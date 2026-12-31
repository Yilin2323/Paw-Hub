"""FUT-016/017/018: direct owner dashboard tests; no production DB access."""
import importlib
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from flask import request

TYPES = ('Pet Day Care', 'Pet Sitting', 'Pet Training', 'Pet Taxi', 'Dog Walking')
TODAY = date(2026, 12, 15)


def sql(text):
    return ' '.join(text.split())


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 15, 12, tzinfo=tz)


class OwnerDashboardFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import init_db
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        database = root / 'owner_dashboard_test.db'
        real_database = Path(__file__).resolve().parents[1] / 'PawHub.db'
        # Verify destination BEFORE initialization or app import; fail closed.
        if database.parent != root or database.resolve() == real_database.resolve():
            raise RuntimeError('Unsafe test database path')
        connect = sqlite3.connect

        def isolated_connect(*args, **kwargs):
            conn = connect(str(database), **kwargs)
            actual = Path(conn.execute('PRAGMA database_list').fetchone()[2]).resolve()
            if actual != database.resolve():
                conn.close()
                raise RuntimeError('Unexpected SQLite database path')
            return conn

        # Reuse the project's temporary-init/import-redirection pattern.
        with patch.object(init_db, 'db_name', str(database)), patch(
            'sqlite3.connect', side_effect=isolated_connect
        ):
            init_db.init_db()
            cls.module = importlib.import_module('app')
        print('\nSAFE IMPORT: verified temporary SQLite path; real DB never connected.')

    def setUp(self):
        self.enterContext(patch('sqlite3.connect', side_effect=AssertionError('Real DB forbidden')))
        self.db = self.enterContext(patch.object(self.module, 'get_db'))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.enterContext(patch.object(self.module, 'datetime', FixedDateTime))

    def payload(self, total=0, statuses=None, types=None):
        return {'totalServices': total, 'joinedDays': 15,
                'applicationStatus': statuses or {'pending': 0, 'approved': 0, 'rejected': 0},
                'serviceTypes': [{'label': t, 'value': (types or {}).get(t, 0)} for t in TYPES]}

    def stats_fixture(self, total=0, statuses=(), types=()):
        cursors = [MagicMock() for _ in range(4)]
        cursors[0].fetchone.return_value = {'c': total}
        cursors[1].fetchone.return_value = {'created_at': '2026-12-01'}
        cursors[2].__iter__.return_value = iter(statuses)
        cursors[3].__iter__.return_value = iter(types)
        self.conn.execute.side_effect = cursors

    def assert_stats_queries(self, uid):
        actual = [(sql(c.args[0]), c.args[1]) for c in self.conn.execute.call_args_list]
        self.assertEqual(actual, [
            ('SELECT COUNT(*) AS c FROM services WHERE owner_id = ?', (uid,)),
            ('SELECT created_at FROM users WHERE user_id = ?', (uid,)),
            ('SELECT a.status AS st, COUNT(*) AS c FROM applications a INNER JOIN services s ON a.service_id = s.service_id WHERE s.owner_id = ? GROUP BY a.status', (uid,)),
            ("SELECT service_type AS st, COUNT(*) AS c FROM services WHERE owner_id = ? AND lower(status) = 'completed' GROUP BY service_type", (uid,)),
        ])
        self.db.assert_called_once_with()
        self.conn.close.assert_called_once_with()

    def booking(self, sid=101, time='10:00', status='approved'):
        return dict(service_id=sid, owner_id=42, approved_sitter_id=3,
                    service_date='2026-12-15', service_time=time, duration='2 Hours',
                    status=status, service_type='Pet Sitting', pet_type='Cat',
                    number_of_pets=1, owner_name='Alice', sitter_name='Jason',
                    location='Cheras', description='Feed the cat')

    def expected_booking(self, row, start, end):
        return dict(row, start_label=start, continues_today=False,
                    end_label='15 December 2026, ' + end)

    def fetch_bookings(self, rows):
        self.conn.execute.return_value.fetchall.return_value = rows
        actual = self.module.fetch_daily_bookings(42, TODAY, role='owner')
        args = self.conn.execute.call_args.args
        self.assertEqual(sql(args[0]),
            "SELECT s.*, u.username AS owner_name, sitter.username AS sitter_name FROM services s JOIN users u ON u.user_id = s.owner_id JOIN users sitter ON sitter.user_id = s.approved_sitter_id WHERE s.owner_id = ? AND lower(s.status) IN ('approved', 'ongoing') AND s.service_date <= ?")
        self.assertEqual(args[1], (42, '2026-12-15'))
        self.conn.execute.assert_called_once()
        self.db.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        return actual

    def test_FUT016_01_owner_access(self):
        payload, bookings = self.payload(1), [self.booking()]
        with self.module.app.test_request_context('/owner/dashboard'), patch.object(
            self.module, 'session', {'role': 'owner', 'user_id': 42, 'display_name': 'Alice'}
        ), patch.object(self.module, 'fetch_owner_dashboard_stats', return_value=payload) as stats, patch.object(
            self.module, 'fetch_daily_bookings', return_value=bookings
        ) as daily, patch.object(self.module, 'render_template', return_value='OWNER HTML') as render:
            self.assertEqual(request.endpoint, 'owner_dashboard')
            self.assertIsNone(self.module.mock_auth_gate())
            self.assertEqual(self.module.owner_dashboard(), 'OWNER HTML')
            render.assert_called_once_with('owner_dashboard.html', user_display_name='Alice',
                owner_dashboard_payload=payload, daily_bookings=bookings,
                daily_booking_date='Tuesday, 15 December 2026', booking_role='owner')
            stats.assert_called_once_with(42)
            daily.assert_called_once_with(42, TODAY, role='owner')
        self.db.assert_not_called()

    def assert_home_response(self, session_data, location=None):
        with self.module.app.test_request_context('/'), patch.object(
            self.module, 'session', session_data
        ), patch.object(self.module, 'get_owner_dashboard_context') as context, patch.object(
            self.module, 'render_template', return_value='LANDING HTML'
        ) as render:
            self.assertIsNone(self.module.mock_auth_gate())
            result = self.module.index()
            if location:
                self.assertEqual((result.status_code, result.location), (302, location))
                render.assert_not_called()
            else:
                self.assertEqual(result, 'LANDING HTML')
                render.assert_called_once_with('landing.html')
            context.assert_not_called()
        self.db.assert_not_called()

    def test_owner_home_redirect(self):
        self.assert_home_response({'role': 'owner', 'user_id': 42}, '/owner/dashboard')

    def test_dashboard_access_gate(self):
        for role, target in [(None, '/login?next=/owner/dashboard'),
                             ('sitter', '/sitter'), ('admin', '/')]:
            with self.subTest(role=role), self.module.app.test_request_context('/owner/dashboard'), patch.object(
                self.module, 'session', {'role': role}
            ):
                result = self.module.mock_auth_gate()
                self.assertEqual((result.status_code, result.location), (302, target))

    def test_FUT016_02_unauthenticated(self):
        self.assert_home_response({})

    def test_FUT016_03_unauthorized_roles(self):
        for role, location in [('sitter', '/sitter'), ('admin', '/admin/dashboard')]:
            with self.subTest(role=role):
                self.assert_home_response({'role': role, 'user_id': 99}, location)

    def test_FUT017_01_existing_booking(self):
        row = self.booking()
        self.assertEqual(self.fetch_bookings([row]), [self.expected_booking(row, '10:00 AM', '12:00 PM')])

    def test_FUT017_02_no_services(self):
        self.stats_fixture()
        self.assertEqual(self.module.fetch_owner_dashboard_stats(42), self.payload())
        self.assert_stats_queries(42)
        self.conn.reset_mock(side_effect=True)
        self.db.reset_mock()
        self.assertEqual(self.fetch_bookings([]), [])

    def test_FUT017_03_multiple_bookings(self):
        late, early = self.booking(102, '14:00', 'ongoing'), self.booking()
        self.assertEqual(self.fetch_bookings([late, early]), [
            self.expected_booking(early, '10:00 AM', '12:00 PM'),
            self.expected_booking(late, '2:00 PM', '4:00 PM')])

    def test_FUT018_01_service_count(self):
        self.stats_fixture(total=4)
        self.assertEqual(self.module.fetch_owner_dashboard_stats(42), self.payload(total=4))
        self.assert_stats_queries(42)

    def test_FUT018_02_status_and_completed_types(self):
        self.stats_fixture(total=6,
            statuses=[{'st': 'pending', 'c': 2}, {'st': 'APPROVED', 'c': 1}, {'st': 'rejected', 'c': 3}],
            types=[{'st': 'Pet Sitting', 'c': 2}, {'st': 'Dog Walking', 'c': 1}])
        self.assertEqual(self.module.fetch_owner_dashboard_stats(42), self.payload(
            6, {'pending': 2, 'approved': 1, 'rejected': 3}, {'Pet Sitting': 2, 'Dog Walking': 1}))
        self.assert_stats_queries(42)

    def test_FUT018_03_authenticated_owner_scope(self):
        # Exercise route -> context -> real helpers; all SQL responses are mocked.
        self.stats_fixture(total=1)
        cursors = list(self.conn.execute.side_effect)
        daily_cursor = MagicMock()
        row = self.booking()
        daily_cursor.fetchall.return_value = [row]
        self.conn.execute.side_effect = cursors + [daily_cursor]
        with self.module.app.test_request_context('/owner/dashboard?owner_id=99'), patch.object(
            self.module, 'session', {'role': 'owner', 'user_id': 42, 'display_name': 'Alice'}
        ), patch.object(self.module, 'render_template', return_value='OWNER HTML') as render:
            self.assertEqual(self.module.owner_dashboard(), 'OWNER HTML')
            render.assert_called_once_with('owner_dashboard.html', user_display_name='Alice',
                owner_dashboard_payload=self.payload(1),
                daily_bookings=[self.expected_booking(row, '10:00 AM', '12:00 PM')],
                daily_booking_date='Tuesday, 15 December 2026', booking_role='owner')
        calls = self.conn.execute.call_args_list
        self.assertEqual(len(calls), 5)
        self.assertEqual([c.args[1] for c in calls], [(42,), (42,), (42,), (42,), (42, '2026-12-15')])
        for i in (0, 2, 3, 4):
            self.assertIn('owner_id = ?', sql(calls[i].args[0]))
        self.assertEqual(self.db.call_args_list, [call(), call()])
        self.assertEqual(self.conn.close.call_args_list, [call(), call()])


if __name__ == '__main__':
    unittest.main(verbosity=2)
