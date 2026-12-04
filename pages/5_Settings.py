from __future__ import annotations

import streamlit as st

from app import get_connection
from db import get_ofx_import_whitelist, save_ofx_import_whitelist


st.title("Settings")
st.caption("Configure which bank transactions are allowed into the expense ledger.")

connection = get_connection()
st.subheader("OFX Import Settings")
st.write(
    "Add one merchant/payee prefix per line. OFX imports match the complete "
    "name or the leading words of the transaction payee/name, ignoring case "
    "and repeated spaces. For example, PHOENIX matches PHOENIX X261002349 "
    "RF1UZAK2. If the list is empty, no OFX transactions will be imported."
)

current_names = get_ofx_import_whitelist(connection)
with st.form("ofx_import_settings"):
    whitelist_text = st.text_area(
        "Allowed OFX transaction names",
        value="\n".join(current_names),
        height=180,
        help="Use one merchant/payee prefix per line, such as Woolworths, Checkers, or Shell.",
    )
    if st.form_submit_button("Save OFX import settings", type="primary"):
        saved_names = save_ofx_import_whitelist(connection, whitelist_text.splitlines())
        current_names = saved_names
        st.success(f"Saved {len(saved_names)} OFX transaction name(s) to the whitelist.")

if current_names:
    st.subheader("Current whitelist")
    st.dataframe(
        {"Transaction name": current_names},
        hide_index=True,
        width="stretch",
    )
else:
    st.info("The OFX whitelist is empty. Add transaction names above before importing a bank statement.")

connection.close()
