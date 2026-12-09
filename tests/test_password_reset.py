"""FUT-010–012: password recovery route units with isolated dependencies."""
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from unittest.mock import Mock, patch, sentinel

from flask import get_flashed_messages, session
from signup_test_support import load_isolated_app
from test_password_validation import REQUIREMENTS_MESSAGE


class PasswordResetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.row = dict(user_id=101, email='alice@example.com', is_suspended=0,
                        pwd_reset_otp_hash='OTP_HASH',
                        pwd_reset_otp_expires_at='2026-10-28T04:10:00',
                        pwd_reset_otp_sent_at='2026-10-28T03:58:00')
        self.m = {}
        for name in ('get_user_by_email', 'get_user_by_id', 'get_db', 'render_template',
                     'check_password_hash', 'generate_password_hash',
                     'assign_password_reset_otp', 'send_otp_email'):
            self.m[name] = self.stack.enter_context(patch.object(self.module, name))
        self.m['get_user_by_email'].return_value = self.row
        self.m['get_user_by_id'].return_value = self.row
        self.m['check_password_hash'].return_value = True
        self.m['generate_password_hash'].return_value = 'HASHED_NEW_PASSWORD'
        self.m['assign_password_reset_otp'].return_value = (True, '')
        self.m['render_template'].return_value = sentinel.page
        self.conn = Mock()
        self.m['get_db'].return_value = self.conn
        clock = self.stack.enter_context(patch.object(self.module, 'datetime', wraps=datetime))
        clock.now.return_value = datetime(2026, 10, 28, 4, 0, tzinfo=timezone.utc)

    def invoke(self, route, data, state):
        paths = {'forgot_password': '/forgot-password',
                 'forgot_password_verify': '/forgot-password/verify',
                 'forgot_password_new': '/forgot-password/new'}
        with self.module.app.test_request_context(paths[route], method='POST', data=data):
            session.update(state)
            response = getattr(self.module, route)()
            flashes = get_flashed_messages(with_categories=True)
            result_state = dict(session)
        self.m['send_otp_email'].assert_not_called()
        return response, flashes, result_state

    def assert_redirect(self, response, location):
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], location)
        self.m['render_template'].assert_not_called()

    def assert_no_write(self):
        self.m['get_db'].assert_not_called()
        self.conn.execute.assert_not_called()
        self.conn.commit.assert_not_called()
        self.m['generate_password_hash'].assert_not_called()
        self.m['assign_password_reset_otp'].assert_not_called()

    def assert_update(self, expected_sql, params):
        self.m['get_db'].assert_called_once_with()
        self.conn.execute.assert_called_once()
        sql, actual_params = self.conn.execute.call_args.args
        sql = ' '.join(line.split('--')[0] for line in sql.splitlines())
        self.assertEqual(' '.join(sql.split()), expected_sql)
        self.assertEqual(actual_params, params)
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()

    def request_reset(self, email):
        return self.invoke('forgot_password', {'email': email},
                           {'password_reset_user_id': 999, 'password_reset_verified': True,
                            'pending_verify_user_id': 888})

    def test_fut010_1_registered_email(self):
        response, flashes, state = self.request_reset(' Alice@Example.com ')
        self.assert_redirect(response, '/forgot-password/verify')
        self.assertEqual(flashes, [('success', 'We sent a 6-digit code to your email. Enter it on the next step.')])
        self.assertEqual(state, {'password_reset_user_id': 101})
        self.m['get_user_by_email'].assert_called_once_with('alice@example.com')
        self.m['get_db'].assert_called_once_with()
        self.m['assign_password_reset_otp'].assert_called_once_with(self.conn, 101, 'alice@example.com')
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.conn.execute.assert_not_called()  # OTP assignment is mocked; no password update.
        self.m['generate_password_hash'].assert_not_called()

    def test_fut010_2_unregistered_email(self):
        self.m['get_user_by_email'].return_value = None
        response, flashes, state = self.request_reset('unknown@example.com')
        self.assertIs(response, sentinel.page)
        self.assertEqual(flashes, [('warning', 'No Paw Hub account is registered with that email. '
                                   'Use the same address you used at sign-up, or create an account first.')])
        self.assertEqual(state, {'pending_verify_user_id': 888})
        self.m['get_user_by_email'].assert_called_once_with('unknown@example.com')
        self.m['render_template'].assert_called_once_with('forgot_password.html', forgot_email='unknown@example.com')
        self.assert_no_write()

    def test_fut010_3_empty_email(self):
        response, flashes, state = self.request_reset('')
        self.assertIs(response, sentinel.page)
        self.assertEqual(flashes, [('danger', 'Enter the email you used to register.')])
        self.assertEqual(state, {'pending_verify_user_id': 888})
        self.m['get_user_by_email'].assert_not_called()
        self.m['render_template'].assert_called_once_with('forgot_password.html', forgot_email='')
        self.assert_no_write()

    def verify(self, otp):
        result = self.invoke('forgot_password_verify', {'otp': otp}, {'password_reset_user_id': 101})
        self.m['get_user_by_id'].assert_called_once_with(101)
        self.m['assign_password_reset_otp'].assert_not_called()
        self.m['generate_password_hash'].assert_not_called()
        return result

    def test_fut011_1_valid_otp(self):
        response, flashes, state = self.verify('123456')
        self.assert_redirect(response, '/forgot-password/new')
        self.assertEqual(flashes, [('success', 'Code accepted. Choose a new password.')])
        self.assertEqual(state, {'password_reset_user_id': 101, 'password_reset_verified': True})
        self.m['check_password_hash'].assert_called_once_with('OTP_HASH', '123456')
        self.assert_update('UPDATE users SET pwd_reset_otp_hash = NULL, pwd_reset_otp_expires_at = NULL, '
                           'pwd_reset_otp_sent_at = NULL WHERE user_id = ?', (101,))

    def rejected_code(self, otp, message):
        response, flashes, state = self.verify(otp)
        self.assertIs(response, sentinel.page)
        self.assertEqual(flashes, [('danger', message)])
        self.assertEqual(state, {'password_reset_user_id': 101})
        self.m['render_template'].assert_called_once_with(
            'forgot_password_verify.html', verify_masked_email='a***@example.com',
            resend_locked_seconds=0, otp_length=6, otp_expiry_minutes=10)
        self.assert_no_write()

    def test_fut011_2_invalid_otp(self):
        self.m['check_password_hash'].return_value = False
        self.rejected_code('999999', 'Invalid code. Try again or request a new code.')
        self.m['check_password_hash'].assert_called_once_with('OTP_HASH', '999999')

    def test_fut011_3_expired_otp(self):
        self.row['pwd_reset_otp_expires_at'] = '2026-10-28T03:59:59'
        self.rejected_code('123456', 'That code has expired. Request a new code below.')
        self.m['check_password_hash'].assert_not_called()

    def new_password(self, password, confirm):
        result = self.invoke('forgot_password_new', {'password': password, 'confirm_password': confirm},
                             {'password_reset_user_id': 101, 'password_reset_verified': True})
        self.m['get_user_by_id'].assert_called_once_with(101)
        self.m['assign_password_reset_otp'].assert_not_called()
        return result

    def test_fut012_1_valid_new_password(self):
        response, flashes, state = self.new_password('NewPaw@123', 'NewPaw@123')
        self.assert_redirect(response, '/login')
        self.assertEqual(flashes, [('success', 'Your password was updated. Sign in with your new password.')])
        self.assertEqual(state, {})
        self.m['generate_password_hash'].assert_called_once_with('NewPaw@123')
        self.assert_update('UPDATE users SET password = ?, pwd_reset_otp_hash = NULL, '
                           'pwd_reset_otp_expires_at = NULL, pwd_reset_otp_sent_at = NULL WHERE user_id = ?',
                           ('HASHED_NEW_PASSWORD', 101))
        self.assertNotIn('NewPaw@123', self.conn.execute.call_args.args[1])

    def rejected_password(self, password, confirm, message):
        response, flashes, state = self.new_password(password, confirm)
        self.assertIs(response, sentinel.page)
        self.assertEqual(flashes, [('danger', message)])
        self.assertEqual(state, {'password_reset_user_id': 101, 'password_reset_verified': True})
        self.m['render_template'].assert_called_once_with('forgot_password_new.html')
        self.assert_no_write()

    def test_fut012_2_weak_password(self):
        self.rejected_password('paw123', 'paw123', REQUIREMENTS_MESSAGE)

    def test_fut012_3_confirmation_mismatch(self):
        self.rejected_password('NewPaw@123', 'OtherPaw@123', 'Passwords do not match.')


if __name__ == '__main__':
    unittest.main(verbosity=2)
