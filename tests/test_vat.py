import sqlite3
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from db import (
    get_vat_rate,
    get_zero_rated_accounts,
    insert_or_update_transaction,
    open_database,
    save_vat_rate,
    save_zero_rated_accounts,
)
from ingestion import add_manual_transaction, import_ofx, vat_exclusive_cents
from rules import apply_rules, save_supplier_rule


class VatSettingsTests(unittest.TestCase):
    def test_default_and_decimal_vat_rate_are_persisted(self):
        connection = open_database(":memory:")
        try:
            self.assertEqual(get_vat_rate(connection), 15.0)
            self.assertEqual(save_vat_rate(connection, Decimal("14.25")), 14.25)
            self.assertEqual(get_vat_rate(connection), 14.25)
            with self.assertRaises(ValueError):
                save_vat_rate(connection, -0.01)
        finally:
            connection.close()

    def test_existing_transactions_are_backfilled_without_changing_gross_amount(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            connection = sqlite3.connect(path)
            connection.executescript(
                """
                CREATE TABLE transactions (
                    id INTEGER PRIMARY KEY,
                    tx_hash TEXT NOT NULL UNIQUE,
                    tx_date TEXT NOT NULL,
                    source TEXT NOT NULL CHECK (source IN ('TILL', 'OFX', 'MANUAL')),
                    raw_supplier TEXT NOT NULL,
                    memo TEXT NOT NULL DEFAULT '',
                    amount_cents INTEGER NOT NULL,
                    account_id INTEGER,
                    is_ignored INTEGER NOT NULL DEFAULT 0,
                    rule_id INTEGER
                );
                INSERT INTO transactions
                    (tx_hash, tx_date, source, raw_supplier, amount_cents)
                VALUES ('legacy', '2026-10-01', 'MANUAL', 'Supplier', 11500);
                """
            )
            connection.commit()
            connection.close()

            migrated = open_database(path)
            try:
                row = migrated.execute(
                    "SELECT amount_cents, vat_rate FROM transactions WHERE tx_hash = 'legacy'"
                ).fetchone()
                self.assertEqual((row["amount_cents"], row["vat_rate"]), (11500, 15.0))
            finally:
                migrated.close()

    def test_manual_entry_captures_current_rate(self):
        connection = open_database(":memory:")
        try:
            save_vat_rate(connection, "12.5")
            add_manual_transaction(connection, date(2026, 10, 1), "Manual", 11250)
            row = connection.execute(
                "SELECT amount_cents, vat_rate FROM transactions"
            ).fetchone()
            self.assertEqual((row["amount_cents"], row["vat_rate"]), (11250, 12.5))
        finally:
            connection.close()

    def test_ofx_import_captures_current_rate(self):
        transactions = [
            SimpleNamespace(
                id="expense-1",
                date=date(2026, 10, 1),
                amount=Decimal("-115.00"),
                payee="Coffee Shop",
                memo="",
            )
        ]
        parsed_ofx = SimpleNamespace(
            accounts=[
                SimpleNamespace(
                    account_id="1234",
                    statement=SimpleNamespace(transactions=transactions),
                )
            ]
        )
        connection = open_database(":memory:")
        try:
            save_vat_rate(connection, 14.25)
            from db import save_ofx_import_whitelist

            save_ofx_import_whitelist(connection, ["Coffee Shop"])
            with patch("ofxparse.OfxParser.parse", return_value=parsed_ofx):
                import_ofx(connection, BytesIO(b"not parsed in this test"))
            row = connection.execute("SELECT vat_rate FROM transactions").fetchone()
            self.assertEqual(row["vat_rate"], 14.25)
        finally:
            connection.close()

    def test_vat_exclusive_calculation_uses_decimal_rounding(self):
        self.assertEqual(vat_exclusive_cents(11500, 15), 10000)
        self.assertEqual(vat_exclusive_cents(10000, 14.25), 8753)
        self.assertEqual(vat_exclusive_cents(10000, 0), 10000)

    def test_zero_rated_account_helpers_persist_account_selection(self):
        connection = open_database(":memory:")
        try:
            save_zero_rated_accounts(connection, ["Rent paid", "Rent paid"])
            self.assertEqual(get_zero_rated_accounts(connection), ["Rent paid"])
            row = connection.execute(
                "SELECT is_zero_rated FROM accounts WHERE name = 'Rent paid'"
            ).fetchone()
            self.assertEqual(row["is_zero_rated"], 1)
        finally:
            connection.close()

    def test_zero_rated_supplier_rule_sets_transaction_override(self):
        connection = open_database(":memory:")
        try:
            add_manual_transaction(connection, date(2026, 10, 1), "Zero Supplier", 11500)
            account_id = connection.execute(
                "SELECT id FROM accounts WHERE name = 'Rent paid'"
            ).fetchone()[0]
            save_supplier_rule(connection, "Zero Supplier", "EXACT", "ALLOCATE", account_id, True)
            row = connection.execute(
                "SELECT account_id, vat_rate, vat_overridden FROM transactions"
            ).fetchone()
            self.assertEqual(row["account_id"], account_id)
            self.assertEqual((row["vat_rate"], row["vat_overridden"]), (0.0, 1))
        finally:
            connection.close()

    def test_standard_supplier_rule_does_not_change_existing_vat_rate(self):
        connection = open_database(":memory:")
        try:
            save_vat_rate(connection, 12.5)
            add_manual_transaction(connection, date(2026, 10, 1), "Standard Supplier", 11250)
            account_id = connection.execute(
                "SELECT id FROM accounts WHERE name = 'Rent paid'"
            ).fetchone()[0]
            save_supplier_rule(connection, "Standard Supplier", "EXACT", "ALLOCATE", account_id)
            row = connection.execute(
                "SELECT vat_rate, vat_overridden FROM transactions"
            ).fetchone()
            self.assertEqual((row["vat_rate"], row["vat_overridden"]), (12.5, 0))
        finally:
            connection.close()

    def test_apply_rules_zero_rates_unallocated_transactions(self):
        connection = open_database(":memory:")
        try:
            add_manual_transaction(connection, date(2026, 10, 1), "Rule Supplier", 11500)
            account_id = connection.execute(
                "SELECT id FROM accounts WHERE name = 'Rent paid'"
            ).fetchone()[0]
            connection.execute(
                "INSERT INTO supplier_rules(pattern, match_type, action, account_id, is_zero_rated) "
                "VALUES (?, 'EXACT', 'ALLOCATE', ?, 1)",
                ("Rule Supplier", account_id),
            )
            connection.commit()
            summary = apply_rules(connection)
            self.assertEqual(summary.allocated, 1)
            row = connection.execute(
                "SELECT vat_rate, vat_overridden FROM transactions"
            ).fetchone()
            self.assertEqual((row["vat_rate"], row["vat_overridden"]), (0.0, 1))
        finally:
            connection.close()

    def test_overridden_rate_is_preserved_and_unchanged_reupload_is_skipped(self):
        connection = open_database(":memory:")
        try:
            values = {
                "tx_hash": "override-hash",
                "tx_date": "2026-10-01",
                "source": "OFX",
                "raw_supplier": "Supplier",
                "memo": "Memo",
                "amount_cents": 11500,
                "vat_rate": 0.0,
                "vat_overridden": 1,
                "account_id": None,
                "is_ignored": 0,
                "rule_id": None,
            }
            self.assertEqual(insert_or_update_transaction(connection, values), "added")
            reupload = dict(values, vat_rate=15.0, vat_overridden=0)
            self.assertEqual(insert_or_update_transaction(connection, reupload), "skipped")
            row = connection.execute(
                "SELECT vat_rate, vat_overridden FROM transactions"
            ).fetchone()
            self.assertEqual((row["vat_rate"], row["vat_overridden"]), (0.0, 1))
        finally:
            connection.close()

    def test_zero_rated_account_takes_precedence_in_net_calculation(self):
        gross = 11500
        self.assertEqual(vat_exclusive_cents(gross, 0.0), 11500)
        self.assertNotEqual(
            vat_exclusive_cents(gross, 15.0), vat_exclusive_cents(gross, 0.0)
        )


if __name__ == "__main__":
    unittest.main()
