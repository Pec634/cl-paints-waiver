"""Staff-only widget data is anonymous, read-only and never extends idle expiry."""
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from html import unescape
import re
import os
import json
from unittest.mock import patch
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit
from staff_widgets import select_timing
from event_countdown import timing_payload
import test_staff_portal_integration as fixtures

main = fixtures.main
URL = '/admin/pos/widget-summary'
HEADERS = {'Accept': 'application/json'}
UK = ZoneInfo('Europe/London')
FIELDS = {'state', 'server_ms', 'valid_until_ms', 'start_ms', 'finish_ms', 'event_kind', 'details_available', 'checklists_completed', 'checklists_outstanding','checklist_attention','upcoming_starts'}
DETAILS = '/admin/pos/widget-event-details'


class StaffWidgetsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.StaffPortalIntegrationTest()
        self.fixture.setUp()
        self.client = self.fixture.client

    def tearDown(self):
        self.fixture.tearDown()

    def test_signed_out_and_missing_pos_grant(self):
        self.assertEqual(self.client.get(URL, headers=HEADERS).status_code, 401)
        self.fixture.grants('bookings')
        self.assertEqual(self.client.get(URL, headers=HEADERS).status_code, 403)

    def test_future_events_require_existing_grant_no_names_or_ids(self):
        now = datetime.now(UK)
        future = now.date() + timedelta(days=1)
        main.db.session.add(main.Event(name='Private name never included', event_date=future,
            start_time=datetime.strptime('12:00', '%H:%M').time(),
            finish_time=datetime.strptime('15:00', '%H:%M').time(), status='Closed'))
        main.db.session.commit()
        self.fixture.grants('pos')
        self.assertEqual(self.client.get(URL, headers=HEADERS).json['state'], 'none')
        self.fixture.grants('pos', 'events')
        with self.client.session_transaction() as state:
            previous = state['pos_last_activity']
            signed_in = state['pos_signed_in_at']
        response = self.client.get(URL, headers=HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertEqual(set(response.json), FIELDS)
        self.assertEqual(response.json['state'], 'event')
        self.assertEqual(response.json['start_ms'], int(datetime.combine(future,
            datetime.strptime('12:00','%H:%M').time(), UK).timestamp()*1000))
        self.assertNotIn(b'Private name', response.data)
        self.assertLessEqual(response.json['valid_until_ms'], int(min(previous+1800, signed_in+28800)*1000))
        with self.client.session_transaction() as state:
            self.assertEqual(state['pos_last_activity'], previous)
            self.assertNotIn('admin_authenticated', state)
        self.assertIn(self.client.post(URL, headers=HEADERS).status_code, (403,405))

    def test_private_booking_directions_stay_in_authenticated_portal(self):
        future = datetime.now(UK).date() + timedelta(days=1)
        address = '12 Test Street, Unit 2 & Annex #5\nDoncaster, DN1 1AA'
        self.fixture.f.booking('synthetic@example.test', status='Accepted', event_date=future,
            event_address=address, start_time='12:00', finish_time='15:00',
            first_name='PrivateClient', last_name='NeverInWidget')
        self.fixture.grants('pos', 'bookings')
        summary = self.client.get(URL, headers=HEADERS)
        self.assertEqual(set(summary.json), FIELDS)
        self.assertTrue(summary.json['details_available'])
        self.assertEqual(summary.json['event_kind'], 'private_booking')
        self.assertNotIn(b'12 Test Street', summary.data)
        self.assertNotIn(b'PrivateClient', summary.data)
        page = self.client.get(DETAILS)
        self.assertEqual(page.status_code, 200)
        self.assertIn('no-store', page.headers['Cache-Control'])
        self.assertEqual(page.headers['Referrer-Policy'], 'no-referrer')
        self.assertIn(b'12 Test Street', page.data)
        self.assertIn(b'12:00', page.data)
        self.assertNotIn(b'PrivateClient', page.data)
        links = [unescape(url) for url in re.findall(r'href="(https://www.google.com/maps/dir/[^"]+)"', page.get_data(as_text=True))]
        expected = {'api': ['1'], 'destination': [' '.join(address.split())]}
        self.assertEqual([parse_qs(urlsplit(link).query) for link in links], [dict(expected, dir_action=['navigate']), expected])
        self.assertNotIn('PrivateClient', ''.join(links))
        self.assertNotIn(b'<iframe', page.data)
        self.assertNotIn(b'<script', page.data)
        self.assertNotEqual(main.app.test_client().get(DETAILS).status_code, 200)
        self.fixture.grants('pos')
        revoked = self.client.get(DETAILS)
        self.assertNotIn(b'12 Test Street', revoked.data)
        self.assertNotIn(b'www.google.com/maps', revoked.data)

    def test_party_checklist_counts_and_permission(self):
        future = datetime.now(UK).date() + timedelta(days=1)
        booking = self.fixture.f.booking('test@example.test', status='Accepted', event_date=future,
            event_address='Private test address', start_time='12:00', finish_time='15:00')
        revision=sha256(b'One\nTwo').hexdigest()
        pack = main.BookingPreparationPack(booking_id=booking.id, published=True, insurance_filename='', insurance=b'',
            include_checklist=True, checklist='One\nTwo', checklist_progress=json.dumps({'revision': revision, 'completed': [0]}))
        main.db.session.add(pack); main.db.session.commit()
        self.fixture.grants('pos', 'bookings')
        summary = self.client.get(URL, headers=HEADERS)
        self.assertEqual((summary.json['checklists_completed'], summary.json['checklists_outstanding']), (0, 1))
        self.assertNotIn(b'Private test address', summary.data)
        page = self.client.get(DETAILS)
        self.assertIn(b'1 of 2 party checklist items completed', page.data)
        self.assertIn(b'Open party checklist', page.data)
        pack.checklist_progress=json.dumps({'revision': revision,'completed':[0,1]})
        main.db.session.commit()
        summary=self.client.get(URL,headers=HEADERS)
        self.assertEqual((summary.json['checklists_completed'], summary.json['checklists_outstanding']), (1, 0))
        self.fixture.grants('pos')
        summary=self.client.get(URL,headers=HEADERS)
        self.assertIsNone(summary.json['checklists_completed'])
        self.assertIsNone(summary.json['checklists_outstanding'])

    def test_multi_day_party_progress_not_counted_for_one_event(self):
        future=datetime.now(UK).date()+timedelta(days=1)
        days=[dict(date=(future+timedelta(days=i)).isoformat(),start_time='12:00',finish_time='15:00',
                   event_type='Birthday',event_address='Test address',publicity_type='Private') for i in (0,1)]
        booking=self.fixture.f.booking('test@example.test',status='Accepted',event_date=future,
            single_date=False,event_schedule=json.dumps({'events':days}))
        pack=main.BookingPreparationPack(booking_id=booking.id,published=True,insurance_filename='',insurance=b'',
            include_checklist=True,checklist='One',checklist_progress=json.dumps({'revision':sha256(b'One').hexdigest(),'completed':[0]}))
        main.db.session.add(pack);main.db.session.commit()
        self.fixture.grants('pos','bookings')
        summary=self.client.get(URL,headers=HEADERS)
        self.assertIsNone(summary.json['checklists_completed'])
        self.assertIsNone(summary.json['checklists_outstanding'])
        self.assertIn(b'Booking-wide progress, not included',self.client.get(DETAILS).data)

    def test_only_current_staff_run_completion_is_counted_by_owner(self):
        from staff_timesheets import digest
        Staff, Assignment, _, _ = main.staff_time_models
        Rule, Run, _ = main.staff_check_models
        future = datetime.now(UK).date()+timedelta(days=1)
        event=main.Event(name='Staff sample',event_date=future,start_time=datetime.strptime('12:00','%H:%M').time(),
            finish_time=datetime.strptime('15:00','%H:%M').time(),event_address='Test venue',status='Open')
        person=Staff(name='Do not expose this name',token_digest=digest('widget-readiness-test'),alert_email='staff@example.test')
        main.db.session.add_all([event,person]); main.db.session.flush()
        assignment=Assignment(staff_id=person.id,event_key=f'e:{event.id}',event_name=event.name,
            event_date=future,venue=event.event_address)
        main.db.session.add(assignment);main.db.session.flush()
        start=datetime.combine(future,event.start_time,UK).astimezone(timezone.utc).replace(tzinfo=None)
        for title,response,completed,offset in [('Done','Ready',['0'],0),('Pending',None,None,0),
            ('Unproven','Ready',[],0),('Stale','Ready',['0'],1)]:
            rule=Rule(title=title,subject='Test',message='Test',tasks=['Example task'],amount=1,unit='days',revision=1)
            main.db.session.add(rule);main.db.session.flush()
            main.db.session.add(Run(rule_id=rule.id,revision=1,assignment_id=assignment.id,
                starts_at=start+timedelta(hours=offset),due_at=start-timedelta(days=1),
                status='Accepted',tasks=[{'text':'Example task'}],response=response,
                response_at=start-timedelta(days=1) if response else None,completed=completed))
        main.db.session.commit()
        admin=main.app.test_client()
        with admin.session_transaction() as state:
            state.update(admin_authenticated=True,admin_last_activity=datetime.now(timezone.utc).timestamp())
        summary=admin.get(URL,headers=HEADERS)
        self.assertEqual((summary.json['checklists_completed'],summary.json['checklists_outstanding']),(1,1))
        self.assertNotIn(b'Do not expose',summary.data)
        self.assertIn(b'1 response(s) lack completion evidence',admin.get(DETAILS).data)
        self.fixture.grants('pos','events')
        restricted=self.client.get(URL,headers=HEADERS)
        self.assertIsNone(restricted.json['checklists_completed'])
        self.assertIsNone(restricted.json['checklists_outstanding'])

    def test_optional_embed_only_in_browser_never_autoload(self):
        future = datetime.now(UK).date()+timedelta(days=1)
        self.fixture.f.booking('test@example.test',status='Accepted',event_date=future,
            event_address='Test address',start_time='12:00',finish_time='15:00')
        self.fixture.grants('pos','bookings')
        with patch.dict(os.environ, {'GOOGLE_MAPS_EMBED_KEY':'fake-embed-key','GOOGLE_MAPS_API_KEY':'different-places-key'}):
            page = self.client.get(DETAILS)
            self.assertIn(b'data-maps-key="fake-embed-key"',page.data)
            self.assertNotIn(b'<iframe',page.data)
            self.assertNotIn(b'different-places-key',page.data)
            self.assertIn('frame-src https://www.google.com',page.headers['Content-Security-Policy'])
            native = self.client.get(DETAILS,headers={'User-Agent':'CLPaintsPOSAndroid/0.3.5'})
            self.assertNotIn(b'fake-embed-key',native.data)
            self.assertIn(b'Start live navigation',native.data)
            self.assertNotIn(b'<iframe',native.data)
        with patch.dict(os.environ, {'GOOGLE_MAPS_EMBED_KEY':'same-key','GOOGLE_MAPS_API_KEY':'same-key'}):
            self.assertNotIn(b'data-maps-key',self.client.get(DETAILS).data)

    def test_selected_public_event_requires_public_event_permission(self):
        today = datetime.now(UK).date()
        event = main.Event(name='Test public venue label', event_date=today, status='Open',
            event_address='Example Hall & Centre, Test Town', start_time=datetime.strptime('08:00','%H:%M').time(),
            finish_time=datetime.strptime('09:00','%H:%M').time())
        main.db.session.add(event); main.db.session.commit()
        self.fixture.grants('pos')
        with self.client.session_transaction() as state:
            state['pos_till_event'] = dict(day=today.isoformat(), id=str(event.id), manual=True)
        summary = self.client.get(URL, headers=HEADERS)
        self.assertFalse(summary.json['details_available'])
        self.assertNotIn(b'Example Hall', summary.data)
        denied = self.client.get(DETAILS)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn(b'Example Hall', denied.data)
        self.fixture.grants('pos', 'events')
        with self.client.session_transaction() as state:
            state['pos_till_event'] = dict(day=today.isoformat(), id=str(event.id), manual=True)
        summary = self.client.get(URL, headers=HEADERS)
        self.assertTrue(summary.json['details_available'])
        self.assertEqual(summary.json['event_kind'], 'public_event')
        self.assertNotIn(b'Example Hall', summary.data)
        self.assertNotIn(b'Test public venue label', summary.data)
        page = self.client.get(DETAILS)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Example Hall &amp; Centre', page.data)
        self.assertIn(b'Start live navigation', page.data)

    def test_missing_address_and_ambiguous_events_never_generate_map_link(self):
        tomorrow = datetime.now(UK).date() + timedelta(days=1)
        self.fixture.f.booking('a@example.test', status='Accepted', event_date=tomorrow,
            event_address='', start_time='12:00', finish_time='15:00')
        self.fixture.grants('pos', 'bookings')
        page = self.client.get(DETAILS)
        self.assertIn(b'Venue address not recorded', page.data)
        self.assertNotIn(b'www.google.com/maps', page.data)
        self.fixture.f.booking('b@example.test', status='Accepted', event_date=tomorrow,
            event_address='Should not be shown', start_time='12:00', finish_time='15:00')
        response = self.client.get(URL, headers=HEADERS)
        self.assertEqual(response.json['state'], 'choose')
        self.assertFalse(response.json['details_available'])
        page = self.client.get(DETAILS)
        self.assertIn(b'Choose an event in the till', page.data)
        self.assertNotIn(b'Should not be shown', page.data)
        self.assertNotIn(b'www.google.com/maps', page.data)

    def test_expiry_and_permission_revocation_close_widget(self):
        self.fixture.grants('pos')
        self.assertEqual(self.client.get(URL, headers=HEADERS).status_code, 200)
        with self.client.session_transaction() as state:
            state['pos_last_activity'] -= 1801
        self.assertEqual(self.client.get(URL, headers=HEADERS).status_code, 401)
        self.fixture.grants('pos')
        self.fixture.person.enabled = False
        main.db.session.commit()
        self.assertEqual(self.client.get(URL, headers=HEADERS).status_code, 401)

    def test_owner_widget_does_not_extend_session(self):
        admin = main.app.test_client()
        previous = datetime.now(timezone.utc).timestamp() - 1500
        with admin.session_transaction() as state:
            state.update(admin_authenticated=True, admin_last_activity=previous)
        response = admin.get(URL, headers=HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json), FIELDS)
        self.assertLessEqual(response.json['valid_until_ms'], int((previous+1800)*1000))
        with admin.session_transaction() as state:
            self.assertEqual(state['admin_last_activity'], previous)


