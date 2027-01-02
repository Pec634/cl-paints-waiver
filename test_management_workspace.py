import unittest
from datetime import datetime, date, timedelta, time, timezone
from zoneinfo import ZoneInfo
from unittest.mock import patch
import test_loyalty as fixtures
from staff_timesheets import digest
from event_countdown import event_start

main=fixtures.main


class ManagementWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.LoyaltyTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.admin=self.fixture.admin
        self.today=datetime.now(ZoneInfo('Europe/London')).date()
        self.tomorrow=self.today+timedelta(days=1)
        self.account=self.fixture.account

    def staff_client(self, grants):
        import json
        staff=main.pos_staff_models[0](username='workspace-test',name='Workspace Staff',role='cashier',
                                      password_hash='unused',permissions_json=json.dumps(grants))
        main.db.session.add(staff);main.db.session.commit()
        client=main.app.test_client()
        now=datetime.now(timezone.utc).timestamp()
        with client.session_transaction() as state:
            state.update(pos_staff_id=staff.id,pos_signed_in_at=now,pos_last_activity=now,client_csrf='staff-token')
        return client

    def test_timeline_links_only_owned_waivers_sales_and_nonsecurity_email(self):
        own=self.fixture.waiver
        other=self.fixture.make_waiver('other@example.test','OTHER-WAIVER')
        other.responsible_account_id=None
        # An explicit account association must win over a matching email.
        unrelated=main.ClientAccount(email='unrelated@example.test',first_name='Private',last_name='Other')
        main.db.session.add(unrelated); main.db.session.flush()
        other.responsible_account_id=unrelated.id
        other.responsible_email=self.account.email
        own.event_name='Own public event'
        own.responsible_account_id=self.account.id
        booking=self.fixture.fixture.booking(self.account.email,status='Accepted')
        main.db.session.add_all([
            main.PosSale(reference='OWN-TILL',waiver_id=own.id,status='Paid',method='Cash',items_json='[]',amount=5),
            # Same booking as organiser does not establish guest ownership.
            main.PosSale(reference='OTHER-TILL',waiver_id=other.id,booking_id=booking.id,status='Paid',method='Cash',items_json='[]',amount=99),
            main.OutgoingEmail(recipient=self.account.email.upper(),sender='info@example.test',subject='Booking reminder demo',
                body_text='PRIVATE EMAIL BODY',kind='booking',trigger='automatic',status='accepted'),
            main.OutgoingEmail(recipient=self.account.email,sender='info@example.test',subject='Your sign-in code',
                body_text='123456',kind='security',trigger='automatic',status='accepted'),
            main.OutgoingEmail(recipient='other@example.test',sender='info@example.test',subject='Other private email',
                body_text='PRIVATE OTHER',kind='booking',trigger='automatic',status='accepted'),
        ]);main.db.session.commit()
        url=f'/admin/clients/{self.account.id}/timeline'
        page=self.admin.get(url)
        self.assertEqual(page.status_code,200)
        for token in (b'Own public event',b'OWN-TILL',b'Booking reminder demo',b'Waiver signed'):
            self.assertIn(token,page.data)
        for token in (b'OTHER-TILL',b'Other private email',b'123456',b'PRIVATE EMAIL BODY',other.public_reference.encode()):
            self.assertNotIn(token,page.data)
        selected=self.admin.get(url+'?kind=till&q=OWN-TILL')
        self.assertIn(b'OWN-TILL',selected.data);self.assertNotIn(b'Own public event',selected.data)
        self.assertIn('no-store',page.headers.get('Cache-Control'))
        staff=self.staff_client(['clients'])
        restricted=staff.get(url)
        self.assertEqual(restricted.status_code,200)
        for token in (b'OWN-TILL',b'Booking reminder demo',b'Own public event'):
            self.assertNotIn(token,restricted.data)
        self.assertEqual(staff.get(url+'?kind=till').status_code,400)

    def test_staff_readiness_and_finances_show_only_when_permitted(self):
        event=main.Event(name='Sample next event',event_date=self.tomorrow,start_time=time(14),finish_time=time(16),
            event_address='Sample venue',status='Open')
        other=main.Event(name='Other same day event',event_date=self.tomorrow,start_time=time(11),status='Open')
        staff=main.staff_time_models[0](name='Alex Assigned',token_digest=digest('sample-assignment'))
        main.db.session.add_all([event,other,staff]);main.db.session.flush()
        assignment=main.staff_time_models[1](staff_id=staff.id,event_key=f'e:{event.id}',event_name=event.name,
            event_date=event.event_date,venue=event.event_address,planned_start=time(13),planned_finish=time(16))
        rule=main.staff_check_models[0](title='Equipment check',subject='Ready?',message='Check kit',
            tasks=['Test tablet'],amount=1,unit='days')
        main.db.session.add_all([assignment,rule]);main.db.session.flush()
        run=main.staff_check_models[1](rule_id=rule.id,revision=rule.revision,assignment_id=assignment.id,
            starts_at=event_start(self.tomorrow,'14:00').replace(tzinfo=None),due_at=datetime.utcnow()-timedelta(hours=1),
            status='Accepted',tasks=[],response='Issue')
        main.db.session.add(run);main.db.session.commit()
        path=f'/admin/event-day?date={self.tomorrow.isoformat()}&focus=e:{event.id}'
        page=self.admin.get(path)
        self.assertEqual(page.status_code,200)
        self.assertIn(b'Alex Assigned',page.data);self.assertIn(b'Issue reported',page.data)
        self.assertIn(b'Net till takings',page.data)
        self.assertIn(b'data-workspace-start=',page.data)
        self.assertNotIn(b'Other same day event',page.data)
        self.assertIn(b'Copy waiver link',page.data)
        self.assertIn(b'Staff check issue',self.admin.get('/admin/dashboard').data)
        limited=self.staff_client(['event_day'])
        page=limited.get(path)
        self.assertEqual(page.status_code,200)
        self.assertNotIn(b'Alex Assigned',page.data)
        self.assertNotIn(b'Issue reported',page.data)
        self.assertNotIn(b'Net till takings',page.data)
        self.assertIn(b'data-workspace-start=',page.data)
        # On a date change a stale assignment must not be considered current.
        assignment.event_date=self.today;main.db.session.commit()
        page=self.admin.get(path)
        self.assertNotIn(b'Alex Assigned',page.data)

    def test_document_dates_are_owner_only_and_due_actions_use_approved_dates(self):
        page=self.admin.get('/admin/dashboard')
        self.assertNotIn(b'No document dates added yet',page.data)
        self.assertIn(b'/admin/safety/document-reviews',page.data)
        editor=self.admin.get('/admin/safety/document-reviews')
        self.assertEqual(editor.status_code,200)
        self.assertIn(b'No document dates added yet',editor.data)
        get=main.app.extensions['document_review_snapshot']
        old=get()
        self.assertEqual(old['items'],[])
        with self.admin.session_transaction() as state: csrf=state['client_csrf']
        url='/admin/dashboard/document-reviews'
        data=dict(action='save',title='Risk assessment demo',due=(self.today+timedelta(days=5)).isoformat(),version=old['version'],csrf_token=csrf)
        self.assertEqual(self.admin.post(url,data={**data,'csrf_token':'bad'}).status_code,400)
        staff=self.staff_client(['event_day'])
        self.assertEqual(staff.post(url,data={**data,'csrf_token':'staff-token'}).status_code,403)
        self.assertEqual(staff.get('/admin/safety/document-reviews').status_code,403)
        self.assertEqual(self.admin.post(url,data=data).status_code,302)
        saved=get()
        self.assertEqual(saved['items'][0]['title'],'Risk assessment demo')
        self.assertIn(b'Document review due',self.admin.get('/admin/dashboard').data)
        # A stale version cannot overwrite the list.
        self.admin.post(url,data={**data,'title':'Unrelated stale edit'})
        self.assertEqual(len(get()['items']),1)
        self.admin.post(url,data=dict(action='remove',id=saved['items'][0]['id'],version=saved['version'],csrf_token=csrf))
        self.assertEqual(get()['items'],[])
