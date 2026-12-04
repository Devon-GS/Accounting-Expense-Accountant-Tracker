"""Supplier-rule matching and classification operations."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass
class RuleSummary:
    allocated: int = 0
    ignored: int = 0


def _matching_rule(connection: sqlite3.Connection, supplier: str):
    exact = connection.execute(
        """SELECT * FROM supplier_rules
           WHERE match_type = 'EXACT' AND lower(pattern) = lower(?)
           ORDER BY id LIMIT 1""",
        (supplier,),
    ).fetchone()
    if exact is not None:
        return exact
    return connection.execute(
        """SELECT * FROM supplier_rules
           WHERE match_type = 'CONTAINS' AND instr(lower(?), lower(pattern)) > 0
           ORDER BY length(pattern) DESC, id""",
        (supplier,),
    ).fetchone()


def apply_rules(connection: sqlite3.Connection) -> RuleSummary:
    """Apply exact rules first, then contains rules, to unclassified transactions."""
    summary = RuleSummary()
    transactions = connection.execute(
        """SELECT id, raw_supplier FROM transactions
           WHERE account_id IS NULL AND is_ignored = 0 ORDER BY id"""
    ).fetchall()
    for transaction in transactions:
        rule = _matching_rule(connection, transaction["raw_supplier"])
        if rule is None:
            continue
        if rule["action"] == "IGNORE":
            connection.execute(
                "UPDATE transactions SET is_ignored = 1, rule_id = ? WHERE id = ?",
                (rule["id"], transaction["id"]),
            )
            summary.ignored += 1
        elif rule["account_id"] is not None:
            if rule["is_zero_rated"]:
                connection.execute(
                    """UPDATE transactions
                       SET account_id = ?, rule_id = ?, vat_rate = 0.0,
                           vat_overridden = 1
                       WHERE id = ?""",
                    (rule["account_id"], rule["id"], transaction["id"]),
                )
            else:
                connection.execute(
                    "UPDATE transactions SET account_id = ?, rule_id = ? WHERE id = ?",
                    (rule["account_id"], rule["id"], transaction["id"]),
                )
            summary.allocated += 1
    connection.commit()
    return summary


def save_supplier_rule(
    connection: sqlite3.Connection,
    pattern: str,
    match_type: str,
    action: str,
    account_id: int | None,
    is_zero_rated: bool = False,
) -> int:
    """Create or replace a rule and immediately apply it."""
    pattern = pattern.strip()
    if not pattern:
        raise ValueError("Rule pattern cannot be blank")
    if action == "IGNORE":
        account_id = None
        is_zero_rated = False
    connection.execute(
        """INSERT INTO supplier_rules(pattern, match_type, action, account_id, is_zero_rated)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(pattern) DO UPDATE SET match_type = excluded.match_type,
                                              action = excluded.action,
                                              account_id = excluded.account_id,
                                              is_zero_rated = excluded.is_zero_rated""",
        (pattern, match_type, action, account_id, int(is_zero_rated)),
    )
    connection.commit()
    rule_id = int(
        connection.execute("SELECT id FROM supplier_rules WHERE pattern = ?", (pattern,)).fetchone()[0]
    )
    if match_type == "EXACT":
        predicate = "lower(raw_supplier) = lower(?)"
    else:
        predicate = "instr(lower(raw_supplier), lower(?)) > 0"
    if action == "IGNORE":
        connection.execute(
            f"UPDATE transactions SET account_id = NULL, is_ignored = 1, rule_id = ? WHERE {predicate}",
            (rule_id, pattern),
        )
    else:
        if is_zero_rated:
            connection.execute(
                f"""UPDATE transactions
                    SET account_id = ?, is_ignored = 0, rule_id = ?,
                        vat_rate = 0.0, vat_overridden = 1
                    WHERE {predicate}""",
                (account_id, rule_id, pattern),
            )
        else:
            connection.execute(
                f"UPDATE transactions SET account_id = ?, is_ignored = 0, rule_id = ? WHERE {predicate}",
                (account_id, rule_id, pattern),
            )
    connection.commit()
    return rule_id


def delete_supplier_rule(connection: sqlite3.Connection, rule_id: int) -> None:
    connection.execute("DELETE FROM supplier_rules WHERE id = ?", (rule_id,))
    connection.execute(
        "UPDATE transactions SET rule_id = NULL WHERE rule_id = ?", (rule_id,)
    )
    connection.commit()

