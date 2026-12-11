from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import Workbook

from db import get_ofx_import_blacklist, open_database, save_ofx_import_blacklist
from ingestion import (
    accountant_workbook_options,
    import_accountant_workbook,
    import_credit_card,
    import_ofx,
    parse_credit_card_csv,
    match_ofx_transaction_name,
    parse_till_workbook,
)


def till_workbook_bytes() -> BytesIO:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "October 26 DAILY"
    sheet["A2"] = "'October 26"
    sheet["B4"] = 1
    sheet["C4"] = 2
    sheet["D4"] = 3
    sheet["A6"] = "Coffee Shop"
    sheet["B6"] = 123.45
    sheet["C6"] = 0
    sheet["A7"] = "Water Supplier "
    sheet["D7"] = 10
    sheet["A8"] = "SUB TOTAL"
    sheet["B8"] = 999999
    sheet["A9"] = "Should not be read"
    sheet["B9"] = 50
    result = BytesIO()
    workbook.save(result)
    result.seek(0)
    return result


class TillParserTests(unittest.TestCase):
    def test_till_matrix_parser_unpivots_values_and_stops_at_subtotal(self):
        transactions = parse_till_workbook(till_workbook_bytes(), "October 26 DAILY")

        self.assertEqual(
            [(item.tx_date, item.raw_supplier, item.amount_cents) for item in transactions],
            [
                (date(2026, 10, 1), "Coffee Shop", 12345),
                (date(2026, 10, 3), "Water Supplier", 1000),
            ],
        )
        expected_hash = hashlib.sha256(
            b"TILL|2026-10-01|Coffee Shop"
        ).hexdigest()
        self.assertEqual(transactions[0].tx_hash, expected_hash)


    def test_till_parser_skips_empty_and_zero_cells(self):
        transactions = parse_till_workbook(till_workbook_bytes(), "October 26 DAILY")
        self.assertEqual(len(transactions), 2)


