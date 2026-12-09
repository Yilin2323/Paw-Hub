"""FUT-025/026/027: sitter dashboard, isolated from production persistence."""
import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, call, patch

from flask import request
from signup_test_support import load_isolated_app

TYPES = ('Pet Day Care', 'Pet Sitting', 'Pet Training', 'Pet Taxi', 'Dog Walking')
TODAY = date(2026, 12, 15)
QUERIES = [
    'SELECT COUNT(*) AS c FROM services WHERE approved_sitter_id = ?',
    'SELECT AVG(rating) AS avg_r FROM reviews WHERE sitter_id = ?',
    'SELECT status AS st, COUNT(*) AS c FROM applications WHERE sitter_id = ? GROUP BY status',
    "SELECT s.service_type AS st, COUNT(*) AS c FROM services s WHERE s.approved_sitter_id = ? AND lower(s.status) = 'completed' GROUP BY s.service_type",
]
BOOKINGS_SQL = "SELECT s.*, u.username AS owner_name, sitter.username AS sitter_name FROM services s JOIN users u ON u.user_id = s.owner_id JOIN users sitter ON sitter.user_id = s.approved_sitter_id WHERE s.approved_sitter_id = ? AND lower(s.status) IN ('approved', 'ongoing') AND s.service_date <= ?"


def sql(text):
    return ' '.join(text.split())


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 15, 12, tzinfo=tz)


class SitterDashboardFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.db = self.enterContext(patch.object(self.module, 'get_db'))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.render = self.enterContext(patch.object(self.module, 'render_template', return_value='SITTER HTML'))
        self.enterContext(patch.object(self.module, 'datetime', FixedDateTime))
        self.session = {'role': 'sitter', 'user_id': 3, 'display_name': 'Jason'}
        self.enterContext(patch.object(self.module, 'session', self.session))

    def payload(self, joined=0, rating=None, statuses=None, categories=None):
        return dict(joinedServices=joined, myRating=rating,
            applicationStatus=statuses or {'pending': 0, 'approved': 0, 'rejected': 0},
            serviceCategoriesJoined=[{'label': t, 'value': (categories or {}).get(t, 0)} for t in TYPES])

    def fixture(self, joined=0, rating=None, statuses=(), categories=(), bookings=None):
        cursors = [MagicMock() for _ in range(4)]
        cursors[0].fetchone.return_value = {'c': joined}
        cursors[1].fetchone.return_value = {'avg_r': rating}
        cursors[2].__iter__.return_value = iter(statuses)
        cursors[3].__iter__.return_value = iter(categories)
        if bookings is not None:
            cursor = MagicMock()
            cursor.fetchall.return_value = bookings
            cursors.append(cursor)
        self.conn.execute.side_effect = cursors

    def assert_queries(self, daily=False):
        expected = [(q, (3,)) for q in QUERIES]
        if daily:
            expected.append((BOOKINGS_SQL, (3, '2026-12-15')))
        self.assertEqual([(sql(c.args[0]), c.args[1]) for c in self.conn.execute.call_args_list], expected)
        n = 2 if daily else 1
        self.assertEqual(self.db.call_args_list, [call()] * n)
        self.assertEqual(self.conn.close.call_args_list, [call()] * n)
        self.conn.commit.assert_not_called()

    def dispatch(self, path='/sitter'):
        # Request contexts alone do not run before_request. Explicitly run the
        # real gate and only invoke the view when Flask would allow dispatch.
        with self.module.app.test_request_context(path):
            self.assertEqual(request.endpoint, 'sitter_dashboard')
            result = self.module.mock_auth_gate()
            return self.module.sitter_dashboard() if result is None else result

    def assert_render(self, payload, bookings):
        self.render.assert_called_once_with('sitter_dashboard.html',
            sitter_display_name='Jason', sitter_dashboard_payload=payload,
            booking_role='sitter', daily_bookings=bookings,
            daily_booking_date='Tuesday, 15 December 2026')

    def test_FUT025_01_authenticated_sitter(self):
        payload = self.payload(2, 4.5)
        with patch.object(self.module, 'fetch_sitter_dashboard_stats', return_value=payload) as stats, patch.object(
            self.module, 'fetch_sitter_daily_bookings', return_value=[]
        ) as bookings:
            self.assertEqual(self.dispatch(), 'SITTER HTML')
            self.assert_render(payload, [])
            stats.assert_called_once_with(3)
            bookings.assert_called_once_with(3, TODAY)
        self.db.assert_not_called()

    def assert_blocked(self, session_data, destination):
        self.session.clear()
        self.session.update(session_data)
        with patch.object(self.module, 'get_sitter_dashboard_context') as context:
            result = self.dispatch()
            self.assertEqual((result.status_code, result.location), (302, destination))
            context.assert_not_called()
        self.render.assert_not_called()
        self.db.assert_not_called()

    def test_FUT025_02_unauthenticated(self):
        self.assert_blocked({}, '/login?next=/sitter')

    def test_FUT025_03_unauthorized_roles(self):
        for role in ('owner', 'admin'):
            with self.subTest(role=role):
                self.assert_blocked({'role': role, 'user_id': 42}, '/')

    def test_FUT026_01_existing_applications(self):
        self.fixture(joined=1, rating=4.56, statuses=[{'st': 'pending', 'c': 1}, {'st': 'approved', 'c': 1}],
            categories=[{'st': 'Pet Sitting', 'c': 1}])
        self.assertEqual(self.module.fetch_sitter_dashboard_stats(3), self.payload(1, 4.6,
            {'pending': 1, 'approved': 1, 'rejected': 0}, {'Pet Sitting': 1}))
        self.assert_queries()

    def test_FUT026_02_no_applications(self):
        self.fixture(bookings=[])
        self.assertEqual(self.dispatch(), 'SITTER HTML')
        self.assert_render(self.payload(), [])
        self.assert_queries(daily=True)

    def test_FUT026_03_multiple_application_groups(self):
        # SQL groups applications, not a chronological application-record list.
        self.fixture(joined=3, statuses=[{'st': 'rejected', 'c': '4'},
            {'st': 'pending', 'c': '2'}, {'st': 'approved', 'c': '3'}],
            categories=[{'st': 'Dog Walking', 'c': '2'}, {'st': 'Pet Sitting', 'c': '1'}])
        self.assertEqual(self.module.fetch_sitter_dashboard_stats(3), self.payload(3, None,
            {'pending': 2, 'approved': 3, 'rejected': 4}, {'Dog Walking': 2, 'Pet Sitting': 1}))
        self.assert_queries()

    def test_FUT027_01_joined_service_count(self):
        # There is no total-application-count field; the summary card counts
        # services assigned to this sitter, without filtering service status.
        self.fixture(joined=5, statuses=[{'st': 'pending', 'c': 2}], bookings=[])
        self.assertEqual(self.dispatch(), 'SITTER HTML')
        self.assert_render(self.payload(5, None, {'pending': 2, 'approved': 0, 'rejected': 0}), [])
        self.assert_queries(daily=True)

    def test_FUT027_02_application_status_accuracy(self):
        self.fixture(statuses=[{'st': 'PENDING', 'c': '2'}, {'st': 'approved', 'c': 3},
            {'st': 'rejected', 'c': 1}, {'st': 'accepted', 'c': 7}], bookings=[])
        self.assertEqual(self.dispatch(), 'SITTER HTML')
        self.assert_render(self.payload(statuses={'pending': 2, 'approved': 3, 'rejected': 1}), [])
        self.assert_queries(daily=True)

    def booking(self, sid, time, day='2026-12-15', status='approved'):
        return dict(service_id=sid, approved_sitter_id=3, owner_id=42,
            service_date=day, service_time=time, duration='2 Hours', status=status,
            owner_name='Alice', sitter_name='Jason', service_type='Pet Sitting',
            pet_type='Cat', number_of_pets=1, location='Cheras', description='Feed cat')

    def test_FUT027_03_sitter_scope_and_daily_boundaries(self):
        overnight = self.booking(101, '23:00', '2026-12-14', 'ongoing')
        early = self.booking(102, '09:00')
        tied = self.booking(103, '09:00')
        late = self.booking(104, '14:00')
        ends_at_midnight = self.booking(105, '22:00', '2026-12-14')
        invalid = self.booking(106, '25:00')
        self.fixture(joined=4, bookings=[late, tied, ends_at_midnight, invalid, early, overnight])
        self.assertEqual(self.dispatch('/sitter?sitter_id=99'), 'SITTER HTML')
        expected = [
            dict(overnight, start_label='11:00 PM', continues_today=True, end_label='15 December 2026, 1:00 AM'),
            dict(early, start_label='9:00 AM', continues_today=False, end_label='15 December 2026, 11:00 AM'),
            dict(tied, start_label='9:00 AM', continues_today=False, end_label='15 December 2026, 11:00 AM'),
            dict(late, start_label='2:00 PM', continues_today=False, end_label='15 December 2026, 4:00 PM'),
        ]
        self.assert_render(self.payload(4), expected)
        self.assert_queries(daily=True)
        # Every query uses session sitter 3; the supplied sitter_id=99 is ignored.
        self.assertTrue(all(c.args[1][0] == 3 for c in self.conn.execute.call_args_list))


if __name__ == '__main__':
    unittest.main(verbosity=2)
