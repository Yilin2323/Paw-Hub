"""FUT-004 through FUT-006: verification with isolated time, DB and email."""
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock, patch, sentinel

from flask import get_flashed_messages, session
from signup_test_support import load_isolated_app


class EmailVerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.now = datetime(2026, 10, 28, 4, 0, tzinfo=timezone.utc)
        self.row = dict(user_id=101, email='alice@example.com', email_verified=0,
                        otp_code_hash='STORED_HASH',
                        otp_expires_at='2026-10-28T04:10:00',
                        otp_last_sent_at='2026-10-28T03:58:00')
        self.send_email = self.module.send_otp_email
        self.mocks = {}
        for name in ('get_user_by_id', 'get_db', 'render_template',
                     'check_password_hash', 'generate_password_hash', 'send_otp_email'):
            self.mocks[name] = self.stack.enter_context(patch.object(self.module, name))
        self.mocks['get_user_by_id'].return_value = self.row
        self.mocks['render_template'].return_value = sentinel.verification_page
        self.mocks['check_password_hash'].return_value = True
        self.mocks['generate_password_hash'].return_value = 'NEW_HASH'
        self.mocks['send_otp_email'].return_value = (True, '')
        self.conn = Mock()
        self.mocks['get_db'].return_value = self.conn
        clock = self.stack.enter_context(patch.object(self.module, 'datetime', wraps=datetime))
        clock.now.return_value = self.now
        self.random = self.stack.enter_context(patch.object(self.module.secrets, 'randbelow', return_value=654321))
        # Exercise the real OTP helper while recording its invocation.
        self.assign = self.stack.enter_context(patch.object(
            self.module, 'assign_and_email_otp', wraps=self.module.assign_and_email_otp))

    def invoke(self, *, otp='123456', pending=True, resend=False):
        path = '/verify-email/resend' if resend else '/verify-email'
        with self.module.app.test_request_context(path, method='POST', data={'otp': otp}):
            if pending:
                session['pending_verify_user_id'] = 101
            response = (self.module.verify_email_resend() if resend else self.module.verify_email())
            return response, get_flashed_messages(with_categories=True), dict(session)

    def assert_redirect(self, response, location):
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], location)

    def assert_no_write(self):
        self.mocks['get_db'].assert_not_called()
        self.conn.execute.assert_not_called()
        self.conn.commit.assert_not_called()
        self.assign.assert_not_called()
        self.mocks['send_otp_email'].assert_not_called()

    def assert_verified(self):
        response, flashes, state = self.invoke()
        self.assert_redirect(response, '/login')
        self.assertEqual(flashes, [('success', 'Email verified. You can sign in now.')])
        self.assertNotIn('pending_verify_user_id', state)
        self.mocks['get_user_by_id'].assert_called_once_with(101)
        self.mocks['check_password_hash'].assert_called_once_with('STORED_HASH', '123456')
        self.mocks['get_db'].assert_called_once_with()
        self.conn.execute.assert_called_once()
        sql, params = self.conn.execute.call_args.args
        sql = ' '.join(line.split('--')[0].strip() for line in sql.splitlines())
        self.assertEqual(' '.join(sql.split()), 'UPDATE users SET email_verified = 1, '
                         'otp_code_hash = NULL, otp_expires_at = NULL, otp_last_sent_at = NULL WHERE user_id = ?')
        self.assertEqual(params, (101,))
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.mocks['render_template'].assert_not_called()
        self.assign.assert_not_called()
        self.mocks['send_otp_email'].assert_not_called()

    def test_fut004_1_correct_otp(self):
        self.assert_verified()

    def assert_rejected_otp(self, otp, message):
        response, flashes, state = self.invoke(otp=otp)
        self.assertIs(response, sentinel.verification_page)
        self.assertEqual(flashes, [('danger', message)])
        self.assertEqual(state['pending_verify_user_id'], 101)
        self.mocks['get_user_by_id'].assert_called_once_with(101)
        self.mocks['render_template'].assert_called_once_with(
            'verify_email.html', **self.module._verify_page_context(self.row, 0))
        self.assert_no_write()

    def test_fut004_2_incorrect_otp(self):
        self.mocks['check_password_hash'].return_value = False
        self.assert_rejected_otp('999999', 'Invalid code. Try again or request a new code.')
        self.mocks['check_password_hash'].assert_called_once_with('STORED_HASH', '999999')

    def test_fut004_3_expired_otp(self):
        self.row['otp_expires_at'] = '2026-10-28T03:59:59'
        self.assert_rejected_otp('123456', 'That code has expired. Request a new code below.')
        self.mocks['check_password_hash'].assert_not_called()

    def test_fut005_1_successful_verification(self):
        self.assert_verified()

    def test_fut005_2_already_verified(self):
        self.row['email_verified'] = 1
        response, flashes, state = self.invoke()
        self.assert_redirect(response, '/login')
        self.assertEqual(flashes, [('success', 'Your email is already verified. You can sign in.')])
        self.assertNotIn('pending_verify_user_id', state)
        self.mocks['check_password_hash'].assert_not_called()
        self.assert_no_write()

    def test_fut005_3_missing_session(self):
        response, flashes, state = self.invoke(pending=False)
        self.assert_redirect(response, '/signup')
        self.assertEqual(flashes, [('info', 'Start by creating an account, or sign in if you already have one.')])
        self.assertNotIn('pending_verify_user_id', state)
        self.mocks['get_user_by_id'].assert_not_called()
        self.mocks['check_password_hash'].assert_not_called()
        self.assert_no_write()

    def test_fut006_1_successful_resend(self):
        response, flashes, state = self.invoke(resend=True)
        self.assert_redirect(response, '/verify-email')
        self.assertEqual(flashes, [('success', 'A new verification code has been sent to your email.')])
        self.assertEqual(state['pending_verify_user_id'], 101)
        self.assign.assert_called_once_with(self.conn, 101, 'alice@example.com')
        self.random.assert_called_once_with(1000000)
        self.mocks['send_otp_email'].assert_called_once_with('alice@example.com', '654321', 'signup')
        self.mocks['generate_password_hash'].assert_called_once_with('654321')
        self.conn.execute.assert_called_once()
        sql, params = self.conn.execute.call_args.args
        self.assertEqual(' '.join(sql.split()), 'UPDATE users SET otp_code_hash = ?, otp_expires_at = ?, otp_last_sent_at = ? WHERE user_id = ?')
        self.assertEqual(params, ('NEW_HASH', '2026-10-28T04:10:00', '2026-10-28T04:00:00', 101))
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()

    def test_fut006_2_cooldown(self):
        self.row['otp_last_sent_at'] = '2026-10-28T03:59:50'
        response, flashes, state = self.invoke(resend=True)
        self.assert_redirect(response, '/verify-email')
        self.assertEqual(flashes, [('warning', 'Please wait 50 seconds before requesting another code.')])
        self.assertEqual(state['pending_verify_user_id'], 101)
        self.random.assert_not_called()
        self.assert_no_write()

    def test_fut006_3_email_failure(self):
        self.mocks['send_otp_email'].return_value = (False, 'Email service unavailable.')
        response, flashes, state = self.invoke(resend=True)
        self.assert_redirect(response, '/verify-email')
        self.assertEqual(flashes, [('danger', 'Email service unavailable.')])
        self.assertEqual(state['pending_verify_user_id'], 101)
        self.assign.assert_called_once_with(self.conn, 101, 'alice@example.com')
        self.mocks['send_otp_email'].assert_called_once_with('alice@example.com', '654321', 'signup')
        self.mocks['generate_password_hash'].assert_not_called()
        self.conn.execute.assert_not_called()
        self.conn.commit.assert_not_called()
        self.conn.close.assert_called_once_with()


    def test_sender_name_keeps_configured_address(self):
        with patch.object(self.module, '_mail_credentials', return_value=('sender@gmail.com', 'secret')), \
                patch.object(self.module, 'MAIL_USE_SSL', True), \
                patch.object(self.module.smtplib, 'SMTP_SSL') as factory:
            smtp = factory.return_value.__enter__.return_value
            for purpose in ('signup', 'password_reset'):
                ok, error = self.send_email('alice@example.com', '123456', purpose)
                self.assertTrue(ok, error)
                msg = smtp.send_message.call_args.args[0]
                self.assertEqual(str(msg['From']), 'Paw Hub <sender@gmail.com>')
                smtp.login.assert_called_with('sender@gmail.com', 'secret')


if __name__ == '__main__':
    unittest.main(verbosity=2)
