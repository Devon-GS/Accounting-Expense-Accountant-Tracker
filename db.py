"""SQLite persistence for the personal accounting application.

The database stores all monetary values as integer cents.  This module keeps
SQL and transaction updates in one place so the Streamlit pages can remain
focused on presentation.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Mapping

DB_PATH = Path(__file__).with_name("accounting.db")
DEFAULT_VAT_RATE = 15.0

EXPENSE_ACCOUNTS = [
    "Accounting fees",
    "Advertising and promotions",
    "Assets under R7000",
    "Bank charges",
    "Cleaning",
    "Courier and postage",
    "Electricity and water",
    "Entertainment expenses",
    "Gas",
    "Insurance",
    "Mibco",
    "Motor vehicle expenses - Fines and license",
    "Motor vehicle expenses - Fuel and oil",
    "Motor vehicle expenses - Repair and maintenance",
    "Packaging",
    "Pest control",
    "Printing and stationery",
    "Rent paid",
    "Repairs and maintenance",
    "Repairs and maintenance - Land and buildings",
    "Salaries and wages",
    "SARS - PAYE/UIF",
    "Security expenses",
    "Stock Shrinkage",
    "Subscriptions",
    "Telephone and internet",
    "Travel and accommodation - Overseas",
    "Uniforms",
    "Workman's compensation fund",
]

OTHER_INCOME_ACCOUNTS = ["Insurance Claim", "TERS-Fund pay-out", "Interest Received"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL CHECK (category IN ('EXPENSE', 'OTHER_INCOME')),
    display_order INTEGER NOT NULL,
    is_zero_rated INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_rated IN (0, 1))
);
CREATE TABLE IF NOT EXISTS supplier_rules (
    id INTEGER PRIMARY KEY,
    pattern TEXT NOT NULL UNIQUE,
    match_type TEXT NOT NULL CHECK (match_type IN ('EXACT', 'CONTAINS')),
    action TEXT NOT NULL CHECK (action IN ('ALLOCATE', 'IGNORE')),
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    is_zero_rated INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_rated IN (0, 1))
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    tx_hash TEXT NOT NULL UNIQUE,
    tx_date TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('TILL', 'OFX', 'CREDIT_CARD', 'MANUAL')),
    raw_supplier TEXT NOT NULL,
    memo TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL,
    vat_rate REAL NOT NULL DEFAULT 15.0,
    vat_overridden INTEGER NOT NULL DEFAULT 0 CHECK (vat_overridden IN (0, 1)),
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    is_ignored INTEGER NOT NULL DEFAULT 0 CHECK (is_ignored IN (0, 1)),
    rule_id INTEGER REFERENCES supplier_rules(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS accountant_figures (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    month TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    UNIQUE(account_id, month)
);
CREATE TABLE IF NOT EXISTS ofx_import_blacklist (
    id INTEGER PRIMARY KEY,
    transaction_name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(tx_date);
CREATE INDEX IF NOT EXISTS idx_transactions_account ON transactions(account_id);
"""


