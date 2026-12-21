"""FUT-040/041/042: admin application listing, deletion and access control."""
import unittest
from unittest.mock import MagicMock, call, patch
from flask import request
from signup_test_support import load_isolated_app


def sql(s):
    return ' '.join(s.split())


SELECT = '''SELECT a.application_id, a.applicant_name, a.applicant_phone,
 a.applicant_gender, a.experience_years, a.applicant_age, a.short_description,
 a.status, a.applied_at, s.service_id, s.service_type, s.pet_type, s.location,
 s.service_date, o.username AS owner_username, sit.username AS sitter_username, review.rating AS service_rating
 FROM applications a INNER JOIN services s ON s.service_id = a.service_id
 INNER JOIN users o ON o.user_id = s.owner_id
 INNER JOIN users sit ON sit.user_id = a.sitter_id
 LEFT JOIN reviews review ON review.service_id = a.service_id AND review.sitter_id = a.sitter_id ORDER BY a.application_id DESC'''
DELETE = 'DELETE FROM applications WHERE application_id = ?'


class AdminApplicationsFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.db = self.enterContext(patch.object(self.module, 'get_db'))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.render = self.enterContext(patch.object(self.module, 'render_template', return_value='APPLICATION HTML'))
        self.flash = self.enterContext(patch.object(self.module, 'flash'))
        self.notify = self.enterContext(patch.object(self.module, 'create_notification'))
        self.session = {'role': 'admin', 'user_id': 1}
        self.enterContext(patch.object(self.module, 'session', self.session))

    def dispatch(self, aid=None):
        path = '/admin/applications' + (f'/{aid}/delete' if aid is not None else '')
        with self.module.app.test_request_context(path, method='POST' if aid is not None else 'GET'):
            self.assertEqual(request.endpoint, 'admin_application_delete' if aid is not None else 'admin_applications')
            gate = self.module.mock_auth_gate()
            if gate is not None:
                return gate
            return self.module.admin_application_delete(aid) if aid is not None else self.module.admin_applications()

    def row(self, aid=201, status='pending', owner='Alice', sitter='Jason', message='Careful sitter'):
        return dict(application_id=aid, applicant_name=' '+sitter+' ', applicant_phone=' 0123456789 ',
            applicant_gender='Male', experience_years=2, applicant_age='28', short_description=message,
            status=status, applied_at=None, service_id=aid+100, service_type='Pet Sitting', pet_type='Cat',
            location='Cheras', service_date='2026-12-15', owner_username=owner, sitter_username=sitter, service_rating=None)

    def expected(self, aid=201, status='Pending', owner='Alice', sitter='Jason', message='Careful sitter'):
        return dict(applicationId=aid, id=str(aid), serviceTitle='Cat · Pet Sitting', ownerName=owner,
            sitterName=sitter, serviceType='Pet Sitting', date='15 December 2026', status=status,
            message=message or 'No message provided.', rating=None,
            applicantPhone='0123456789', applicantAge=28, sitterAccountName=sitter, location='Cheras',
            searchBlob=f'cat · pet sitting {owner.lower()} {sitter.lower()} pet sitting {status.lower()}' +
                (' '+message.lower() if message else ''))

    def queries(self):
        return [(sql(c.args[0]), *c.args[1:]) for c in self.conn.execute.call_args_list]

    def assert_listing(self, rows, expected):
        self.conn.execute.return_value.fetchall.return_value = rows
        self.assertEqual(self.dispatch(), 'APPLICATION HTML')
        self.render.assert_called_once_with('admin_applications.html', admin_applications_rows=expected)
        self.assertEqual(self.queries(), [(sql(SELECT),)])
        self.conn.commit.assert_not_called()
        self.conn.close.assert_called_once_with()
        self.db.assert_called_once_with()
        self.notify.assert_not_called()

    def test_FUT040_01_existing_applications(self):
        self.assert_listing([self.row(202, owner='Bea', sitter='Sam'), self.row()],
            [self.expected(202, owner='Bea', sitter='Sam'), self.expected()])

    def test_FUT040_02_no_applications(self):
        self.assert_listing([], [])

    def test_FUT040_03_statuses_without_message_flag(self):
        self.assert_listing([self.row(203, 'rejected', message=''), self.row(202, 'approved'), self.row()],
            [self.expected(203, 'Rejected', message=''), self.expected(202, 'Approved'), self.expected()])

    def test_service_rating_is_included(self):
        row = self.row(status='approved')
        row['service_rating'] = 5
        expected = self.expected(status='Approved')
        expected['rating'] = 5
        self.assert_listing([row], [expected])

    def assert_delete(self, aid, affected):
        self.conn.execute.return_value.rowcount = affected
        result = self.dispatch(aid)
        self.assertEqual((result.status_code, result.location), (302, '/admin/applications'))
        self.assertEqual(self.queries(), [(DELETE, (aid,))])
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.db.assert_called_once_with()
        self.render.assert_not_called()
        self.notify.assert_not_called()
        self.flash.assert_called_once_with(*(('Application removed.', 'success') if affected else ('Application not found.', 'danger')))

    def test_FUT041_01_delete_existing(self):
        # Deletion does not inspect message content or application status.
        self.assert_delete(201, 1)

    def test_FUT041_02_delete_nonexistent(self):
        self.assert_delete(999, 0)

    def test_FUT041_03_confirm_deleted_and_preserve_unrelated(self):
        records = {201: self.row(message='This service is damn stupid.'),
                   202: self.row(202, owner='Bea', sitter='Sam')}
        def execute(statement, parameters=()):
            cursor = MagicMock()
            if sql(statement) == sql(SELECT):
                self.assertEqual(parameters, ())
                cursor.fetchall.return_value = [records[k] for k in sorted(records, reverse=True)]
            elif sql(statement) == DELETE:
                self.assertEqual(parameters, (201,))
                cursor.rowcount = int(records.pop(parameters[0], None) is not None)
            else:
                self.fail('Unexpected SQL: '+statement)
            return cursor
        self.conn.execute.side_effect = execute
        self.assertEqual(self.dispatch(), 'APPLICATION HTML')
        self.render.assert_called_once_with('admin_applications.html', admin_applications_rows=[
            self.expected(202, owner='Bea', sitter='Sam'), self.expected(message='This service is damn stupid.')])
        self.render.reset_mock()
        response = self.dispatch(201)
        self.assertEqual((response.status_code, response.location), (302, '/admin/applications'))
        self.assertEqual(self.dispatch(), 'APPLICATION HTML')
        self.render.assert_called_once_with('admin_applications.html', admin_applications_rows=[self.expected(202, owner='Bea', sitter='Sam')])
        self.assertEqual(records, {202: self.row(202, owner='Bea', sitter='Sam')})
        self.assertEqual(self.queries(), [(sql(SELECT),), (DELETE, (201,)), (sql(SELECT),)])
        self.conn.commit.assert_called_once_with()
        self.assertEqual(self.conn.close.call_args_list, [call()] * 3)
        self.flash.assert_called_once_with('Application removed.', 'success')
        self.notify.assert_not_called()

    def test_FUT042_01_admin_access(self):
        payload = {'admin_applications_rows': []}
        with patch.object(self.module, 'get_admin_applications_context', return_value=payload) as context:
            self.assertEqual(self.dispatch(), 'APPLICATION HTML')
            context.assert_called_once_with()
            self.render.assert_called_once_with('admin_applications.html', **payload)
        self.db.assert_not_called()

    def assert_blocked(self, role):
        self.session.clear()
        if role:
            self.session.update(role=role, user_id=2 if role == 'owner' else 3)
        for aid in (None, 201):
            with self.subTest(role=role, application_id=aid):
                path = '/admin/applications' + (f'/{aid}/delete' if aid else '')
                destination = '/login?next='+path if role is None else ('/' if role == 'owner' else '/sitter')
                with patch.object(self.module, 'get_admin_applications_context') as context:
                    response = self.dispatch(aid)
                    self.assertEqual((response.status_code, response.location), (302, destination))
                    context.assert_not_called()
                self.db.assert_not_called()
                self.conn.execute.assert_not_called()
                self.conn.commit.assert_not_called()
                self.render.assert_not_called()
                self.notify.assert_not_called()

    def test_FUT042_02_unauthenticated(self):
        self.assert_blocked(None)

    def test_FUT042_03_unauthorized_roles(self):
        for role in ('owner', 'sitter'):
            self.assert_blocked(role)


if __name__ == '__main__':
    unittest.main(verbosity=2)
