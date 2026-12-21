import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from unittest.mock import patch
import test_loyalty as fixtures
from pos import parse_items
from test_admin_polish_browser import BrowserChecks, EDGE

main = fixtures.main


class PosTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LoyaltyTest()
        self.fixture.setUp()
        self.admin = self.fixture.admin
        self.env = patch.dict(os.environ, SUMUP_API_KEY='test-key', SUMUP_MERCHANT_CODE='MERCHANT',
                              SUMUP_POS_AFFILIATE_KEY='affiliate')
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.fixture.tearDown()

    def create(self, method='Cash', **extra):
        data = dict(csrf_token='admin-token', sale_token='a' * 24, method=method,
            cash_tender='20.00',
            items=json.dumps([dict(name='Face painting', quantity=2, price='7.50')]))
        data.update(extra)
        return self.admin.post('/admin/pos/sales', data=data)

    def test_search_is_staff_only_and_covers_participant_adult_email_reference(self):
        self.assertEqual(main.app.test_client().get('/admin/pos?q=Alex').status_code, 302)
        for query in ['Alex', 'Test Client', self.fixture.account.email, 'SOURCE']:
            page = self.admin.get('/admin/pos', query_string={'q':query})
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'Link to sale', page.data)
            self.assertNotIn(b'Original signature', page.data)
            self.assertEqual(page.headers['Cache-Control'], 'no-store')
        self.assertNotIn(b'Link to sale', self.admin.get('/admin/pos?q=%25').data)
        self.fixture.waiver.expiry_date = datetime.utcnow() - timedelta(days=2)
        main.db.session.commit()
        page = self.admin.get('/admin/pos?q=Alex')
        self.assertIn(b'Expired', page.data)
        self.assertNotIn(b'Link to sale', page.data)
        self.fixture.waiver.is_archived = True
        main.db.session.commit()
        self.assertNotIn(b'SOURCE', self.admin.get('/admin/pos?q=Alex').data)

    def test_extra_time_is_one_verified_till_sale_with_linked_booking_receipt(self):
        now = datetime.now(ZoneInfo('Europe/London')).replace(hour=14, minute=0, second=0, microsecond=0)
        booking = self.fixture.fixture.booking(self.fixture.account.email, status='Accepted',
            event_date=now.date(), start_time='12:00', finish_time='14:00')
        path = '/admin/pos/extra-time'
        form = dict(csrf_token='admin-token', booking_day=f'{booking.id}:0',
                    duration='30:22.50', client_agreed='yes')
        with patch('booking_extensions.datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            self.assertIn(booking.public_reference.encode(), self.admin.get(path).data)
            response = self.admin.post(path, data=form)
            sale = main.PosSale.query.one()
            self.assertEqual(sale.booking_id, booking.id)
            self.assertEqual(response.location, self.admin.post(path, data=form).location)
            self.assertEqual(main.booking_schedule_events(booking)[0]['finish_time'], '14:00')
            timing = self.admin.get('/admin/pos/event-timing').get_json()
            tracked = next(row for row in timing['bookings'] if row['key'] == f'{booking.id}:0')
            self.assertEqual((tracked['local_finish'], tracked['extra']), ('14:00',0))
            sale_path = f'/admin/pos/sales/{sale.id}'
            self.assertIn(b'sumupmerchant://pay', self.admin.post(sale_path + '/start', data=form).data)
            payment = dict(status='SUCCESSFUL', currency='GBP', amount='22.50',
                           transaction_code='EXTRA-TEST', foreign_transaction_id=sale.reference,
                           timestamp=now.astimezone(timezone.utc).isoformat())
            with patch('pos.reader_transaction', return_value=payment):
                for _ in range(2):
                    self.assertEqual(self.admin.post(sale_path + '/verify', data=form).status_code, 302)

        self.assertEqual(main.PosSale.query.count(), 1)
        self.assertEqual(main.tool_models[1].query.count(), 0)
        self.assertEqual(main.booking_schedule_events(booking)[0]['finish_time'], '14:30')
        timing = self.admin.get('/admin/pos/event-timing')
        self.assertEqual(timing.headers['Cache-Control'], 'no-store')
        tracked = next(row for row in timing.get_json()['bookings'] if row['key'] == f'{booking.id}:0')
        self.assertEqual((tracked['local_finish'], tracked['extra']), ('14:30',30))
        self.assertEqual(main.app.test_client().get('/admin/pos/event-timing').status_code, 302)
        event = main.Event(name='Linked display test', event_date=now.date(), booking_id=booking.id,
                           booking_day_number=1, status='Open')
        main.db.session.add(event);main.db.session.commit()
        timing = self.admin.get('/admin/pos/event-timing').get_json()
        self.assertEqual(timing['trading'][str(event.id)]['extra'],30)
        self.assertEqual(timing['trading'][str(event.id)]['local_finish'],'14:30')
        self.assertFalse(any(row['key']==f'{booking.id}:0' for row in timing['bookings']))
        self.assertIn(b'New finish 14:30', self.admin.get(sale_path).data)
        receipt = f'/client/booking-extension-receipts/{sale.id}'
        self.assertEqual(main.app.test_client().get(receipt).status_code, 302)
        self.assertIn(b'EXTRA-TEST', self.fixture.client.get(receipt).data)
        self.assertIn(receipt.encode(), self.fixture.client.get(f'/client/bookings/{booking.id}').data)
        income = self.admin.get('/admin/income', query_string={'tax_year': 'all', 'q': 'EXTRA-TEST'})
        self.assertEqual(income.status_code, 200)
        self.assertIn(booking.public_reference.encode(), income.data)
        self.assertEqual(main.booking_original_schedule(booking)[0]['finish_time'], '14:00')

    def test_extra_time_paid_after_a_conflict_requires_review(self):
        now = datetime.now(ZoneInfo('Europe/London')).replace(hour=14, minute=0, second=0, microsecond=0)
        booking = self.fixture.fixture.booking(self.fixture.account.email, status='Accepted',
            event_date=now.date(), start_time='12:00', finish_time='14:00')
        form = dict(csrf_token='admin-token', booking_day=f'{booking.id}:0', duration='30:22.50', client_agreed='yes')
        path = '/admin/pos/extra-time'
        with patch('booking_extensions.datetime', wraps=datetime) as clock:
            clock.now.return_value = now - timedelta(minutes=1)
            self.assertIn(b'Stop at the agreed finish time', self.admin.post(path, data=form).data)
            self.assertEqual(main.PosSale.query.count(), 0)
            clock.now.return_value = now
            self.admin.post(path, data=form)
            sale = main.PosSale.query.one()
            sale_path = f'/admin/pos/sales/{sale.id}'
            self.assertIn(b'sumupmerchant://pay', self.admin.post(sale_path + '/start', data=form).data)
            main.db.session.add(main.tool_models[2](starts_at=now.replace(tzinfo=None) + timedelta(minutes=15),
                ends_at=now.replace(tzinfo=None) + timedelta(hours=1), reason='Booked during checkout'))
            main.db.session.commit()
            result = dict(status='SUCCESSFUL', currency='GBP', amount='22.50',
                transaction_code='EXTRA-CONFLICT', foreign_transaction_id=sale.reference,
                timestamp=now.astimezone(timezone.utc).isoformat())
            with patch('pos.reader_transaction', return_value=result):
                self.admin.post(sale_path + '/verify', data=form)
            self.assertEqual(sale.status, 'Paid')
            self.assertIsNone(sale.booking_extension.confirmed_finish)
            self.assertIn(b'Review this booking before resuming', self.admin.get(sale_path).data)
            self.assertEqual(main.booking_schedule_events(booking)[0]['finish_time'], '14:00')
            tracked = next(row for row in self.admin.get('/admin/pos/event-timing').get_json()['bookings']
                           if row['key'] == f'{booking.id}:0')
            self.assertEqual((tracked['local_finish'], tracked['extra']), ('14:00',0))
            self.assertIn(b'overlaps another booking', self.admin.get('/admin/payments?filter=finance_review').data)

    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_extra_time_quote_shows_booking_and_card_price_in_browser(self):
        today = datetime.now(ZoneInfo('Europe/London')).date()
        booking = self.fixture.fixture.booking(self.fixture.account.email, status='Accepted',
            event_date=today, start_time='12:00', finish_time='14:00')
        markup = self.admin.get('/admin/pos/extra-time', query_string={'booking_day': f'{booking.id}:0'}).data
        BrowserChecks.browser(self, markup, """
            const form = document.querySelector('#pos-extra-time');
            assert(form.elements.booking_day.value.endsWith(':0'), 'Booking day was not selected');
            assert(form.elements.duration.value === '15:11.25', 'Initial price mismatch');
            form.elements.duration.value = '30:22.50';
            change(form.elements.duration);
            assert(form.elements.duration.selectedOptions[0].textContent.includes('£22.50'), 'Charge is not visible');
            assert(document.querySelector('#pos-extra-time-finish').textContent, 'Finish estimate is missing');
            assert(!form.elements.client_agreed.checked, 'Client confirmation must be explicit');
        """, 900)

    def test_cash_totals_idempotency_csrf_and_consent_history(self):
        self.assertEqual(self.create(csrf_token='bad').status_code, 400)
        result = self.create(waiver_id=str(self.fixture.waiver.id))
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.admin.get(result.location).status_code, 200)
        self.create()
        sale = main.PosSale.query.one()
        self.assertEqual(str(sale.amount), '15.00')
        self.assertEqual(sale.status, 'Paid')
        self.assertEqual(sale.waiver_id, self.fixture.waiver.id)
        self.assertEqual(self.admin.post(f'/admin/waivers/{sale.waiver_id}/delete',
                                        headers={'X-CSRF-Token': 'admin-token'}).status_code, 409)

    def test_invalid_prices_and_waiver_are_rejected(self):
        for price in ['NaN', 'Infinity', '-1', '0', '1.001', '100000']:
            with self.assertRaises(ValueError):
                parse_items(json.dumps([dict(name='Test', quantity=1, price=price)]))
        for quantity in ['1.2', 0, 1000]:
            with self.assertRaises(ValueError):
                parse_items(json.dumps([dict(name='Test', quantity=quantity, price='1.00')]))
        self.fixture.waiver.expiry_date = datetime.utcnow() - timedelta(days=2)
        main.db.session.commit()
        self.create(waiver_id=str(self.fixture.waiver.id))
        self.assertEqual(main.PosSale.query.count(), 0)

    def test_card_launch_once_verify_exact_provider_payment(self):
        self.create('Card')
        sale = main.PosSale.query.one()
        start = f'/admin/pos/sales/{sale.id}/start'
        verify = f'/admin/pos/sales/{sale.id}/verify'
        self.assertEqual(self.admin.post(verify, data={'csrf_token':'admin-token'}).status_code, 409)
        response = self.admin.post(start, data={'csrf_token':'admin-token'})
        self.assertIn(b'sumupmerchant://pay/1.0?', response.data)
        self.assertNotIn(b'test-key', response.data)
        self.assertEqual(self.admin.post(start, data={'csrf_token':'admin-token'}).status_code, 302)
        self.assertEqual(sale.status, 'Awaiting verification')
        good = dict(status='SUCCESSFUL', currency='GBP', amount=15,
            foreign_transaction_id=sale.reference, transaction_code='TX123')
        for changes in [dict(status='PENDING'), dict(currency='EUR'), dict(amount=1), dict(foreign_transaction_id='wrong'), dict(merchant_code='WRONG')]:
            with patch('pos.reader_transaction', return_value={**good, **changes}):
                self.admin.post(verify, data={'csrf_token':'admin-token'})
            self.assertEqual(sale.status, 'Awaiting verification')
        with patch('pos.reader_transaction', return_value=good) as provider:
            self.admin.post(verify, data={'csrf_token':'admin-token'})
            self.admin.post(verify, data={'csrf_token':'admin-token'})
        provider.assert_called_once_with('MERCHANT', sale.reference)
        self.assertEqual(sale.status, 'Paid')
        self.assertEqual(sale.transaction_code, 'TX123')

    def test_one_tap_card_flow_and_verified_confirmation(self):
        response=self.create('Card')
        self.assertIn('start_reader=1',response.location)
        sale=main.PosSale.query.one();path=f'/admin/pos/sales/{sale.id}'
        headers = {'User-Agent': 'CLPaintsPOSAndroid/0.3.0 SumUpNative/2'}
        self.assertIn(b'data-auto-start="true"',self.admin.get(response.location, headers=headers).data)
        start=self.admin.post(path+'/start',data={'csrf_token':'admin-token'})
        self.assertIn(b'data-reader-launch',start.data)
        self.assertIn(b'skip-screen-success=true',start.data)
        self.assertNotIn(b'data-payment-time-left',start.data)
        pending=self.admin.get(path+'?confirmed=1').data
        self.assertNotIn(b'Payment successful',pending)
        self.assertNotIn(b'data-reader-launch',pending)
        with patch('pos.reader_transaction',side_effect=ValueError('Still pending')):
            response=self.admin.post(path+'/verify',data={'csrf_token':'admin-token'},headers={'Accept':'application/json'})
        self.assertEqual(response.json['status'],'Awaiting verification')
        self.assertIsNone(response.json['next_url'])
        good=dict(status='SUCCESSFUL',currency='GBP',amount=15,foreign_transaction_id=sale.reference,transaction_code='AUTO-TX')
        with patch('pos.reader_transaction',return_value=good) as provider:
            response=self.admin.post(path+'/verify',data={'csrf_token':'admin-token'},headers={'Accept':'application/json'})
            self.admin.post(path+'/verify',data={'csrf_token':'admin-token'},headers={'Accept':'application/json'})
        provider.assert_called_once()
        self.assertEqual(response.json['status'],'Paid')
        self.assertIn('confirmed=1',response.json['next_url'])
        confirmation=self.admin.get(response.json['next_url']).data
        self.assertIn(b'Payment successful',confirmation)
        self.assertIn(b'data-paid-confirmed="true"',confirmation)
        self.assertNotIn(b'data-paid-confirmed',self.admin.get(path).data)

    def test_reader_return_uses_transaction_code_but_verifies_sale_reference(self):
        self.create('Card')
        sale = main.PosSale.query.one()
        path = f'/admin/pos/sales/{sale.id}'
        self.admin.post(path+'/start', data={'csrf_token': 'admin-token'})
        self.assertGreater(sale.next_verification_at, datetime.utcnow())
        payload = {'csrf_token': 'admin-token', 'transaction_code': 'TX123'}
        headers = {'Accept': 'application/json'}
        result = dict(status='SUCCESSFUL', currency='GBP', amount='15.00', transaction_code='TX123',
                      foreign_transaction_id=sale.reference)
        with patch('pos.reader_transaction', side_effect=[dict(result, foreign_transaction_id='wrong'),
                dict(result, status='PENDING')]) as provider:
            response = self.admin.post(path+'/verify', data=payload, headers=headers)
        self.assertEqual(response.json['status'], 'Awaiting verification')
        self.assertEqual(provider.call_count, 2)
        with patch('pos.reader_transaction', return_value=result) as provider:
            response = self.admin.post(path+'/verify', data=payload, headers=headers)
        provider.assert_called_once_with('MERCHANT', sale.reference, transaction_code='TX123')
        self.assertEqual(response.json['status'], 'Paid')
        self.assertIsNone(sale.next_verification_at)
        self.assertEqual(self.admin.get(path+'?reader_return=1').location, response.json['next_url'])

    def test_history_shows_cash_and_card_and_filters_without_counting_pending_as_paid(self):
        self.create('Cash')
        cash=main.PosSale.query.one()
        self.create('Card',sale_token='b'*24)
        card=main.PosSale.query.filter_by(method='Card').one()
        card.status='Paid';card.transaction_code='HISTORY-CARD';main.db.session.commit()
        self.create('Card',sale_token='c'*24)
        pending=main.PosSale.query.filter_by(status='Ready').one()
        event = main.Event(name='Past fair', event_date=datetime.now(ZoneInfo('Europe/London')).date() - timedelta(days=7), status='Archived')
        main.db.session.add(event)
        main.db.session.flush()
        card.trading_event_id = pending.trading_event_id = event.id
        pending.status='Awaiting verification';main.db.session.commit()
        page=self.admin.get('/admin/pos').get_data(as_text=True)
        self.assertIn('data-payment-method="Cash"',page)
        self.assertIn('data-payment-method="Card"',page)
        self.assertIn('All payments (cash and card)',page)
        self.assertIn('1 card payment awaiting confirmation',page)
        self.assertIn(f'/admin/pos/sales/{pending.id}?review=1',page)
        paid_list=page.split('aria-label="Sale history records">',1)[1].split('</ul>',1)[0]
        self.assertIn(f'Sale #{cash.id}',paid_list)
        self.assertIn(f'Sale #{card.id}',paid_list)
        self.assertNotIn(f'Sale #{pending.id}',paid_list)
        cash_only=self.admin.get('/admin/pos?history_method=Cash').data
        self.assertIn(b'data-payment-method="Cash"',cash_only)
        self.assertNotIn(b'data-payment-method="Card"',cash_only)
        self.assertIn(b'1 card payment awaiting confirmation',cash_only)
        card_only=self.admin.get('/admin/pos?history_method=Card').data
        self.assertIn(b'data-payment-method="Card"',card_only)
        self.assertNotIn(b'data-payment-method="Cash"',card_only)
        by_event = self.admin.get(f'/admin/pos?history_event={event.id}').get_data(as_text=True)
        event_list = by_event.split('aria-label="Sale history records">', 1)[1].split('</ul>', 1)[0]
        self.assertIn('Past fair', event_list)
        self.assertIn(f'Sale #{card.id}', event_list)
        self.assertNotIn(f'Sale #{cash.id}', event_list)
        unallocated = self.admin.get('/admin/pos?history_event=unallocated').get_data(as_text=True)
        daily_list = unallocated.split('aria-label="Sale history records">', 1)[1].split('</ul>', 1)[0]
        self.assertIn(f'Sale #{cash.id}', daily_list)
        self.assertNotIn(f'Sale #{card.id}', daily_list)
        review_check = self.admin.post(f'/admin/pos/sales/{card.id}/verify?review=1',
            data={'csrf_token': 'admin-token'}, headers={'Accept': 'application/json'})
        self.assertEqual(review_check.json, {'status': 'Paid', 'next_url': f'/admin/pos/sales/{card.id}'})

    def test_missing_configuration_does_not_create_card_sale(self):
        with patch.dict(os.environ, SUMUP_POS_AFFILIATE_KEY=''):
            self.create('Card')
        self.assertEqual(main.PosSale.query.count(), 0)

    def test_reader_minimum_is_enforced_before_preparing_a_card_sale(self):
        items = json.dumps([dict(name='Face painting', quantity=1, price='0.99')])
        response = self.create('Card', items=items)
        self.assertIn(b'Card payments start at', self.admin.get(response.location).data)
        self.assertEqual(main.PosSale.query.count(), 0)

        self.create('Card')
        sale = main.PosSale.query.one()
        sale.amount = '0.99'
        main.db.session.commit()
        response = self.admin.post(f'/admin/pos/sales/{sale.id}/start', data={'csrf_token': 'admin-token'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sale.status, 'Ready')


if __name__ == '__main__':
    unittest.main()
