from __future__ import annotations

import hashlib

import streamlit as st

from app import get_connection
from rules import apply_rules, delete_supplier_rule, save_supplier_rule

st.title("Link Suppliers & Rules")
connection = get_connection()

feedback = st.session_state.pop("rule_feedback", None)
if feedback:
    st.success(feedback)

accounts = connection.execute("SELECT id, name FROM accounts ORDER BY display_order").fetchall()
account_options = {row["name"]: row["id"] for row in accounts}
unallocated = connection.execute("SELECT raw_supplier, COUNT(*) AS count FROM transactions WHERE account_id IS NULL AND is_ignored = 0 GROUP BY raw_supplier ORDER BY raw_supplier").fetchall()
st.subheader("Unallocated suppliers")
if not unallocated:
    st.success("Everything is currently allocated or ignored.")
for supplier_row in unallocated:
    supplier = supplier_row["raw_supplier"]
    supplier_key = hashlib.sha256(supplier.encode("utf-8")).hexdigest()[:12]
    form_key = f"supplier_rule_{supplier_key}"
    action_key = f"action_{supplier_key}"
    account_key = f"account_{supplier_key}"
    zero_rated_key = f"zero_rated_{supplier_key}"
    save_key = f"save_supplier_{supplier_key}"
    with st.form(form_key):
        left, middle, right, zero = st.columns([2, 1, 2, 1])
        left.write(f"**{supplier}** ({supplier_row['count']} transactions)")
        action = middle.selectbox(
            "Action", ["ALLOCATE", "IGNORE"], key=action_key
        )
        selected = right.selectbox(
            "Main account",
            ["— IGNORE —", *account_options],
            key=account_key,
            disabled=action == "IGNORE",
        )
        is_zero_rated = zero.checkbox(
            "Zero-rated (0% VAT)", key=zero_rated_key, disabled=action == "IGNORE"
        )
        if st.form_submit_button("Save & Apply", key=save_key):
            if action == "ALLOCATE" and selected == "— IGNORE —":
                st.error("Select a main account before allocating this supplier.")
                continue
            account_id = None if action == "IGNORE" else account_options[selected]
            save_supplier_rule(
                connection, supplier, "EXACT", action, account_id, is_zero_rated
            )
            summary = apply_rules(connection)
            st.session_state["rule_feedback"] = (
                f"Saved rule. {summary.allocated} allocated and {summary.ignored} ignored."
            )
            for widget_key in (action_key, account_key, zero_rated_key, save_key):
                st.session_state.pop(widget_key, None)
            connection.close()
            st.rerun()

st.divider()
st.subheader("Existing rules")
rules = connection.execute(
    """SELECT r.id, r.pattern, r.match_type, r.action, r.account_id,
              r.is_zero_rated, a.name AS account_name
       FROM supplier_rules r
       LEFT JOIN accounts a ON a.id = r.account_id
       ORDER BY r.pattern"""
).fetchall()
for rule in rules:
    with st.form(f"existing_rule_{rule['id']}"):
        cols = st.columns([2, 1, 1, 2, 1, 1])
        cols[0].write(rule["pattern"])
        cols[1].write(rule["match_type"])
        cols[2].write(rule["action"])
        cols[3].write(rule["account_name"] or "—")
        zero_rated = cols[4].checkbox(
            "Zero-rated",
            value=bool(rule["is_zero_rated"]),
            disabled=rule["action"] == "IGNORE",
            key=f"existing_zero_rated_{rule['id']}",
        )
        save_clicked = cols[5].form_submit_button("Save")
        delete_clicked = cols[5].form_submit_button("Delete")
        if save_clicked:
            save_supplier_rule(
                connection,
                rule["pattern"],
                rule["match_type"],
                rule["action"],
                rule["account_id"],
                zero_rated,
            )
            st.rerun()
        if delete_clicked:
            delete_supplier_rule(connection, rule["id"])
            st.rerun()
if st.button("Re-run Rules"):
    summary = apply_rules(connection)
    st.success(f"Re-run complete: {summary.allocated} allocated, {summary.ignored} ignored.")
connection.close()