class TimingSelectionTest(unittest.TestCase):
    def test_selected_event_and_ambiguous_events(self):
        day = '2026-12-27'
        now = datetime(2026, 12, 27, 13, tzinfo=timezone.utc)
        first = timing_payload(day, '12:00', '13:30')
        second = timing_payload(day, '12:30', '15:00')
        catalog = dict(trading={'a': first, 'b': second}, bookings=[])
        self.assertEqual(select_timing(catalog, {}, [], now), ('choose', None))
        self.assertEqual(select_timing(catalog, dict(day=day,id='a'), [], now)[1][1].hour, 13)
        extended = timing_payload(day, '12:00', '14:00', 30)
        catalog['trading']['a'] = extended
        self.assertEqual(select_timing(catalog, dict(day=day,id='a'), [], now)[1][1].hour, 14)

    def test_earliest_future_and_bad_timestamps(self):
        now = datetime(2026, 12, 27, 13, tzinfo=timezone.utc)
        catalog = dict(trading={}, bookings=[dict(start='garbage')])
        future = [timing_payload('2026-12-29', '10:00', '14:00'),
                  timing_payload('2026-12-28', '12:00', '15:00')]
        state, timing = select_timing(catalog, {}, future, now)
        self.assertEqual((state,timing[0].day), ('event',28))


if __name__ == '__main__':
    unittest.main()
