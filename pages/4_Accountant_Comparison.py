from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from app import format_rand, get_connection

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
mine = {
    row["name"]: row["amount_cents"]
    for row in connection.execute(
        """SELECT a.name, SUM(t.amount_cents) AS amount_cents
           FROM transactions t
           JOIN accounts a ON a.id = t.account_id
           WHERE t.is_ignored = 0 AND substr(t.tx_date, 1, 7) = ?
           GROUP BY a.name""",
        (selected_month,),
    )
}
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
for account in connection.execute("SELECT name FROM accounts ORDER BY display_order"):
    my = mine.get(account["name"], 0)
    theirs = accountant.get(account["name"], 0)
    records.append({"Account": account["name"], "My Total": format_rand(my), "Accountant Total": format_rand(theirs), "Variance": format_rand(my - theirs), "_variance": my - theirs})
frame = pd.DataFrame(records)
st.dataframe(frame.drop(columns=["_variance"]), hide_index=True, width="stretch")
st.caption(f"{sum(1 for record in records if record['_variance'] != 0)} non-zero variances shown above.")
connection.close()
