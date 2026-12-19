import json
import re
import unittest
from datetime import datetime
from unittest.mock import patch

import test_business_tools as fixtures
from test_admin_polish_browser import BrowserChecks, EDGE


main = fixtures.main


class BookingDraftTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BusinessToolsTest()
        self.fixture.setUp()
        self.client = self.fixture.client
        self.admin = self.fixture.admin
        page = self.client.get('/booking')
        self.key = re.search(rb'name="draft_key" value="([^"]+)"', page.data)[1].decode()
        self.csrf = self.fixture.fixture.fixture.csrf()
        self.save_path = '/client/booking-drafts/save'
        self.resume_path = f'/booking?resume={self.key}'
        self.day = dict(date='2099-04-18', start_time='10:00', finish_time='12:00', event_address='Draft venue',
            event_type='Birthday', theme='N/A', pitch_fee_required='no', publicity_type='Private',
            location_type='Indoors', charge_type='Client')

    def tearDown(self):
        self.fixture.tearDown()

    def save(self, version=0, key=None, days=None, **fields):
        return self.client.post(self.save_path, headers={'X-CSRF-Token': self.csrf}, json=dict(
            key=key or self.key, version=version, fields=fields,
            schedule=dict(events=days if days is not None else [self.day], same_details=False)))

    def test_draft_is_private_counted_and_visible_only_on_admin_calendar(self):
        count = main.Booking.query.count()
        response = self.save(first_name='Editable draft name', signature='Signature must not persist', booking_source='other', booking_source_detail='  Local summer programme  ')
        self.assertEqual(response.json['version'], 1)
        self.assertEqual(main.Booking.query.count(), count)
        self.assertIn(b'Resume booking', self.client.get('/client/').data)
        self.assertIn(b'Last saved', self.client.get('/client/bookings').data)
        account_fixture = self.fixture.fixture.fixture
        second_device = main.app.test_client()
        with second_device.session_transaction() as state:
            state['client_id'] = self.fixture.fixture.account.id
            state['client_signed_in'] = datetime.now().timestamp()
        page = second_device.get(self.resume_path)
        self.assertIn('no-store', page.headers['Cache-Control'])
        self.assertIn(b'Editable draft name', page.data)
        self.assertIn(b'Draft venue', page.data)
        self.assertIn(b'<option value="other" selected>Other</option>', page.data)
        self.assertIn(b'value="Local summer programme"', page.data)
        self.assertNotIn(b'id="bookingSourceOther" hidden', page.data)
        self.assertNotIn(b'Signature must not persist', page.data)

        other = main.app.test_client()
        code = account_fixture.request_code(client=other, email='other-draft@example.com')
        self.assertEqual(account_fixture.verify(code, client=other).status_code, 302)
        self.assertEqual(other.get(self.resume_path).status_code, 404)
        self.assertEqual(other.get(f'/admin/calendar/booking-drafts/{self.key}').status_code, 302)
        dashboard = self.admin.get('/admin/dashboard')
        self.assertIn(b'Saved booking drafts</span><strong>1</strong>', dashboard.data)
        self.assertLess(dashboard.data.index(b'Saved booking drafts'), dashboard.data.index(b'Bookings awaiting review'))
        calendar = self.admin.get('/admin/calendar?month=2099-04&fragment=month')
        self.assertIn(b'calendar-event--draft', calendar.data)
        self.assertIn(f'/admin/calendar/booking-drafts/{self.key}'.encode(), calendar.data)
        summary = self.admin.get(f'/admin/calendar/booking-drafts/{self.key}')
        self.assertIn(b'Draft venue', summary.data)
        self.assertNotIn(b'Editable draft name', summary.data)
        availability = self.client.post('/api/bookings/availability-check', json=self.day)
        self.assertTrue(availability.json['available'])

    def test_source_dropdown_is_optional_before_liability_and_invalid_values_are_ignored(self):
        from booking_drafts import draft_content
        from booking_sources import booking_source
        guest = main.app.test_client().get('/booking')
        self.assertEqual(guest.status_code, 200)
        self.assertLess(guest.data.index(b'How did you hear about CL Paints?'),
                        guest.data.index(b'Read the liability statement'))
        self.assertNotIn(b'required', re.search(rb'<select name="booking_source"[^>]*>', guest.data)[0])
        self.assertIn(b'<option value="">Choose an option</option>', guest.data)
        self.assertEqual(booking_source(''), '')
        self.assertEqual(booking_source('unknown channel'), '')
        self.assertIn(b'id="bookingSourceOther" hidden', guest.data)
        self.assertNotIn('booking_source_detail', draft_content(
            {'fields': {'booking_source': 'facebook', 'booking_source_detail': 'Should not be saved'},
             'schedule': {'events': []}})['fields'])
        from booking_sources import booking_source_detail
        self.assertEqual(booking_source_detail('other', 'x' * 150), 'x' * 120)
        self.assertEqual(draft_content({'fields': {'booking_source': 'unknown channel'},
                                        'schedule': {'events': []}})['fields']['booking_source'], '')

    def test_submission_replaces_draft_and_a_stale_save_cannot_restore_it(self):
        self.assertEqual(self.save().status_code, 200)
        self.assertEqual(self.save(version=1, phone='+447911123456').json['version'], 2)
        self.assertEqual(self.save(version=1).status_code, 409)
        count = main.Booking.query.count()
        form = dict(csrf_token=self.csrf, request_type='booking', client_type='individual',
            first_name='Test', last_name='Client', phone='+447911123456', address_property='10',
            address_street='Abbey Road', address_city='London', address_postcode='NW10 7TR',
            address_country='United Kingdom', signature='Test Client', date_of_birth='1990-01-01',
            is_over_18='yes', ethnicity='Prefer not to say', religion='Prefer not to say',
            single_date='yes', payment_preference='Full payment', liability_acknowledged='yes',
            terms_accepted='yes', event_schedule=json.dumps({'events': [self.day]}),
            draft_key=self.key, draft_version='2', booking_source='other', booking_source_detail='  Local library leaflet  ')
        invalid = self.client.post('/booking', data=dict(form, signature=''))
        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(self.client.get(self.resume_path).status_code, 200)
        with patch.object(main, 'send_booking_request_confirmation', return_value=True):
            response = self.client.post('/booking', data=form)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(main.Booking.query.count(), count + 1)
        booking = main.Booking.query.order_by(main.Booking.id.desc()).first()
        intake = json.loads(booking.event_schedule)['intake_options']
        self.assertEqual(intake['booking_source'], 'other')
        self.assertEqual(intake['booking_source_detail'], 'Local library leaflet')
        detail = self.admin.get(f'/admin/bookings/{booking.id}')
        self.assertIn(b'How they heard about CL Paints:</strong> Other: Local library leaflet', detail.data)
        self.assertEqual(self.save(version=2).status_code, 409)
        self.assertEqual(self.save(version=0).status_code, 409)
        self.assertEqual(self.client.get(self.resume_path).status_code, 404)
        self.assertNotIn(b'Resume booking', self.client.get('/client/bookings').data)
        self.assertIn(b'Saved booking drafts</span><strong>0</strong>', self.admin.get('/admin/dashboard').data)
        calendar = self.admin.get('/admin/calendar?month=2099-04')
        self.assertNotIn(b'calendar-event--draft', calendar.data)
        self.assertIn(b'Draft venue', calendar.data)

    def test_undated_draft_counts_and_can_be_discarded(self):
        self.assertEqual(self.save(days=[{}], phone='+447911123456').status_code, 200)
        self.assertIn(b'Date to be added', self.admin.get('/admin/calendar/booking-drafts').data)
        self.assertIn(b'Saved booking drafts</span><strong>1</strong>', self.admin.get('/admin/dashboard').data)
        self.assertNotIn(b'calendar-event--draft', self.admin.get('/admin/calendar?month=2099-04').data)
        response = self.client.post(f'/client/booking-drafts/{self.key}/discard',
            data={'csrf_token': self.csrf, 'version': 1})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(self.resume_path).status_code, 404)
        self.assertIn(b'No active booking drafts', self.admin.get('/admin/calendar/booking-drafts').data)

    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_save_button_saves_incomplete_forms_in_the_browser(self):
        page = self.client.get('/booking')
        BrowserChecks.browser(self, page.data, """
            const form = document.querySelector('.booking-form');
            const button = form.querySelector('[data-save-booking-draft]');
            assert(!form.checkValidity(), 'An incomplete form should not be submittable');
            const date = form.querySelector('[data-event-field="date"]');
            date.value = '2099-04-18';
            window.fetch = async (_url, options) => {
                const payload = JSON.parse(options.body);
                assert(payload.schedule.events[0].date === '2099-04-18', 'The draft lost the event date');
                assert(!('signature' in payload.fields), 'A draft must not save a signature');
                return new Response(JSON.stringify({version: 1, resume_url: location.href, saved_at: 'today'}));
            };
            button.click();
            await new Promise(resolve => setTimeout(resolve, 20));
            assert(form.elements.draft_version.value === '1', 'The saved version did not update');
            assert(document.querySelector('#booking-draft-status').textContent.includes('Draft saved'),
                'The saved status was not announced');
        """, 900)
