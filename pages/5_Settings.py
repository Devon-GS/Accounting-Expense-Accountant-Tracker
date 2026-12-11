from __future__ import annotations

import streamlit as st

from app import get_connection
from db import (
    get_ofx_import_blacklist,
    get_vat_rate,
    get_zero_rated_accounts,
    save_ofx_import_blacklist,
    save_vat_rate,
    save_zero_rated_accounts,
)


st.title("Settings")
st.caption("Configure which bank transactions are excluded from the expense ledger.")

connection = get_connection()
st.subheader("VAT Settings")
st.write(
    "New Till, bank, credit-card, and manual transactions are treated as "
    "VAT-inclusive. The rate is stored on each transaction when it is created."
)
with st.form("vat_settings"):
    vat_rate = st.number_input(
        "Default VAT percentage",
        min_value=0.0,
        value=get_vat_rate(connection),
        step=0.1,
        format="%.2f",
        help="Use 15% for the current standard VAT rate. Rates may include decimals.",
    )
    if st.form_submit_button("Save VAT settings", type="primary"):
        try:
            saved_rate = save_vat_rate(connection, vat_rate)
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.success(f"Saved default VAT rate: {saved_rate:g}%.")

st.divider()
st.subheader("Zero-rated / Non-VAT Accounts")
account_names = [
    row["name"]
    for row in connection.execute("SELECT name FROM accounts ORDER BY display_order")
]
with st.form("zero_rated_accounts"):
    zero_rated_accounts = st.multiselect(
        "Accounts treated as zero-rated",
        account_names,
        default=get_zero_rated_accounts(connection),
        help="Transactions linked to these accounts use 0% VAT in the comparison.",
    )
    if st.form_submit_button("Save zero-rated accounts", type="primary"):
        saved_accounts = save_zero_rated_accounts(connection, zero_rated_accounts)
        st.success(f"Saved {len(saved_accounts)} zero-rated account(s).")

st.divider()
st.subheader("OFX Import Settings")
st.write(
    "Add one merchant/payee prefix per line. OFX imports match the complete "
    "name or the leading words of the transaction payee/name, ignoring case "
    "and repeated spaces. For example, PHOENIX excludes PHOENIX X261002349 "
    "RF1UZAK2. If the list is empty, all OFX debit transactions will be imported."
)

current_names = get_ofx_import_blacklist(connection)
with st.form("ofx_import_blacklist_settings"):
    blacklist_text = st.text_area(
        "Blocked OFX transaction names or prefixes",
        value="\n".join(current_names),
        height=180,
        help="Use one merchant/payee prefix per line. Matching OFX debit transactions will be skipped.",
    )
    if st.form_submit_button("Save OFX import settings", type="primary"):
        saved_names = save_ofx_import_blacklist(connection, blacklist_text.splitlines())
        current_names = saved_names
        st.success(f"Saved {len(saved_names)} OFX transaction name(s) to the blacklist.")

if current_names:
    st.subheader("Current blacklist")
    st.dataframe(
        {"Transaction name": current_names},
        hide_index=True,
        width="stretch",
    )
else:
    st.info("The OFX blacklist is empty. All OFX debit transactions will be imported.")

connection.close()
