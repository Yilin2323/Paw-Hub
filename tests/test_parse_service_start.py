"""Direct backend date/time parsing tests with isolated import-time migrations."""

import importlib
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch


class ParseServiceStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import init_db

        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        database = str(Path(temp.name) / "parse_service_start.db")
        with patch.object(init_db, "db_name", database):
            init_db.init_db()
        connect = sqlite3.connect
        # Follow the existing setup: migrations must only use disposable data.
        with patch(
            "sqlite3.connect",
            side_effect=lambda *args, **kwargs: connect(database, **kwargs),
        ):
            cls.module = importlib.import_module("app")

    def assert_start_result(self, service_date, service_time, expected):
        with patch(
            "sqlite3.connect",
            side_effect=AssertionError("Date/time parsing must not access a database"),
        ) as connect:
            actual = self.module._parse_service_start(service_date, service_time)
            connect.assert_not_called()
        outcome = "PASS" if actual == expected else "FAIL"
        print(
            f"\nInput: {(service_date, service_time)!r} | "
            f"Expected: {expected!r} | Actual: {actual!r} | {outcome}",
            flush=True,
        )
        if expected is None:
            self.assertIsNone(actual)
        else:
            self.assertIsInstance(actual, datetime)
            self.assertEqual(actual, expected)
            self.assertIsNone(actual.tzinfo)

    def test_01_valid_date_and_time(self):
        self.assert_start_result(
            "2026-12-15", "10:30", datetime(2026, 12, 15, 10, 30),
        )

    def test_02_midnight_time(self):
        self.assert_start_result(
            "2026-12-15", "00:00", datetime(2026, 12, 15, 0, 0),
        )

    def test_03_invalid_date(self):
        self.assert_start_result("2026-02-30", "10:00", None)

    def test_04_invalid_time(self):
        self.assert_start_result("2026-12-15", "25:00", None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
