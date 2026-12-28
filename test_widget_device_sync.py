import hashlib
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import test_staff_portal_integration as fixtures
main=fixtures.main
HEADERS={'Accept':'application/json'}
PREPARE='/admin/pos/widget-device/prepare'
AUTH='/admin/pos/widget-device/authorise'
SUMMARY='/widget-device/summary'
REVOKE='/widget-device/revoke'
IDENTITY='/admin/pos/widget-device/identity'

class DeviceSyncTest(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.StaffPortalIntegrationTest();self.f.setUp()
        self.client=self.f.client
        self.background=main.app.test_client()
    def tearDown(self):self.f.tearDown()
    def issue(self,client=None,old=None):
        client=client or self.client
        csrf=client.get(PREPARE,headers=HEADERS).json['csrf']
        headers=dict(HEADERS,**{'X-Widget-CSRF':csrf})
        if old:headers['Authorization']='Bearer '+old
        response=client.post(AUTH,json={},headers=headers)
        self.assertEqual(response.status_code,200)
        self.assertEqual(client.post(AUTH,json={},headers=headers).status_code,409)
        return response.json['token']
    def test_explicit_opt_in_and_hash_only_scoped_after_logout(self):
        self.assertNotEqual(self.client.get(PREPARE,headers=HEADERS).status_code,200)
        self.f.grants('pos')
        self.assertEqual(self.client.get(PREPARE,headers=HEADERS).status_code,403)
        self.f.grants('pos','bookings')
        self.assertEqual(self.client.post(AUTH,json={},headers=HEADERS).status_code,403)
        future=datetime.now(ZoneInfo('Europe/London')).date()+timedelta(days=1)
        self.f.f.booking('x@example.test',status='Accepted',event_date=future,event_address='Private address',start_time='12:00',finish_time='15:00')
        with self.client.session_transaction() as state:before=state['pos_last_activity']
        token=self.issue()
        row=main.StaffWidgetDevice.query.one()
        self.assertEqual(row.token_hash,hashlib.sha256(token.encode()).hexdigest())
        self.assertNotEqual(row.token_hash,token)
        with self.client.session_transaction() as state:self.assertEqual(state['pos_last_activity'],before)
        self.client.get('/admin/pos/staff/logout')
        h=dict(HEADERS,Authorization='Bearer '+token)
        response=self.background.get(SUMMARY,headers=h)
        self.assertEqual(response.status_code,200)
        self.assertEqual(len(response.json['upcoming_starts']),1)
        self.assertNotIn(b'Private address',response.data)
        self.assertNotIn('Set-Cookie',response.headers)
        self.assertNotEqual(self.background.get('/admin/pos/widget-event-details',headers=h).status_code,200)
        self.assertEqual(self.background.get(SUMMARY+'?token='+token,headers=HEADERS).status_code,401)
        self.assertEqual(self.background.post(REVOKE,headers=h).status_code,200)
        self.assertEqual(self.background.get(SUMMARY,headers=h).status_code,401)
    def test_permission_revocation_rotation_identity_and_expiry(self):
        self.f.grants('pos','events')
        token=self.issue();h=dict(HEADERS,Authorization='Bearer '+token)
        self.assertEqual(self.client.get(IDENTITY,headers=h).status_code,200)
        rotated=self.issue(old=token)
        self.assertEqual(self.background.get(SUMMARY,headers=h).status_code,401)
        h=dict(HEADERS,Authorization='Bearer '+rotated)
        self.f.grants('pos')
        self.assertEqual(self.background.get(SUMMARY,headers=h).status_code,401)
        self.f.grants('pos','events')
        self.assertEqual(self.background.get(SUMMARY,headers=h).status_code,401)
        fresh=self.issue();h=dict(HEADERS,Authorization='Bearer '+fresh)
        owner=main.app.test_client()
        with owner.session_transaction() as state:state.update(admin_authenticated=True,admin_last_activity=datetime.now().timestamp())
        self.assertEqual(owner.get(IDENTITY,headers=h).status_code,409)
        self.assertEqual(self.background.get(SUMMARY,headers=h).status_code,401)
        exp=self.issue();h=dict(HEADERS,Authorization='Bearer '+exp)
        row=main.StaffWidgetDevice.query.filter_by(token_hash=hashlib.sha256(exp.encode()).hexdigest()).one()
        row.expires_at=datetime.utcnow()-timedelta(seconds=1);main.db.session.commit()
        self.assertEqual(self.background.get(SUMMARY,headers=h).status_code,401)
    def test_owner_management_and_staff_disabled(self):
        self.f.grants('pos','events')
        token=self.issue();h=dict(HEADERS,Authorization='Bearer '+token)
        owner=main.app.test_client()
        with owner.session_transaction() as state:state.update(admin_authenticated=True,admin_last_activity=datetime.now().timestamp())
        page=owner.get('/admin/pos/widget-devices')
        self.assertIn(b'Revoke device',page.data)
        row=main.StaffWidgetDevice.query.one()
        self.assertEqual(owner.post('/admin/pos/widget-devices',data={'device_id':row.id}).status_code,403)
        with owner.session_transaction() as state:csrf=state['widget_device_csrf']
        response=owner.post('/admin/pos/widget-devices',data={'device_id':row.id,'csrf':csrf})
        self.assertEqual(response.status_code,302)
        self.assertEqual(self.background.get(SUMMARY,headers=h).status_code,401)
        token=self.issue();h=dict(HEADERS,Authorization='Bearer '+token)
        self.f.person.enabled=False;main.db.session.commit()
        self.assertEqual(self.background.get(SUMMARY,headers=h).status_code,401)
