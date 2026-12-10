"""In-memory exports for accountant comparison reports."""

from __future__ import annotations

from decimal import Decimal
from html import escape
from io import BytesIO
from typing import Mapping, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


VAT_NOTE = (
    "My Total is VAT-exclusive using each transaction's stored VAT rate. "
    "Transactions linked to zero-rated accounts use 0% VAT."
)
COMPARISON_HEADERS = ["Account", "My Total", "Accountant Total", "Variance"]
RAND_FORMAT = 'R #,##0.00;[Red]-R #,##0.00'


def _rand_value(cents: int) -> Decimal:
    return (Decimal(cents) / Decimal(100)).quantize(Decimal("0.01"))


def _row_values(row: Mapping[str, object]) -> tuple[str, int, int, int]:
    return (
        str(row["account"]),
        int(row["my_total_cents"]),
        int(row["accountant_total_cents"]),
        int(row["variance_cents"]),
    )


def build_comparison_excel(
    month_label: str, rows: Sequence[Mapping[str, object]]
) -> bytes:
    """Build an Excel comparison report and return it as in-memory bytes."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Accountant Comparison"
    sheet.merge_cells("A1:D1")
    sheet["A1"] = f"Accountant Comparison - {month_label}"
    sheet["A1"].font = Font(bold=True, size=14)
    sheet["A1"].alignment = Alignment(horizontal="left")
    sheet.merge_cells("A2:D2")
    sheet["A2"] = VAT_NOTE
    sheet["A2"].alignment = Alignment(wrap_text=True, vertical="top")
    sheet.row_dimensions[2].height = 32

    header_row = 4
    for column_index, header in enumerate(COMPARISON_HEADERS, start=1):
        cell = sheet.cell(row=header_row, column=column_index, value=header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.alignment = Alignment(horizontal="left" if column_index == 1 else "right")

    first_data_row = header_row + 1
    for row_index, row in enumerate(rows, start=first_data_row):
        account, my_cents, accountant_cents, variance_cents = _row_values(row)
        sheet.cell(row=row_index, column=1, value=account)
        for column_index, cents in enumerate(
            (my_cents, accountant_cents, variance_cents), start=2
        ):
            cell = sheet.cell(row=row_index, column=column_index, value=_rand_value(cents))
            cell.number_format = RAND_FORMAT
            cell.alignment = Alignment(horizontal="right")

    total_row = first_data_row + len(rows)
    sheet.cell(row=total_row, column=1, value="Total")
    for column_index in range(2, 5):
        cell = sheet.cell(
            row=total_row,
            column=column_index,
            value=f"=SUM({get_column_letter(column_index)}{first_data_row}:{get_column_letter(column_index)}{total_row - 1})",
        )
        cell.number_format = RAND_FORMAT
        cell.alignment = Alignment(horizontal="right")
    for cell in sheet[total_row]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="D9EAF7")

    sheet.column_dimensions["A"].width = max(
        42, max((len(_row_values(row)[0]) for row in rows), default=0) + 4
    )
    for column in ("B", "C", "D"):
        sheet.column_dimensions[column].width = 24
    sheet.freeze_panes = "A5"

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def build_comparison_pdf(
    month_label: str, rows: Sequence[Mapping[str, object]]
) -> bytes:
    """Build an A4 PDF comparison report and return it as in-memory bytes."""
    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        title=f"Accountant Comparison - {month_label}",
    )
    styles = getSampleStyleSheet()
    title_style = styles["Title"]
    note_style = ParagraphStyle(
        "ComparisonNote", parent=styles["Normal"], fontSize=8, leading=10, spaceAfter=8
    )
    account_style = ParagraphStyle(
        "AccountCell", parent=styles["Normal"], fontSize=8.5, leading=10, alignment=TA_LEFT
    )
    amount_style = ParagraphStyle(
        "AmountCell", parent=styles["Normal"], fontSize=8.5, leading=10, alignment=TA_RIGHT
    )
    header_style = ParagraphStyle(
        "HeaderCell", parent=styles["Normal"], fontSize=8.5, leading=10, alignment=TA_RIGHT
    )
    header_account_style = ParagraphStyle(
        "HeaderAccountCell", parent=header_style, alignment=TA_LEFT
    )

    def amount_text(cents: int) -> str:
        value = _rand_value(cents)
        return f"R {value:,.2f}"

    table_data = [
        [
            Paragraph("Account", header_account_style),
            Paragraph("My Total", header_style),
            Paragraph("Accountant Total", header_style),
            Paragraph("Variance", header_style),
        ]
    ]
    for row in rows:
        account, my_cents, accountant_cents, variance_cents = _row_values(row)
        table_data.append(
            [
                Paragraph(escape(account), account_style),
                Paragraph(amount_text(my_cents), amount_style),
                Paragraph(amount_text(accountant_cents), amount_style),
                Paragraph(amount_text(variance_cents), amount_style),
            ]
        )

    total_my = sum(_row_values(row)[1] for row in rows)
    total_accountant = sum(_row_values(row)[2] for row in rows)
    total_variance = sum(_row_values(row)[3] for row in rows)
    bold_account_style = ParagraphStyle(
        "BoldAccountCell", parent=account_style, fontName="Helvetica-Bold"
    )
    bold_amount_style = ParagraphStyle(
        "BoldAmountCell", parent=amount_style, fontName="Helvetica-Bold"
    )
    table_data.append(
        [
            Paragraph("Total", bold_account_style),
            Paragraph(amount_text(total_my), bold_amount_style),
            Paragraph(amount_text(total_accountant), bold_amount_style),
            Paragraph(amount_text(total_variance), bold_amount_style),
        ]
    )

    table = Table(table_data, colWidths=[80 * mm, 32 * mm, 36 * mm, 32 * mm], repeatRows=1)
    total_index = len(table_data) - 1
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9EADBA")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("BACKGROUND", (0, total_index), (-1, total_index), colors.HexColor("#D9EAF7")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story = [
        Paragraph(f"Accountant Comparison - {escape(month_label)}", title_style),
        Paragraph(VAT_NOTE, note_style),
        Spacer(1, 4),
        table,
    ]
    document.build(story)
    return output.getvalue()
