"""FUT-019/020/021: owner Services operations with mocked persistence."""
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

from flask import request
from signup_test_support import load_isolated_app


def sql(text):
    return ' '.join(text.split())


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 14, 12, tzinfo=tz)


class OwnerServicesFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.db = self.enterContext(patch.object(self.module, 'get_db'))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.render = self.enterContext(patch.object(self.module, 'render_template', return_value='HTML'))
        self.flash = self.enterContext(patch.object(self.module, 'flash'))
        self.notify = self.enterContext(patch.object(self.module, 'create_notification'))
        self.enterContext(patch.object(self.module, 'session', {'role': 'owner', 'user_id': 42}))
        self.enterContext(patch.object(self.module, 'datetime', FixedDateTime))
        self.form = dict(pet_type='Cat', service_type='Pet Sitting', number_of_pets='2',
            service_date='2026-12-15', service_time='2:00 PM', duration='2 Hours',
            location='Cheras', salary='80.50', description=' Feed twice. ', full_address=' 12 Test Road ')

    def invoke(self, path, endpoint, fn, *args, data=None):
        with self.module.app.test_request_context(path, method='POST' if data is not None else 'GET', data=data):
            self.assertEqual(request.endpoint, endpoint)
            self.assertIsNone(self.module.mock_auth_gate())
            return fn(*args)

    def queries(self):
        return [(sql(c.args[0]), c.args[1]) for c in self.conn.execute.call_args_list]

    def assert_redirect(self, response):
        self.assertEqual((response.status_code, response.location), (302, '/owner/services'))

    def assert_write_closed(self):
        self.db.assert_called_once_with()
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.notify.assert_not_called()

    def test_FUT019_01_valid_creation(self):
        result = self.invoke('/owner/create-service', 'create_service', self.module.create_service, data=self.form)
        self.assert_redirect(result)
        self.assertEqual(self.queries(), [(
            "INSERT INTO services ( owner_id, pet_type, service_type, number_of_pets, service_date, service_time, duration, location, salary, description, status, full_address, pickup_address, destination_address ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
            (42, 'Cat', 'Pet Sitting', 2, '2026-12-15', '14:00', '2 Hours', 'Cheras', 80.5, 'Feed twice.', '12 Test Road', None, None))])
        self.flash.assert_called_once_with('Your service is live. Sitters can now apply.', 'success')
        self.render.assert_not_called()
        self.assert_write_closed()

    def test_taxi_addresses_are_saved(self):
        self.form.update(service_type='Pet Taxi', pickup_address=' 12 Pickup Road ',
                         destination_address=' 34 Destination Road ')
        result = self.invoke('/owner/create-service', 'create_service', self.module.create_service, data=self.form)
        self.assert_redirect(result)
        self.assertEqual(self.queries()[0][1][-3:], (None, '12 Pickup Road', '34 Destination Road'))

    def test_taxi_requires_both_addresses(self):
        for pickup, destination in [('', 'Destination'), ('Pickup', '  '), ('', '')]:
            with self.subTest(pickup=pickup, destination=destination):
                self.render.reset_mock()
                self.flash.reset_mock()
                self.assert_invalid_creation(dict(self.form, service_type='Pet Taxi',
                    pickup_address=pickup, destination_address=destination),
                    'Please enter both pickup and destination addresses for Pet Taxi.')

    def test_taxi_addresses_only_reach_approved_sitter(self):
        for status in ('pending', 'rejected', 'approved'):
            with self.subTest(status=status):
                self.conn.execute.return_value.fetchall.return_value = [dict(
                    application_id=1, status=status, service_type='Pet Taxi', pet_type='Cat',
                    number_of_pets=1, service_date='2026-12-15', service_time='14:00',
                    location='Cheras', salary=80, owner_name='Owner', owner_phone='',
                    owner_email='', owner_avatar_filename=None, full_address=None,
                    pickup_address='Pickup', destination_address='Destination')]
                with self.module.app.test_request_context('/'):
                    result = self.module.fetch_sitter_applications_payload(3)[0]
                self.assertEqual(result['pickupAddress'], 'Pickup' if status == 'approved' else '')
                self.assertEqual(result['destinationAddress'], 'Destination' if status == 'approved' else '')

    def test_taxi_rejects_long_address(self):
        self.assert_invalid_creation(dict(self.form, service_type='Pet Taxi',
            pickup_address='x' * 256, destination_address='Destination'),
            'Pickup and destination addresses must be 255 characters or fewer.')

    def assert_invalid_creation(self, form, message):
        result = self.invoke('/owner/create-service', 'create_service', self.module.create_service, data=form)
        self.assertEqual(result, ('HTML', 400))
        self.render.assert_called_once_with('create_service.html')
        self.flash.assert_called_once_with(message, 'danger')
        self.db.assert_not_called()
        self.conn.execute.assert_not_called()
        self.conn.commit.assert_not_called()
        self.notify.assert_not_called()

    def test_FUT019_02_missing_required_field(self):
        del self.form['service_type']
        self.assert_invalid_creation(self.form, 'Please fill all required fields with valid values.')

    def test_FUT019_03_invalid_inputs(self):
        cases = [
            ('service_date', '2026-02-30', 'Please enter a valid service date and time.'),
            ('service_time', '25:00', 'Please enter a valid service date and time.'),
            ('service_date', '2026-12-13', 'Service date and time must be in the future.'),
            ('salary', '0', 'Please fill all required fields with valid values.'),
        ]
        for field, value, message in cases:
            with self.subTest(field=field, value=value):
                self.render.reset_mock()
                self.flash.reset_mock()
                self.assert_invalid_creation(dict(self.form, **{field: value}), message)

    def row(self, sid, status, service_date='2026-12-15'):
        return dict(service_id=sid, owner_id=42, status=status, service_date=service_date,
            service_time='14:00', service_type='Pet Sitting', pet_type='Cat', number_of_pets=2,
            location='Cheras', salary=80.5, description=' Feed twice. ',
            approved_sitter_id=3 if status in ('approved', 'ongoing', 'completed') else None,
            created_at=None)

    def card(self, sid, assigned=False, date='15 December 2026'):
        return dict(id=sid, serviceType='Pet Sitting', petType='Cat', pets=2,
            date=date, time='2:00 PM', location='Cheras', salary='RM 80.50',
            description='Feed twice.', sitterApplied=assigned, postedAt='—')

    def assert_partition_query(self):
        self.assertEqual(self.queries(), [('SELECT * FROM services WHERE owner_id = ? ORDER BY service_id DESC', (42,))])
        self.db.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.conn.commit.assert_not_called()

    def test_FUT020_01_view_existing_services(self):
        self.conn.execute.return_value.fetchall.return_value = [
            self.row(103, 'completed'), self.row(102, 'ongoing'), self.row(101, 'pending')]
        result = self.invoke('/owner/services', 'owner_services', self.module.owner_services)
        self.assertEqual(result, 'HTML')
        self.render.assert_called_once_with('owner_services.html', owner_service_partition={
            'latest': [self.card(101)], 'upcoming': [self.card(102, True)], 'completed': [self.card(103, True)]})
        self.assert_partition_query()
        self.flash.assert_not_called()

    def edit(self, affected):
        self.conn.execute.return_value.rowcount = affected
        response = self.invoke('/owner/services/101/description', 'owner_service_patch_desc',
            self.module.owner_service_patch_desc, 101, data={'description': ' Updated feeding instructions. '})
        self.assert_redirect(response)
        self.assertEqual(self.queries(), [('UPDATE services SET description = ? WHERE service_id = ? AND owner_id = ?',
            ('Updated feeding instructions.', 101, 42))])
        self.assert_write_closed()
        self.render.assert_not_called()

    def test_FUT020_02_edit_description(self):
        self.edit(1)
        self.flash.assert_called_once_with('Description updated.', 'success')

    def test_FUT020_03_other_owner_edit(self):
        # Owner-scoped UPDATE matches no row for a service owned by someone else.
        self.edit(0)
        self.flash.assert_called_once_with('Could not update description.', 'danger')

    def test_FUT021_01_delete_latest(self):
        self.conn.execute.return_value.fetchone.return_value = {'1': 1}
        result = self.invoke('/owner/services/101/delete', 'owner_service_delete',
            self.module.owner_service_delete, 101, data={})
        self.assert_redirect(result)
        self.assertEqual(self.queries(), [
            ('SELECT 1 FROM services WHERE service_id = ? AND owner_id = ?', (101, 42)),
            ('DELETE FROM applications WHERE service_id = ?', (101,)),
            ('DELETE FROM reviews WHERE service_id = ?', (101,)),
            ('DELETE FROM services WHERE service_id = ? AND owner_id = ?', (101, 42))])
        self.flash.assert_called_once_with('Service deleted.', 'success')
        self.assert_write_closed()

    def test_FUT021_02_unavailable_deletion(self):
        # Nonexistent and other-owner IDs both fail the same ownership lookup.
        for sid in (999, 202):
            with self.subTest(service_id=sid):
                self.conn.reset_mock()
                self.db.reset_mock()
                self.flash.reset_mock()
                self.conn.execute.return_value.fetchone.return_value = None
                result = self.invoke(f'/owner/services/{sid}/delete', 'owner_service_delete',
                    self.module.owner_service_delete, sid, data={})
                self.assert_redirect(result)
                self.assertEqual(self.queries(), [('SELECT 1 FROM services WHERE service_id = ? AND owner_id = ?', (sid, 42))])
                self.flash.assert_called_once_with('Service not found.', 'danger')
                self.db.assert_called_once_with()
                self.conn.commit.assert_not_called()
                self.conn.close.assert_called_once_with()
                self.notify.assert_not_called()

    def test_FUT021_03_services_status_partition(self):
        # Completion is offered under Applications; verify Services visibility instead.
        self.conn.execute.return_value.fetchall.return_value = [
            self.row(105, 'completed', '2026-12-13'), self.row(104, 'approved', '2026-12-13'),
            self.row(103, 'ongoing', '2026-12-13'), self.row(102, 'pending', '2026-12-13'),
            self.row(101, 'pending')]
        actual = self.module.fetch_owner_service_partition(42)
        self.assertEqual(actual, {'latest': [self.card(101)],
            'upcoming': [self.card(104, True, '13 December 2026'), self.card(103, True, '13 December 2026')],
            'completed': [self.card(105, True, '13 December 2026')]})
        self.assert_partition_query()
        self.flash.assert_not_called()
        self.notify.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
