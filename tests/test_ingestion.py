from datetime import date
from io import BytesIO
import hashlib
import unittest

from openpyxl import Workbook

from ingestion import parse_till_workbook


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


if __name__ == "__main__":
    unittest.main()
