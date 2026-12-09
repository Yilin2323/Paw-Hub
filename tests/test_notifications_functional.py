"""FUT-049/050/051 and isolated notification transport contract tests."""
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch
from flask import request
from signup_test_support import load_isolated_app
import test_owner_applications_functional as owner_tests
import test_sitter_services_functional as sitter_tests

SELECT = 'SELECT notification_id, title, message, notif_type, is_read, created_at FROM notifications WHERE user_id = ? ORDER BY notification_id DESC'
UPDATE = 'UPDATE notifications SET is_read = 1 WHERE notification_id = ? AND user_id = ?'
COUNT = 'SELECT COUNT(*) AS c FROM notifications WHERE user_id = ? AND is_read = 0'


class NotificationsFunctionalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_isolated_app(cls)

    def setUp(self):
        self.db = self.enterContext(patch.object(self.module, 'get_db'))
        self.conn = MagicMock()
        self.db.return_value = self.conn
        self.render = self.enterContext(patch.object(self.module, 'render_template', return_value='NOTIFICATION HTML'))
        self.session = {'role': 'sitter', 'user_id': 3}
        self.enterContext(patch.object(self.module, 'session', self.session))
        self.emit = self.enterContext(patch.object(self.module.socketio, 'emit'))

    def reuse(self, case_type, method):
        # Reuse exact event assertions and fixtures without collecting unrelated tests.
        case = case_type(method)
        case.module = self.module
        case.setUp()
        try:
            getattr(case, method)()
        finally:
            case.doCleanups()

    def test_FUT049_01_new_application(self):
        self.reuse(sitter_tests.SitterServicesFunctionalTests, 'test_FUT030_01_apply_available')
        self.reuse(sitter_tests.SitterServicesFunctionalTests, 'test_FUT030_02_duplicate')

    def test_FUT049_02_approval(self):
        self.reuse(owner_tests.OwnerApplicationsFunctionalTests, 'test_FUT023_01_approve_pending')
        self.reuse(owner_tests.OwnerApplicationsFunctionalTests, 'test_FUT022_03_other_owner_access_and_mutations')

    def test_FUT049_03_completion(self):
        self.reuse(owner_tests.OwnerApplicationsFunctionalTests, 'test_FUT024_01_complete_service')

    def row(self, nid=77, read=0):
        return dict(notification_id=nid,title='Ignored stored title',message='Application approved.',
            notif_type='success',is_read=read,created_at='2026-12-15 02:30:00')

    def expected(self, nid=77, read=0):
        return dict(notification_id=nid,title='Good News',message='Application approved.',
            notif_type='success',is_read=read,created_at='15 Dec 2026, 10:30 AM',created_at_iso='2026-12-15T02:30:00Z')

    def queries(self):
        return [(' '.join(c.args[0].split()), *c.args[1:]) for c in self.conn.execute.call_args_list]

    def dispatch(self, path, endpoint, *args, method='GET'):
        with self.module.app.test_request_context(path,method=method):
            self.assertEqual(request.endpoint,endpoint)
            gate=self.module.mock_auth_gate()
            return gate if gate is not None else getattr(self.module,endpoint)(*args)

    def test_FUT050_01_existing_notifications(self):
        self.conn.execute.return_value.fetchall.return_value=[self.row(78,1),self.row()]
        self.assertEqual(self.dispatch('/notifications','notifications'),'NOTIFICATION HTML')
        self.render.assert_called_once_with('notifications.html',notifications=[self.expected(78,1),self.expected()])
        self.assertEqual(self.queries(),[(SELECT,(3,))])
        self.conn.close.assert_called_once_with()
        self.conn.commit.assert_not_called()

    def test_FUT050_02_empty_notifications(self):
        self.conn.execute.return_value.fetchall.return_value=[]
        self.assertEqual(self.dispatch('/notifications','notifications'),'NOTIFICATION HTML')
        self.render.assert_called_once_with('notifications.html',notifications=[])
        response=self.dispatch('/api/notifications','api_notifications_list')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.get_json(),{'notifications':[]})
        self.assertEqual(self.queries(),[(SELECT,(3,)),(SELECT,(3,))])
        self.assertEqual(self.conn.close.call_count,2)

    def test_FUT050_03_user_specific_json(self):
        self.conn.execute.return_value.fetchall.return_value=[self.row()]
        response=self.dispatch('/api/notifications?user_id=99','api_notifications_list')
        self.assertEqual(response.get_json(),{'notifications':[self.expected(read=False)]})
        self.assertIs(response.get_json()['notifications'][0]['is_read'],False)
        self.assertEqual(self.queries(),[(SELECT,(3,))])
        self.conn.close.assert_called_once_with()
        self.conn.commit.assert_not_called()

    def test_FUT051_01_mark_read(self):
        response=self.dispatch('/notifications/77/read','notification_mark_read',77,method='POST')
        self.assertEqual((response.status_code,response.location),(302,'/notifications'))
        self.assertEqual(self.queries(),[(UPDATE,(77,3))])
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.emit.assert_not_called()

    def test_FUT051_02_unread_count(self):
        self.conn.execute.return_value.fetchone.return_value={'c':'4'}
        self.assertEqual(self.module.count_unread_notifications(3),4)
        self.assertEqual(self.queries(),[(COUNT,(3,))])
        self.conn.close.assert_called_once_with()
        self.assertEqual(self.module.count_unread_notifications(None),0)
        self.db.assert_called_once_with()

    def test_FUT051_03_other_user_protected_record(self):
        records={77:{'user_id':3,'is_read':0},88:{'user_id':99,'is_read':0}}
        def execute(statement,params):
            cursor=MagicMock()
            if ' '.join(statement.split())==UPDATE:
                nid,uid=params
                affected=nid in records and records[nid]['user_id']==uid
                if affected: records[nid]['is_read']=1
                cursor.rowcount=int(affected)
            else:
                self.assertEqual(' '.join(statement.split()),SELECT)
                cursor.fetchall.return_value=[self.row(nid,r['is_read']) for nid,r in records.items() if r['user_id']==params[0]]
            return cursor
        self.conn.execute.side_effect=execute
        response=self.dispatch('/notifications/88/read','notification_mark_read',88,method='POST')
        self.assertEqual((response.status_code,response.location),(302,'/notifications'))
        result=self.dispatch('/api/notifications?user_id=99','api_notifications_list')
        self.assertEqual(result.get_json(),{'notifications':[self.expected(read=False)]})
        self.assertEqual(records,{77:{'user_id':3,'is_read':0},88:{'user_id':99,'is_read':0}})
        self.assertEqual(self.queries(),[(UPDATE,(88,3)),(SELECT,(3,))])
        self.conn.commit.assert_called_once_with()  # Handler commits even if no row matches.
        self.assertEqual(self.conn.close.call_count,2)

    def test_storage_and_socket_emit(self):
        insert, timestamp=MagicMock(),MagicMock()
        insert.lastrowid=77
        timestamp.fetchone.return_value={'created_at':'2026-12-15 02:30:00'}
        self.conn.execute.side_effect=[insert,timestamp]
        self.assertEqual(self.module.create_notification('3','Application approved.','success'),77)
        self.assertEqual(self.queries(),[
            ('INSERT INTO notifications (user_id, title, message, notif_type) VALUES (?, ?, ?, ?)',(3,None,'Application approved.','success')),
            ('SELECT created_at FROM notifications WHERE notification_id = ?',(77,))])
        self.conn.commit.assert_called_once_with()
        self.conn.close.assert_called_once_with()
        self.emit.assert_called_once_with('new_notification',{**self.expected(),'type':'success'},room='user_3')

    def test_socket_room_ownership_and_unauthenticated_routes(self):
        with patch.object(self.module,'join_room') as join:
            with self.module.app.test_request_context('/'):
                request.sid='test-socket'
                self.module._socket_on_join({'user_id':3})
                join.assert_called_once_with('user_3')
                join.reset_mock()
                self.module._socket_on_join({'user_id':99})
                join.assert_not_called()
        self.session.clear()
        for path,endpoint,args,method in [('/notifications','notifications',(),'GET'),
            ('/notifications/77/read','notification_mark_read',(77,),'POST')]:
            with self.subTest(path=path):
                result=self.dispatch(path,endpoint,*args,method=method)
                self.assertEqual((result.status_code,result.location),(302,'/login?next='+path))
        # Direct API validation separately from the global auth gate.
        with self.module.app.test_request_context('/api/notifications'):
            response,status=self.module.api_notifications_list()
            self.assertEqual(status,401)
            self.assertEqual(response.get_json(),{'error':'Unauthorized'})
        self.db.assert_not_called()

    def test_javascript_socket_event_contract(self):
        node=shutil.which('node')
        self.assertIsNotNone(node)
        result=subprocess.run([node,str(Path(__file__).with_name('notifications_socket_harness.js'))],
            text=True,capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('PASS:',result.stdout)
        print(result.stdout.strip())


if __name__=='__main__':
    unittest.main(verbosity=2)
