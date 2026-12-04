from __future__ import annotations

from datetime import date

import streamlit as st
from openpyxl import load_workbook

from app import get_connection
from ingestion import (
    accountant_workbook_options,
    add_manual_transaction,
    import_accountant_workbook,
    import_ofx,
    import_till,
    money_to_cents,
)
from rules import apply_rules

st.title("Import Data")
st.caption("Upload source files or add a one-off manual entry. Imports are deduplicated in accounting.db.")
connection = get_connection()

till_file = st.file_uploader("Till payout workbook (.xlsx)", type=["xlsx"], key="till_file")
if till_file is not None:
    till_file.seek(0)
    workbook = load_workbook(till_file, read_only=True, data_only=True)
    sheet_name = st.selectbox("Till sheet", workbook.sheetnames)
    workbook.close()
    if st.button("Import Till sheet", type="primary"):
        till_file.seek(0)
        summary = import_till(connection, till_file, sheet_name)
        rule_summary = apply_rules(connection)
        st.success(f"Till import: {summary.added} added, {summary.updated} updated, {summary.skipped} unchanged. Rules: {rule_summary.allocated} allocated, {rule_summary.ignored} ignored.")

ofx_file = st.file_uploader("Bank statement (.ofx)", type=["ofx", "qfx"], key="ofx_file")
if ofx_file is not None and st.button("Import bank statement"):
    ofx_file.seek(0)
    summary = import_ofx(connection, ofx_file)
    rule_summary = apply_rules(connection)
    st.success(f"Bank import: {summary.added} added, {summary.updated} updated, {summary.skipped} unchanged. Rules: {rule_summary.allocated} allocated, {rule_summary.ignored} ignored.")

management_file = st.file_uploader("Accountant Management accounts (.xlsx)", type=["xlsx"], key="management_file")
if management_file is not None:
    management_file.seek(0)
    management_options = accountant_workbook_options(management_file)
    if not management_options:
        st.warning("No sheet with a recognizable month column was found in this workbook.")
    else:
        management_sheet = st.selectbox("Management-account sheet", list(management_options), key="management_sheet")
        management_month = st.selectbox(
            "Management-account month",
            management_options[management_sheet],
            key="management_month",
            format_func=lambda value: date.fromisoformat(f"{value}-01").strftime("%B %Y"),
        )
        if st.button("Import accountant figures", key="import_accountant_figures", type="primary"):
            management_file.seek(0)
            imported = import_accountant_workbook(connection, management_file, management_sheet, management_month)
            st.success(f"Imported or updated {imported} accountant figures for {management_month}.")

st.divider()
st.subheader("Manual entry")
preset = st.selectbox("Preset", ["Rent", "Water and Sewage", "ELM Training", "Custom"])
preset_suppliers = {"Rent": "Rent", "Water and Sewage": "Water and Sewage", "ELM Training": "ELM Training"}
supplier = st.text_input("Supplier / description", value=preset_suppliers.get(preset, ""))
entry_date = st.date_input("Date", value=date.today())
amount = st.number_input("Amount (Rand)", min_value=0.0, step=0.01, format="%.2f")
memo = st.text_input("Memo (optional)")
if st.button("Add manual entry"):
    if not supplier.strip() or amount <= 0:
        st.error("Enter a supplier and a positive amount.")
    else:
        status = add_manual_transaction(connection, entry_date, supplier, money_to_cents(amount), memo)
        rule_summary = apply_rules(connection)
        st.success(f"Manual entry {status}. Rules: {rule_summary.allocated} allocated, {rule_summary.ignored} ignored.")
connection.close()