class OfxImportTests(unittest.TestCase):
    def test_ofx_name_matching_supports_prefixes_and_normalized_whitespace(self):
        self.assertEqual(
            match_ofx_transaction_name("PHOENIX X261002349 RF1UZAK2", ["PHOENIX"]),
            "PHOENIX",
        )
        self.assertEqual(
            match_ofx_transaction_name("mtn   sp A5129099 0195775054", ["MTN SP"]),
            "MTN SP",
        )
        self.assertEqual(
            match_ofx_transaction_name(
                "TDUPLESSIS_332759866_TDUPLESSI", ["TDUPLESSIS"]
            ),
            "TDUPLESSIS",
        )
        self.assertEqual(
            match_ofx_transaction_name(
                "TDUPLESSIS_998877665_TDUPLESSI", ["TDUPLESSIS"]
            ),
            "TDUPLESSIS",
        )
        self.assertEqual(
            match_ofx_transaction_name("TDUPLESSIS-332759866/TDUPLESSI", ["TDUPLESSIS"]),
            "TDUPLESSIS",
        )
        self.assertIsNone(
            match_ofx_transaction_name("MTNMobile A5129099", ["MTN"])
        )
        self.assertIsNone(
            match_ofx_transaction_name("TDUPLESSIS2_332759866", ["TDUPLESSIS"])
        )
        self.assertIsNone(
            match_ofx_transaction_name("Phoenix", ["Shell"])
        )

    def test_ofx_name_matching_prefers_exact_then_longest_prefix(self):
        self.assertEqual(
            match_ofx_transaction_name("MTN SP", ["MTN", "MTN SP"]),
            "MTN SP",
        )
        self.assertEqual(
            match_ofx_transaction_name("MTN SP A5129099", ["M", "MTN", "MTN SP"]),
            "MTN SP",
        )

    def test_empty_blacklist_imports_all_ofx_debits_but_not_credits(self):
        transactions = [
            SimpleNamespace(
                id="expense-1",
                date=date(2026, 10, 1),
                amount=Decimal("-123.45"),
                payee="Coffee Shop",
                memo="Card purchase",
            ),
            SimpleNamespace(
                id="credit-1",
                date=date(2026, 10, 2),
                amount=Decimal("500.00"),
                payee="Customer refund",
                memo="Credit",
            ),
            SimpleNamespace(
                id="other-expense-1",
                date=date(2026, 10, 2),
                amount=Decimal("-50.00"),
                payee="Unlisted Supplier",
                memo="Should not be imported",
            ),
            SimpleNamespace(
                id="zero-1",
                date=date(2026, 10, 3),
                amount=Decimal("0.00"),
                payee="Zero value",
                memo="",
            ),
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
            with patch("ofxparse.OfxParser.parse", return_value=parsed_ofx):
                summary = import_ofx(connection, BytesIO(b"not parsed in this test"))

            self.assertEqual(summary.added, 2)
            rows = connection.execute(
                "SELECT tx_date, raw_supplier, amount_cents FROM transactions ORDER BY tx_date"
            ).fetchall()
            self.assertEqual(
                [(row["tx_date"], row["raw_supplier"], row["amount_cents"]) for row in rows],
                [
                    ("2026-10-01", "Coffee Shop", 12345),
                    ("2026-10-02", "Unlisted Supplier", 5000),
                ],
            )
        finally:
            connection.close()

    def test_blacklist_excludes_exact_and_prefix_matches(self):
        transactions = [
            SimpleNamespace(
                id="blocked-exact",
                date=date(2026, 10, 1),
                amount=Decimal("-10.00"),
                payee="PHOENIX",
                memo="",
            ),
            SimpleNamespace(
                id="blocked-prefix",
                date=date(2026, 10, 2),
                amount=Decimal("-20.00"),
                payee="TDUPLESSIS_332759866_TDUPLESSI",
                memo="",
            ),
            SimpleNamespace(
                id="allowed",
                date=date(2026, 10, 3),
                amount=Decimal("-30.00"),
                payee="Other Merchant_9988",
                memo="",
            ),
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
            save_ofx_import_blacklist(connection, ["PHOENIX", "TDUPLESSIS"])
            with patch("ofxparse.OfxParser.parse", return_value=parsed_ofx):
                summary = import_ofx(connection, BytesIO(b"not parsed in this test"))

            self.assertEqual(summary.added, 1)
            row = connection.execute("SELECT raw_supplier FROM transactions").fetchone()
            self.assertEqual(row["raw_supplier"], "Other Merchant_9988")
        finally:
            connection.close()


class CreditCardImportTests(unittest.TestCase):
    def credit_card_csv(self) -> BytesIO:
        return BytesIO(
            b"Account number: ,123456,,,,,\n"
            b"Account description: ,Business card,,,,,\n"
            b",,,,,,\n"
            b"Purchase date,Process date,Reference number,Description:,Amount,VAT #,Addendum Data\n"
            b"09/05/2026 12:00,09/07/2026 12:00,REF-1,Office Depot,\"1,234.56\",,Stationery\n"
            b"9/15/2026 12:00:00 PM,9/16/2026 12:00:00 PM,REF-2,Travel Shop,(50.00),,\n"
        )

    def test_credit_card_parser_reads_metadata_header_and_amounts(self):
        transactions = parse_credit_card_csv(self.credit_card_csv())

        self.assertEqual(
            [(item.tx_date, item.raw_supplier, item.amount_cents, item.memo) for item in transactions],
            [
                (date(2026, 9, 5), "Office Depot", 123456, "Stationery"),
                (date(2026, 9, 15), "Travel Shop", 5000, ""),
            ],
        )

    def test_credit_card_import_upserts_with_dedicated_source(self):
        connection = open_database(":memory:")
        try:
            summary = import_credit_card(connection, self.credit_card_csv())
            self.assertEqual(summary.added, 2)
            self.assertEqual(summary.processed, 2)
            rows = connection.execute(
                "SELECT source, raw_supplier, amount_cents FROM transactions ORDER BY id"
            ).fetchall()
            self.assertEqual(
                [(row["source"], row["raw_supplier"], row["amount_cents"]) for row in rows],
                [
                    ("CREDIT_CARD", "Office Depot", 123456),
                    ("CREDIT_CARD", "Travel Shop", 5000),
                ],
            )
        finally:
            connection.close()


class AccountantWorkbookImportTests(unittest.TestCase):
    def management_workbook_bytes(self) -> BytesIO:
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Income Statement"
        sheet["B2"] = datetime(2026, 1, 1)
        sheet["C2"] = datetime(2026, 2, 1)
        sheet["A3"] = "Accounting fees"
        sheet["B3"] = 100
        sheet["C3"] = 200
        sheet["A4"] = "Rent paid"
        sheet["B4"] = 300
        sheet["C4"] = 400
        result = BytesIO()
        workbook.save(result)
        result.seek(0)
        return result

    def test_options_expose_sheets_and_normalized_months(self):
        options = accountant_workbook_options(self.management_workbook_bytes())

        self.assertEqual(
            options,
            {"Income Statement": ["2026-01", "2026-02"]},
        )

    def test_import_uses_only_selected_sheet_and_month_column(self):
        connection = open_database(":memory:")
        try:
            imported = import_accountant_workbook(
                connection,
                self.management_workbook_bytes(),
                "Income Statement",
                "2026-02",
            )

            self.assertEqual(imported, 2)
            rows = connection.execute(
                """SELECT a.name, f.month, f.amount_cents
                   FROM accountant_figures f
                   JOIN accounts a ON a.id = f.account_id
                   ORDER BY a.name"""
            ).fetchall()
            self.assertEqual(
                [(row["name"], row["month"], row["amount_cents"]) for row in rows],
                [
                    ("Accounting fees", "2026-02", 20000),
                    ("Rent paid", "2026-02", 40000),
                ],
            )
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
