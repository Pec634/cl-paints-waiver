import unittest
import json
import re
from datetime import datetime
from unittest.mock import patch
import test_client_portal as fixtures
import test_native_form_browser as browsers


class PublicWebsiteTest(unittest.TestCase):
    def test_availability_requires_only_date_and_times(self):
        page = self.client.get('/booking/calendar')
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('name="address"', page.text)
        self.assertNotIn('name="event_type"', page.text)
        self.assertNotIn('maps.googleapis.com', page.text)
        self.assertIn('Check this date', page.text)
        form = self.client.get('/booking').text
        self.assertNotIn('id="booking-check-dates"', form)
        self.assertIn('Availability is checked automatically', form)
        response = self.client.post('/api/bookings/availability-check', json={
            'date': '2099-01-01', 'start_time': '10:00', 'finish_time': '12:00'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json['available'])
        self.assertIn('This date and time is available.', response.json['message'])
        self.assertIn('Your booking is not confirmed', response.json['message'])
        response = self.client.post('/api/bookings/availability-check', json={
            'date': '2099-01-01', 'start_time': '12:00', 'finish_time': '10:00'})
        self.assertEqual(response.status_code, 400)

    def test_availability_rejects_start_times_that_have_already_passed(self):
        with patch.object(fixtures.main, 'booking_local_now', return_value=datetime(2040, 7, 20, 11, 15)):
            for start in ('11:00', '11:15'):
                response = self.client.post('/api/bookings/availability-check', json={
                    'date': '2040-07-20', 'start_time': start, 'finish_time': '13:30'})
                self.assertEqual(response.status_code, 400)
                self.assertIn('already passed', response.json['error'])
                self.assertNotIn('available', response.json)
            response = self.client.post('/api/bookings/availability-check', json={
                'date': '2040-07-20', 'start_time': '11:30', 'finish_time': '13:30'})
            self.assertTrue(response.json['available'])

    @unittest.skipUnless(browsers.EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_booking_form_shows_age_error_before_review(self):
        with patch.object(fixtures.main, 'booking_local_now', return_value=datetime(2040, 7, 20, 11, 15)):
            markup = self.client.get('/booking').data
        browsers.NativeFormBrowserTest().browser(markup, '''
            const form = document.querySelector('.booking-form');
            const dob = form.elements.date_of_birth;
            const error = document.getElementById('bookingBirthDateError');
            assert(dob.max === '2022-07-20', 'Incorrect 18th birthday cutoff');
            dob.value = '2022-07-21';
            input(dob);
            assert(!dob.checkValidity(), 'Under-18 date must be rejected by the form');
            assert(error.textContent.includes('18 or over'), 'Age message missing beside the field');
            assert(!document.getElementById('bookingReviewDialog').open, 'Review should not open');
            dob.value = '2022-07-20';
            input(dob);
            assert(dob.checkValidity() && !error.textContent, '18th birthday should clear the field error');
            form.elements.client_type.value = 'business';
            change(form.elements.client_type);
            dob.value = '';
            input(dob);
            assert(dob.checkValidity(), 'Business booking should still allow a blank birth date');
        ''', width=390)

    def test_availability_reports_overlapping_confirmed_booking(self):
        booking = fixtures.main.Booking(status='Accepted')
        calendar_row = dict(booking=booking, occupied_start=datetime(2099, 1, 1, 10),
                            occupied_end=datetime(2099, 1, 1, 12))
        with patch.dict(fixtures.main.app.extensions, calendar_rows=lambda: [calendar_row]):
            response = self.client.post('/api/bookings/availability-check', json={
                'date': '2099-01-01', 'start_time': '09:00', 'finish_time': '11:00'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json['available'])
        self.assertEqual(response.json['message'], 'This date and time is unavailable. Please choose another date or time.')
        self.assertTrue(response.json['alternatives'])
        self.assertNotIn('booking', {key for slot in response.json['alternatives'] for key in slot})
        for slot in response.json['alternatives']:
            start = datetime.fromisoformat(f"{slot['date']}T{slot['start_time']}")
            finish = datetime.fromisoformat(f"{slot['date']}T{slot['finish_time']}")
            self.assertFalse(start < calendar_row['occupied_end'] and finish > calendar_row['occupied_start'])

    def test_service_booking_links_prefill_event_setting_and_payment_type(self):
        services = self.client.get('/services').get_data(as_text=True)
        for service, setting, payer in [('private', 'Private', 'Client'), ('public', 'Public', 'Customers')]:
            self.assertIn(f'/booking?service={service}', services)
            page = self.client.get(f'/booking?service={service}').get_data(as_text=True)
            field = re.search(r'id="eventScheduleInput" value="([^"]*)"', page)[1]
            from html import unescape
            day = json.loads(unescape(field))['events'][0]
            self.assertEqual((day['publicity_type'], day['charge_type']), (setting, payer))

    @unittest.skipUnless(browsers.EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_booking_form_checks_dates_and_applies_an_alternative(self):
        markup = self.client.get('/booking?service=public').data
        browsers.NativeFormBrowserTest().browser(markup, """
            const day = document.querySelector('[data-event-day]');
            const field = name => day.querySelector('[data-event-field="' + name + '"]');
            assert(field('publicity_type').value === 'Public', 'The public service was not preselected');
            assert(field('charge_type').value === 'Customers', 'The charging choice was not preselected');
            field('date').value = '2099-02-04';
            field('start_time').value = '10:00';
            field('finish_time').value = '12:00';
            input(field('finish_time'));
            await new Promise(resolve => setTimeout(resolve, 600));
            assert(day.querySelector('.booking-slot-result[data-available="false"]'), 'Unavailable state not marked');
            const alternative = day.querySelector('[data-slot-availability] button');
            assert(alternative, 'The automatic check did not offer the alternative');
            alternative.click();
            assert(field('start_time').value === '11:00', 'Selecting a slot did not update the start');
            assert(field('finish_time').value === '13:00', 'Selecting a slot did not update the finish');
            assert(!day.querySelector('[data-available]'), 'Old status persists after input changes');
            await new Promise(resolve => setTimeout(resolve, 600));
            assert(day.querySelector('.booking-slot-result[data-available="true"]'), 'Available state not marked');
        """, setup="""
            const fetchLive = window.fetch;
            window.fetch = (url, options) => String(url).includes('availability-check')
                ? Promise.resolve(new Response(JSON.stringify(JSON.parse(options.body).start_time === '11:00'
                    ? {available: true, message: 'This date and time is available.'}
                    : {available: false, message: 'This date and time is unavailable.',
                       alternatives: [{date: '2099-02-04', start_time: '11:00', finish_time: '13:00'}]}),
                    {headers: {'Content-Type': 'application/json'}}))
                : fetchLive(url, options);
        """)

    def setUp(self):
        self.fixture=fixtures.ClientPortalTest();self.fixture.setUp()
        self.client=fixtures.main.app.test_client()

    def tearDown(self):self.fixture.tearDown()

    def test_public_pages_and_private_admin(self):
        for path in ['/','/services','/about','/gallery','/contact']:
            page=self.client.get(path)
            self.assertEqual(page.status_code,200)
            self.assertEqual(page.data.count(b'<h1>'),1)
            self.assertIn(b'name="description"',page.data)
            self.assertIn(b'href="/booking"',page.data)
            self.assertIn(b'href="/client/login"',page.data)
        self.assertEqual(self.client.get('/admin/dashboard').status_code,302)

    @unittest.skipUnless(browsers.EDGE.is_file(),'Microsoft Edge is not installed')
    def test_home_fits_phone(self):
        browsers.NativeFormBrowserTest().browser(self.client.get('/').data, '''
            assert(document.documentElement.scrollWidth<=innerWidth,'Homepage fits phone');
            assert(document.querySelector('.hero-photo img').complete,'Hero photo loads');
            assert(document.querySelector('.hero-photo img').naturalWidth>0,'Hero image available');
            assert(document.querySelector('nav a[aria-current="page"]').textContent==='Home','Current page identified');
            const menu=document.querySelector('.website-menu-toggle');
            menu.click();
            assert(menu.getAttribute('aria-expanded')==='true','Mobile menu expands');
            document.querySelector('.hero-photo .photo-expand').click();
            assert(document.querySelector('.website-lightbox').open,'Photo opens full size');
            document.querySelector('.website-lightbox button').click();
            assert(!document.querySelector('.website-lightbox').open,'Photo can close');
        ''',width=390)

    def test_studio_public_and_old_link_redirects(self):
        page=self.client.get('/face-paint-studio')
        self.assertEqual(page.status_code,200)
        self.assertIn(b'data-player="guest"',page.data)
        self.assertNotIn(b'<form id="studio-community-share"',page.data)
        self.assertIn(b'Sign in to share your design',page.data)
        self.assertEqual(self.client.get('/client/face-paint-studio').location,'/face-paint-studio')

    @unittest.skipUnless(browsers.EDGE.is_file(),'Microsoft Edge is not installed')
    def test_studio_header_buttons_visible(self):
        for width in [1280,390]:
            browsers.NativeFormBrowserTest().browser(self.client.get('/face-paint-studio').data, '''
                const menu=document.querySelector('.website-menu-toggle');
                if(getComputedStyle(menu).display!=='none')menu.click();
                const booking=document.querySelector('.site-header a[href="/booking"]');
                const style=getComputedStyle(booking),rect=booking.getBoundingClientRect();
                assert(rect.width>0 && rect.height>0 && rect.right<=innerWidth,'Booking button visible and fits screen');
                assert(style.color!==style.backgroundColor,'Booking text contrasts with background');
                const portal=document.querySelector('.site-header .button.light');
                assert(getComputedStyle(portal).color!==getComputedStyle(portal).backgroundColor,'Client portal text visible');
            ''',width=width)

    @unittest.skipUnless(browsers.EDGE.is_file(),'Microsoft Edge is not installed')
    def test_next_steps_count_visible_when_collapsed(self):
        self.fixture.signup()
        browsers.NativeFormBrowserTest().browser(self.fixture.client.get('/client/').data, '''
            const panel=document.querySelector('.portal-next-steps');
            const folder=panel.closest('details');
            const badge=folder.querySelector('summary .client-dashboard-action-count');
            assert(!folder.open,'Next steps starts collapsed');
            assert(badge && badge.getBoundingClientRect().width>0,'Action count visible when collapsed');
            assert(badge.textContent.trim()===panel.querySelector('.dashboard-count').textContent.trim(),'Summary shows current action total');
            assert(badge.getAttribute('aria-label').includes('outstanding action'),'Count has accessible meaning');
        ''',width=390)

    def test_search_metadata_and_legacy_links(self):
        page = self.client.get('/', base_url='https://preview.example').get_data(as_text=True)
        self.assertIn('rel="canonical" href="https://my.clpaints.com/"', page)
        schema = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S).group(1))
        self.assertEqual(schema['@type'], 'LocalBusiness')
        self.assertEqual(schema['areaServed'], ['Doncaster', 'South Yorkshire'])
        self.assertNotIn('aggregateRating', schema)
        self.assertIn('property="og:image"', page)
        self.assertIn('Football cheek painting', page)
        self.assertIn('<section class="section"><h2>From your idea', page)
        for old, new in [('/home','/'),('/home/','/'),('/gallery-1','/gallery'),('/gallery-1/','/gallery'),('/about-us/','/about')]:
            response = self.client.get(old)
            self.assertEqual(response.status_code, 301)
            self.assertEqual(response.location, new)
        self.assertIn(b'https://my.clpaints.com/gallery', self.client.get('/sitemap.xml').data)
        self.assertIn(b'Sitemap: https://my.clpaints.com/sitemap.xml', self.client.get('/robots.txt').data)
        self.assertIn('noindex', self.client.get('/client/login').headers['X-Robots-Tag'])
        self.assertNotIn('X-Robots-Tag', self.client.get('/').headers)
