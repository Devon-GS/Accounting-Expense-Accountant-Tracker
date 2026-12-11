"""Import parsers and import helpers for Till, OFX, credit-card CSV and manual transactions."""

from __future__ import annotations

import hashlib
import csv
import io
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import BinaryIO

from openpyxl import load_workbook

from db import get_ofx_import_blacklist, get_vat_rate, insert_or_update_transaction


@dataclass(frozen=True)
class TillTransaction:
    tx_date: date
    raw_supplier: str
    amount_cents: int
    tx_hash: str
    source: str = "TILL"
    memo: str = ""


@dataclass
class ImportSummary:
    added: int = 0
    updated: int = 0
    skipped: int = 0

    @property
    def processed(self) -> int:
        return self.added + self.updated + self.skipped


@dataclass(frozen=True)
class CreditCardTransaction:
    tx_date: date
    raw_supplier: str
    amount_cents: int
    tx_hash: str
    memo: str = ""


def _parse_credit_card_date(value: object) -> date:
    text = str(value or "").strip()
    for pattern in (
        "%m/%d/%Y %H:%M",
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y %I:%M %p",
        "%m/%d/%Y %I:%M:%S %p",
    ):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    raise ValueError(f"Could not parse credit-card date: {value!r}")


def _parse_credit_card_amount(value: object) -> int:
    text = str(value or "").strip()
    if not text:
        raise ValueError("Credit-card amount is blank")
    if text.startswith("(") and text.endswith(")"):
        text = f"-{text[1:-1]}"
    text = re.sub(r"[^0-9.+-]", "", text)
    return abs(money_to_cents(text))


def parse_credit_card_csv(source: str | Path | BinaryIO) -> list[CreditCardTransaction]:
    """Parse the credit-card CSV export's metadata and transaction sections."""
    if isinstance(source, (str, Path)):
        with open(source, "rb") as handle:
            content = handle.read().decode("utf-8-sig")
    else:
        if hasattr(source, "seek"):
            source.seek(0)
        content = source.read()
        if isinstance(content, bytes):
            content = content.decode("utf-8-sig")

    rows = list(csv.reader(io.StringIO(content)))
    header_index = next(
        (
            index
            for index, row in enumerate(rows)
            if row and row[0].strip().casefold().rstrip(":") == "purchase date"
        ),
        None,
    )
    if header_index is None:
        raise ValueError("Credit-card CSV is missing the Purchase date header")

    header = {
        cell.strip().casefold().rstrip(":"): index
        for index, cell in enumerate(rows[header_index])
        if cell.strip()
    }
    required = {"purchase date", "description", "amount"}
    if not required.issubset(header):
        raise ValueError("Credit-card CSV is missing a required transaction column")

    account_number = ""
    for row in rows[:header_index]:
        if row and row[0].strip().casefold().rstrip(":") == "account number" and len(row) > 1:
            account_number = row[1].strip()
            break

    transactions: list[CreditCardTransaction] = []
    for row_number, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        try:
            tx_date = _parse_credit_card_date(row[header["purchase date"]])
            supplier = row[header["description"]].strip()
            amount_cents = _parse_credit_card_amount(row[header["amount"]])
        except (IndexError, ValueError):
            continue
        if not supplier or amount_cents == 0:
            continue
        reference = row[header["reference number"]].strip() if "reference number" in header and header["reference number"] < len(row) else ""
        memo = row[header["addendum data"]].strip() if "addendum data" in header and header["addendum data"] < len(row) else ""
        tx_hash = hashlib.sha256(
            f"CREDIT_CARD|{account_number}|{reference}|{row_number}|{tx_date.isoformat()}|{supplier}|{amount_cents}".encode("utf-8")
        ).hexdigest()
        transactions.append(CreditCardTransaction(tx_date, supplier, amount_cents, tx_hash, memo))
    return transactions


