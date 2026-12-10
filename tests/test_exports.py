import unittest
from io import BytesIO

from openpyxl import load_workbook

from exports import build_comparison_excel, build_comparison_pdf


ROWS = [
    {
        "account": "Motor vehicle expenses - Repair and maintenance",
        "my_total_cents": 11500,
        "accountant_total_cents": 10000,
        "variance_cents": 1500,
    },
    {
        "account": "Office supplies",
        "my_total_cents": 5000,
        "accountant_total_cents": 7500,
        "variance_cents": -2500,
    },
]


class ComparisonExportTests(unittest.TestCase):
    def test_excel_export_has_numeric_values_and_total_formulas(self):
        workbook = load_workbook(
            BytesIO(build_comparison_excel("March 2026", ROWS)), data_only=False
        )
        sheet = workbook["Accountant Comparison"]

        self.assertEqual(sheet["A1"].value, "Accountant Comparison - March 2026")
        self.assertEqual(sheet["A5"].value, ROWS[0]["account"])
        self.assertEqual(sheet["B5"].value, 115.0)
        self.assertEqual(sheet["C6"].value, 75.0)
        self.assertEqual(sheet["D6"].value, -25.0)
        self.assertEqual(sheet["A7"].value, "Total")
        self.assertEqual(sheet["B7"].value, "=SUM(B5:B6)")
        self.assertEqual(sheet["C7"].value, "=SUM(C5:C6)")
        self.assertEqual(sheet["D7"].value, "=SUM(D5:D6)")
        self.assertGreaterEqual(sheet.column_dimensions["B"].width, 24)
        self.assertIn("R", sheet["B5"].number_format)

    def test_pdf_export_is_a_valid_non_empty_pdf(self):
        pdf = build_comparison_pdf("March 2026", ROWS)

        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 1000)


if __name__ == "__main__":
    unittest.main()
