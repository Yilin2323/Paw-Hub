"""FUT-037/038/039: one administrator managing owners and sitters."""
import unittest
from unittest.mock import MagicMock, patch
from flask import request
from signup_test_support import load_isolated_app


def sql(s):
    return ' '.join(s.split())


LIST_SQL = [
    "SELECT sitter_id AS uid, AVG(rating) AS avg_r, GROUP_CONCAT(TRIM(COALESCE(review_comment, '')), char(10)) AS txt FROM reviews GROUP BY sitter_id",
    "SELECT user_id, username, email, phone_number, gender, role, is_suspended FROM users WHERE email_verified = 1 AND lower(role) = 'owner' ORDER BY lower(username)",
    "SELECT user_id, username, email, phone_number, gender, role, is_suspended FROM users WHERE email_verified = 1 AND lower(role) = 'sitter' ORDER BY lower(username)",
]
LOOKUP = 'SELECT role, is_suspended FROM users WHERE user_id = ?'


class AdminUsersFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.db = self.enterContext(patch.object(self.module, 'get_db'))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.render = self.enterContext(patch.object(self.module, 'render_template', return_value='USER HTML'))
        self.flash = self.enterContext(patch.object(self.module, 'flash'))
        self.session = {'role': 'admin', 'user_id': 1}
        self.enterContext(patch.object(self.module, 'session', self.session))

    def dispatch(self, action=None, uid=2):
        path = '/admin/users' + (f'/{uid}/{action}' if action else '')
        endpoint = 'admin_user_' + action if action else 'admin_users'
        with self.module.app.test_request_context(path, method='POST' if action else 'GET'):
            self.assertEqual(request.endpoint, endpoint)
            gate = self.module.mock_auth_gate()
            return gate if gate is not None else getattr(self.module, endpoint)(*((uid,) if action else ()))

    def queries(self):
        return [(sql(c.args[0]), *c.args[1:]) for c in self.conn.execute.call_args_list]

    def reset_calls(self):
        for mock in (self.db, self.conn, self.render, self.flash):
            mock.reset_mock(side_effect=True)

    def row(self, uid, role, name, suspended=0):
        return dict(user_id=uid, role=role, username=name, email=name.lower()+'@example.com',
            phone_number='0123456789', gender=None, is_suspended=suspended)

    def expected(self, uid, role, name, suspended=False, rating=None, review='—'):
        label = 'Pet Owner' if role == 'owner' else 'Pet Sitter'
        return dict(userId=uid, username=name, email=name.lower()+'@example.com', phone='0123456789',
            gender='—', ratingLabel='—' if rating is None else '4.0', ratingNumeric=rating,
            starGlyphs='' if rating is None else '★★★★☆', reviewSummary=review,
            isSuspended=suspended, roleKey=role, roleLabel=label,
            searchBlob=f'{name.lower()} {name.lower()}@example.com 0123456789 ' +
                (review.lower()+' ' if review != '—' else '') + label.lower())

    def listing(self, owners, sitters, reviews=()):
        cursors = [MagicMock() for _ in range(3)]
        for cursor, rows in zip(cursors, (reviews, owners, sitters)):
            cursor.__iter__.return_value = iter(rows)
        self.conn.execute.side_effect = cursors

    def assert_list_queries(self):
        self.assertEqual(self.queries(), [(q,) for q in LIST_SQL])
        self.db.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.conn.commit.assert_not_called()

    def test_FUT037_01_registered_users(self):
        self.listing([self.row(2, 'owner', 'Zoe')], [self.row(3, 'sitter', 'Alice')],
            [{'uid': 3, 'avg_r': 4, 'txt': ' Helpful \n\n Reliable '}])
        self.assertEqual(self.dispatch(), 'USER HTML')
        owner = self.expected(2, 'owner', 'Zoe')
        sitter = self.expected(3, 'sitter', 'Alice', rating=4.0, review='Helpful · Reliable')
        self.render.assert_called_once_with('admin_users.html', admin_pet_owners=[owner],
            admin_pet_sitters=[sitter], admin_users_rows=[sitter, owner], admin_users_count=2)
        self.assert_list_queries()

    def test_FUT037_02_no_users(self):
        self.listing([], [])
        self.assertEqual(self.dispatch(), 'USER HTML')
        self.render.assert_called_once_with('admin_users.html', admin_pet_owners=[],
            admin_pet_sitters=[], admin_users_rows=[], admin_users_count=0)
        self.assert_list_queries()

    def test_FUT037_03_roles_and_suspension_labels(self):
        self.listing([self.row(2, 'owner', 'Alice')], [self.row(3, 'sitter', 'Jason', 1)])
        self.assertEqual(self.dispatch(), 'USER HTML')
        owner = self.expected(2, 'owner', 'Alice')
        sitter = self.expected(3, 'sitter', 'Jason', suspended=True)
        self.render.assert_called_once_with('admin_users.html', admin_pet_owners=[owner],
            admin_pet_sitters=[sitter], admin_users_rows=[owner, sitter], admin_users_count=2)
        self.assert_list_queries()

    def assert_mutation(self, action, uid, row, update, message, category):
        self.conn.execute.return_value.fetchone.return_value = row
        response = self.dispatch(action, uid)
        self.assertEqual((response.status_code, response.location), (302, '/admin/users'))
        expected = [(LOOKUP, (uid,))]
        if update is not None:
            expected.append((f'UPDATE users SET is_suspended = {update} WHERE user_id = ?', (uid,)))
            self.conn.commit.assert_called_once_with()
        else:
            self.conn.commit.assert_not_called()
        self.assertEqual(self.queries(), expected)
        self.flash.assert_called_once_with(message, category)
        self.db.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.render.assert_not_called()

    def test_FUT038_01_suspend_and_block_login(self):
        self.assert_mutation('suspend', 2, {'role': 'owner', 'is_suspended': 0}, 1,
            'User has been suspended. They cannot sign in until reactivated.', 'success')
        self.reset_calls()
        self.session.clear()
        with patch.object(self.module, 'get_user_by_email', return_value={
            'user_id': 2, 'role': 'owner', 'password': 'HASH', 'is_suspended': 1,
            'email_verified': 1}) as lookup, patch.object(self.module, 'check_password_hash', return_value=True) as password:
            with self.module.app.test_request_context('/login', method='POST',
                data={'email': 'alice@example.com', 'password': 'PawHub@123'}):
                self.assertEqual(self.module.login(), 'USER HTML')
            lookup.assert_called_once_with('alice@example.com')
            password.assert_called_once_with('HASH', 'PawHub@123')
        self.render.assert_called_once_with('login.html')
        self.flash.assert_called_once_with('This account is suspended. Contact support.', 'danger')
        self.assertEqual(self.session, {})
        self.db.assert_not_called()

    def test_FUT038_02_reactivate(self):
        self.assert_mutation('unsuspend', 3, {'role': 'sitter', 'is_suspended': 1}, 0,
            'User has been reactivated. They can sign in again.', 'success')

    def test_FUT038_03_invalid_and_self_management(self):
        cases = [
            ('suspend', 999, None, 'User not found.', 'danger'),
            ('unsuspend', 999, None, 'User not found.', 'danger'),
            ('suspend', 1, {'role': 'admin', 'is_suspended': 0}, 'Administrator accounts cannot be suspended.', 'warning'),
            ('suspend', 2, {'role': 'owner', 'is_suspended': 1}, 'This account is already suspended.', 'info'),
            ('unsuspend', 3, {'role': 'sitter', 'is_suspended': 0}, 'This account is already active.', 'info'),
        ]
        for action, uid, row, message, category in cases:
            with self.subTest(action=action, uid=uid, message=message):
                self.reset_calls()
                self.assert_mutation(action, uid, row, None, message, category)

    def test_FUT039_01_admin_access(self):
        context = dict(admin_pet_owners=[], admin_pet_sitters=[], admin_users_rows=[], admin_users_count=0)
        with patch.object(self.module, 'get_admin_users_context', return_value=context) as get_context:
            self.assertEqual(self.dispatch(), 'USER HTML')
            get_context.assert_called_once_with()
            self.render.assert_called_once_with('admin_users.html', **context)
        self.db.assert_not_called()

    def assert_access_blocked(self, role):
        self.session.clear()
        if role:
            self.session.update(role=role, user_id=2 if role == 'owner' else 3)
        for action in (None, 'suspend', 'unsuspend'):
            with self.subTest(role=role, action=action):
                path = '/admin/users' + (f'/2/{action}' if action else '')
                expected = '/login?next=' + path if not role else ('/' if role == 'owner' else '/sitter')
                with patch.object(self.module, 'get_admin_users_context') as context:
                    result = self.dispatch(action, 2)
                    self.assertEqual((result.status_code, result.location), (302, expected))
                    context.assert_not_called()
                self.db.assert_not_called()
                self.conn.execute.assert_not_called()
                self.conn.commit.assert_not_called()
                self.render.assert_not_called()

    def test_FUT039_02_unauthenticated(self):
        self.assert_access_blocked(None)

    def test_FUT039_03_unauthorized_roles(self):
        for role in ('owner', 'sitter'):
            self.assert_access_blocked(role)


if __name__ == '__main__':
    unittest.main(verbosity=2)
