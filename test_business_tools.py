from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
import json
from unittest.mock import patch
from zoneinfo import ZoneInfo
import test_loyalty as loyalty_tests
from restore_database import validate, restore
from test_admin_polish_browser import BrowserChecks, EDGE

main=loyalty_tests.main
Plan, Entry, Block, Workflow, Reminder, Correction, _ = main.tool_models

class BusinessToolsTest(unittest.TestCase):
    def test_nonexclusive_planning_entries_expire_and_giveaway_stays_reserved(self):
        day='2099-02-12'
        self.admin.get('/admin/calendar')
        with self.admin.session_transaction() as session:token=session['client_csrf']
        data=dict(csrf_token=token,starts_at=day+'T10:00',ends_at=day+'T13:00',kind='provisional',
                  contact_name='Planning Example',contact_email='planning@example.com',hold_hours='48',reason='Example call')
        self.assertEqual(self.admin.post('/admin/calendar',data={**data,'contact_email':''}).status_code,302)
        self.assertEqual(Block.query.count(),0)
        self.assertEqual(self.admin.post('/admin/calendar',data=data).status_code,302)
        block=Block.query.one()
        self.assertIsNone(block.client_id)
        self.assertTrue(47 < (block.expires_at-datetime.utcnow()).total_seconds()/3600 <= 48)
        check='/api/bookings/availability-check'; slot={'date':day,'start_time':'10:00','finish_time':'12:00'}
        visitor=main.app.test_client()
        self.assertTrue(visitor.post(check,json=slot).json['available'])
        grid=self.admin.get('/admin/calendar?month=2099-02').data
        self.assertIn(b'Planning Example',grid)
        self.assertIn(b'Still publicly available',grid)
        prefill=self.admin.get(f'/admin/bookings/new?planning_id={block.id}')
        self.assertEqual(prefill.status_code,200)
        self.assertIn(b'planning@example.com',prefill.data)
        self.assertIn(b'all applicable payment requirements have been met',prefill.data)
        block.expires_at=datetime.utcnow()-timedelta(minutes=1);main.db.session.commit()
        self.assertTrue(block.expired)
        self.assertTrue(visitor.post(check,json=slot).json['available'])
        self.assertIn(b'Provisional interest (expired)',self.admin.get('/admin/calendar?month=2099-02').data)
        self.admin.post('/admin/calendar',data={**data,'kind':'enquiry_note'})
        self.assertTrue(visitor.post(check,json=slot).json['available'])
        self.admin.post('/admin/calendar',data={**data,'kind':'giveaway_hold','client_id':self.fixture.account.id})
        hold=Block.query.filter_by(kind='giveaway_hold').one()
        self.assertIsNone(hold.expires_at)
        self.assertFalse(visitor.post(check,json=slot).json['available'])
        self.assertTrue(self.client.post(check,json=slot).json['available'])
        self.assertIn(b'Giveaway winner hold',self.admin.get('/admin/calendar?month=2099-02').data)

    def test_existing_reserved_holds_require_explicit_classification(self):
        day='2099-02-15'
        block=Block(starts_at=datetime.fromisoformat(day+'T10:00'),ends_at=datetime.fromisoformat(day+'T13:00'),
                    kind='client_hold',client_id=self.fixture.account.id,reason='Old hold')
        main.db.session.add(block);main.db.session.commit()
        visitor=main.app.test_client();slot={'date':day,'start_time':'10:00','finish_time':'12:00'}
        self.assertFalse(visitor.post('/api/bookings/availability-check',json=slot).json['available'])
        path=f'/admin/calendar/blocks/{block.id}/edit';page=self.admin.get(path)
        self.assertIn(b'Existing reserved hold',page.data)
        with self.admin.session_transaction() as session:token=session['client_csrf']
        self.assertEqual(self.admin.post(path,data={'csrf_token':token,'starts_at':day+'T10:00',
            'ends_at':day+'T13:00','reason':'Old hold','reclassify':'provisional','action':'save'}).status_code,302)
        self.assertEqual(block.kind,'provisional')
        self.assertEqual(block.contact_email,self.fixture.account.email)
        self.assertTrue(visitor.post('/api/bookings/availability-check',json=slot).json['available'])
        self.assertIn(b'Old hold',self.admin.get('/admin/calendar/blocks/history').data)

    def test_moving_unavailable_time_previews_overlap_and_audits_edit_and_delete(self):
        day = self.booking.event_date.isoformat()
        self.booking.status = 'Accepted'
        self.booking.event_schedule = json.dumps(dict(events=[dict(date=day, start_time='10:00', finish_time='12:00')]))
        block = Block(starts_at=datetime.fromisoformat(day + 'T07:00'),
                      ends_at=datetime.fromisoformat(day + 'T08:00'), reason='Original notes')
        main.db.session.add(block)
        main.db.session.commit()
        path = f'/admin/calendar/blocks/{block.id}'
        self.assertEqual(self.admin.get(path + '/edit').status_code, 200)
        with self.admin.session_transaction() as state:
            token = state['client_csrf']
        data = dict(csrf_token=token, starts_at=day + 'T10:30', ends_at=day + 'T11:30', reason='Updated notes')
        preview = self.admin.post(path + '/edit', data=dict(data, action='preview'))
        self.assertIn(self.booking.public_reference.encode(), preview.data)
        self.assertEqual(block.reason, 'Original notes')
        self.assertEqual(self.admin.post(path + '/edit', data=data).status_code, 200)
        self.assertEqual(self.admin.post(path + '/edit', data=dict(data, confirm_overlap='yes')).status_code, 302)
        self.assertEqual(self.admin.post(path + '/delete', data={'csrf_token': token}).status_code, 302)
        history = self.admin.get('/admin/calendar/blocks/history').data
        for expected in (b'Original notes', b'Updated notes', b'Edited', b'Deleted', b'Portal administrator'):
            self.assertIn(expected, history)

    def test_calendar_today_shortcut(self):
        today = datetime.now(ZoneInfo('Europe/London')).date()
        other_month = self.admin.get('/admin/calendar?month=2099-01')
        self.assertIn(f'/admin/calendar?month={today:%Y-%m}#calendar-today'.encode(), other_month.data)
        current = self.admin.get(f'/admin/calendar?month={today:%Y-%m}')
        self.assertEqual(current.data.count(b'id="calendar-today"'), 1)
        if EDGE.is_file():
            BrowserChecks.browser(self, current.data, '''
                document.querySelector('[data-calendar-today]').click();
                const today = document.querySelector('#calendar-today');
                assert(document.activeElement === today, 'the Today button did not focus the date');
                assert(today.querySelector('time').getAttribute('aria-current') === 'date', 'wrong date selected');
                const controls = document.querySelector('.calendar-month-controls');
                assert(controls.children.length === 3, 'month controls are not grouped');
                assert(controls.children[1].matches('[data-calendar-today].primary'), 'Today is not the centre action');
                assert(document.querySelector('.calendar-page-tools').children.length === 3, 'calendar tools are not grouped');
            ''', 1200)

    def test_calendar_month_fragment_keeps_events_and_access_rules(self):
        main.db.session.add(Block(starts_at=datetime(2099, 2, 8, 9), ends_at=datetime(2099, 2, 8, 12),
                                  reason='February equipment setup'))
        main.db.session.commit()
        path = '/admin/calendar?month=2099-02&fragment=month'
        fragment = self.admin.get(path)
        self.assertEqual(fragment.status_code, 200)
        self.assertIn(b'data-calendar-month="2099-02"', fragment.data)
        self.assertIn(b'February equipment setup', fragment.data)
        self.assertIn(b'id="calendar-detail-2099-02-0"', fragment.data)
        self.assertNotIn(b'Block unavailable time', fragment.data)
        self.assertEqual(self.client.get(path).status_code, 302)
        if EDGE.is_file():
            january = self.admin.get('/admin/calendar?month=2099-01').get_data(as_text=True)
            payload = json.dumps(fragment.get_data(as_text=True)).replace('<', '\\u003c')
            mock = f'<script>window.fetch = async url => url.searchParams.get("month") === "2099-02" ? new Response({payload}) : new Response("", {{status: 404}});</script>'
            markup = january.replace('</head>', mock + '</head>').encode()
            BrowserChecks.browser(self, markup, '''
                const calendar = document.querySelector('[data-calendar-stream]');
                calendar.scrollTop = calendar.scrollHeight;
                for (let attempt = 0; attempt < 20 && !calendar.querySelector('[data-calendar-month="2099-02"]'); attempt++) {
                    await new Promise(resolve => setTimeout(resolve, 40));
                }
                const month = calendar.querySelector('[data-calendar-month="2099-02"]');
                assert(month, 'scrolling did not append February');
                assert(calendar.querySelector('[data-calendar-month="2099-01"]'), 'January disappeared');
                const schedule = document.querySelector('.calendar-schedule-panel');
                assert(!schedule.open, 'schedule is expanded by default');
                schedule.querySelector('summary').click();
                assert(schedule.open, 'schedule did not expand');
                schedule.querySelector('summary').click();
                month.querySelector('[data-calendar-detail]').click();
                const dialog = document.querySelector('#calendar-event-dialog');
                assert(dialog.open && dialog.textContent.includes('February equipment setup'), 'new month details did not open');
            ''', 1200)

    def setUp(self):
        self.fixture=loyalty_tests.LoyaltyTest()
        self.fixture.setUp()
        self.admin=self.fixture.admin
        self.client=self.fixture.client
        self.booking=self.fixture.fixture.booking(self.fixture.account.email,total_event_cost=Decimal('100'))

    def tearDown(self):
        self.fixture.tearDown()

    def payment_form(self):
        self.assertEqual(self.admin.get(f'/admin/bookings/{self.booking.id}/payments').status_code,200)
        with self.admin.session_transaction() as session:
            return dict(csrf_token=session['client_csrf'],entry_token=session[f'payment_entry_{self.booking.id}'])

    def test_booking_request_pdf_downloads_single_and_selected_bookings(self):
        from io import BytesIO
        from pypdf import PdfReader
        from zipfile import ZipFile

        second = self.fixture.fixture.booking('second-download@example.com')
        second.liability_acknowledged = False
        second.terms_version = 'pending-client'
        self.booking.signature = 'Sample Client Signature'
        self.booking.event_schedule = json.dumps({
            'events': [
                {'date': '2027-01-02', 'pitch_fee_required': True, 'pitch_fee_amount': '35.00',
                 'additional_info': 'First-day access instructions'},
                {'date': '2027-01-03', 'revenue_share_percent': 10, 'additional_info': 'Second-day access instructions'},
            ],
            'intake_options': {'extras': [{'name': 'Glitter extras', 'price': '12.00'}]},
            'seasonal_form': {'title': 'Winter booking', 'answers': {'Colour preference': 'Blue'}},
            'booking_legal': {'html': '<p>Saved liability wording.</p>'},
        })
        main.db.session.commit()
        path = '/admin/bookings/requests.pdf'
        page = self.admin.get('/admin/bookings')
        self.assertIn(b'Preview selected PDFs', page.data)
        self.assertEqual(main.app.test_client().post(path).status_code, 302)
        self.assertEqual(self.admin.post(path, data={'single': self.booking.id}).status_code, 400)
        with self.admin.session_transaction() as state:
            data = {'csrf_token': state['client_csrf'], 'booking_id': [self.booking.id, second.id]}
        preview = self.admin.post(path, data=data)
        self.assertEqual(preview.status_code, 200)
        self.assertIn(b'Booking PDF preview', preview.data)
        self.assertIn(b'CL Paints Limited', preview.data)
        self.assertIn(b'Registered office: Suite 53C', preview.data)
        self.assertIn(b'Download PDFs as ZIP', preview.data)
        self.assertIn(self.booking.email.encode(), preview.data)
        self.assertIn(second.email.encode(), preview.data)
        self.assertIn(b'No acceptance recorded', preview.data)
        self.assertIn(b'Colour preference', preview.data)
        self.assertIn(b'Second-day access instructions', preview.data)
        single_preview = self.admin.post(path, data=data | {'single': self.booking.id})
        self.assertIn(self.booking.email.encode(), single_preview.data)
        self.assertNotIn(second.email.encode(), single_preview.data)
        single = self.admin.post(path, data=data | {'single': self.booking.id, 'action': 'download'})
        self.assertEqual(single.status_code, 200)
        self.assertEqual(single.mimetype, 'application/pdf')
        single_pages = PdfReader(BytesIO(single.data)).pages
        single_page = single_pages[0]
        single_text = '\n'.join(pdf_page.extract_text() for pdf_page in single_pages)
        self.assertIn(self.booking.email, single_page.extract_text())
        self.assertIn(f"Email: {main.get_business_settings()['contact_email']}", single_page.extract_text())
        self.assertIn('NW10 7TR', single_page.extract_text())
        self.assertIn('Agreed to terms and conditions: Yes', single_text)
        self.assertNotIn('Saved liability wording.', single_text)
        self.assertEqual(preview.data.count('☑'.encode()), 2)
        self.assertEqual(preview.data.count('☐'.encode()), 2)
        self.assertIn('Liability statement acknowledged: Yes', single_text)
        for saved_answer in ('£35.00', '10%', 'Glitter extras', 'Colour preference: Blue',
                             'Second-day access instructions', 'Sample Client Signature'):
            self.assertIn(saved_answer, single_text)
        self.assertEqual(len(single_page.images), 1)
        bulk = self.admin.post(path, data=data | {'action': 'download'})
        self.assertEqual(bulk.status_code, 200)
        self.assertEqual(bulk.mimetype, 'application/zip')
        self.assertIn('booking-requests.zip', bulk.headers['Content-Disposition'])
        with ZipFile(BytesIO(bulk.data)) as archive:
            self.assertEqual(archive.namelist(), [f'booking-request-{booking.id}.pdf' for booking in (self.booking, second)])
            for booking, other in ((self.booking, second), (second, self.booking)):
                pdf = archive.read(f'booking-request-{booking.id}.pdf')
                pdf_page = PdfReader(BytesIO(pdf)).pages[0]
                content = pdf_page.extract_text()
                self.assertIn('CL Paints Limited', content)
                self.assertEqual(len(pdf_page.images), 1)
                self.assertIn(booking.public_reference, content)
                self.assertIn(booking.email, content)
                self.assertNotIn(other.email, content)

    def test_confirm_zero_total_booking_without_payment(self):
        self.booking.status = 'Under Review'
        self.booking.total_event_cost = Decimal('0')
        main.db.session.commit()
        path = f'/admin/bookings/{self.booking.id}/manage'

        response = self.admin.post(path, data={'action': 'accept', 'travel_miles_0': '35'})
        self.assertIn('payment_error=confirmation', response.location)
        self.assertEqual(self.booking.status, 'Under Review')

        response = self.admin.post(path, data={'action': 'accept', 'travel_miles_0': '0'})
        self.assertIn('assign_booking=', response.location)
        self.assertEqual(self.booking.status, 'Accepted')
        self.assertEqual(Entry.query.filter_by(booking_id=self.booking.id).count(), 0)

    def test_email_receipt_for_recorded_cash_payment(self):
        path = f'/admin/bookings/{self.booking.id}/payments'
        token = self.payment_form()
        self.admin.post(path, data=dict(token, action='entry', kind='payment', amount='25.00',
            method='Cash', note='PRIVATE NOTE', paid_date=datetime.now(ZoneInfo('Europe/London')).date().isoformat()))
        entry = Entry.query.one()
        data = dict(token, action='email_cash_receipt', entry_id=entry.id)
        with patch.object(main, 'send_client_email', return_value=True) as send:
            self.assertEqual(self.admin.post(path, data=data).status_code, 302)
            send.assert_called_once()
            recipient, _, body = send.call_args.args
            self.assertEqual(recipient, self.booking.email)
            self.assertIn('£25.00', body)
            self.assertNotIn('PRIVATE NOTE', body)
            entry.method = 'SumUp'
            main.db.session.commit()
            self.assertEqual(self.admin.post(path, data=data).status_code, 404)
            send.assert_called_once()
        self.assertEqual(Entry.query.count(), 1)

    def test_payment_deposit_refund_idempotency_and_client_privacy(self):
        path=f'/admin/bookings/{self.booking.id}/payments'
        token=self.payment_form()
        data=dict(token,action='entry',kind='payment',amount='25.00',method='SumUp',note='INTERNAL PAYMENT NOTE',paid_date=datetime.now(ZoneInfo('Europe/London')).date().isoformat())
        self.assertEqual(self.admin.post(path,data=data).status_code,302)
        self.admin.post(path,data=data)
        self.assertEqual(Entry.query.count(),1)
        summary=main.app.extensions['payment_summary'](self.booking)
        self.assertEqual(summary['outstanding'],Decimal('75'))
        detail=self.client.get(f'/client/bookings/{self.booking.id}')
        self.assertIn(b'75.00',detail.data)
        self.assertNotIn(b'INTERNAL PAYMENT NOTE',detail.data)
        token=self.payment_form()
        self.admin.post(path,data=dict(token,action='entry',kind='refund',amount='26',method='Cash',paid_date=data['paid_date']))
        self.assertEqual(Entry.query.count(),1)
        token=self.payment_form()
        self.admin.post(path,data=dict(token,action='entry',kind='refund',amount='5',method='Cash',paid_date=data['paid_date']))
        self.assertEqual(main.app.extensions['payment_summary'](self.booking)['paid'],Decimal('20'))
        self.admin.post(path,data={'csrf_token':'admin-token','action':'plan','deposit':'30','deposit_due':'2099-01-01','balance_due':'2099-01-02'})
        self.assertEqual(main.db.session.get(Plan,self.booking.id).deposit,Decimal('30'))
        self.assertEqual(main.app.test_client().get(path).status_code,302)

    def test_booking_filters_use_balance_due_date_and_all_event_days(self):
        self.booking.status = 'Accepted'
        self.booking.event_schedule = '{"events":[{"date":"2000-01-01"},{"date":"2099-01-01"}]}'
        main.db.session.add(Plan(booking_id=self.booking.id, deposit=Decimal('30'), deposit_due=datetime.now().date()))
        main.db.session.commit()
        marker = f'id="booking-{self.booking.id}"'.encode()
        for filter_name in ['upcoming','deposit','balance']:
            page = self.admin.get(f'/admin/bookings?filter={filter_name}')
            self.assertEqual(page.status_code, 200)
            self.assertIn(marker, page.data)
        self.assertNotIn(marker, self.admin.get('/admin/bookings?filter=review').data)
        self.booking.status = 'Cancelled'
        main.db.session.commit()
        self.assertIn(marker, self.admin.get('/admin/bookings?filter=cancelled').data)
        self.assertNotIn(marker, self.admin.get('/admin/bookings?filter=balance').data)
        self.assertNotIn(marker, self.admin.get('/admin/bookings?filter=upcoming').data)
        self.assertEqual(self.admin.get('/admin/bookings?filter=invalid').status_code, 400)

    def test_older_booking_has_a_direct_url_and_search_handles_a_malformed_schedule(self):
        self.booking.event_schedule = '{'
        self.booking.internal_notes = 'OLD-BOOKING-591'
        self.booking.status = 'Under Review'
        for index in range(26):
            self.fixture.fixture.booking(f'newer-{index}@example.com', status='Under Review')
        main.db.session.commit()
        marker = f'id="booking-{self.booking.id}"'.encode()
        self.assertNotIn(marker, self.admin.get('/admin/bookings?filter=all').data)
        self.assertIn(marker, self.admin.get('/admin/bookings?filter=all&page=2').data)
        calendar_page_two = self.admin.get('/admin/calendar?search_page=2')
        self.assertIn(b'<h3>26. ', calendar_page_two.data)
        result = self.admin.get('/admin/bookings', query_string={'q': 'OLD-BOOKING-591'})
        self.assertIn(f'href="/admin/bookings/{self.booking.id}"'.encode(), result.data)
        detail = self.admin.get(f'/admin/bookings/{self.booking.id}')
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'OLD-BOOKING-591', detail.data)
        self.assertIn(b'travel_miles_0', detail.data)

    def test_calendar_buffers_and_unavailability(self):
        self.booking.status='Accepted'
        other=self.fixture.fixture.booking('other@example.com',status='Accepted',start_time='12:30',finish_time='14:00')
        main.db.session.commit()
        rows=main.app.extensions['calendar_rows']()
        self.assertTrue(all(row['conflicts'] for row in rows))
        self.admin.post('/admin/calendar',data={'csrf_token':'admin-token','starts_at':'2099-01-01T08:00','ends_at':'2099-01-01T10:00','reason':'Travel'})
        self.assertEqual(Block.query.count(),1)
        self.assertEqual(self.admin.get('/admin/calendar?month=2099-01').status_code,200)
        self.assertEqual(self.admin.get('/admin/calendar?month=bad').status_code,400)

        block=Block.query.one()
        self.assertEqual(self.admin.post(f'/admin/calendar/blocks/{block.id}/delete',data={}).status_code,400)
        self.admin.post(f'/admin/calendar/blocks/{block.id}/delete',data={'csrf_token':'admin-token'})
        self.assertEqual(Block.query.count(),0)

    def test_calendar_today_and_dashboard_countdowns_use_uk_dates(self):
        import json
        today = datetime.now(ZoneInfo('Europe/London')).date()
        yesterday = today - timedelta(days=1)
        self.booking.status = 'Accepted'
        self.booking.event_schedule = json.dumps({'events': [
            {'date': (today + timedelta(days=offset)).isoformat()}
            for offset in (-1, 0, 1, 7)
        ]})
        self.fixture.fixture.booking('past@example.com', status='Accepted', event_date=yesterday)
        self.fixture.fixture.booking('pending@example.com', status='Awaiting Payment', event_date=today)
        main.db.session.commit()

        calendar = self.admin.get('/admin/calendar').get_data(as_text=True)
        self.assertIn(f'datetime="{today.isoformat()}" aria-current="date"', calendar)
        self.assertRegex(calendar, rf'(?s)class="availability-day(?: outside)? past">\s*<time[^>]+datetime="{yesterday.isoformat()}"')
        dashboard = self.admin.get('/admin/dashboard').get_data(as_text=True)
        for label in ('Today', 'In 1 day', 'In 7 days'):
            self.assertRegex(dashboard,rf'<time class="dashboard-tag dashboard-countdown"[^>]*>{label}</time>')
        self.assertEqual(dashboard.count('class="dashboard-tag dashboard-countdown"'), 3)
        self.assertIn('href="/admin/bookings?filter=upcoming"><span>Upcoming confirmed bookings</span><strong>1</strong>', dashboard)
        self.assertIn('href="/admin/bookings?filter=confirmed"><small>2 confirmed in total</small>', dashboard)
        self.assertEqual(dashboard.count('Checklist unpublished'), 2)

    def test_calendar_status_titles_date_specific_details_and_admin_access(self):
        import json
        self.booking.status = 'Under Review'
        self.booking.first_name = 'Calendar'
        self.booking.last_name = 'Client'
        self.booking.internal_notes = 'ADMIN ONLY CALENDAR NOTE'
        self.booking.event_schedule = json.dumps({'events': [
            dict(date='2099-01-10', start_time='10:00', finish_time='11:00',
                 event_type='Birthday', theme='Dinosaurs', event_address='First venue'),
            dict(date='2099-01-11', start_time='14:00', finish_time='16:00',
                 event_type='School fair', theme='<script>alert(1)</script>', event_address='Second venue'),
        ]})
        accepted = self.fixture.fixture.booking('calendar-accepted@example.com', status='Accepted')
        declined = self.fixture.fixture.booking('calendar-declined@example.com', status='Declined')
        awaiting=self.fixture.fixture.booking('calendar-awaiting@example.com',status='Awaiting Payment')
        main.db.session.add(Block(starts_at=datetime(2099, 1, 12, 9),
                                  ends_at=datetime(2099, 1, 12, 12), reason='Unavailable calendar test'))
        main.db.session.commit()
        page = self.admin.get('/admin/calendar?month=2099-01')
        self.assertEqual(page.status_code, 200)
        for marker in [b'calendar-event--review',b'calendar-event--payment', b'calendar-event--accepted',
                       b'calendar-event--unavailable', b'Calendar Client', b'Birthday', b'Dinosaurs',
                       b'10:00', b'11:00', b'School fair', b'14:00', b'16:00',
                       b'First venue', b'Second venue', b'Open full booking',
                       b'https://www.google.com/maps/search/?api=1&amp;query=First%20venue',
                       b'https://www.google.com/maps/search/?api=1&amp;query=Second%20venue',
                       b'Open in Google Maps', b'rel="noopener noreferrer"',
                       b'data-calendar-detail=', b'id="calendar-event-dialog"',
                       b'admin-calendar.js', accepted.public_reference.encode()]:
            self.assertIn(marker, page.data)
        self.assertIn(b'&lt;script&gt;alert(1)&lt;/script&gt;', page.data)
        self.assertNotIn(b'<script>alert(1)</script>', page.data)
        self.assertNotIn(b'ADMIN ONLY CALENDAR NOTE', page.data)
        self.assertIn(b'ADMIN ONLY CALENDAR NOTE', self.admin.get(f'/admin/bookings/{self.booking.id}').data)
        self.assertNotIn(b'data-calendar-booking-result', self.admin.get('/admin/calendar',
            query_string={'month': '2099-01', 'q': 'ADMIN ONLY CALENDAR NOTE'}).data)
        self.assertNotIn(declined.public_reference.encode(), page.data)
        rows = [row for row in main.app.extensions['calendar_rows']() if row['booking'] == self.booking]
        self.assertEqual([row['event']['event_address'] for row in rows], ['First venue', 'Second venue'])
        for browser in [self.client, main.app.test_client()]:
            response = browser.get('/admin/calendar?month=2099-01')
            self.assertEqual(response.status_code, 302)
            self.assertNotIn(b'ADMIN ONLY CALENDAR NOTE', response.data)

    def test_calendar_search_finds_booking_days_across_months(self):
        booking = self.booking
        booking.first_name, booking.last_name = 'Mina', 'Rook'
        booking.email = 'calendar-rook@example.com'
        booking.phone = '+44 7911 123456'
        booking.status = 'Accepted'
        booking.event_schedule = json.dumps({'events': [
            dict(date='2099-01-10', start_time='10:00', finish_time='11:00',
                 event_type='Birthday', theme='Woodland', event_address='January Hall'),
            dict(date='2099-02-18', start_time='14:00', finish_time='16:00',
                 event_type='Village Fair', theme='Wildlife', event_address='February Orchard'),
        ]})
        main.db.session.add(Block(starts_at=datetime(2099, 1, 12, 9),
                                  ends_at=datetime(2099, 1, 12, 12), reason='January Travel Block'))
        main.db.session.commit()

        marker = b'data-calendar-booking-result'
        january = {'month': '2099-01'}
        target = f'calendar-booking-{booking.id}-2'.encode()
        for month, day, other_day in (
            ('2099-01', 1, 2),
            ('2099-02', 2, 1),
        ):
            with self.subTest(month=month):
                page = self.admin.get('/admin/calendar', query_string={'month': month, 'booking_view': 'dates'})
                self.assertEqual(page.status_code, 200)
                self.assertIn(b'class="calendar-workspace calendar-workspace-tabs combined-booking-calendar"', page.data)
                self.assertIn(f'data-calendar-month="{month}"'.encode(), page.data)
                self.assertEqual(page.data.count(marker), 2)
                listing = page.data.split(b'id="calendar-booking-search"', 1)[1]
                self.assertIn(b'January Hall', listing)
                self.assertIn(b'February Orchard', listing)
                self.assertIn(f'id="calendar-booking-{booking.id}-{day}"'.encode(), page.data)
                self.assertNotIn(f'id="calendar-booking-{booking.id}-{other_day}"'.encode(), page.data)

        for term in ('February Orchard', '18/02/2099', '2099-02-18'):
            with self.subTest(query=term):
                page = self.admin.get('/admin/calendar', query_string={**january, 'q': term})
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.data.count(marker), 1)
                result = page.data.split(marker, 1)[1].split(b'</article>', 1)[0]
                self.assertIn(b'February Orchard', result)
                self.assertIn(b'18 Feb 2099', result)
                self.assertNotIn(b'January Hall', result)
                self.assertIn(f'href="/admin/bookings/{booking.id}?calendar_day=2"'.encode(), result)
                self.assertRegex(result, rb'href="/admin/calendar\?[^"]*month=2099-02[^"]*#' + target + rb'"')
                self.assertIn(b'data-calendar-month="2099-01"', page.data)
                self.assertIn(b'January Travel Block', page.data)
        detail = self.admin.get(f'/admin/bookings/{booking.id}?calendar_day=2')
        self.assertIn(f'href="/admin/calendar?month=2099-02#{target.decode()}" data-bookings-switch>Back to calendar</a>'.encode(), detail.data)

        for term in ('mina rook', booking.email, '07911 123456', booking.public_reference):
            with self.subTest(query=term):
                page = self.admin.get('/admin/calendar', query_string={**january, 'q': term})
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.data.count(marker), 2)

        destination = self.admin.get('/admin/calendar?month=2099-02')
        self.assertRegex(destination.data, rb'id="' + target + rb'"[^>]*data-calendar-detail="calendar-detail-[^"]+"')

    def test_calendar_filters_past_and_future_booking_dates(self):
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo('Europe/London')).date()
        days = [today + timedelta(days=offset) for offset in (-1, 0, 1)]
        self.booking.event_schedule = json.dumps({'events': [
            dict(date=day.isoformat(), start_time='10:00', finish_time='11:00')
            for day in days
        ]})
        main.db.session.commit()
        for period, indices in (('past', [0, 1]), ('future', [2]), ('', [2])):
            with self.subTest(period=period):
                page = self.admin.get('/admin/calendar', query_string={
                    'period': period, 'q': self.booking.public_reference,
                })
                result_list = page.data.split(b'class="calendar-booking-list"', 1)[1].split(b'</section>', 1)[0]
                for index, day in enumerate(days):
                    self.assertEqual(day.isoformat().encode() + b'T10:00' in result_list, index in indices)

    def test_calendar_search_excludes_non_bookings_and_requires_admin_access(self):
        historical = [self.fixture.fixture.booking(f'{status.lower()}-calendar-search@example.com', status=status)
                      for status in ('Cancelled', 'Completed')]
        self.fixture.fixture.booking('declined-calendar-search@example.com', status='Declined')
        draft_owner = main.ClientAccount(first_name='Draft-only', last_name='Visitor',
                                         email='draft-calendar-search@example.com')
        main.db.session.add(draft_owner)
        main.db.session.flush()
        main.db.session.add_all([
            main.BookingDraft(key='d' * 32, client_id=draft_owner.id, payload=json.dumps({
                'schedule': {'events': [dict(date='2099-01-15', start_time='12:00', finish_time='13:00')]},
            })),
            Block(starts_at=datetime(2099, 1, 16, 9), ends_at=datetime(2099, 1, 16, 12), reason='Holiday setup'),
        ])
        main.db.session.commit()

        month = self.admin.get('/admin/calendar?month=2099-01&booking_view=dates')
        self.assertEqual(month.data.count(b'data-calendar-booking-result'), 3)
        self.assertIn(f'data-calendar-booking-result="{self.booking.id}"'.encode(), month.data)
        self.assertIn(b'calendar-event--draft', month.data)
        self.assertIn(b'calendar-event--unavailable', month.data)
        for booking in historical:
            self.assertIn(f'id="calendar-booking-{booking.id}-1"'.encode(), month.data)
            page = self.admin.get('/admin/calendar', query_string={'month': '2099-01', 'q': booking.email})
            self.assertIn(f'data-calendar-booking-result="{booking.id}"'.encode(), page.data)
        booking_ids = {booking.id for booking in historical}
        calendar_rows = main.app.extensions['calendar_rows']
        self.assertFalse(any(row['booking'] and row['booking'].id in booking_ids for row in calendar_rows()))
        shown = [row for row in calendar_rows(include_all_bookings=True)
                 if row['booking'] and row['booking'].id in booking_ids]
        self.assertEqual(len(shown), 2)
        self.assertTrue(all(not row['conflicts'] for row in shown))

        for term in ('declined-calendar-search@example.com', 'Draft-only Visitor', 'Holiday setup'):
            with self.subTest(query=term):
                page = self.admin.get('/admin/calendar', query_string={'month': '2099-01', 'q': term})
                self.assertEqual(page.status_code, 200)
                self.assertNotIn(b'data-calendar-booking-result', page.data)
                self.assertIn(b'calendar-event--draft', page.data)
                self.assertIn(b'Holiday setup', page.data)

        for browser in (self.client, main.app.test_client()):
            page = browser.get('/admin/calendar', query_string={'month': '2099-01', 'q': 'Test Client'})
            self.assertEqual(page.status_code, 302)
            self.assertNotIn(b'data-calendar-booking-result', page.data)

    def test_calendar_and_booking_list_link_to_a_single_detail_page(self):
        calendar = self.admin.get('/admin/calendar?month=2099-01&booking_view=dates')
        self.assertEqual(calendar.status_code, 200)
        self.assertIn(b'data-calendar-month="2099-01"', calendar.data)
        self.assertNotIn(b'<iframe', calendar.data)
        self.assertIn(b'Bookings by date', calendar.data)
        self.assertIn(b'aria-label="Bookings and availability"', calendar.data)
        self.assertIn(b'Bookings &amp; calendar',calendar.data)
        self.assertNotIn(b'aria-label="Calendar views"',calendar.data)
        self.assertIn(b'id="calendar-month-view"',calendar.data)
        self.assertIn(b'id="calendar-booking-search"',calendar.data)
        self.assertIn(b'<strong>Mon</strong>',calendar.data)
        self.assertIn(b'<strong>Sun</strong>',calendar.data)
        self.assertGreaterEqual(calendar.data.count(b'class="availability-day'),28)
        from pathlib import Path
        css=Path('static/admin-calendar.css').read_text()
        self.assertIn('grid-template-columns: repeat(7,minmax(0,1fr))',css)
        self.assertNotIn('.availability-day:not(.today, :has(.calendar-event))',css)

        self.assertIn(b'href="/admin/bookings" data-bookings-switch aria-current="page">Bookings &amp; calendar</a>', calendar.data)
        profile_url = f'/admin/clients/{self.fixture.account.id}'
        self.assertIn(f'href="{profile_url}">'.encode(), calendar.data)
        self.assertIn(f'href="/admin/bookings/{self.booking.id}?calendar_day=1"'.encode(), calendar.data)

        bookings = self.admin.get('/admin/bookings')
        self.assertEqual(bookings.status_code, 200)
        self.assertIn(b'id="calendar-month-view"',bookings.data)
        self.assertIn(b'bookingStatusFilter',bookings.data)
        self.assertNotIn(b'data-calendar-booking-result',bookings.data)
        self.assertIn(f'href="{profile_url}">'.encode(), bookings.data)
        for control in (
            b'Booking actions', b'bookingStatusFilter', b'bookingSearch', b'Awaiting review',
            b'All bookings', b'View booking details', b'Payments &amp; invoices',
        ):
            self.assertIn(control, bookings.data)
        action = f'action="/admin/bookings/{self.booking.id}/manage"'.encode()
        self.assertNotIn(action, bookings.data)
        calendar_link = f'/admin/calendar?month=2099-01#calendar-booking-{self.booking.id}-1'.encode()
        self.assertIn(calendar_link, bookings.data)
        detail = self.admin.get(f'/admin/bookings/{self.booking.id}')
        self.assertIn(action, detail.data)
        self.assertIn(calendar_link, detail.data)
        self.assertIn('no-store', detail.headers['Cache-Control'])

    def test_admin_booking_separates_event_and_client_details(self):
        self.booking.status = "Accepted"
        main.db.session.commit()
        page = self.admin.get(f'/admin/bookings/{self.booking.id}')
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        event = html.split('<summary>Event details</summary>', 1)[1].split('</details>', 1)[0]
        client = html.split('<summary>Client details</summary>', 1)[1].split('</details>', 1)[0]
        self.assertIn('class="booking-information-grid"', html)
        self.assertIn('class="calendar-details booking-readiness-grid"', html)
        readiness = html.split('<summary>Event readiness</summary>', 1)[1].split('</details>', 1)[0]
        self.assertEqual(readiness.count('class="readiness-status"'), 4)
        self.assertIn('class="readiness-action"', readiness)
        self.assertIn('Scheduled hours', event)
        self.assertIn('Pricing and payment arrangements', event)
        self.assertNotIn('Client address', event)
        self.assertIn('Client address', client)
        self.assertIn('Email address', client)
        self.assertIn('Client signature', client)
        self.assertNotIn('Scheduled hours', client)
        self.assertIn('Event packs</a>', html)

    def test_bookings_and_calendar_results_order_by_event_date(self):
        expected_dates = [(2099, 1, 3), (2099, 1, 8), (2001, 1, 8), (2001, 1, 3)]
        bookings = {}
        for year, month, day in reversed(expected_dates):
            bookings[year, month, day] = self.fixture.fixture.booking(
                f'sort-test-{year}-{day}@example.com', first_name='CalendarSort',
                event_date=datetime(year, month, day).date(), status='Accepted',
            )
        for path, marker, dates in (
            ('/admin/bookings?q=CalendarSort', 'id="booking-{}"', expected_dates),
            ('/admin/calendar?q=CalendarSort', 'data-calendar-booking-result="{}"', expected_dates[:2]),
            ('/admin/calendar?q=CalendarSort&period=past', 'data-calendar-booking-result="{}"', expected_dates[2:]),
        ):
            page = self.admin.get(path).get_data(as_text=True)
            positions = [page.index(marker.format(bookings[day].id)) for day in dates]
            self.assertEqual(positions, sorted(positions), path)

    def test_calendar_date_scope_filters_results_independently_of_grid(self):
        self.booking.status = 'Accepted'
        cancelled = self.fixture.fixture.booking('cancelled-filter@example.com', status='Cancelled')
        later = self.fixture.fixture.booking('later-filter@example.com', status='Accepted',
                                             event_date=datetime(2099, 2, 15).date())
        page = self.admin.get('/admin/calendar?month=2099-01&scope=month&status=accepted')
        self.assertEqual(page.status_code, 200)
        self.assertIn(f'data-calendar-booking-result="{self.booking.id}"'.encode(), page.data)
        self.assertNotIn(f'data-calendar-booking-result="{later.id}"'.encode(), page.data)
        self.assertIn(f'data-calendar-booking-result="{cancelled.id}"'.encode(), page.data)
        self.assertIn(f'id="calendar-booking-{cancelled.id}-1"'.encode(), page.data)
        all_dates = self.admin.get('/admin/calendar?month=2099-01&status=accepted')
        self.assertIn(f'data-calendar-booking-result="{later.id}"'.encode(), all_dates.data)

    def test_calendar_only_staff_can_find_dates_without_the_bookings_workspace(self):
        staff = main.pos_staff_models[0](
            username='calendar-office', name='Calendar office', password_hash='unused',
            role='cashier', permissions_json=json.dumps(['calendar']),
        )
        main.db.session.add(staff)
        main.db.session.commit()
        browser = main.app.test_client()
        now = datetime.utcnow().timestamp()
        with browser.session_transaction() as state:
            state.update(pos_staff_id=staff.id, pos_last_activity=now, pos_signed_in_at=now)

        calendar = browser.get('/admin/calendar?month=2099-01')
        self.assertEqual(calendar.status_code, 200)
        self.assertNotIn(b'data-calendar-bookings-frame', calendar.data)
        self.assertIn(f'data-calendar-booking-result="{self.booking.id}"'.encode(), calendar.data)
        detail_url = f'/admin/bookings/{self.booking.id}'
        calendar_detail_link = f'href="{detail_url}?calendar_day=1"'.encode()
        self.assertNotIn(calendar_detail_link, calendar.data)
        self.assertEqual(browser.get('/admin/bookings').status_code, 403)
        self.assertEqual(browser.get(detail_url).status_code, 403)
        self.assertEqual(browser.get(f'{detail_url}/event-pack').status_code, 403)

        staff.permissions_json = json.dumps(['calendar', 'bookings'])
        main.db.session.commit()
        calendar = browser.get('/admin/calendar?month=2099-01')
        self.assertIn(calendar_detail_link, calendar.data)
        self.assertNotIn(f'href="/admin/clients/{self.fixture.account.id}">'.encode(), calendar.data)
        self.assertEqual(browser.get('/admin/bookings').status_code, 200)
        self.assertEqual(browser.get(detail_url).status_code, 200)
        self.assertEqual(browser.get(f'{detail_url}/event-pack').status_code, 200)
        self.assertEqual(browser.get('/admin/bookings/event-pack-library').status_code, 200)

    def test_payments_overview_due_filters_and_access(self):
        today = datetime.now().date()
        main.db.session.add(Plan(booking_id=self.booking.id, deposit=Decimal('30'), deposit_due=today, balance_due=today-timedelta(days=1)))
        main.db.session.commit()
        for filter_name in ['outstanding','deposit','overdue']:
            response = self.admin.get('/admin/payments', query_string={'filter':filter_name})
            self.assertEqual(response.status_code,200)
            self.assertIn(self.booking.public_reference.encode(),response.data)
        self.assertEqual(self.client.get('/admin/payments').status_code,302)
        self.booking.status='Cancelled'
        main.db.session.commit()
        self.assertNotIn(self.booking.public_reference.encode(),self.admin.get('/admin/payments?filter=outstanding').data)
        self.assertIn(self.booking.public_reference.encode(),self.admin.get('/admin/payments?filter=all').data)
        self.assertEqual(self.admin.get('/admin/payments?filter=invalid').status_code,400)

    def test_balance_due_defaults_to_event_date_until_overridden(self):
        summary = main.app.extensions['payment_summary']
        today = datetime.now(ZoneInfo('Europe/London')).date()
        self.booking.status = 'Accepted'
        self.booking.event_date = today
        main.db.session.commit()
        reference = self.booking.public_reference.encode()
        self.assertEqual(summary(self.booking)['balance_due'], today)
        self.assertNotIn(reference, self.admin.get('/admin/payments?filter=overdue').data)

        self.booking.event_date = today - timedelta(days=1)
        main.db.session.add(Plan(booking_id=self.booking.id, deposit=Decimal('30')))
        main.db.session.commit()
        self.assertEqual(summary(self.booking)['balance_due'], self.booking.event_date)
        self.assertIn(reference, self.admin.get('/admin/payments?filter=overdue').data)

        main.db.session.get(Plan, self.booking.id).balance_due = today + timedelta(days=1)
        main.db.session.commit()
        self.assertEqual(summary(self.booking)['balance_due'], today + timedelta(days=1))
        self.assertNotIn(reference, self.admin.get('/admin/payments?filter=overdue').data)

    def test_dashboard_overdue_amounts_link_to_their_booking_payments(self):
        today = datetime.now(ZoneInfo('Europe/London')).date()
        self.booking.status = 'Accepted'
        self.booking.total_event_cost = Decimal('135.00')
        older = self.fixture.fixture.booking('older@example.com', status='Accepted',
                                             event_date=today-timedelta(days=2), total_event_cost=Decimal('50'))
        due_today = self.fixture.fixture.booking('today@example.com', status='Accepted',
                                                 event_date=today, total_event_cost=Decimal('20'))
        main.db.session.add(Plan(booking_id=self.booking.id, balance_due=today-timedelta(days=1)))
        main.db.session.add(Entry(booking_id=self.booking.id, token='dashboard-deposit', amount=Decimal('67.50'),
                                  kind='payment', method='SumUp', paid_date=today-timedelta(days=7)))
        main.db.session.commit()

        response = self.admin.get('/admin/dashboard')
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn('href="/admin/payments?filter=overdue"', page)
        self.assertIn('&pound;117.50', page)
        self.assertIn('2 bookings past the balance due date', page)
        for booking, amount in [(self.booking, '67.50'), (older, '50.00')]:
            path = f'/admin/bookings/{booking.id}/payments'
            link = f'href="{path}"'
            self.assertEqual(page.count(link), 1)
            row = page.partition(link)[2].partition('</a>')[0]
            self.assertIn(booking.public_reference, row)
            self.assertIn(f'£{amount}', row)
            self.assertIn('Balance overdue', row)
            self.assertEqual(self.admin.get(path).status_code, 200)
        self.assertLess(page.index(f'/admin/bookings/{older.id}/payments'),
                        page.index(f'/admin/bookings/{self.booking.id}/payments'))
        due_today_link = f'href="/admin/bookings/{due_today.id}/payments"'
        self.assertIn(due_today_link, page)
        due_today_row = page.partition(due_today_link)[2].partition('</a>')[0]
        self.assertIn('<h3>Balance due</h3>', due_today_row)
        queue = self.admin.get('/admin/payments?filter=follow_up').get_data(as_text=True)
        self.assertIn('Payment follow-up', queue)
        self.assertIn('£67.50', queue)
        self.assertIn(self.booking.public_reference, queue)
        path = f'/admin/bookings/{self.booking.id}/payments'
        response = self.admin.post(path, data={'csrf_token': 'admin-token', 'action': 'log_payment_reminder'})
        self.assertTrue(response.location.endswith('/admin/payments?filter=follow_up'))
        queue = self.admin.get(response.location).get_data(as_text=True)
        self.assertIn(f'Last payment reminder &middot; {today:%d %b %Y}', queue)
        self.assertIn('Agreed total', self.admin.get(f'/admin/bookings/{self.booking.id}').get_data(as_text=True))

    def test_enquiry_status_reply_saved_and_emailed_once(self):
        self.client.post('/client/contact',data={'csrf_token':self.fixture.fixture.csrf(),'subject':'Access','message':'Where do we meet?'})
        enquiry=main.ClientEnquiry.query.one()
        path=f'/admin/enquiries/{enquiry.id}/update'
        with patch.object(main,'send_client_email',return_value=True) as send:
            self.admin.post(path,data={'csrf_token':'admin-token','status':'replied','reply':'Meet at the entrance.'})
            self.admin.post(path,data={'csrf_token':'admin-token','status':'resolved','reply':'Meet at the entrance.'})
            send.assert_called_once()
        self.assertEqual(main.db.session.get(Workflow,enquiry.id).status,'resolved')
        self.assertIn(b'Meet at the entrance.',self.client.get('/client/contact').data)
        self.assertEqual(main.app.test_client().post(path,data={'csrf_token':'admin-token'}).status_code,302)

    def test_booking_readiness_and_finance_checks(self):
        today = datetime.now(ZoneInfo('Europe/London')).date()
        self.booking.status = 'Accepted'
        self.booking.event_date = today + timedelta(days=1)
        self.booking.event_address = ''
        self.booking.total_event_cost = Decimal('0')
        main.db.session.add(Entry(booking_id=self.booking.id, token='review-readiness-payment', amount=Decimal('10'),
                                  kind='payment', method='Cash', paid_date=today))
        main.db.session.commit()
        details = self.admin.get(f'/admin/bookings/{self.booking.id}').get_data(as_text=True)
        for label in ('Event readiness', 'Venue details missing', 'Assignment needed', 'Review the booking price', 'Unpublished'):
            self.assertIn(label, details)
        queue = self.admin.get('/admin/payments?filter=finance_review').get_data(as_text=True)
        self.assertIn('Money received on a booking with a £0.00 total.', queue)
        self.assertIn(f'/admin/bookings/{self.booking.id}/payments', queue)

    def test_loyalty_correction_latest_first_and_no_reclaim(self):
        _, path1=self.fixture.event()
        self.fixture.post_scan(path1)
        _, path2=self.fixture.event()
        self.fixture.post_scan(path2)
        visits=loyalty_tests.Visit.query.order_by(loyalty_tests.Visit.id).all()
        self.admin.post(f'/admin/loyalty/visits/{visits[0].id}/reverse',data={'csrf_token':'admin-token','reason':'Wrong selection'})
        self.assertEqual(Correction.query.count(),0)
        for visit in reversed(visits):
            self.admin.post(f'/admin/loyalty/visits/{visit.id}/reverse',data={'csrf_token':'admin-token','reason':'Wrong selection'})
        self.assertEqual(Correction.query.count(),2)
        self.assertEqual(main.db.session.get(loyalty_tests.Balance,self.fixture.person.id).points,0)
        self.fixture.post_scan(path1)
        self.assertEqual(main.db.session.get(loyalty_tests.Balance,self.fixture.person.id).points,0)
        self.assertIn(b'Wrong selection',self.client.get(path1).data)

    def test_reminder_dry_run_delivery_deduplication_and_retry(self):
        self.booking.status='Accepted'
        self.booking.event_date=datetime.now(ZoneInfo('Europe/London')).date()+timedelta(days=1)
        main.db.session.add(main.BusinessSetting(key='public_app_url',value='https://example.com'))
        main.db.session.commit()
        function=main.app.extensions['send_due_reminders']
        self.assertEqual(len(function()),1)
        self.assertEqual(Reminder.query.count(),0)
        with patch.object(main,'send_client_email',return_value=False): function(dry_run=False)
        self.assertIsNone(Reminder.query.one().sent_at)
        with patch.object(main,'send_client_email',return_value=True) as send:
            function(dry_run=False)
            function(dry_run=False)
            send.assert_called_once()
        self.assertIsNotNone(Reminder.query.one().sent_at)

    def test_previews_history_backup_and_restore_with_synthetic_data(self):
        self.assertEqual(self.admin.get('/admin/email-preview/booking').status_code,200)
        self.assertEqual(self.admin.get('/admin/email-preview/reward').status_code,200)
        self.assertEqual(self.admin.get('/admin/email-history').status_code,200)
        self.assertEqual(self.admin.get('/admin/backups').status_code,200)
        self.assertEqual(self.admin.post('/admin/backups',data={}).status_code,400)
        response=self.admin.post('/admin/backups',data={'csrf_token':'admin-token'})
        self.assertEqual(response.status_code,200)
        with tempfile.TemporaryDirectory() as folder:
            backup=Path(folder)/'backup.db'
            backup.write_bytes(response.data)
            validate(backup)
            target=Path(folder)/'target.db'
            with closing(sqlite3.connect(target)) as connection:
                connection.execute('CREATE TABLE previous(value TEXT)')
                connection.execute("INSERT INTO previous VALUES ('preserved')")
                connection.commit()
            safety=restore(backup,target)
            validate(target)
            with closing(sqlite3.connect(safety)) as connection:
                self.assertEqual(connection.execute('SELECT value FROM previous').fetchone()[0],'preserved')
            invalid=Path(folder)/'invalid.db'
            invalid.write_text('not a database')
            with self.assertRaises(sqlite3.DatabaseError): validate(invalid)

if __name__=='__main__': unittest.main()
