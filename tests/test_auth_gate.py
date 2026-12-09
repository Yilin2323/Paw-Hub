"""Unit-test the auth gate using real routes and isolated session state."""

import importlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import request


class AuthGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import init_db

        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        database = str(Path(temp.name) / "auth_gate.db")
        with patch.object(init_db, "db_name", database):
            init_db.init_db()
        connect = sqlite3.connect
        # Use the existing safe setup for app.py's import-time migrations.
        with patch(
            "sqlite3.connect",
            side_effect=lambda *args, **kwargs: connect(database, **kwargs),
        ):
            cls.module = importlib.import_module("app")

    def assert_gate_result(self, path, endpoint, restricted_endpoints, session_data,
                           expected):
        self.assertIn(endpoint, restricted_endpoints)
        self.assertNotIn(endpoint, self.module.PUBLIC_ENDPOINTS)
        # Flask resolves the actual endpoint, but does not dispatch its handler.
        with self.module.app.test_request_context(path, method="GET"):
            self.assertEqual(request.endpoint, endpoint)
            with patch.object(self.module, "session", session_data), patch(
                "sqlite3.connect",
                side_effect=AssertionError("Auth gate must not access a database"),
            ) as connect:
                response = self.module.mock_auth_gate()
                connect.assert_not_called()
            actual = None if response is None else (
                response.status_code, response.headers.get("Location")
            )
        outcome = "PASS" if actual == expected else "FAIL"
        print(
            f"\nSession: {session_data!r} | Endpoint: {endpoint} | Path: {path} | "
            f"Expected: {expected!r} | Actual: {actual!r} | {outcome}",
            flush=True,
        )
        if expected is None:
            self.assertIsNone(response)
        else:
            self.assertEqual(actual, expected)

    def test_01_owner_accessing_owner_endpoint(self):
        self.assert_gate_result(
            "/owner/services", "owner_services", self.module.OWNER_ONLY,
            {"user_id": 2, "role": "owner"}, None,
        )

    def test_02_sitter_accessing_owner_endpoint(self):
        self.assert_gate_result(
            "/owner/services", "owner_services", self.module.OWNER_ONLY,
            {"user_id": 3, "role": "sitter"}, (302, "/sitter"),
        )

    def test_03_admin_accessing_admin_endpoint(self):
        self.assert_gate_result(
            "/admin/dashboard", "admin_dashboard", self.module.ADMIN_ONLY,
            {"user_id": 1, "role": "admin"}, None,
        )

    def test_04_unauthenticated_accessing_protected_endpoint(self):
        self.assert_gate_result(
            "/owner/services", "owner_services", self.module.OWNER_ONLY,
            {}, (302, "/login?next=/owner/services"),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
