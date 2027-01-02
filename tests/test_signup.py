"""FUT-001 and FUT-003: isolated signup orchestration, no real DB or email."""

import unittest
from contextlib import ExitStack
from unittest.mock import Mock, call, patch, sentinel

from flask import get_flashed_messages, session
from signup_test_support import load_isolated_app


class SignupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.form = dict(
            username="Alice",
            email="alice@example.com",
            phone="0123456789",
            role="owner",
            gender="Female",
            password="Pawhub@1",
            confirm_password="Pawhub@1",
        )
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.mocks = {}
        for name in (
            "get_user_by_email",
            "get_db",
            "render_template",
            "generate_password_hash",
            "assign_and_email_otp",
            "send_otp_email",
        ):
            self.mocks[name] = self.stack.enter_context(patch.object(self.module, name))
        self.mocks["get_user_by_email"].return_value = None
        self.mocks["render_template"].return_value = sentinel.rendered_signup
        self.mocks["generate_password_hash"].return_value = "HASHED_PASSWORD"
        self.mocks["assign_and_email_otp"].return_value = (True, "")
        self.conn = Mock()
        self.mocks["get_db"].return_value = self.conn

    def reject(self, message, duplicate=False):
        with self.module.app.test_request_context(
            "/signup", method="POST", data=self.form
        ):
            self.assertIs(self.module.signup(), sentinel.rendered_signup)
            self.assertEqual(
                get_flashed_messages(with_categories=True), [("danger", message)]
            )
            self.assertNotIn("pending_verify_user_id", session)
        self.mocks["render_template"].assert_called_once_with(
            "signup.html",
            signup_email=self.form["email"].strip().lower(),
            signup_username=self.form["username"].strip(),
            signup_phone=self.form["phone"],
            signup_role=self.form["role"],
            signup_gender=self.form["gender"],
        )
        if duplicate:
            self.mocks["get_user_by_email"].assert_called_once_with("alice@example.com")
        else:
            self.mocks["get_user_by_email"].assert_not_called()
        for name in (
            "get_db",
            "generate_password_hash",
            "assign_and_email_otp",
            "send_otp_email",
        ):
            self.mocks[name].assert_not_called()
        print(
            f"Actual: rejected; danger: {message}; signup form returned; no creation or OTP"
        )

    def test_fut001_2_admin_role(self):
        self.form["role"] = "admin"
        self.reject("Please select a valid account role.")

    def test_fut001_3_blank_username(self):
        self.form["username"] = "   "
        self.reject("Username is required.")

    def test_fut003_1_existing_normalized_email(self):
        self.form["email"] = " Alice@Example.com "
        self.mocks["get_user_by_email"].return_value = {"user_id": 7}
        self.reject("Email already in use.", duplicate=True)

    def create_account(self, role, uid, gender):
        self.form.update(role=role, gender=gender)
        self.conn.execute.return_value.lastrowid = uid
        order = Mock()
        order.attach_mock(self.conn, "connection")
        order.attach_mock(self.mocks["assign_and_email_otp"], "otp")
        with self.module.app.test_request_context(
            "/signup", method="POST", data=self.form
        ):
            session.update(password_reset_user_id=999, password_reset_verified=True)
            response = self.module.signup()
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], "/verify-email")
            self.assertEqual(session["pending_verify_user_id"], uid)
            self.assertNotIn("password_reset_user_id", session)
            self.assertNotIn("password_reset_verified", session)
            self.assertEqual(
                get_flashed_messages(with_categories=True),
                [
                    (
                        "success",
                        "We sent a 6-digit code to your email. Enter it below to verify your account.",
                    )
                ],
            )
        self.mocks["get_user_by_email"].assert_called_once_with("alice@example.com")
        self.mocks["generate_password_hash"].assert_called_once_with("Pawhub@1")
        self.mocks["get_db"].assert_called_once_with()
        self.conn.execute.assert_called_once()
        sql, params = self.conn.execute.call_args.args
        self.assertEqual(
            " ".join(sql.split()),
            "INSERT INTO users ( username, role, email, phone_number, password, gender, "
            "experience_years, email_verified ) VALUES (?, ?, ?, ?, ?, ?, 0, 0)",
        )
        self.assertEqual(
            params,
            (
                "Alice",
                role,
                "alice@example.com",
                "0123456789",
                "HASHED_PASSWORD",
                gender or None,
            ),
        )
        self.mocks["assign_and_email_otp"].assert_called_once_with(
            self.conn, uid, "alice@example.com"
        )
        self.assertEqual(
            order.mock_calls,
            [
                call.connection.execute(sql, params),
                call.otp(self.conn, uid, "alice@example.com"),
                call.connection.commit(),
                call.connection.close(),
            ],
        )
        self.conn.rollback.assert_not_called()
        self.mocks["render_template"].assert_not_called()
        self.mocks["send_otp_email"].assert_not_called()
        print(
            f"Actual: {role} INSERT requested; email_verified=0; hashed password; OTP called; "
            f"commit/close; pending_verify_user_id={uid}; 302 /verify-email; exact success flash"
        )

    def test_fut003_2_owner_creation(self):
        self.create_account("owner", 101, "Female")

    def test_fut003_3_sitter_creation(self):
        self.create_account("sitter", 102, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
