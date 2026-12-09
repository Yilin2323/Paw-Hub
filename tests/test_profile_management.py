"""FUT-013–015: isolated profile units; no real database or image writes."""
import io
import sqlite3
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, call, patch, sentinel

from flask import get_flashed_messages, session
from signup_test_support import load_isolated_app


class ProfileManagementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.conn = Mock()
        self.row = dict(user_id=101, username='Alice', email='alice@example.com',
                        phone_number='0123456789', gender='Female', email_verified=1,
                        avatar_filename=None, password='STORED_HASH')
        self.conn.execute.return_value.fetchone.return_value = self.row
        self.m = {}
        for name in ('get_db', 'get_user_by_email', 'render_template', '_avatar_url_for_storage',
                     'generate_password_hash', 'check_password_hash'):
            self.m[name] = self.stack.enter_context(patch.object(self.module, name))
        self.m['get_db'].return_value = self.conn
        self.m['get_user_by_email'].return_value = self.row
        self.m['render_template'].return_value = sentinel.page
        self.m['_avatar_url_for_storage'].return_value = '/mock-avatar.png'
        self.avatar = self.stack.enter_context(patch.object(
            self.module, '_save_user_avatar_file', wraps=self.module._save_user_avatar_file))
        # Any unexpected upload storage attempt fails before touching application files.
        for name in ('makedirs', 'remove'):
            self.stack.enter_context(patch.object(self.module.os, name, side_effect=AssertionError('Forbidden image mutation')))
        self.stack.enter_context(patch('builtins.open', side_effect=AssertionError('Forbidden file access')))
        self.form = dict(username='Alice', email='alice@example.com', phone='0123456789', gender='Female')
        self.state = dict(user_id=101, role='owner', display_name='Alice', email='alice@example.com')

    def invoke(self, method='GET', data=None, authenticated=True):
        with self.module.app.test_request_context('/profile', method=method, data=data):
            if authenticated:
                session.update(self.state)
            response = self.module.profile()
            flashes = get_flashed_messages(with_categories=True)
            return response, flashes, dict(session)

    def context(self, missing=False):
        return dict(user_display_name='Alice', profile_username='' if missing else 'Alice',
                    profile_email='' if missing else 'alice@example.com',
                    profile_phone='' if missing else '0123456789',
                    profile_gender='' if missing else 'Female', profile_email_verified=not missing,
                    profile_avatar_url='/mock-avatar.png')

    def assert_no_update(self):
        self.assertFalse(any(c.args[0].lstrip().upper().startswith('UPDATE') for c in self.conn.execute.call_args_list))
        self.conn.commit.assert_not_called()
        self.m['generate_password_hash'].assert_not_called()

    def test_fut013_1_valid_profile(self):
        response, flashes, state = self.invoke()
        self.assertIs(response, sentinel.page)
        self.assertEqual(flashes, [])
        self.assertEqual(state, self.state)
        self.m['render_template'].assert_called_once_with('profile.html', **self.context())
        self.conn.execute.assert_called_once()
        sql, params = self.conn.execute.call_args.args
        self.assertEqual(' '.join(sql.split()), 'SELECT username, email, phone_number, gender, email_verified, avatar_filename FROM users WHERE user_id = ?')
        self.assertEqual(params, (101,))
        self.conn.close.assert_called_once_with()
        self.assert_no_update()

    def test_fut013_2_unknown_profile(self):
        self.state['user_id'] = 999
        self.conn.execute.return_value.fetchone.return_value = None
        response, flashes, state = self.invoke()
        self.assertIs(response, sentinel.page)
        self.assertEqual(flashes, [])
        self.assertEqual(state, self.state)
        self.m['render_template'].assert_called_once_with('profile.html', **self.context(missing=True))
        self.assertEqual(self.conn.execute.call_args.args[1], (999,))
        self.conn.close.assert_called_once_with()
        self.assert_no_update()

    def test_fut013_3_unauthenticated(self):
        response, flashes, state = self.invoke(authenticated=False)
        self.assertEqual((response.status_code, response.headers['Location']), (302, '/login'))
        self.assertEqual((flashes, state), ([], {}))
        # Direct route guard and actual before-request authentication guard.
        with self.module.app.test_request_context('/profile'):
            gate = self.module.mock_auth_gate()
            self.assertEqual((gate.status_code, gate.headers['Location']), (302, '/login?next=/profile'))
        self.m['get_db'].assert_not_called()
        self.m['render_template'].assert_not_called()
        self.assert_no_update()

    def assert_saved(self, expected):
        response, flashes, state = self.invoke('POST', self.form)
        self.assertEqual((response.status_code, response.headers['Location']), (302, '/profile'))
        self.assertEqual(flashes, [('profile_success', 'Your profile has been saved.')])
        self.assertEqual(state, dict(self.state, display_name=expected[0], email=expected[1]))
        self.m['get_user_by_email'].assert_called_once_with(expected[1])
        self.assertEqual(self.conn.execute.call_args_list, [
            call('SELECT user_id, email, password FROM users WHERE user_id = ?', (101,)),
            call('UPDATE users SET username = ?, email = ?, phone_number = ?, gender = ? WHERE user_id = ?', expected + (101,))])
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.avatar.assert_not_called()
        self.m['generate_password_hash'].assert_not_called()
        self.m['render_template'].assert_not_called()

    def test_fut014_1_username_update(self):
        self.form.update(username=' Alice Updated ', user_id='999')
        self.assert_saved(('Alice Updated', 'alice@example.com', '0123456789', 'Female'))

    def test_fut014_2_multiple_fields(self):
        self.state['role'] = 'sitter'
        self.form.update(username=' Sam ', email=' SAM@Example.com ', phone=' 0198765432 ', gender='Male', user_id='999')
        self.m['get_user_by_email'].return_value = None
        self.assert_saved(('Sam', 'sam@example.com', '0198765432', 'Male'))

    def test_fut014_3_unchanged_details(self):
        self.assert_saved(('Alice', 'alice@example.com', '0123456789', 'Female'))

    def test_fut015_1_empty_username(self):
        self.form['username'] = '   '
        response, flashes, state = self.invoke('POST', self.form)
        self.assertIs(response, sentinel.page)
        self.assertEqual(flashes, [('profile_danger', 'Username is required.')])
        self.assertEqual(state, self.state)
        self.m['render_template'].assert_called_once_with('profile.html', **self.context())
        self.m['get_user_by_email'].assert_not_called()
        self.avatar.assert_not_called()
        self.assert_no_update()

    def test_fut015_2_invalid_image_format(self):
        self.form['profile_photo'] = (io.BytesIO(b'not an image at all'), 'photo.png', 'image/png')
        response, flashes, state = self.invoke('POST', self.form)
        self.assertIs(response, sentinel.page)
        self.assertEqual(flashes, [('profile_danger', 'Please upload a JPG, PNG, GIF, or WebP image.')])
        self.assertEqual(state, self.state)
        self.avatar.assert_called_once()
        uid, upload = self.avatar.call_args.args
        self.assertEqual((uid, upload.filename), (101, 'photo.png'))
        self.m['render_template'].assert_called_once_with('profile.html', **self.context())
        self.assert_no_update()

    def test_fut015_3_database_update_failure(self):
        error = sqlite3.OperationalError('simulated database failure')
        self.conn.execute.side_effect = [self.conn.execute.return_value, error]
        self.form['username'] = 'Alice Updated'
        with self.module.app.test_request_context('/profile', method='POST', data=self.form):
            session.update(self.state)
            with self.assertRaises(sqlite3.OperationalError) as caught:
                self.module.profile()
            self.assertIs(caught.exception, error)
            self.assertEqual(get_flashed_messages(with_categories=True), [])
            self.assertEqual(dict(session), self.state)
        self.assertEqual(self.conn.execute.call_args.args, (
            'UPDATE users SET username = ?, email = ?, phone_number = ?, gender = ? WHERE user_id = ?',
            ('Alice Updated', 'alice@example.com', '0123456789', 'Female', 101)))
        self.conn.commit.assert_not_called()
        self.conn.close.assert_called_once_with()
        self.m['render_template'].assert_not_called()
        self.avatar.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
