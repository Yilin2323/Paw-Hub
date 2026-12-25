"""FUT-043/044/045: displayed analytics only; legacy insight logic stubbed."""
import unittest
from unittest.mock import MagicMock, patch
from flask import request
from signup_test_support import load_isolated_app


QUERIES = [
    'SELECT COUNT(*) AS c FROM services',
    'SELECT COUNT(*) AS c FROM applications',
    'SELECT COUNT(*) AS c FROM reviews',
    "SELECT strftime('%Y-%m', created_at, '+8 hours') AS ym, COUNT(*) AS c FROM users WHERE email_verified = 1 AND role IN ('owner', 'sitter') AND created_at IS NOT NULL GROUP BY ym",
    "SELECT u.username AS un, u.user_id, AVG(r.rating) AS avg_r, COUNT(*) AS n FROM reviews r INNER JOIN users u ON u.user_id = r.sitter_id WHERE u.role = 'sitter' GROUP BY r.sitter_id ORDER BY avg_r DESC, n DESC, u.username COLLATE NOCASE, u.user_id",
    "SELECT service_type AS st, COUNT(*) AS c FROM services WHERE lower(status) = 'completed' GROUP BY service_type ORDER BY c DESC",
]


class AdminAnalyticsFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.db = self.enterContext(patch.object(self.module, 'get_db'))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.render = self.enterContext(patch.object(self.module, 'render_template', return_value='ANALYTICS HTML'))
        self.session = {'role': 'admin', 'user_id': 1}
        self.enterContext(patch.object(self.module, 'session', self.session))
        self.enterContext(patch.object(self.module, '_admin_current_month_key', return_value='2026-10'))
        # The page does not show insights. Do not execute or test the legacy helper.
        self.enterContext(patch.object(self.module, '_build_admin_ai_insights', return_value=[]))

    def fixture(self, services=0, applications=0, reviews=0, registrations=(), sitters=(), popular=()):
        cursors = [MagicMock() for _ in range(6)]
        for cursor, count in zip(cursors[:3], (services, applications, reviews)):
            cursor.fetchone.return_value = {'c': count}
        cursors[3].__iter__.return_value = iter(registrations)
        cursors[4].fetchall.return_value = list(sitters)
        cursors[5].fetchall.return_value = list(popular)
        self.conn.execute.side_effect = cursors

    def expected(self, **changes):
        payload = dict(totalServices=0, totalApplications=0, totalReviews=0, popularServiceName='—',
            monthlyRegistrations=[{'ym': '2026-10', 'label': 'Oct 2026', 'users': 0}],
            topSitters=[], attentionSitters=[], popularServices=[])
        payload.update(changes)
        rows = payload['popularServices']
        present = {row['serviceType'] for row in rows}
        for name in ('Pet Sitting', 'Pet Day Care', 'Pet Taxi', 'Pet Training', 'Dog Walking'):
            if name not in present:
                rows.append({'serviceType': name, 'count': 0})
        return payload

    def assert_payload(self, expected):
        with self.module.app.test_request_context('/admin/analytics'):
            self.assertEqual(request.endpoint, 'admin_analytics')
            self.assertIsNone(self.module.mock_auth_gate())
            self.assertEqual(self.module.admin_analytics(), 'ANALYTICS HTML')
        # Assert every displayed field, and exact template forwarding of that payload.
        self.render.assert_called_once()
        args, kwargs = self.render.call_args
        self.assertEqual(args, ('admin_analytics.html',))
        self.assertEqual(set(kwargs), {'admin_analytics_payload'})
        actual = dict(kwargs['admin_analytics_payload'])
        actual.pop('aiInsights', None)  # Deliberately outside this test's scope.
        self.assertEqual(actual, expected)
        self.assertEqual([' '.join(c.args[0].split()) for c in self.conn.execute.call_args_list], QUERIES)
        self.assertTrue(all(len(c.args) == 1 and not c.kwargs for c in self.conn.execute.call_args_list))
        self.db.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.conn.commit.assert_not_called()

    def test_dashboard_and_analytics_show_only_completed_jobs(self):
        popular = [{'st': 'Pet Day Care', 'c': 5}, {'st': 'Pet Training', 'c': 2}]
        self.fixture(services=10, popular=popular)
        analytics = self.module.fetch_admin_analytics_payload()
        self.conn.reset_mock()
        cursors = [MagicMock() for _ in range(5)]
        cursors[3].fetchall.return_value = popular
        cursors[4].fetchall.return_value = []
        self.conn.execute.side_effect = cursors
        dashboard = self.module.fetch_admin_dashboard_payload()
        self.assertEqual(' '.join(self.conn.execute.call_args_list[3].args[0].split()), QUERIES[-1])
        counts = {item['label']: item['value'] for item in dashboard['serviceTypes']}
        self.assertEqual(sum(counts.values()), 7)
        self.assertEqual(analytics['totalServices'], 10)
        for item in analytics['popularServices']:
            self.assertEqual(counts[item['serviceType']], item['count'])
        self.assertEqual(counts, {'Pet Sitting': 0, 'Pet Day Care': 5, 'Pet Taxi': 0,
                                  'Pet Training': 2, 'Dog Walking': 0})
        self.assertEqual(len(analytics['popularServices']), 5)

    def test_FUT043_01_total_services(self):
        self.fixture(services='12')
        self.assert_payload(self.expected(totalServices=12))

    def test_FUT043_02_total_applications(self):
        self.fixture(applications='27')
        self.assert_payload(self.expected(totalApplications=27))

    def test_FUT043_03_most_popular_service(self):
        self.fixture(services=12, popular=[{'st': 'Pet Sitting', 'c': '7'}, {'st': 'Dog Walking', 'c': 5}])
        self.assert_payload(self.expected(totalServices=12, popularServiceName='Pet Sitting',
            popularServices=[{'serviceType': 'Pet Sitting', 'count': 7}, {'serviceType': 'Dog Walking', 'count': 5}]))

    def test_FUT044_01_monthly_registrations(self):
        # Controlled grouped query results: Aug registrations, no Sep, Oct registrations.
        # Exact SQL assertion covers role filter and UTC+8 month grouping contract.
        self.fixture(registrations=[{'ym': '2026-10', 'c': 3}, {'ym': '2026-08', 'c': 2}])
        self.assert_payload(self.expected(monthlyRegistrations=[
            {'ym': '2026-08', 'label': 'Aug 2026', 'users': 2},
            {'ym': '2026-09', 'label': 'Sep 2026', 'users': 0},
            {'ym': '2026-10', 'label': 'Oct 2026', 'users': 3}]))

    def test_FUT044_02_no_registrations(self):
        self.fixture()
        self.assert_payload(self.expected())

    def test_FUT044_03_multiple_registrations_one_month(self):
        self.fixture(registrations=[{'ym': '2026-10', 'c': '6'}])
        self.assert_payload(self.expected(monthlyRegistrations=[{'ym': '2026-10', 'label': 'Oct 2026', 'users': 6}]))

    def sitter(self, name, avg, count, rank):
        return dict(username=name, avgRating=avg, reviewCount=count, rank=rank)

    def test_FUT045_01_top_three_with_ties(self):
        # Already ordered by SQL: average, count, name (NOCASE), user ID.
        self.fixture(reviews=31, sitters=[
            {'un': 'Alice', 'user_id': 3, 'avg_r': 5, 'n': 10},
            {'un': 'Bob', 'user_id': 4, 'avg_r': 5, 'n': 10},
            {'un': 'Cara', 'user_id': 5, 'avg_r': 5, 'n': 5},
            {'un': 'Dan', 'user_id': 6, 'avg_r': 5, 'n': 5},
            {'un': 'Eva', 'user_id': 7, 'avg_r': 4, 'n': 1}])
        self.assert_payload(self.expected(totalReviews=31, topSitters=[
            self.sitter('Alice', 5.0, 10, 1), self.sitter('Bob', 5.0, 10, 1),
            self.sitter('Cara', 5.0, 5, 3), self.sitter('Dan', 5.0, 5, 3)]))

    def test_FUT045_02_needs_attention_boundary(self):
        self.fixture(reviews=10, sitters=[
            {'un': 'Alice', 'user_id': 3, 'avg_r': 3.0, 'n': 1},
            {'un': 'Bob', 'user_id': 4, 'avg_r': 2.99, 'n': 2},
            {'un': 'Cara', 'user_id': 5, 'avg_r': 2.5, 'n': 4},
            {'un': 'Dan', 'user_id': 6, 'avg_r': 1.0, 'n': 3}])
        self.assert_payload(self.expected(totalReviews=10,
            topSitters=[self.sitter('Alice', 3.0, 1, 1), self.sitter('Bob', 2.99, 2, 2), self.sitter('Cara', 2.5, 4, 3)],
            attentionSitters=[self.sitter('Dan', 1.0, 3, 4), self.sitter('Cara', 2.5, 4, 3), self.sitter('Bob', 2.99, 2, 2)]))

    def test_FUT045_03_no_eligible_reviews(self):
        self.fixture(sitters=[])
        self.assert_payload(self.expected(topSitters=[], attentionSitters=[]))

    def test_analytics_access_control(self):
        for role, target in [(None, '/login?next=/admin/analytics'), ('owner', '/'), ('sitter', '/sitter')]:
            with self.subTest(role=role):
                self.session.clear()
                if role:
                    self.session.update(role=role, user_id=2 if role == 'owner' else 3)
                with self.module.app.test_request_context('/admin/analytics'):
                    result = self.module.mock_auth_gate()
                    self.assertEqual((result.status_code, result.location), (302, target))
                self.db.assert_not_called()
                self.render.assert_not_called()
                self.conn.execute.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
