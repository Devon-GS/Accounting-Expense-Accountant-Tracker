from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from app import format_rand, get_connection
from exports import build_comparison_excel, build_comparison_pdf
from ingestion import vat_exclusive_cents

st.title("Accountant Comparison")
st.caption("Compare your imported transactions with the accountant figures for one month.")
connection = get_connection()
month_rows = connection.execute(
    """SELECT month FROM accountant_figures
       UNION
       SELECT substr(tx_date, 1, 7) FROM transactions
       ORDER BY month"""
).fetchall()
months = [row["month"] for row in month_rows if row["month"]]
if not months:
    st.info("Import accountant figures or transactions to compare a month.")
    connection.close()
    st.stop()

selected_month = st.selectbox(
    "Month",
    months,
    index=len(months) - 1,
    format_func=lambda value: date.fromisoformat(f"{value}-01").strftime("%B %Y"),
)
mine = {}
for row in connection.execute(
    """SELECT a.name, t.amount_cents, t.vat_rate,
              COALESCE(a.is_zero_rated, 0) AS is_zero_rated
       FROM transactions t
       JOIN accounts a ON a.id = t.account_id
       WHERE t.is_ignored = 0 AND substr(t.tx_date, 1, 7) = ?""",
    (selected_month,),
):
    effective_vat_rate = 0.0 if row["is_zero_rated"] else row["vat_rate"]
    mine[row["name"]] = mine.get(row["name"], 0) + vat_exclusive_cents(
        row["amount_cents"], effective_vat_rate
    )
accountant = {
    row["name"]: row["amount_cents"]
    for row in connection.execute(
        """SELECT a.name, f.amount_cents
           FROM accountant_figures f
           JOIN accounts a ON a.id = f.account_id
           WHERE f.month = ?""",
        (selected_month,),
    )
}
records = []
export_rows = []
for account in connection.execute("SELECT name FROM accounts ORDER BY display_order"):
    my = mine.get(account["name"], 0)
    theirs = accountant.get(account["name"], 0)
    variance = my - theirs
    export_rows.append(
        {
            "account": account["name"],
            "my_total_cents": my,
            "accountant_total_cents": theirs,
            "variance_cents": variance,
        }
    )
    records.append(
        {
            "Account": account["name"],
            "My Total": format_rand(my),
            "Accountant Total": format_rand(theirs),
            "Variance": format_rand(variance),
            "_variance": variance,
        }
    )
frame = pd.DataFrame(records)
st.dataframe(
    frame.drop(columns=["_variance"]),
    hide_index=True,
    width="stretch",
    alt="Comparison of VAT-exclusive personal totals and accountant totals by account",
)
st.caption(f"{sum(1 for record in records if record['_variance'] != 0)} non-zero variances shown above.")
month_label = date.fromisoformat(f"{selected_month}-01").strftime("%B %Y")
excel_bytes = build_comparison_excel(month_label, export_rows)
pdf_bytes = build_comparison_pdf(month_label, export_rows)
download_columns = st.columns(2)
download_columns[0].download_button(
    "Download Excel (.xlsx)",
    data=excel_bytes,
    file_name=f"accountant_comparison_{selected_month}.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    width="stretch",
)
download_columns[1].download_button(
    "Download PDF (.pdf)",
    data=pdf_bytes,
    file_name=f"accountant_comparison_{selected_month}.pdf",
    mime="application/pdf",
    width="stretch",
)
connection.close()
