from __future__ import annotations

import pandas as pd
import streamlit as st

from app import format_rand, get_connection

st.title("Transaction Ledger")
connection = get_connection()
months = [row[0] for row in connection.execute("SELECT DISTINCT substr(tx_date, 1, 7) FROM transactions ORDER BY 1 DESC")]
month = st.selectbox("Month", ["All months", *months])
source = st.selectbox("Source", ["All sources", "TILL", "OFX", "CREDIT_CARD", "MANUAL"])
status = st.selectbox("Status", ["All statuses", "Unallocated", "Allocated", "Ignored"])
conditions, params = [], []
if month != "All months":
    conditions.append("substr(t.tx_date, 1, 7) = ?")
    params.append(month)
if source != "All sources":
    conditions.append("t.source = ?")
    params.append(source)
if status == "Unallocated":
    conditions.append("t.account_id IS NULL AND t.is_ignored = 0")
elif status == "Allocated":
    conditions.append("t.account_id IS NOT NULL AND t.is_ignored = 0")
elif status == "Ignored":
    conditions.append("t.is_ignored = 1")
where = " WHERE " + " AND ".join(conditions) if conditions else ""
rows = connection.execute(f"SELECT t.id, t.tx_date, t.source, t.raw_supplier, t.memo, t.amount_cents, t.account_id, t.is_ignored, COALESCE(a.name, '') AS account_name FROM transactions t LEFT JOIN accounts a ON a.id = t.account_id{where} ORDER BY t.tx_date, t.id", params).fetchall()
account_names = [row["name"] for row in connection.execute("SELECT name FROM accounts ORDER BY display_order")]
data = pd.DataFrame([
    {"id": row["id"], "Date": row["tx_date"], "Source": row["source"], "Supplier": row["raw_supplier"], "Memo": row["memo"], "Amount": format_rand(row["amount_cents"]), "Account": row["account_name"] or None, "Ignored": bool(row["is_ignored"])}
    for row in rows
])
if data.empty:
    st.info("No transactions match these filters.")
else:
    edited = st.data_editor(data, hide_index=True, disabled=["id", "Date", "Source", "Supplier", "Memo", "Amount"], column_config={"Account": st.column_config.SelectboxColumn(options=account_names, required=False), "Ignored": st.column_config.CheckboxColumn()}, key="ledger_editor")
    if st.button("Save Changes", type="primary"):
        for _, row in edited.iterrows():
            account_id = None if pd.isna(row["Account"]) or not row["Account"] else connection.execute("SELECT id FROM accounts WHERE name = ?", (row["Account"],)).fetchone()[0]
            connection.execute("UPDATE transactions SET account_id = ?, is_ignored = ? WHERE id = ?", (account_id, int(bool(row["Ignored"])), int(row["id"])))
        connection.commit()
        st.success("Ledger changes saved.")
connection.close()
