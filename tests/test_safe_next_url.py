"""Test the real redirect validator without touching the working database."""

import importlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class SafeNextUrlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import init_db

        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        database = str(Path(temp.name) / "safe_next_url.db")
        with patch.object(init_db, "db_name", database):
            init_db.init_db()
        connect = sqlite3.connect
        # Match the project's safe setup: redirect import-time migrations.
        with patch(
            "sqlite3.connect",
            side_effect=lambda *args, **kwargs: connect(database, **kwargs),
        ):
            cls.module = importlib.import_module("app")

    def assert_url_result(self, target, expected):
        actual = self.module._safe_next_url(target)
        outcome = "PASS" if actual == expected else "FAIL"
        print(
            f"\nInput: {target!r} | Expected: {expected!r} | "
            f"Actual: {actual!r} | {outcome}",
            flush=True,
        )
        if expected is None:
            self.assertIsNone(actual)
        else:
            self.assertEqual(actual, expected)

    def test_01_valid_internal_url(self):
        self.assert_url_result("/sitter/services", "/sitter/services")

    def test_02_external_url(self):
        self.assert_url_result("https://example.com", None)

    def test_03_invalid_relative_url(self):
        self.assert_url_result("sitter/services", None)

    def test_04_protocol_relative_external_url(self):
        self.assert_url_result("//example.com", None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
