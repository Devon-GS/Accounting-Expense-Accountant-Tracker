from __future__ import annotations

import math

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
rows = connection.execute(
    f"""SELECT t.id, t.tx_date, t.source, t.raw_supplier, t.memo,
               t.amount_cents, t.vat_rate, t.account_id, t.is_ignored,
               COALESCE(a.name, '') AS account_name,
               COALESCE(a.is_zero_rated, 0) AS account_is_zero_rated
        FROM transactions t
        LEFT JOIN accounts a ON a.id = t.account_id{where}
        ORDER BY t.tx_date, t.id""",
    params,
).fetchall()
account_names = [row["name"] for row in connection.execute("SELECT name FROM accounts ORDER BY display_order")]
data = pd.DataFrame([
    {
        "id": row["id"],
        "Date": row["tx_date"],
        "Source": row["source"],
        "Supplier": row["raw_supplier"],
        "Memo": row["memo"],
        "Amount": format_rand(row["amount_cents"]),
        "VAT %": float(row["vat_rate"]),
        "Account": row["account_name"] or None,
        "Account VAT": "Zero-rated" if row["account_is_zero_rated"] else "Standard",
        "Ignored": bool(row["is_ignored"]),
    }
    for row in rows
])
if data.empty:
    st.info("No transactions match these filters.")
else:
    edited = st.data_editor(
        data,
        hide_index=True,
        disabled=["id", "Date", "Source", "Supplier", "Memo", "Amount", "Account VAT"],
        column_config={
            "Account": st.column_config.SelectboxColumn(options=account_names, required=False),
            "VAT %": st.column_config.NumberColumn(
                min_value=0.0, step=0.1, format="%.2f"
            ),
            "Account VAT": st.column_config.TextColumn(),
            "Ignored": st.column_config.CheckboxColumn(),
        },
        key="ledger_editor",
    )
    if st.button("Save Changes", type="primary"):
        original_by_id = {int(row["id"]): row for row in rows}
        invalid_vat = []
        for _, row in edited.iterrows():
            value = row["VAT %"]
            if pd.isna(value) or not math.isfinite(float(value)) or float(value) < 0:
                invalid_vat.append(int(row["id"]))
        if invalid_vat:
            st.error("VAT % must be a non-negative number for every transaction.")
            connection.close()
            st.stop()
        for _, row in edited.iterrows():
            account_id = None if pd.isna(row["Account"]) or not row["Account"] else connection.execute("SELECT id FROM accounts WHERE name = ?", (row["Account"],)).fetchone()[0]
            transaction_id = int(row["id"])
            vat_rate = float(row["VAT %"])
            vat_changed = vat_rate != float(original_by_id[transaction_id]["vat_rate"])
            if vat_changed:
                connection.execute(
                    """UPDATE transactions
                       SET account_id = ?, is_ignored = ?, vat_rate = ?,
                           vat_overridden = 1
                       WHERE id = ?""",
                    (account_id, int(bool(row["Ignored"])), vat_rate, transaction_id),
                )
            else:
                connection.execute(
                    "UPDATE transactions SET account_id = ?, is_ignored = ? WHERE id = ?",
                    (account_id, int(bool(row["Ignored"])), transaction_id),
                )
        connection.commit()
        st.success("Ledger changes saved.")
connection.close()