def import_credit_card(
    connection: sqlite3.Connection,
    source: str | Path | BinaryIO,
) -> ImportSummary:
    """Import credit-card purchases from a CSV export."""
    summary = ImportSummary()
    vat_rate = get_vat_rate(connection)
    for transaction in parse_credit_card_csv(source):
        status = insert_or_update_transaction(
            connection,
            {
                "tx_hash": transaction.tx_hash,
                "tx_date": transaction.tx_date.isoformat(),
                "source": "CREDIT_CARD",
                "raw_supplier": transaction.raw_supplier,
                "memo": transaction.memo,
                "amount_cents": transaction.amount_cents,
                "vat_rate": vat_rate,
                "account_id": None,
                "is_ignored": 0,
                "rule_id": None,
            },
        )
        setattr(summary, status, getattr(summary, status) + 1)
    connection.commit()
    return summary


def money_to_cents(value: object) -> int:
    """Convert a numeric Rand value to cents without binary floating-point math."""
    amount = Decimal(str(value).replace(",", "").strip())
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def vat_exclusive_cents(gross_cents: int, vat_rate: object) -> int:
    """Convert a gross amount to VAT-exclusive cents using Decimal arithmetic."""
    rate = Decimal(str(vat_rate))
    if not rate.is_finite() or rate < 0:
        raise ValueError("VAT rate must be a non-negative number")
    net = Decimal(gross_cents) / (Decimal(1) + rate / Decimal(100))
    return int(net.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _normalize_ofx_transaction_name(value: object) -> str:
    """Normalize OFX names for case-insensitive, whitespace-safe matching."""
    return " ".join(str(value or "").split()).casefold()


def match_ofx_transaction_name(
    transaction_name: object, configured_names: list[str]
) -> str | None:
    """Return the most specific blacklist name matching an OFX description.

    Blacklist entries match either the complete normalized description or its
    leading words. Prefix matching requires a delimiter boundary, so ``MTN``
    does not match ``MTNMobile`` but does match ``MTN SP`` or ``MTN_SP``.
    Whitespace, ``_``, ``-`` and ``/`` are accepted delimiters. When more than
    one entry matches, exact matches win and the longest prefix wins (for
    example, ``MTN SP`` beats ``MTN``).
    """
    description = _normalize_ofx_transaction_name(transaction_name)
    if not description:
        return None

    normalized_names = [
        (name, _normalize_ofx_transaction_name(name))
        for name in configured_names
        if _normalize_ofx_transaction_name(name)
    ]
    exact_matches = [name for name, normalized in normalized_names if normalized == description]
    if exact_matches:
        return max(exact_matches, key=lambda name: len(_normalize_ofx_transaction_name(name)))

    prefix_matches = [
        name
        for name, normalized in normalized_names
        if description.startswith(normalized)
        and (
            len(description) == len(normalized)
            or description[len(normalized)] in " _-/"
        )
    ]
    if not prefix_matches:
        return None
    return max(prefix_matches, key=lambda name: len(_normalize_ofx_transaction_name(name)))


def _parse_month_year(value: object) -> tuple[int, int]:
    text = str(value or "").strip().lstrip("'")
    match = re.search(r"([A-Za-z]+)\s+([0-9]{2,4})", text)
    if not match:
        raise ValueError(f"Could not parse month/year from A2: {value!r}")
    month = next(
        (index for index in range(1, 13) if date(2000, index, 1).strftime("%B").lower().startswith(match.group(1).lower())),
        None,
    )
    if month is None:
        raise ValueError(f"Unknown month in A2: {value!r}")
    year = int(match.group(2))
    if year < 100:
        year += 2000
    return month, year


def parse_till_sheet(sheet) -> list[TillTransaction]:
    """Parse the Till matrix layout described in the project specification."""
    month, year = _parse_month_year(sheet["A2"].value)
    transactions: list[TillTransaction] = []
    for row in sheet.iter_rows(min_row=6, max_col=32, values_only=True):
        supplier_value = row[0]
        supplier = str(supplier_value or "").strip()
        if not supplier:
            continue
        if supplier.upper() == "SUB TOTAL":
            break
        for column_index, value in enumerate(row[1:32], start=2):
            if value is None or isinstance(value, bool):
                continue
            try:
                amount_cents = money_to_cents(value)
            except (ArithmeticError, ValueError):
                continue
            if amount_cents == 0:
                continue
            day_value = sheet.cell(row=4, column=column_index).value
            try:
                day = int(day_value)
                tx_date = date(year, month, day)
            except (TypeError, ValueError):
                continue
            tx_hash = hashlib.sha256(
                f"TILL|{tx_date.isoformat()}|{supplier}".encode("utf-8")
            ).hexdigest()
            transactions.append(TillTransaction(tx_date, supplier, amount_cents, tx_hash))
    return transactions


def parse_till_workbook(source: str | Path | BinaryIO, sheet_name: str) -> list[TillTransaction]:
    """Load and parse one Till workbook sheet with formulas disabled."""
    workbook = load_workbook(source, data_only=True, read_only=True)
    try:
        if sheet_name not in workbook.sheetnames:
            raise ValueError(f"Unknown Till sheet: {sheet_name}")
        return parse_till_sheet(workbook[sheet_name])
    finally:
        workbook.close()


def import_till(
    connection: sqlite3.Connection,
    source: str | Path | BinaryIO,
    sheet_name: str,
) -> ImportSummary:
    """Parse one sheet and upsert its transactions."""
    summary = ImportSummary()
    vat_rate = get_vat_rate(connection)
    for transaction in parse_till_workbook(source, sheet_name):
        status = insert_or_update_transaction(
            connection,
            {
                "tx_hash": transaction.tx_hash,
                "tx_date": transaction.tx_date.isoformat(),
                "source": transaction.source,
                "raw_supplier": transaction.raw_supplier,
                "memo": transaction.memo,
                "amount_cents": transaction.amount_cents,
                "vat_rate": vat_rate,
                "account_id": None,
                "is_ignored": 0,
                "rule_id": None,
            },
        )
        setattr(summary, status, getattr(summary, status) + 1)
    connection.commit()
    return summary


def import_ofx(connection: sqlite3.Connection, source: str | Path | BinaryIO) -> ImportSummary:
    """Import OFX expenses using FITID-based deduplication.

    OFX bank debits are represented by negative ``TRNAMT`` values.  Credits
    (income/refunds) and zero-value entries are deliberately excluded because
    this importer feeds the expense ledger.  Imported expenses are stored as
    positive cents, matching Till and manual expense entries.
    """
    try:
        from ofxparse import OfxParser
    except ImportError as exc:  # pragma: no cover - dependency is declared in requirements.txt
        raise RuntimeError("OFX imports require the 'ofxparse' package") from exc
    if hasattr(source, "seek"):
        source.seek(0)
    ofx = OfxParser.parse(source)
    blacklist = get_ofx_import_blacklist(connection)
    vat_rate = get_vat_rate(connection)
    summary = ImportSummary()
    for account in ofx.accounts:
        account_key = str(getattr(account, "account_id", ""))
        for tx in account.statement.transactions:
            fitid = str(getattr(tx, "id", ""))
            if not fitid:
                continue
            amount_cents = money_to_cents(tx.amount)
            if amount_cents >= 0:
                continue
            transaction_name = str(
                getattr(tx, "payee", "") or getattr(tx, "name", "") or ""
            ).strip()
            if match_ofx_transaction_name(transaction_name, blacklist) is not None:
                continue
            tx_hash = hashlib.sha256(f"OFX|{account_key}|{fitid}".encode()).hexdigest()
            tx_date = tx.date.date() if hasattr(tx.date, "date") else tx.date
            values = {
                "tx_hash": tx_hash,
                "tx_date": tx_date.isoformat(),
                "source": "OFX",
                "raw_supplier": transaction_name,
                "memo": str(getattr(tx, "memo", "") or "").strip(),
                "amount_cents": abs(amount_cents),
                "vat_rate": vat_rate,
                "account_id": None,
                "is_ignored": 0,
                "rule_id": None,
            }
            status = insert_or_update_transaction(connection, values)
            setattr(summary, status, getattr(summary, status) + 1)
    connection.commit()
    return summary


def add_manual_transaction(
    connection: sqlite3.Connection,
    tx_date: date,
    supplier: str,
    amount_cents: int,
    memo: str = "",
) -> str:
    """Insert a manual entry with a deterministic hash."""
    vat_rate = get_vat_rate(connection)
    tx_hash = hashlib.sha256(
        f"MANUAL|{tx_date.isoformat()}|{supplier.strip()}|{amount_cents}|{memo.strip()}".encode()
    ).hexdigest()
    status = insert_or_update_transaction(
        connection,
        {
            "tx_hash": tx_hash,
            "tx_date": tx_date.isoformat(),
            "source": "MANUAL",
            "raw_supplier": supplier.strip(),
            "memo": memo.strip(),
            "amount_cents": amount_cents,
            "vat_rate": vat_rate,
            "account_id": None,
            "is_ignored": 0,
            "rule_id": None,
        },
    )
    connection.commit()
    return status


def _month_label(value: object) -> str | None:
    if isinstance(value, (datetime, date)):
        return f"{value.year:04d}-{value.month:02d}"
    text = str(value or "").strip().lstrip("'")
    match = re.search(r"([A-Za-z]{3,9})[\s/-]+([0-9]{2,4})", text)
    if not match:
        return None
    month = next(
        (i for i in range(1, 13) if date(2000, i, 1).strftime("%B").lower().startswith(match.group(1).lower())),
        None,
    )
    if month is None:
        return None
    year = int(match.group(2))
    if year < 100:
        year += 2000
    return f"{year:04d}-{month:02d}"


def _accountant_month_columns(sheet) -> tuple[int | None, dict[int, str]]:
    """Find the management-account month header row and its month columns."""
    for row_index, row in enumerate(
        sheet.iter_rows(min_row=1, max_row=15, values_only=True), start=1
    ):
        found = {
            index: month
            for index, value in enumerate(row)
            if (month := _month_label(value))
        }
        if found:
            return row_index, found
    return None, {}


def accountant_workbook_options(
    source: str | Path | BinaryIO,
) -> dict[str, list[str]]:
    """Return each management-account sheet and its available month columns."""
    if hasattr(source, "seek"):
        source.seek(0)
    workbook = load_workbook(source, data_only=True, read_only=True)
    try:
        options: dict[str, list[str]] = {}
        for sheet in workbook.worksheets:
            _, month_columns = _accountant_month_columns(sheet)
            if month_columns:
                options[sheet.title] = list(dict.fromkeys(month_columns.values()))
        return options
    finally:
        workbook.close()


def import_accountant_workbook(
    connection: sqlite3.Connection,
    source: str | Path | BinaryIO,
    sheet_name: str,
    month: str,
) -> int:
    """Import one month column from one account-by-month workbook sheet.

    The parser finds a row containing month headings, then matches account
    names exactly in the first three columns beneath that heading. ``month``
    must be the normalized ``YYYY-MM`` value returned by
    :func:`accountant_workbook_options`.
    """
    if hasattr(source, "seek"):
        source.seek(0)
    workbook = load_workbook(source, data_only=True, read_only=True)
    account_rows = {
        row["name"]: row["id"]
        for row in connection.execute("SELECT id, name FROM accounts")
    }
    imported = 0
    try:
        if sheet_name not in workbook.sheetnames:
            raise ValueError(f"Unknown management-account sheet: {sheet_name}")
        sheet = workbook[sheet_name]
        header_row, month_columns = _accountant_month_columns(sheet)
        matching_columns = [column for column, value in month_columns.items() if value == month]
        if header_row is None or not matching_columns:
            raise ValueError(f"Month {month} was not found on sheet {sheet_name}")
        month_column = matching_columns[0]
        for row in sheet.iter_rows(min_row=header_row + 1, values_only=True):
            account_name = next(
                (str(value).strip() for value in row[:3] if str(value or "").strip() in account_rows),
                None,
            )
            if account_name is None:
                continue
            value = row[month_column] if month_column < len(row) else None
            if value in (None, ""):
                continue
            try:
                cents = money_to_cents(value)
            except (ArithmeticError, ValueError):
                continue
            connection.execute(
                """INSERT INTO accountant_figures(account_id, month, amount_cents)
                   VALUES (?, ?, ?)
                   ON CONFLICT(account_id, month) DO UPDATE SET amount_cents = excluded.amount_cents""",
                (account_rows[account_name], month, cents),
            )
            imported += 1
    finally:
        workbook.close()
    connection.commit()
    return imported

