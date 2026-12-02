from __future__ import annotations

import pandas as pd
import streamlit as st

from app import format_rand, get_connection

st.title("Accountant Comparison")
st.caption("Tax-year views run March to February; choose a start year to compare March–February.")
connection = get_connection()
year = st.number_input("Tax year start", min_value=2000, max_value=2100, value=2026, step=1)
months = [f"{year + (month > 12):04d}-{((month - 1) % 12) + 1:02d}" for month in range(3, 15)]
placeholders = ",".join("?" for _ in months)
mine = {(row["name"], row["month"]): row["amount_cents"] for row in connection.execute(f"SELECT a.name, substr(t.tx_date, 1, 7) AS month, SUM(t.amount_cents) AS amount_cents FROM transactions t JOIN accounts a ON a.id = t.account_id WHERE t.is_ignored = 0 AND substr(t.tx_date, 1, 7) IN ({placeholders}) GROUP BY a.name, month", months)}
accountant = {(row["name"], row["month"]): row["amount_cents"] for row in connection.execute(f"SELECT a.name, f.month, f.amount_cents FROM accountant_figures f JOIN accounts a ON a.id = f.account_id WHERE f.month IN ({placeholders})", months)}
records = []
for account in connection.execute("SELECT name FROM accounts ORDER BY display_order"):
    for month in months:
        my = mine.get((account["name"], month), 0)
        theirs = accountant.get((account["name"], month), 0)
        records.append({"Account": account["name"], "Month": month, "My Total": format_rand(my), "Accountant Total": format_rand(theirs), "Variance": format_rand(my - theirs), "_variance": my - theirs})
frame = pd.DataFrame(records)
st.dataframe(frame.drop(columns=["_variance"]), hide_index=True, use_container_width=True)
st.caption(f"{sum(1 for record in records if record['_variance'] != 0)} non-zero variances shown above.")
connection.close()
