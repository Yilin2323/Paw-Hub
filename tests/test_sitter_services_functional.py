"""FUT-028/029/030: sitter service browsing and application unit tests."""
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch
from flask import request
from signup_test_support import load_isolated_app


def sql(s):
    return ' '.join(s.split())


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 14, 12, tzinfo=tz)


SELECT = 'SELECT owner_id, status, service_type, pet_type, service_date, service_time, duration FROM services WHERE service_id = ?'
DUP = 'SELECT 1 FROM applications WHERE service_id = ? AND sitter_id = ? LIMIT 1'
INSERT = "INSERT INTO applications ( service_id, sitter_id, applicant_name, applicant_phone, applicant_gender, experience_years, applicant_age, short_description, status ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending')"
BROWSE_QUERIES = [
    "SELECT service_id FROM applications WHERE sitter_id = ? AND lower(status) = 'pending'",
    "SELECT service_id FROM applications WHERE sitter_id = ? AND lower(status) = 'rejected'",
    "SELECT s.*, u.username AS owner_name FROM services s INNER JOIN users u ON u.user_id = s.owner_id WHERE s.status = 'pending' AND s.owner_id != ? ORDER BY s.service_id DESC",
    "SELECT s.*, u.username AS owner_name FROM services s INNER JOIN users u ON u.user_id = s.owner_id WHERE s.approved_sitter_id = ? AND s.status IN ('approved', 'ongoing') ORDER BY s.service_id DESC",
    "SELECT s.*, u.username AS owner_name FROM services s INNER JOIN users u ON u.user_id = s.owner_id WHERE s.approved_sitter_id = ? AND s.status = 'completed' ORDER BY s.service_id DESC",
]


class SitterServicesFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.db = self.enterContext(patch.object(self.module, 'get_db'))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.render = self.enterContext(patch.object(self.module, 'render_template', return_value='SERVICES HTML'))
        self.flash = self.enterContext(patch.object(self.module, 'flash'))
        self.notify = self.enterContext(patch.object(self.module, 'create_notification'))
        self.conflict = self.enterContext(patch.object(self.module, '_sitter_booking_time_error', return_value=None))
        self.defaults = self.enterContext(patch.object(self.module, 'fetch_sitter_apply_defaults', return_value={
            'name': 'Jason', 'phone': '0123456789', 'gender': 'Male', 'experienceYears': 2}))
        self.session = {'user_id': 3, 'role': 'sitter'}
        self.enterContext(patch.object(self.module, 'session', self.session))
        self.enterContext(patch.object(self.module, 'datetime', FixedDateTime))
        self.form = dict(applicant_name=' Jason ', applicant_phone='0123456789', applicant_gender='Male',
            experience_years='2', applicant_age='28', short_description=' Experienced sitter. ')

    def fixture(self, *values):
        cursors = []
        for value in values:
            cur = MagicMock()
            cur.fetchone.return_value = value
            cur.fetchall.return_value = value
            cursors.append(cur)
        self.conn.execute.side_effect = cursors

    def queries(self):
        return [(sql(c.args[0]), *c.args[1:]) for c in self.conn.execute.call_args_list]

    def dispatch(self, apply=False):
        path = '/sitter/services/101/apply' if apply else '/sitter/services'
        with self.module.app.test_request_context(path, method='POST' if apply else 'GET', data=self.form if apply else None):
            self.assertEqual(request.endpoint, 'sitter_apply_service' if apply else 'sitter_services')
            gate = self.module.mock_auth_gate()
            if gate is not None:
                return gate
            return self.module.sitter_apply_service(101) if apply else self.module.sitter_services()

    def row(self, sid=101, **changes):
        row = dict(service_id=sid, owner_id=42, owner_name=' Alice ', status='pending',
            service_type='Pet Sitting', pet_type='Cat', number_of_pets=2, service_date='2026-12-15',
            service_time='14:00', duration='2 Hours', location='Cheras', salary=80.5,
            description=' Feed twice. ', approved_sitter_id=None, created_at=None,
            full_address='Private address')
        row.update(changes)
        return row

    def card(self, sid=101, applied=False, description='Feed twice.'):
        return dict(id=sid, serviceType='Pet Sitting', petType='Cat', pets=2, date='15 December 2026',
            time='2:00 PM', location='Cheras', salary='RM 80.50', description=description,
            sitterApplied=False, postedAt='—', ownerName='Alice', alreadyApplied=applied,
            applicationBlockedReason=None)

    def browse(self, rows, expected, pending=(), rejected=()):
        self.fixture(list(pending), list(rejected), rows, [], [])
        self.assertEqual(self.dispatch(), 'SERVICES HTML')
        self.render.assert_called_once_with('sitter_services.html', sitter_service_partition={
            'browse': expected, 'upcoming': [], 'completed': []}, sitter_apply_defaults=self.defaults.return_value)
        self.defaults.assert_called_once_with(3)
        self.assertEqual(self.queries(), [(q, (3,)) for q in BROWSE_QUERIES])
        self.db.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.conn.commit.assert_not_called()

    def test_FUT028_01_available_services(self):
        self.browse([self.row()], [self.card()])

    def test_FUT028_02_no_services(self):
        self.browse([], [])

    def test_FUT028_03_multiple_and_applied(self):
        self.browse([self.row(103), self.row(102), self.row(101)],
            [self.card(103), self.card(102, True), self.card(101)], pending=[{'service_id': 102}])

    def test_FUT029_01_service_details(self):
        actual = self.module._service_row_to_card_for_sitter(self.row())
        expected = self.card()
        del expected['alreadyApplied']
        del expected['applicationBlockedReason']
        self.assertEqual(actual, expected)
        self.assertNotIn('full_address', actual)
        self.db.assert_not_called()

    def test_FUT029_02_unavailable_cards(self):
        # No individual detail endpoint: verify implemented browse exclusions.
        self.browse([self.row(103), self.row(102, service_date='2026-12-13'), self.row(101)],
            [self.card(101)], rejected=[{'service_id': 103}])

    def test_FUT029_03_requirements_description(self):
        self.browse([self.row(102, description=' Give medicine at 6 PM. '), self.row(101, description=None)],
            [self.card(102, description='Give medicine at 6 PM.'), self.card(101, description='')])

    def assert_redirect(self, result, destination='/sitter/services'):
        self.assertEqual((result.status_code, result.location), (302, destination))

    def test_FUT030_01_apply_available(self):
        row = self.row()
        self.fixture(None, row, None, None)
        self.assert_redirect(self.dispatch(apply=True))
        self.assertEqual(self.queries(), [('BEGIN IMMEDIATE',), (SELECT, (101,)), (DUP, (101, 3)),
            (INSERT, (101, 3, 'Jason', '0123456789', 'Male', 2, 28, 'Experienced sitter.'))])
        self.conflict.assert_called_once_with(self.conn, 3, row, 101, include_pending=True)
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.flash.assert_called_once_with('Application sent. The owner will review it.', 'success')
        self.notify.assert_called_once_with(42, "Jason would like to help with your Pet Sitting request for Cat. Open Applications whenever you're ready to read their note and respond.", 'info')

    def test_FUT030_02_duplicate(self):
        self.fixture(None, self.row(), {'1': 1})
        self.assert_redirect(self.dispatch(apply=True))
        self.assertEqual(self.queries(), [('BEGIN IMMEDIATE',), (SELECT, (101,)), (DUP, (101, 3))])
        self.flash.assert_called_once_with('You have already applied for this service.', 'warning')
        self.conn.commit.assert_not_called()
        self.conn.close.assert_called_once_with()
        self.conflict.assert_not_called()
        self.notify.assert_not_called()

    def reset_calls(self):
        for mock in (self.conn, self.db, self.flash, self.notify, self.conflict):
            mock.reset_mock(side_effect=True)

    def test_FUT030_03_unavailable_and_access_control(self):
        for row in (None, self.row(status='completed'), self.row(status='ongoing'), self.row(status='approved'), self.row(owner_id=3)):
            with self.subTest(service=row):
                self.reset_calls()
                self.fixture(None, row)
                self.assert_redirect(self.dispatch(apply=True))
                self.assertEqual(self.queries(), [('BEGIN IMMEDIATE',), (SELECT, (101,))])
                self.flash.assert_called_once_with('This listing is not available to apply for.', 'danger')
                self.conn.commit.assert_not_called()
                self.conn.close.assert_called_once_with()
                self.conflict.assert_not_called()
                self.notify.assert_not_called()
        for session_data, destination in [({}, '/login?next=/sitter/services/101/apply'),
            ({'role': 'owner', 'user_id': 42}, '/'), ({'role': 'admin', 'user_id': 1}, '/')]:
            with self.subTest(session=session_data):
                self.reset_calls()
                self.session.clear()
                self.session.update(session_data)
                self.assert_redirect(self.dispatch(apply=True), destination)
                self.db.assert_not_called()
                self.conn.execute.assert_not_called()
                self.conn.commit.assert_not_called()
                self.notify.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
