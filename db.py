"""SQLite persistence for the personal accounting application.

The database stores all monetary values as integer cents.  This module keeps
SQL and transaction updates in one place so the Streamlit pages can remain
focused on presentation.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Mapping

DB_PATH = Path(__file__).with_name("accounting.db")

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
    display_order INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS supplier_rules (
    id INTEGER PRIMARY KEY,
    pattern TEXT NOT NULL UNIQUE,
    match_type TEXT NOT NULL CHECK (match_type IN ('EXACT', 'CONTAINS')),
    action TEXT NOT NULL CHECK (action IN ('ALLOCATE', 'IGNORE')),
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    tx_hash TEXT NOT NULL UNIQUE,
    tx_date TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('TILL', 'OFX', 'CREDIT_CARD', 'MANUAL')),
    raw_supplier TEXT NOT NULL,
    memo TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL,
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
CREATE TABLE IF NOT EXISTS ofx_import_whitelist (
    id INTEGER PRIMARY KEY,
    transaction_name TEXT NOT NULL UNIQUE COLLATE NOCASE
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
    connection.executescript(SCHEMA)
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
                account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
                is_ignored INTEGER NOT NULL DEFAULT 0 CHECK (is_ignored IN (0, 1)),
                rule_id INTEGER REFERENCES supplier_rules(id) ON DELETE SET NULL
            )"""
        )
        connection.execute(
            """INSERT INTO transactions
               (id, tx_hash, tx_date, source, raw_supplier, memo, amount_cents,
                account_id, is_ignored, rule_id)
               SELECT id, tx_hash, tx_date, source, raw_supplier, memo, amount_cents,
                      account_id, is_ignored, rule_id
               FROM transactions_legacy"""
        )
        connection.execute("DROP TABLE transactions_legacy")
        connection.execute("CREATE INDEX idx_transactions_date ON transactions(tx_date)")
        connection.execute("CREATE INDEX idx_transactions_account ON transactions(account_id)")
        connection.execute("PRAGMA foreign_keys = ON")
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


def get_ofx_import_whitelist(connection: sqlite3.Connection) -> list[str]:
    """Return configured OFX transaction names in display order."""
    return [
        row["transaction_name"]
        for row in connection.execute(
            "SELECT transaction_name FROM ofx_import_whitelist ORDER BY transaction_name COLLATE NOCASE"
        )
    ]


def save_ofx_import_whitelist(
    connection: sqlite3.Connection, transaction_names: list[str]
) -> list[str]:
    """Replace the OFX whitelist with cleaned, case-insensitively unique names."""
    cleaned_names: list[str] = []
    seen: set[str] = set()
    for name in transaction_names:
        cleaned = name.strip()
        key = cleaned.casefold()
        if not cleaned or key in seen:
            continue
        seen.add(key)
        cleaned_names.append(cleaned)

    connection.execute("DELETE FROM ofx_import_whitelist")
    connection.executemany(
        "INSERT INTO ofx_import_whitelist(transaction_name) VALUES (?)",
        [(name,) for name in cleaned_names],
    )
    connection.commit()
    return cleaned_names


def insert_or_update_transaction(
    connection: sqlite3.Connection, values: Mapping[str, object]
) -> str:
    """Upsert an imported transaction and return ``added``, ``updated`` or ``skipped``.

    Existing manual classification is preserved when a source re-upload changes
    only the imported amount or memo.
    """
    tx_hash = str(values["tx_hash"])
    existing = connection.execute(
        "SELECT amount_cents, memo, account_id, is_ignored, rule_id FROM transactions WHERE tx_hash = ?",
        (tx_hash,),
    ).fetchone()
    if existing is None:
        connection.execute(
            """INSERT INTO transactions
               (tx_hash, tx_date, source, raw_supplier, memo, amount_cents,
                account_id, is_ignored, rule_id)
               VALUES (:tx_hash, :tx_date, :source, :raw_supplier, :memo,
                       :amount_cents, :account_id, :is_ignored, :rule_id)""",
            dict(values),
        )
        return "added"
    changed = (
        existing["amount_cents"] != values["amount_cents"]
        or existing["memo"] != values.get("memo", "")
    )
    if not changed:
        return "skipped"
    connection.execute(
        "UPDATE transactions SET amount_cents = ?, memo = ? WHERE tx_hash = ?",
        (values["amount_cents"], values.get("memo", ""), tx_hash),
    )
    return "updated"

