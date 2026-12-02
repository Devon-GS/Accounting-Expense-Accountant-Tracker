"""Import parsers and import helpers for Till, OFX and manual transactions."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import BinaryIO

from openpyxl import load_workbook

from db import insert_or_update_transaction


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


def money_to_cents(value: object) -> int:
    """Convert a numeric Rand value to cents without binary floating-point math."""
    amount = Decimal(str(value).replace(",", "").strip())
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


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
                "account_id": None,
                "is_ignored": 0,
                "rule_id": None,
            },
        )
        setattr(summary, status, getattr(summary, status) + 1)
    connection.commit()
    return summary


def import_ofx(connection: sqlite3.Connection, source: str | Path | BinaryIO) -> ImportSummary:
    """Import OFX transactions using FITID-based deduplication."""
    try:
        from ofxparse import OfxParser
    except ImportError as exc:  # pragma: no cover - dependency is declared in requirements.txt
        raise RuntimeError("OFX imports require the 'ofxparse' package") from exc
    if hasattr(source, "seek"):
        source.seek(0)
    ofx = OfxParser.parse(source)
    summary = ImportSummary()
    for account in ofx.accounts:
        account_key = str(getattr(account, "account_id", ""))
        for tx in account.statement.transactions:
            fitid = str(getattr(tx, "id", ""))
            if not fitid:
                continue
            tx_hash = hashlib.sha256(f"OFX|{account_key}|{fitid}".encode()).hexdigest()
            tx_date = tx.date.date() if hasattr(tx.date, "date") else tx.date
            values = {
                "tx_hash": tx_hash,
                "tx_date": tx_date.isoformat(),
                "source": "OFX",
                "raw_supplier": str(getattr(tx, "payee", "") or "").strip(),
                "memo": str(getattr(tx, "memo", "") or "").strip(),
                "amount_cents": money_to_cents(tx.amount),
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
            "account_id": None,
            "is_ignored": 0,
            "rule_id": None,
        },
    )
    connection.commit()
    return status


def _month_label(value: object) -> str | None:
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


def import_accountant_workbook(
    connection: sqlite3.Connection, source: str | Path | BinaryIO
) -> int:
    """Import a conventional account-by-month management workbook.

    The parser finds a row containing month headings, then matches account
    names exactly in the first three columns beneath that heading.
    """
    workbook = load_workbook(source, data_only=True, read_only=True)
    account_rows = {
        row["name"]: row["id"]
        for row in connection.execute("SELECT id, name FROM accounts")
    }
    imported = 0
    try:
        for sheet in workbook.worksheets:
            header_row = None
            month_columns: dict[int, str] = {}
            for row_index, row in enumerate(sheet.iter_rows(min_row=1, max_row=15, values_only=True), start=1):
                found = {index: month for index, value in enumerate(row) if (month := _month_label(value))}
                if len(found) >= 2:
                    header_row, month_columns = row_index, found
                    break
            if header_row is None:
                continue
            for row in sheet.iter_rows(min_row=header_row + 1, values_only=True):
                account_name = next(
                    (str(value).strip() for value in row[:3] if str(value or "").strip() in account_rows),
                    None,
                )
                if account_name is None:
                    continue
                for column, month in month_columns.items():
                    value = row[column] if column < len(row) else None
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

