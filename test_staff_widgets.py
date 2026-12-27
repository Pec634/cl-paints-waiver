"""Staff-only widget data is anonymous, read-only and never extends idle expiry."""
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from staff_widgets import select_timing
from event_countdown import timing_payload
import test_staff_portal_integration as fixtures

main = fixtures.main
URL = '/admin/pos/widget-summary'
HEADERS = {'Accept': 'application/json'}
UK = ZoneInfo('Europe/London')
FIELDS = {'state', 'server_ms', 'valid_until_ms', 'start_ms', 'finish_ms'}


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
