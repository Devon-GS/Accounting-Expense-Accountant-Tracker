import sqlite3
import tempfile
import unittest
from pathlib import Path

from db import get_ofx_import_blacklist, open_database


class OfxBlacklistMigrationTests(unittest.TestCase):
    def test_legacy_whitelist_is_retired_without_copying_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            connection = sqlite3.connect(path)
            connection.execute(
                """CREATE TABLE ofx_import_whitelist (
                    id INTEGER PRIMARY KEY,
                    transaction_name TEXT NOT NULL UNIQUE COLLATE NOCASE
                )"""
            )
            connection.execute(
                "INSERT INTO ofx_import_whitelist(transaction_name) VALUES (?)",
                ("Previously Allowed Payee",),
            )
            connection.commit()
            connection.close()

            migrated = open_database(path)
            try:
                self.assertEqual(get_ofx_import_blacklist(migrated), [])
                self.assertIsNone(
                    migrated.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ofx_import_whitelist'"
                    ).fetchone()
                )
                self.assertIsNotNone(
                    migrated.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ofx_import_blacklist'"
                    ).fetchone()
                )
            finally:
                migrated.close()


if __name__ == "__main__":
    unittest.main()
