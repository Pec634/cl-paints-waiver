"""Staff-only widget data is anonymous, read-only and never extends idle expiry."""
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from html import unescape
import re
from urllib.parse import parse_qs, urlsplit
from staff_widgets import select_timing
from event_countdown import timing_payload
import test_staff_portal_integration as fixtures

main = fixtures.main
URL = '/admin/pos/widget-summary'
HEADERS = {'Accept': 'application/json'}
UK = ZoneInfo('Europe/London')
FIELDS = {'state', 'server_ms', 'valid_until_ms', 'start_ms', 'finish_ms', 'event_kind', 'details_available'}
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
        maps = unescape(re.search(r'href="(https://www.google.com/maps/dir/[^"]+)"', page.get_data(as_text=True)).group(1))
        self.assertEqual(parse_qs(urlsplit(maps).query), {'api': ['1'], 'destination': [' '.join(address.split())]})
        self.assertNotIn('PrivateClient', maps)
        self.assertNotIn(b'<iframe', page.data)
        self.assertNotIn(b'<script', page.data)
        self.assertNotEqual(main.app.test_client().get(DETAILS).status_code, 200)
        self.fixture.grants('pos')
        revoked = self.client.get(DETAILS)
        self.assertNotIn(b'12 Test Street', revoked.data)
        self.assertNotIn(b'www.google.com/maps', revoked.data)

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
        self.assertIn(b'Open Google Maps directions', page.data)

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
