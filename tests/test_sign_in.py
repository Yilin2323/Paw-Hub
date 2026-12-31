"""FUT-007–009: direct login unit tests with no real DB access or email."""
import unittest
from contextlib import ExitStack
from unittest.mock import patch, sentinel

from flask import get_flashed_messages, session
from signup_test_support import load_isolated_app


class SignInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.row = dict(user_id=101, username='Alice', email='alice@example.com',
                        role='owner', password='STORED_HASH', is_suspended=0,
                        email_verified=1, avatar_filename=' uploads/avatars/101.png ')
        self.form = dict(email='alice@example.com', password='Pawhub@1')
        self.mocks = {}
        for name in ('get_user_by_email', 'check_password_hash', 'render_template',
                     'get_db', 'send_otp_email', 'assign_and_email_otp'):
            self.mocks[name] = self.stack.enter_context(patch.object(self.module, name))
        self.mocks['get_user_by_email'].return_value = self.row
        self.mocks['check_password_hash'].return_value = True
        self.mocks['render_template'].return_value = sentinel.login_page

    def invoke(self):
        with self.module.app.test_request_context('/login', method='POST', data=self.form):
            self.assertEqual(dict(session), {})
            response = self.module.login()
            flashes = get_flashed_messages(with_categories=True)
            state = dict(session)
        self.mocks['get_user_by_email'].assert_called_once_with(self.form['email'].strip().lower())
        for name in ('get_db', 'send_otp_email', 'assign_and_email_otp'):
            self.mocks[name].assert_not_called()
        return response, flashes, state

    def assert_rejected(self, password_checked):
        response, flashes, state = self.invoke()
        self.assertIs(response, sentinel.login_page)
        self.assertEqual(flashes, [('danger', 'Invalid email or password.')])
        self.assertEqual(state, {})  # No authenticated or pending session keys.
        self.mocks['render_template'].assert_called_once_with('login.html')
        if password_checked:
            self.mocks['check_password_hash'].assert_called_once_with('STORED_HASH', self.form['password'])
        else:
            self.mocks['check_password_hash'].assert_not_called()

    def assert_authenticated(self, location):
        response, flashes, state = self.invoke()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], location)
        self.assertEqual(flashes, [])
        self.assertEqual(state, dict(user_id=self.row['user_id'], role=self.row['role'],
                                    email=self.row['email'], display_name=self.row['username'],
                                    avatar_filename=(self.row['avatar_filename'] or '').strip()))
        self.mocks['check_password_hash'].assert_called_once_with('STORED_HASH', 'Pawhub@1')
        self.mocks['render_template'].assert_not_called()

    def test_fut007_1_empty_email(self):
        self.form['email'] = ''
        self.mocks['get_user_by_email'].return_value = None
        self.assert_rejected(password_checked=False)

    def test_fut007_2_empty_password(self):
        self.form['password'] = ''
        self.mocks['check_password_hash'].return_value = False
        self.assert_rejected(password_checked=True)

    def test_fut007_3_unregistered_email(self):
        self.form['email'] = 'unknown@example.com'
        self.mocks['get_user_by_email'].return_value = None
        self.assert_rejected(password_checked=False)

    def test_fut008_1_correct_credentials(self):
        self.form['email'] = ' Alice@Example.com '
        self.assert_authenticated('/owner/dashboard')

    def test_fut008_2_incorrect_password(self):
        self.form['password'] = 'WrongPass@1'
        self.mocks['check_password_hash'].return_value = False
        self.assert_rejected(password_checked=True)

    def test_fut008_3_unverified_email(self):
        self.row['email_verified'] = 0
        response, flashes, state = self.invoke()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], '/verify-email')
        self.assertEqual(flashes, [('warning', 'Please verify your email. Enter the 6-digit code we sent you.')])
        self.assertEqual(state, {'pending_verify_user_id': 101})
        self.mocks['check_password_hash'].assert_called_once_with('STORED_HASH', 'Pawhub@1')
        self.mocks['render_template'].assert_not_called()

    def test_fut009_1_owner_session(self):
        self.assert_authenticated('/owner/dashboard')

    def test_fut009_2_sitter_session(self):
        self.row.update(user_id=102, username='Sam', email='sam@example.com',
                        role='sitter', avatar_filename=None)
        self.form['email'] = 'sam@example.com'
        self.assert_authenticated('/sitter')

    def test_fut009_3_admin_session(self):
        self.row.update(user_id=1, username='Admin', email='admin@example.com', role='admin')
        self.form['email'] = 'admin@example.com'
        self.assert_authenticated('/admin/dashboard')


if __name__ == '__main__':
    unittest.main(verbosity=2)