def connect(path: str | Path = DB_PATH) -> sqlite3.Connection:
    """Open a configured SQLite connection."""
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(connection: sqlite3.Connection) -> None:
    """Create tables and seed the exact accountant account list."""
    # Whitelist entries represented allowed payees, so never migrate them into
    # the blacklist. Retire the legacy table before creating the new empty one.
    connection.execute("DROP TABLE IF EXISTS ofx_import_whitelist")
    connection.executescript(SCHEMA)
    for table, column, definition in (
        ("accounts", "is_zero_rated", "INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_rated IN (0, 1))"),
        ("supplier_rules", "is_zero_rated", "INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_rated IN (0, 1))"),
    ):
        columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    connection.execute("UPDATE supplier_rules SET is_zero_rated = 0 WHERE action = 'IGNORE'")

    transaction_schema = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'transactions'"
    ).fetchone()[0]
    if "'CREDIT_CARD'" not in transaction_schema:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("DROP INDEX IF EXISTS idx_transactions_date")
        connection.execute("DROP INDEX IF EXISTS idx_transactions_account")
        connection.execute("ALTER TABLE transactions RENAME TO transactions_legacy")
        connection.execute(
            """CREATE TABLE transactions (
                id INTEGER PRIMARY KEY,
                tx_hash TEXT NOT NULL UNIQUE,
                tx_date TEXT NOT NULL,
                source TEXT NOT NULL CHECK (source IN ('TILL', 'OFX', 'CREDIT_CARD', 'MANUAL')),
                raw_supplier TEXT NOT NULL,
                memo TEXT NOT NULL DEFAULT '',
                amount_cents INTEGER NOT NULL,
                vat_rate REAL NOT NULL DEFAULT 15.0,
                vat_overridden INTEGER NOT NULL DEFAULT 0 CHECK (vat_overridden IN (0, 1)),
                account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
                is_ignored INTEGER NOT NULL DEFAULT 0 CHECK (is_ignored IN (0, 1)),
                rule_id INTEGER REFERENCES supplier_rules(id) ON DELETE SET NULL
            )"""
        )
        connection.execute(
            """INSERT INTO transactions
               (id, tx_hash, tx_date, source, raw_supplier, memo, amount_cents,
                vat_rate, vat_overridden, account_id, is_ignored, rule_id)
               SELECT id, tx_hash, tx_date, source, raw_supplier, memo, amount_cents,
                      15.0, 0, account_id, is_ignored, rule_id
               FROM transactions_legacy"""
        )
        connection.execute("DROP TABLE transactions_legacy")
        connection.execute("CREATE INDEX idx_transactions_date ON transactions(tx_date)")
        connection.execute("CREATE INDEX idx_transactions_account ON transactions(account_id)")
        connection.execute("PRAGMA foreign_keys = ON")
    transaction_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(transactions)")
    }
    if "vat_rate" not in transaction_columns:
        connection.execute(
            "ALTER TABLE transactions ADD COLUMN vat_rate REAL NOT NULL DEFAULT 15.0"
        )
    if "vat_overridden" not in transaction_columns:
        connection.execute(
            "ALTER TABLE transactions ADD COLUMN vat_overridden INTEGER NOT NULL DEFAULT 0 "
            "CHECK (vat_overridden IN (0, 1))"
        )
    connection.execute(
        "UPDATE transactions SET vat_rate = ? WHERE vat_rate IS NULL",
        (DEFAULT_VAT_RATE,),
    )
    connection.execute(
        "INSERT INTO app_settings(key, value) VALUES ('vat_rate', ?) "
        "ON CONFLICT(key) DO NOTHING",
        (DEFAULT_VAT_RATE,),
    )
    rows = [(name, "EXPENSE", index) for index, name in enumerate(EXPENSE_ACCOUNTS)]
    offset = len(rows)
    rows.extend(
        (name, "OTHER_INCOME", offset + index)
        for index, name in enumerate(OTHER_INCOME_ACCOUNTS)
    )
    connection.executemany(
        """INSERT INTO accounts(name, category, display_order)
           VALUES (?, ?, ?)
           ON CONFLICT(name) DO UPDATE SET category = excluded.category,
                                           display_order = excluded.display_order""",
        rows,
    )
    connection.commit()


def get_vat_rate(connection: sqlite3.Connection) -> float:
    """Return the configured default VAT rate as a non-negative percentage."""
    row = connection.execute(
        "SELECT value FROM app_settings WHERE key = 'vat_rate'"
    ).fetchone()
    return float(row[0]) if row is not None else DEFAULT_VAT_RATE


def save_vat_rate(connection: sqlite3.Connection, vat_rate: object) -> float:
    """Validate and persist the default VAT rate as a decimal percentage."""
    try:
        value = Decimal(str(vat_rate))
    except (InvalidOperation, ValueError):
        raise ValueError("VAT rate must be a non-negative number") from None
    if not value.is_finite() or value < 0:
        raise ValueError("VAT rate must be a non-negative number")
    rate = float(value)
    connection.execute(
        "INSERT INTO app_settings(key, value) VALUES ('vat_rate', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (rate,),
    )
    connection.commit()
    return rate


