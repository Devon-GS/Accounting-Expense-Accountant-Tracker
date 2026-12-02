"""Entry point and shared helpers for the Streamlit accounting app."""

from __future__ import annotations

from decimal import Decimal

import streamlit as st

from db import open_database

def format_rand(cents: int | None) -> str:
    value = (Decimal(cents or 0) / Decimal(100)).quantize(Decimal("0.01"))
    return f"R {value:,.2f}"


def get_connection():
    return open_database()


if __name__ == "__main__":
    st.set_page_config(page_title="Personal Accounts", page_icon="🧾", layout="wide")
    st.title("Personal Accounting & Reconciliation")
    st.caption("Local-first bookkeeping with SQLite-backed imports, rules, and reconciliation.")
    connection = get_connection()
    counts = {
        "Transactions": connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0],
        "Unallocated": connection.execute("SELECT COUNT(*) FROM transactions WHERE account_id IS NULL AND is_ignored = 0").fetchone()[0],
        "Rules": connection.execute("SELECT COUNT(*) FROM supplier_rules").fetchone()[0],
    }
    cols = st.columns(3)
    for column, (label, value) in zip(cols, counts.items()):
        column.metric(label, value)
    st.info("Use the pages in the sidebar to import data, link suppliers, review the ledger, and compare against management accounts.")
    connection.close()
