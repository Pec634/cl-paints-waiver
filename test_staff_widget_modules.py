import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import test_staff_portal_integration as fixtures
main=fixtures.main
URL='/admin/pos/widget-workspace/'
UK=ZoneInfo('Europe/London')
HEADERS={'Accept':'application/json'}

class StaffModuleTest(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.StaffPortalIntegrationTest();self.fixture.setUp()
        self.client=self.fixture.client
    def tearDown(self):self.fixture.tearDown()
    def test_upcoming_three_only_authorized_and_anonymous_launcher(self):
        future=datetime.now(UK).date()+timedelta(days=1)
        for n in range(4):
            self.fixture.f.booking('test@example.test',status='Accepted',event_date=future+timedelta(days=n),
                 event_address=f'Private sample address {n}',start_time='12:00',finish_time='15:00')
        self.assertNotEqual(self.client.get(URL+'upcoming').status_code,200)
        self.fixture.grants('pos')
        response=self.client.get(URL+'upcoming')
        self.assertNotIn(b'Private sample address',response.data)
        self.assertEqual(self.client.get('/admin/pos/widget-summary',headers=HEADERS).json['upcoming_starts'],[])
        self.fixture.grants('pos','bookings')
        response=self.client.get(URL+'upcoming')
        self.assertIn(b'Private sample address 0',response.data)
        self.assertIn(b'Private sample address 2',response.data)
        self.assertNotIn(b'Private sample address 3',response.data)
        summary=self.client.get('/admin/pos/widget-summary',headers=HEADERS)
        self.assertEqual(len(summary.json['upcoming_starts']),3)
        self.assertNotIn(b'Private sample address',summary.data)
        self.assertIn('no-store',response.headers['Cache-Control'])
    def test_event_performance_is_real_ledger_and_never_on_launcher(self):
        from datetime import time
        today=datetime.now(UK).date()
        event=main.Event(name='Synthetic event name',event_date=today,start_time=time(12),finish_time=time(15),status='Open')
        main.db.session.add(event);main.db.session.commit()
        self.fixture.grants('pos','pos_manager','reports','events')
        with self.client.session_transaction() as state:
            state['pos_till_event']={'day':today.isoformat(),'id':str(event.id)}
        page=self.client.get(URL+'performance')
        self.assertEqual(page.status_code,200)
        self.assertIn(b'Synthetic event name',page.data)
        self.assertIn(b'Net takings',page.data)
        summary=self.client.get('/admin/pos/widget-summary',headers=HEADERS)
        self.assertNotIn(b'Synthetic event name',summary.data)
        self.assertNotIn(b'cash_net',summary.data)
        self.fixture.grants('pos','events','reports')
        self.assertEqual(self.client.get(URL+'performance').status_code,403)

    def test_modules_use_existing_grants_and_clock_identity(self):
        self.fixture.grants('pos')
        self.assertEqual(self.client.get(URL+'performance').status_code,403)
        self.assertIn(b'personal staff clocking link',self.client.get(URL+'rota').data)
        self.assertNotIn(b'View authorised staff rota',self.client.get(URL+'rota').data)
        self.assertNotIn(b'Activity, event changes and notifications',self.client.get(URL+'alerts').data)
        self.fixture.grants('pos','pos_manager')
        self.assertEqual(self.client.get(URL+'performance').status_code,403)
        self.fixture.grants('pos','pos_manager','reports','rota','notifications')
        self.assertEqual(self.client.get(URL+'performance').status_code,200)
        self.assertIn(b'View authorised staff rota',self.client.get(URL+'rota').data)
        self.assertIn(b'Activity, event changes and notifications',self.client.get(URL+'alerts').data)
        self.assertEqual(self.client.get(URL+'readiness').location,'/admin/pos/widget-event-details')
        self.assertIn(b'Live ETA and departure suggestions are not calculated',self.client.get(URL+'travel').data)
        self.assertEqual(self.client.get(URL+'https:bad').status_code,404)