def open_database(path: str | Path = DB_PATH) -> sqlite3.Connection:
    """Open a database, creating its schema and seed data when necessary."""
    connection = connect(path)
    initialize_database(connection)
    return connection


def account_map(connection: sqlite3.Connection) -> dict[str, int]:
    return {
        row["name"]: row["id"]
        for row in connection.execute("SELECT id, name FROM accounts ORDER BY display_order")
    }


def get_ofx_import_blacklist(connection: sqlite3.Connection) -> list[str]:
    """Return configured OFX blacklist names in display order."""
    return [
        row["transaction_name"]
        for row in connection.execute(
            "SELECT transaction_name FROM ofx_import_blacklist ORDER BY transaction_name COLLATE NOCASE"
        )
    ]


def save_ofx_import_blacklist(
    connection: sqlite3.Connection, transaction_names: list[str]
) -> list[str]:
    """Replace the OFX blacklist with cleaned, case-insensitively unique names."""
    cleaned_names: list[str] = []
    seen: set[str] = set()
    for name in transaction_names:
        cleaned = name.strip()
        key = cleaned.casefold()
        if not cleaned or key in seen:
            continue
        seen.add(key)
        cleaned_names.append(cleaned)

    connection.execute("DELETE FROM ofx_import_blacklist")
    connection.executemany(
        "INSERT INTO ofx_import_blacklist(transaction_name) VALUES (?)",
        [(name,) for name in cleaned_names],
    )
    connection.commit()
    return cleaned_names


def get_zero_rated_accounts(connection: sqlite3.Connection) -> list[str]:
    """Return zero-rated account names in display order."""
    return [
        row["name"]
        for row in connection.execute(
            "SELECT name FROM accounts WHERE is_zero_rated = 1 ORDER BY display_order"
        )
    ]


def save_zero_rated_accounts(
    connection: sqlite3.Connection, account_names: list[str]
) -> list[str]:
    """Replace the configured zero-rated accounts and return saved names."""
    cleaned_names = list(dict.fromkeys(name.strip() for name in account_names if name.strip()))
    connection.execute("UPDATE accounts SET is_zero_rated = 0")
    if cleaned_names:
        connection.executemany(
            "UPDATE accounts SET is_zero_rated = 1 WHERE name = ?",
            [(name,) for name in cleaned_names],
        )
    connection.commit()
    return get_zero_rated_accounts(connection)


def insert_or_update_transaction(
    connection: sqlite3.Connection, values: Mapping[str, object]
) -> str:
    """Upsert an imported transaction and return ``added``, ``updated`` or ``skipped``.

    Existing manual classification is preserved when a source re-upload changes
    only the imported amount or memo.
    """
    tx_hash = str(values["tx_hash"])
    existing = connection.execute(
        "SELECT amount_cents, vat_rate, vat_overridden, memo, account_id, is_ignored, rule_id FROM transactions WHERE tx_hash = ?",
        (tx_hash,),
    ).fetchone()
    if existing is None:
        values_to_insert = dict(values)
        values_to_insert.setdefault("vat_overridden", 0)
        connection.execute(
            """INSERT INTO transactions
               (tx_hash, tx_date, source, raw_supplier, memo, amount_cents,
                vat_rate, vat_overridden, account_id, is_ignored, rule_id)
               VALUES (:tx_hash, :tx_date, :source, :raw_supplier, :memo,
                       :amount_cents, :vat_rate, :vat_overridden, :account_id, :is_ignored, :rule_id)""",
            values_to_insert,
        )
        return "added"
    existing_vat_overridden = bool(existing["vat_overridden"])
    changed = (
        existing["amount_cents"] != values["amount_cents"]
        or existing["memo"] != values.get("memo", "")
    )
    if not existing_vat_overridden:
        changed = changed or existing["vat_rate"] != values["vat_rate"]
    if not changed:
        return "skipped"
    connection.execute(
        "UPDATE transactions SET amount_cents = ?, vat_rate = ?, memo = ? WHERE tx_hash = ?",
        (
            values["amount_cents"],
            existing["vat_rate"] if existing_vat_overridden else values["vat_rate"],
            values.get("memo", ""),
            tx_hash,
        ),
    )
    return "updated"

