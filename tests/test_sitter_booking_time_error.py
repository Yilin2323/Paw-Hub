"""Four direct conflict checks against disposable SQLite booking data."""

import importlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


CONFLICT_MESSAGE = (
    "Time conflict: this service overlaps with an existing confirmed booking. "
    "You cannot apply for this service."
)


class SitterBookingTimeErrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import init_db

        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        database = str(Path(temp.name) / "booking_import.db")
        with patch.object(init_db, "db_name", database):
            init_db.init_db()
        connect = sqlite3.connect
        # Existing safe setup: redirect every import-time migration connection.
        with patch(
            "sqlite3.connect",
            side_effect=lambda *args, **kwargs: connect(database, **kwargs),
        ):
            cls.module = importlib.import_module("app")

    def setUp(self):
        # Minimal isolated schema containing the actual query's dependencies.
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("""
            CREATE TABLE services (
                service_id INTEGER PRIMARY KEY,
                approved_sitter_id INTEGER,
                status TEXT,
                service_date TEXT,
                service_time TEXT,
                duration TEXT
            )
        """)
        self.conn.execute("""
            INSERT INTO services VALUES
                (101, 3, 'approved', '2026-12-15', '10:00', '2 Hours')
        """)
        self.conn.commit()

    def assert_booking_result(self, new_start, expected):
        service = {
            "service_date": "2026-12-15",
            "service_time": new_start,
            "duration": "2 Hours",
        }
        # Only the supplied in-memory connection may be used by the function.
        with patch(
            "sqlite3.connect",
            side_effect=AssertionError("Unexpected database connection"),
        ) as connect:
            actual = self.module._sitter_booking_time_error(
                self.conn, 3, service, 102,
            )
            connect.assert_not_called()
        outcome = "PASS" if actual == expected else "FAIL"
        print(
            f"\nDate: 2026-12-15 | Sitter: 3 | Existing: 10:00–12:00 approved | "
            f"New start: {new_start} | Duration: 2 Hours | "
            f"Expected: {expected!r} | Actual: {actual!r} | {outcome}",
            flush=True,
        )
        if expected is None:
            self.assertIsNone(actual)
        else:
            self.assertEqual(actual, expected)

    def test_01_no_time_conflict(self):
        self.assert_booking_result("14:00", None)

    def test_02_overlapping_time_slots(self):
        self.assert_booking_result("11:00", CONFLICT_MESSAGE)

    def test_03_identical_time_slots(self):
        self.assert_booking_result("10:00", CONFLICT_MESSAGE)

    def test_04_adjacent_time_slots(self):
        self.assert_booking_result("12:00", None)


if __name__ == "__main__":
    unittest.main(verbosity=2)
