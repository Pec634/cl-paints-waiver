import os
os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
import csv
from io import StringIO
from datetime import datetime, date
from unittest.mock import patch
import unittest
from flask import template_rendered
import app as main
import rewards
import reports
from test_admin_polish_browser import BrowserChecks, EDGE


class ReportsTest(unittest.TestCase):
    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_overview_breaks_down_dates_and_uses_detailed_y_ticks(self):
        for _ in range(10):
            self.booking(submitted_at=datetime(2026, 8, 15), status='Declined')
        self.booking(submitted_at=datetime(2026, 7, 1), event_date=date(2026, 9, 2), finish_time='10:30')
        _, page = self.data(dict(self.query, start='2026-08-01', end='2026-09-30'))
        BrowserChecks.browser(self, page.data, '''
            const breakdown = document.getElementById('report-trend-breakdown');
            const measure = document.getElementById('report-trend-measure');
            const booking = document.querySelector('[data-trend-panel="bookings"]');
            const values = (root, selector) => [...root.querySelectorAll(selector)].map(node => node.firstChild.textContent);
            const change = (field, value) => { field.value = value; field.dispatchEvent(new Event('change', {bubbles: true})); };
            assert(breakdown.value === 'week', 'Short multi-month ranges show a weekly breakdown');
            assert(values(booking, '.report-month-label').join(',') === 'Aug 2026,Sept 2026' ||
                   values(booking, '.report-month-label').join(',') === 'Aug 2026,Sep 2026', 'Group weeks under month names');
            assert(values(booking, '.report-y-tick').join(',') === '0,2,4,6,8,10', 'Use evenly spaced count ticks');
            change(breakdown, 'month');
            assert(values(booking, '.report-x-tick').length === 2, 'Switch back to the two monthly totals');
            change(breakdown, 'day');
            const details = booking.querySelector('details');
            details.open = true;
            details.dispatchEvent(new Event('toggle'));
            assert(booking.querySelectorAll('svg circle').length === 61, 'Draw one point per day in the selected period');
            assert(details.querySelectorAll('.report-bar-row').length === 61, 'Exact figures use the same breakdown');
            const chart = booking.querySelector('[data-line-chart]');
            assert(chart.scrollWidth > chart.clientWidth && chart.getBoundingClientRect().right <= innerWidth + 1,
                   'The chart scrolls within its panel at phone width');
            change(measure, 'workload');
            const workload = document.querySelector('[data-trend-panel="workload"]');
            assert(booking.hidden && !workload.hidden && values(workload, '.report-y-tick').includes('0.1'),
                   'Keep the chosen daily breakdown and show fractional hour ticks');
        ''', 390)

    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_targets_share_one_line_chart(self):
        _, page = self.data()
        BrowserChecks.browser(self, page.data, '''
            document.querySelector('[data-report-tab="targets"]').click();
            const container = document.querySelector('#report-target-line');
            assert(!container.hidden && container.querySelectorAll('svg').length === 1, 'expected one chart');
            assert(container.querySelectorAll('polyline').length === 7, 'expected one line for each metric');
            const toggle = container.querySelector('input[type="checkbox"]');
            toggle.click();
            assert(container.querySelector('g').getAttribute('display') === 'none', 'line toggle did not hide series');
            assert(document.querySelector('[aria-label="Exact report figures and targets"] tbody').rows.length === 7,
                'exact figures table is missing metrics');
        ''', 900)

    def setUp(self):
        self.context = main.app.app_context()
        self.context.push()
        main.db.drop_all()
        main.db.create_all()
        rewards.execute('DELETE FROM referrals')
        self.client = main.app.test_client()
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        self.query = {'period': 'custom', 'start': '2026-01-01', 'end': '2026-12-31'}

    def tearDown(self):
        self.context.pop()

    def booking(self, **extra):
        values = dict(request_type='booking', client_type='individual', first_name='Private',
            last_name='Client', date_of_birth=date(1990, 1, 1), is_over_18=True,
            ethnicity='Prefer not to say', religion='Prefer not to say',
            client_address='1 Private Road, London SW1A 1AA', phone='+447700900000', email='test@example.com',
            event_date=date(2026, 8, 1), single_date=True, start_time='10:00', finish_time='12:00',
            event_address='Venue, Leeds LS1 1AA', publicity_type='Private', charge_type='Client',
            location_type='Indoor', event_type='Birthday', theme='N/A', pitch_fee_required=False,
            payment_preference='Full payment', signature='Private Client', liability_acknowledged=True,
            terms_accepted_at=datetime(2026, 8, 1), terms_version='test', status='Accepted',
            submitted_at=datetime(2026, 6, 1), total_event_cost=90, travel_charge=10)
        values.update(extra)
        booking = main.Booking(**values)
        main.db.session.add(booking)
        main.db.session.commit()
        return booking

    def data(self, query=None):
        captured = []
        def capture(sender, template, context, **unused):
            captured.append(context)
        with template_rendered.connected_to(capture, main.app):
            response = self.client.get('/admin/reports', query_string=query or self.query)
        self.assertEqual(response.status_code, 200)
        return captured[-1], response

    def test_aggregates_and_location_deduplication(self):
        self.booking(promo_code='AbC23')
        self.booking(submitted_at=datetime(2026, 7, 1), status='Declined')
        self.booking(submitted_at=datetime(2025, 7, 1), email='outside@example.com')
        waiver = main.Waiver(waiver_reference='TEST', responsible_first_name='Private',
            responsible_last_name='Adult', responsible_email='adult@example.com', signed_date=datetime(2026, 5, 1),
            expiry_date=datetime(2027, 5, 1), event_name='Test', terms_version='test', terms_snapshot='Test', signature_text='Adult')
        main.db.session.add(waiver)
        main.db.session.flush()
        for age in [4, 12]:
            main.db.session.add(main.Participant(waiver_id=waiver.id, first_name='Child', last_name='Private', age=age, gender='Other'))
        main.db.session.commit()
        rewards.execute("INSERT INTO referrals(customer_name,code,original_event_date,expires_date,friend_event_date,reward_earned_date,status) VALUES ('Private','AbC23','2026-01-01','2027-01-01','2026-08-01','2026-08-01','earned')")
        data, response = self.data()
        self.assertEqual(data['booking_count'], 2)
        self.assertEqual(data['unique_clients'], 1)
        self.assertEqual(data['average_age'], 8)
        self.assertEqual(data['participant_count'], 2)
        self.assertEqual(data['estimated_value'], '100.00')
        self.assertEqual(data['areas'][0]['clients'], 1)
        self.assertEqual(data['areas'][0]['bookings'], 2)
        self.assertEqual(data['areas'][0]['outcode'], 'SW1A')
        self.assertEqual(sum(item['value'] for item in data['workload']), 4)
        self.assertEqual([item['value'] for item in data['referral_flow']], [1, 1, 1, 0])
        self.assertNotIn(b'1 Private Road', response.data)
        self.assertNotIn(b'test@example.com', response.data)
        venue, _ = self.data(dict(self.query, location='venue'))
        self.assertEqual(venue['areas'][0]['outcode'], 'LS1')

    def test_financial_year_comparison_and_saved_targets(self):
        from decimal import Decimal
        self.booking(submitted_at=datetime(2026, 6, 1), total_event_cost=180, travel_charge=20)
        self.booking(submitted_at=datetime(2025, 6, 1), total_event_cost=90, travel_charge=10)
        self.booking(submitted_at=datetime(2025, 11, 1), total_event_cost=500, travel_charge=0)
        with patch('report_targets.datetime') as clock:
            clock.now.return_value = datetime(2026, 10, 13)
            clock.combine.side_effect = datetime.combine
            clock.min = datetime.min
            data, page = self.data()
            targets = data['targets']
            self.assertEqual(targets['start'], date(2026, 4, 1))
            self.assertEqual(targets['previous_end'], date(2025, 10, 13))
            value = next(item for item in targets['metrics'] if item['key'] == 'estimated_value')
            self.assertEqual(value['current'], Decimal('200'))
            self.assertEqual(value['previous'], Decimal('100'))
            self.assertEqual(value['change'], 100)
            self.assertEqual(value['history'][0], Decimal('600'))
            self.assertIn(b'Booking outcomes', page.data)
            self.assertIn(b'Targets &amp; financial years', page.data)
            response = self.client.post('/admin/reports/targets', data={
                'csrf_token': targets['csrf'], 'year': '2026', 'estimated_value': '300', 'booking_count': '5'})
            self.assertEqual(response.status_code, 302)
            saved, _ = self.data()
            value = next(item for item in saved['targets']['metrics'] if item['key'] == 'estimated_value')
            self.assertEqual(value['target'], Decimal('300'))
            self.assertEqual(value['percent'], 66.7)
            self.assertEqual(value['status'], 'On track')
            chart = dict(zip(saved['targets']['comparison_labels'], value['comparison'], strict=True))
            self.assertEqual(chart['Current year to date'], Decimal('200'))
            self.assertEqual(chart['Annual target'], Decimal('300'))
            self.assertEqual(chart['Expected by today'], value['expected'])
            self.assertEqual(sum(label.endswith(' full year') for label in chart), 3)
            self.assertEqual(self.client.post('/admin/reports/targets', data={'year': '2026'}).status_code, 400)
            self.client.post('/admin/reports/targets', data={
                'csrf_token': targets['csrf'], 'year': '2026', 'booking_count': '1.5'})
            self.assertIn('300', main.db.session.get(main.BusinessSetting, 'report_targets_2026').value)

    def test_financial_year_boundaries_and_target_pace(self):
        from decimal import Decimal
        from report_targets import financial_year, progress
        self.assertEqual(financial_year(date(2026, 3, 31)), date(2025, 4, 1))
        self.assertEqual(financial_year(date(2026, 4, 1)), date(2026, 4, 1))
        self.assertEqual(progress(Decimal(10), None, 10, 365)['status'], 'No target set')
        self.assertEqual(progress(Decimal(10), Decimal(100), 200, 365)['status'], 'Behind pace')
        self.assertEqual(progress(Decimal(100), Decimal(100), 200, 365)['status'], 'Target achieved')
        self.assertEqual(progress(Decimal(0), Decimal(0), 200, 365)['percent'], 100)

    def test_targets_payments_use_paid_dates_and_subtract_refunds(self):
        from decimal import Decimal
        booking = self.booking()
        Entry = main.tool_models[1]
        for token, amount, kind, day in [('paid', 150, 'payment', date(2026, 5, 1)),
                                         ('refund', 20, 'refund', date(2026, 6, 1)),
                                         ('future', 100, 'payment', date(2026, 11, 1))]:
            main.db.session.add(Entry(booking_id=booking.id, token=token, amount=amount, kind=kind,
                                     method='Cash', note='', paid_date=day))
        main.db.session.commit()
        with patch('report_targets.datetime') as clock:
            clock.now.return_value = datetime(2026, 10, 13)
            clock.combine.side_effect = datetime.combine
            clock.min = datetime.min
            data, _ = self.data(dict(self.query, setting='Public'))
        payment = next(item for item in data['targets']['metrics'] if item['key'] == 'net_payments')
        self.assertEqual(payment['current'], Decimal('130'))
        self.assertEqual(data['booking_count'], 0)

    def test_repeat_customers_use_history_email_identity_and_selected_setting(self):
        self.booking(email='RETURN@example.com', submitted_at=datetime(2025, 6, 1))
        self.booking(email=' return@example.com ', submitted_at=datetime(2026, 6, 1))
        self.booking(email='pending@example.com', status='Declined', submitted_at=datetime(2025, 6, 1))
        self.booking(email='pending@example.com', status='Under Review')
        self.booking(email='new@example.com')
        self.booking(email='new@example.com', submitted_at=datetime(2027, 1, 1))
        self.booking(email='no-current-request@example.com', submitted_at=datetime(2025, 6, 1))
        self.booking(email='no-current-request@example.com', submitted_at=datetime(2025, 7, 1))
        self.booking(email='cross-setting@example.com', publicity_type='Public', submitted_at=datetime(2025, 6, 1))
        self.booking(email='cross-setting@example.com', publicity_type='Private')
        data, page = self.data()
        self.assertEqual(data['loyal_clients'], 2)
        self.assertEqual(data['repeat_clients'], 3)
        self.assertEqual(data['repeat_requests'], 3)
        self.assertIn(b'Loyal customers', page.data)
        private, _ = self.data(dict(self.query, setting='Private'))
        self.assertEqual(private['loyal_clients'], 1)
        self.assertEqual(private['repeat_clients'], 2)
        self.assertEqual(private['repeat_requests'], 2)
        export = self.client.get('/admin/reports/export', query_string=self.query)
        self.assertIn(b'Summary,loyal_clients,2', export.data)
        self.assertIn(b'Summary,repeat_clients,3', export.data)
        self.assertNotIn(b'pending@example.com', export.data)

    def test_csv_and_invalid_dates_and_authentication(self):
        self.booking(event_type='=DANGEROUS()')
        response = self.client.get('/admin/reports/export', query_string=self.query)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"'=DANGEROUS()", response.data)
        self.assertNotIn(b'Private Road', response.data)
        parsed = list(csv.reader(StringIO(response.data.decode('utf-8-sig'))))
        self.assertEqual(parsed[0], ['Report', 'Category', 'Value', 'Start date', 'End date'])
        invalid = dict(self.query, start='2027-01-01')
        self.assertEqual(self.client.get('/admin/reports/export', query_string=invalid).status_code, 400)
        self.assertIn(b'start date must', self.client.get('/admin/reports', query_string=invalid).data)
        outsider = main.app.test_client()
        for path in ['/admin/reports', '/admin/reports/export']:
            self.assertEqual(outsider.get(path).status_code, 302)
        self.assertEqual(outsider.post('/admin/reports/locations/refresh').status_code, 302)

    def test_location_refresh_and_cache(self):
        self.booking()
        with patch.object(reports, 'lookup_outcode', return_value={'latitude': 51.5, 'longitude': -0.1, 'town': 'London'}) as lookup:
            self.assertEqual(self.client.post('/admin/reports/locations/refresh', data=self.query).status_code, 302)
            lookup.assert_called_once_with('SW1A')
            self.client.post('/admin/reports/locations/refresh', data=self.query)
            self.assertEqual(lookup.call_count, 1)
        data, _ = self.data()
        self.assertEqual(data['markers'][0]['latitude'], 51.5)

    def test_missing_locations_and_multi_date_workload(self):
        import json
        self.booking(client_address='No postcode', event_schedule=json.dumps({'events': [
            {'date': '2026-08-01', 'start_time': '10:00', 'finish_time': '12:00', 'event_address': 'Leeds LS1 1AA'},
            {'date': '2026-09-01', 'start_time': '10:00', 'finish_time': '13:00', 'event_address': 'London SW1A 1AA'}]}))
        data, _ = self.data()
        self.assertEqual(data['missing_addresses'], 1)
        self.assertEqual(sum(item['value'] for item in data['workload']), 5)
        self.assertEqual(reports.extract_outcode('London SW1A1AA'), 'SW1A')
        self.assertIsNone(reports.extract_outcode('No postcode'))

    def test_trend_breakdowns_keep_dates_filters_and_empty_periods(self):
        self.booking(publicity_type='Public', submitted_at=datetime(2026, 8, 31, 22),
            event_date=date(2026, 9, 2), finish_time='11:30')
        self.booking(publicity_type='Public', submitted_at=datetime(2026, 7, 31),
            event_date=date(2026, 9, 9), finish_time='10:45')
        self.booking(publicity_type='Private', submitted_at=datetime(2026, 9, 6),
            event_date=date(2026, 9, 6))
        waiver = main.Waiver(waiver_reference='TREND', responsible_first_name='Private',
            responsible_last_name='Adult', responsible_email='adult@example.com',
            signed_date=datetime(2026, 9, 1), expiry_date=datetime(2027, 9, 1),
            event_name='Test', terms_version='test', terms_snapshot='Test', signature_text='Adult')
        main.db.session.add(waiver)
        main.db.session.flush()
        main.db.session.add(main.Participant(waiver_id=waiver.id,
            first_name='Child', last_name='Private', age=12, gender='Other'))
        main.db.session.commit()

        query = dict(self.query, start='2026-08-27', end='2026-09-09', setting='Public')
        data, _ = self.data(query)
        breakdowns = data['trend_breakdowns']
        daily = {measure: {row['label']: row['value'] for row in rows}
                 for measure, rows in breakdowns['day'].items()}
        self.assertEqual(len(daily['bookings']), 14)
        self.assertEqual(daily['bookings']['2026-08-27'], 0)
        self.assertEqual(daily['bookings']['2026-08-31'], 1)
        self.assertEqual(daily['bookings']['2026-09-06'], 0)
        self.assertEqual(daily['waivers']['2026-09-01'], 1)
        self.assertEqual(daily['participants']['2026-09-01'], 1)
        self.assertEqual(daily['workload']['2026-09-02'], 1.5)
        self.assertEqual(daily['workload']['2026-09-09'], 0.75)
        self.assertEqual(breakdowns['week']['workload'], [
            {'label': '2026-08-27', 'end': '2026-08-30', 'value': 0},
            {'label': '2026-08-31', 'end': '2026-09-06', 'value': 1.5},
            {'label': '2026-09-07', 'end': '2026-09-09', 'value': 0.75},
        ])
        self.assertEqual([row['value'] for row in data['booking_trend']], [1, 0])
        self.assertEqual([row['value'] for row in data['workload']], [0, 2.25])

        private, _ = self.data(dict(query, setting='Private'))
        for resolution in ('day', 'week'):
            for measure in ('waivers', 'participants'):
                self.assertFalse(any(row['value'] for row in private['trend_breakdowns'][resolution][measure]))

    def test_public_private_filters(self):
        import json
        self.booking(publicity_type='Private')
        self.booking(publicity_type='Public', email='public@example.com')
        self.booking(email='mixed@example.com', event_schedule=json.dumps({'events': [
            {'date': '2026-08-01', 'start_time': '10:00', 'finish_time': '12:00', 'event_address': 'Leeds LS1 1AA', 'publicity_type': 'Private'},
            {'date': '2026-09-01', 'start_time': '10:00', 'finish_time': '13:00', 'event_address': 'London SW1A 1AA', 'publicity_type': 'Public'}]}))
        public, _ = self.data(dict(self.query, setting='Public'))
        private, _ = self.data(dict(self.query, setting='Private'))
        self.assertEqual(public['booking_count'], 2)
        self.assertEqual(private['booking_count'], 2)
        self.assertEqual(sum(item['value'] for item in public['workload']), 5)
        self.assertEqual(sum(item['value'] for item in private['workload']), 4)
        comparison = {item['label']: item['value'] for item in public['setting_comparison']}
        self.assertEqual(comparison, {'Private': 1, 'Public': 1, 'Mixed public/private': 1})
        export = self.client.get('/admin/reports/export', query_string=dict(self.query, setting='Public'))
        self.assertIn(b'Event setting,Public', export.data)

    def test_private_hides_waiver_and_age_reports(self):
        _, response = self.data(dict(self.query, setting='Private'))
        details = response.data.split(b'data-report-view="details"', 1)[1].split(b'data-report-view="locations"', 1)[0]
        for title in [b'Waivers signed', b'Participants recorded', b'Average participant age',
                      b'Participant age bands', b'Waivers over time', b'Participants over time']:
            self.assertNotIn(title, details)
        export = self.client.get('/admin/reports/export', query_string=dict(self.query, setting='Private'))
        for field in [b'waiver_count', b'participant_count', b'average_age', b'waiver_trend', b'participant_trend', b'ages,']:
            self.assertNotIn(field, export.data)
        _, public = self.data(dict(self.query, setting='Public'))
        self.assertIn(b'Waivers signed', public.data)


if __name__ == '__main__':
    unittest.main()
