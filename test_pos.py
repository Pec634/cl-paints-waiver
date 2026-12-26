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
        if 'items' not in extra:
            product = main.PosProduct.query.filter_by(name='Standard test paint').first()
            if product is None:
                product = main.PosProduct(name='Standard test paint', price=7.50)
                main.db.session.add(product)
                main.db.session.commit()
            extra['items'] = json.dumps([dict(name=product.name, quantity=2, price='7.50', product_id=product.id)])
        data = dict(csrf_token='admin-token', sale_token='a' * 24, method=method,
            cash_tender='20.00')
        data.update(extra)
        return self.admin.post('/admin/pos/sales', data=data)

    def test_even_a_manager_cannot_sell_a_custom_item(self):
        response = self.create(items=json.dumps([dict(name='Custom paint', quantity=1, price='7.50')]))
        self.assertEqual(main.PosSale.query.count(), 0)
        self.assertIn(b'add a saved item from the till tiles', self.admin.get(response.location).data)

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
        timing_url = '/admin/pos/event-timing'
        booking_key = f'{booking.id}:0'
        path = '/admin/pos/extra-time'
        form = dict(csrf_token='admin-token', booking_day=booking_key,
                    duration='30:22.50', client_agreed='yes')
        with patch('booking_extensions.datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            self.assertIn(booking.public_reference.encode(), self.admin.get(path).data)
            response = self.admin.post(path, data=form)
            sale = main.PosSale.query.one()
            self.assertEqual(sale.booking_id, booking.id)
            self.assertEqual(response.location, self.admin.post(path, data=form).location)
            self.assertEqual(main.booking_schedule_events(booking)[0]['finish_time'], '14:00')
            timing = self.admin.get(timing_url).get_json()
            tracked = next(row for row in timing['bookings'] if row['key'] == booking_key)
            self.assertEqual((tracked['local_finish'], tracked['extra']), ('14:00', 0))
            event = main.Event(name='Timed event', event_date=now.date(), booking_id=booking.id, booking_day_number=1)
            main.db.session.add(event)
            main.db.session.commit()
            progress_url = f'/admin/pos/event-progress?event_id={event.id}'
            self.assertFalse(self.admin.get(progress_url).json['extended'])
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
        progress = self.admin.get(progress_url).json
        self.assertTrue(progress['extended'])
        self.assertEqual(progress['scheduled'][11:16], '14:00')
        self.assertEqual(progress['finish'][11:16], '14:30')
        timing = self.admin.get(timing_url)
        self.assertEqual(timing.headers['Cache-Control'], 'no-store')
        linked_timing = timing.get_json()
        tracked = linked_timing['trading'][str(event.id)]
        self.assertEqual((tracked['local_finish'], tracked['extra']), ('14:30', 30))
        self.assertFalse(any(row['key'] == booking_key for row in linked_timing['bookings']))
        self.assertEqual(main.app.test_client().get(timing_url).status_code, 302)
        self.assertIn(b'New finish 14:30', self.admin.get(sale_path).data)
        receipt = f'/client/booking-extension-receipts/{sale.id}'
        self.assertEqual(main.app.test_client().get(receipt).status_code, 302)
        self.assertIn(b'EXTRA-TEST', self.fixture.client.get(receipt).data)
        self.assertIn(receipt.encode(), self.fixture.client.get(f'/client/bookings/{booking.id}').data)
        income = self.admin.get('/admin/income', query_string={'tax_year': 'all', 'q': 'EXTRA-TEST'})
        self.assertEqual(income.status_code, 200)
        self.assertIn(booking.public_reference.encode(), income.data)
        self.assertEqual(main.booking_original_schedule(booking)[0]['finish_time'], '14:00')
        event.booking_id = None
        main.db.session.commit()
        timing = self.admin.get(timing_url).get_json()
        tracked = next(row for row in timing['bookings'] if row['key'] == booking_key)
        self.assertEqual((tracked['local_finish'], tracked['extra']), ('14:30', 30))

    def test_private_extra_time_can_be_added_once_and_paid_via_the_portal(self):
        now = datetime.now(ZoneInfo('Europe/London')).replace(hour=14, minute=0, second=0, microsecond=0)
        booking = self.fixture.fixture.booking(self.fixture.account.email, status='Accepted', publicity_type='Private',
            event_date=now.date(), start_time='12:00', finish_time='14:00')
        booking.total_event_cost = 90
        booking.travel_charge = 0
        main.BusinessSetting.query.filter_by(key='public_app_url').delete()
        main.db.session.add(main.BusinessSetting(key='public_app_url', value='https://example.com'))
        main.db.session.commit()
        path = '/admin/pos/extra-time'
        form = dict(csrf_token='admin-token', booking_day=f'{booking.id}:0', duration='60:45.00',
                    payment_route='balance', extension_reference='extra-' + 'a'*48, client_agreed='yes')
        with patch('booking_extensions.datetime', wraps=datetime) as clock:
            clock.now.return_value = now
            booking.publicity_type = 'Public'
            main.db.session.commit()
            self.assertIn(b'Only confirmed private bookings', self.admin.post(path, data=form).data)
            self.assertEqual(booking.total_event_cost, 90)
            booking.publicity_type = 'Private'
            main.db.session.add(main.SumupCheckout(booking_id=booking.id, token='existing',
                reference='EXISTING', amount=90, purpose='Balance', merchant='MERCHANT', provider_status='PENDING'))
            main.db.session.commit()
            self.assertIn(b'earlier SumUp checkout is open', self.admin.post(path, data=form).data)
            self.assertEqual(main.PosSale.query.count(), 0)
            main.SumupCheckout.query.one().provider_status = 'EXPIRED'
            main.db.session.commit()
            result = self.admin.post(path, data=form)
            self.assertTrue(result.location.endswith('/payments#payment-tools'))
            self.assertEqual(self.admin.post(path, data=form).status_code, 302)
        self.assertEqual(main.PosSale.query.one().status, 'Added to booking')
        self.assertEqual(main.tool_models[1].query.count(), 0)
        self.assertEqual(main.booking_schedule_events(booking)[0]['finish_time'], '15:00')
        timing = self.admin.get('/admin/pos/event-timing').get_json()
        tracked = next(row for row in timing['bookings'] if row['key'] == f'{booking.id}:0')
        self.assertEqual((tracked['local_finish'], tracked['extra']), ('15:00', 0))
        self.assertEqual(main.app.extensions['payment_summary'](booking)['outstanding'], 135)
        portal_path = f'/client/bookings/{booking.id}'
        page = self.fixture.client.get(portal_path)
        self.assertIn(b'added to booking balance', page.data)
        with self.fixture.client.session_transaction() as state:
            csrf = state['client_csrf']
        with patch('sumup_checkout.provider_request', return_value={
            'id': 'abc123', 'hosted_checkout_url': 'https://checkout.sumup.com/pay/abc123',
        }) as provider:
            result = self.fixture.client.post(portal_path + '/pay', data=dict(csrf_token=csrf, purpose='Balance'))
        self.assertEqual(result.location, 'https://checkout.sumup.com/pay/abc123')
        self.assertEqual(provider.call_args.args[1]['amount'], 135.0)

    def test_event_painted_count_deduplicates_paid_and_confirmed_records(self):
        today = datetime.now(ZoneInfo('Europe/London')).date()
        event = main.Event(name='Paint count', event_date=today)
        main.db.session.add(event)
        main.db.session.flush()
        participant = self.fixture.person
        for reference, status, person in [('paint-paid', 'Paid', participant), ('paint-pending', 'Ready', self.fixture.other)]:
            main.db.session.add(main.PosSale(reference=reference, method='Card', status=status, items_json='[]', amount=10,
                trading_event_id=event.id, selected_participants_json=json.dumps([{'id': person.id}])))
        main.db.session.add(main.loyalty_models[2](participant_id=participant.id, event_id=event.id,
            client_id=self.fixture.account.id, status='point', confirmed_at=datetime.utcnow()))
        main.db.session.commit()
        url = f'/admin/pos/event-progress?event_id={event.id}'
        self.assertEqual(self.admin.get(url).json['automatic'], 1)
        self.assertFalse(self.admin.get(url).json['manual_allowed'])
        self.assertEqual(self.admin.post(url, data={'delta': 1}).status_code, 400)
        self.assertEqual(self.admin.post(url, data={'delta': 1, 'csrf_token': 'admin-token'}).status_code, 403)
        self.assertEqual(self.admin.post(url, data={'delta': -1, 'csrf_token': 'admin-token'}).status_code, 403)
        self.assertEqual(self.admin.get(url).json['total'], 1)
        # Preserve old manual adjustments without allowing new ones for public events.
        main.db.session.add(main.EventProgress(event_id=event.id, adjustment=2))
        main.db.session.commit()
        self.assertEqual(self.admin.get(url).json['total'], 3)
        self.assertEqual(self.admin.get(url).json['adjustment'], 2)
        response = self.admin.post(f'/admin/event-day/{event.id}/progress', data={
            'csrf_token': 'admin-token', 'finish_time': '16:45', 'warning_minutes': 20,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.admin.get(url).json['finish'][11:16], '16:45')
        self.assertEqual(self.admin.get(url).json['warning_minutes'], 20)
        dashboard = self.admin.get('/admin/event-day').data
        self.assertIn(b'3 painted', dashboard)

    def test_private_booking_manual_count_without_waivers_and_audited_correction(self):
        today = datetime.now(ZoneInfo('Europe/London')).date()
        booking = self.fixture.fixture.booking(self.fixture.account.email, status='Accepted',
            event_date=today, publicity_type='Private')
        event = main.Event(name='Prepaid birthday', event_date=today, status='Open',
            booking_id=booking.id, booking_day_number=1)
        main.db.session.add(event)
        main.db.session.commit()
        url = f'/admin/pos/event-progress?event_id={event.id}'
        data = self.admin.get(url).json
        self.assertTrue(data['manual_allowed'])
        self.assertEqual(data['setting'], 'Private')
        self.assertEqual(data['total'], 0)
        self.assertEqual(self.admin.post(url, data={'delta': 1}).status_code, 400)
        addition = {'delta': 1, 'csrf_token': 'admin-token', 'request_id': '39ec00a4-cb0c-49d5-b032-b394bc41eebc'}
        self.assertEqual(self.admin.post(url, data=addition).json['total'], 1)
        retry = self.admin.post(url, data=addition).json
        self.assertEqual(retry['total'], 1)
        self.assertEqual(len(retry['history']), 1)
        self.assertTrue(retry['history'][0]['actor'])
        self.assertEqual(self.admin.post(url, data={'delta': 1,'csrf_token':'admin-token'}).json['total'], 2)
        self.assertEqual(self.admin.post(url, data={'delta': -1,'csrf_token':'admin-token'}).json['total'], 1)
        self.assertEqual(self.admin.post(url, data={'delta': -1,'csrf_token':'admin-token'}).json['total'], 0)
        result = self.admin.post(url, data={'delta': -1,'csrf_token':'admin-token'}).json
        self.assertEqual(result['total'], 0)
        self.assertEqual(len(result['history']), 4)
        self.assertEqual(main.PosSale.query.count(), 0)
        self.assertNotIn(b'id="pos-manual-paint"', self.admin.get('/admin/pos').data)
        # The server—not a browser flag—checks the current event setting.
        booking.publicity_type = 'Public'
        main.db.session.commit()
        self.assertFalse(self.admin.get(url).json['manual_allowed'])
        self.assertEqual(self.admin.post(url, data={'delta': 1, 'csrf_token':'admin-token'}).status_code, 403)

    def test_public_face_paint_sale_requires_waiver_and_matches_count(self):
        today = datetime.now(ZoneInfo('Europe/London')).date()
        event = main.Event(name='Walk-up paints', event_date=today)
        product = main.PosProduct(name='Face painting', price=7.50, stock_quantity=20)
        main.db.session.add_all([event, product])
        main.db.session.commit()
        items = json.dumps([dict(name=product.name, price='7.50', quantity=1, product_id=product.id)])
        progress_url = f'/admin/pos/event-progress?event_id={event.id}'
        self.assertEqual(self.create(items=items, pos_event_id=event.id).status_code, 302)
        self.assertEqual(main.PosSale.query.count(), 0)
        self.assertEqual(main.db.session.get(main.PosProduct,product.id).stock_quantity,20)
        self.assertEqual(self.admin.get(progress_url).json['total'], 0)
        self.assertEqual(self.create(items=items, pos_event_id=event.id, sale_token='b' * 24,
            waiver_id=self.fixture.waiver.id).status_code, 302)
        self.assertEqual(main.PosSale.query.count(), 0)
        self.assertEqual(self.create(items=items, pos_event_id=event.id, sale_token='b' * 24,
            waiver_id=self.fixture.waiver.id, painted_participant_id=self.fixture.person.id).status_code, 302)
        self.assertEqual(self.admin.get(progress_url).json['total'], 1)
        self.assertEqual(self.create(items=items, pos_event_id=event.id, sale_token='c' * 24,
            waiver_id=self.fixture.waiver.id, painted_participant_id=self.fixture.person.id).status_code, 302)
        self.assertEqual(self.admin.get(progress_url).json['total'], 1)
        items = json.dumps([dict(name=product.name, price='7.50', quantity=2, product_id=product.id)])
        self.assertEqual(self.create(items=items, pos_event_id=event.id, sale_token='d' * 24,
            waiver_id=self.fixture.waiver.id, painted_participant_id=self.fixture.person.id).status_code, 302)
        self.assertEqual(main.PosSale.query.count(),2)
        self.assertEqual(self.create(items=items, pos_event_id=event.id, sale_token='d' * 24,
            waiver_id=self.fixture.waiver.id, painted_participant_id=[self.fixture.person.id, self.fixture.other.id]).status_code, 302)
        self.assertEqual(self.admin.get(progress_url).json['total'], 2)

    def test_public_paint_checkout_preserves_private_and_merchandise_flows(self):
        today = datetime.now(ZoneInfo('Europe/London')).date()
        booking = self.fixture.fixture.booking(self.fixture.account.email,status='Accepted',
            event_date=today,publicity_type='Private')
        private = main.Event(name='Private birthday',event_date=today,status='Open',booking_id=booking.id,booking_day_number=1)
        public = main.Event(name='Market',event_date=today,status='Open')
        paint = main.PosProduct(name='Small face paint',price=5)
        merchandise = main.PosProduct(name='Hair bow',price=2)
        main.db.session.add_all([private,public,paint,merchandise]);main.db.session.commit()
        row=lambda p:json.dumps([dict(name=p.name,price=f'{p.price:.2f}',quantity=1,product_id=p.id)])
        self.assertEqual(self.create(items=row(merchandise),pos_event_id=public.id).status_code,302)
        self.assertEqual(self.create(items=row(paint),pos_event_id=private.id,sale_token='b'*24).status_code,302)
        self.assertEqual(main.PosSale.query.count(),2)
        self.fixture.waiver.expiry_date=datetime.utcnow()-timedelta(days=2);main.db.session.commit()
        self.assertEqual(self.create(items=row(paint),pos_event_id=public.id,sale_token='c'*24,
            waiver_id=self.fixture.waiver.id,painted_participant_id=self.fixture.person.id).status_code,302)
        self.assertEqual(main.PosSale.query.count(),2)

    def test_public_card_reader_start_rechecks_waiver(self):
        today=datetime.now(ZoneInfo('Europe/London')).date()
        event=main.Event(name='Market',event_date=today,status='Open')
        product=main.PosProduct(name='Face Paint',price=5,stock_quantity=3)
        main.db.session.add_all([event,product]);main.db.session.commit()
        items=json.dumps([dict(name=product.name,price='5.00',quantity=1,product_id=product.id)])
        self.create(method='Card',items=items,pos_event_id=event.id,waiver_id=self.fixture.waiver.id,
            painted_participant_id=self.fixture.person.id)
        sale=main.PosSale.query.one()
        self.assertEqual(sale.status,'Ready')
        self.fixture.waiver.is_archived=True;main.db.session.commit()
        result=self.admin.post(f'/admin/pos/sales/{sale.id}/start',data={'csrf_token':'admin-token'})
        self.assertEqual(result.status_code,302)
        self.assertEqual(main.db.session.get(main.PosSale,sale.id).status,'Ready')
        self.assertEqual(main.db.session.get(main.PosProduct,product.id).stock_quantity,3)

    def test_quick_summary_manager_only_and_unconfirmed_excluded(self):
        today=datetime.now(ZoneInfo('Europe/London')).date()
        event=main.Event(name='Selected Market',event_date=today,status='Open')
        other=main.Event(name='Other event',event_date=today,status='Open')
        main.db.session.add_all([event,other]);main.db.session.flush()
        now=datetime.utcnow()
        for ref,status,method,amount,eid in [('cash','Paid','Cash',20,event.id),('card','Paid','Card',15,event.id),
                ('pending','Awaiting verification','Card',7,event.id),('cancel-review','Cancellation review','Card',3,event.id),
                ('cancelled','Cancelled','Card',9,event.id),('other','Paid','Cash',100,other.id)]:
            main.db.session.add(main.PosSale(reference='summary-'+ref,status=status,method=method,amount=amount,
                trading_event_id=eid,items_json='[]',created_at=now,paid_at=now if status=='Paid' else None))
        main.db.session.commit()
        url=f'/admin/pos/event-summary/quick?event_id={event.id}'
        data=self.admin.get(url).json
        self.assertEqual(data['net'],'35.00')
        self.assertEqual(data['cash_net'],'20.00')
        self.assertEqual(data['card_net'],'15.00')
        self.assertEqual(data['unresolved']['count'],2)
        self.assertEqual(data['unresolved']['amount'],'10.00')
        self.assertIsNone(data['cashup']['variance'])
        self.assertIn('Whole-day',data['cashup']['scope'])
        # A saved whole-day count is shown but never treated as event-specific.
        ledger=main.app.extensions['pos_ledger']
        reconciliation=main.pos_operation_models[1](day=today,revision=1,status='Closed',recorded_by='Manager',
            data_json=json.dumps(dict(ledger=ledger.summary(today),expected_cash='100.00',counted_cash='99.00',cash_variance='-1.00')))
        main.db.session.add(reconciliation);main.db.session.commit()
        self.assertEqual(self.admin.get(url).json['cashup']['variance'],'-1.00')
        main.db.session.add(main.PosSale(reference='summary-change',status='Paid',method='Cash',amount=1,
            trading_event_id=other.id,items_json='[]',paid_at=now))
        main.db.session.commit()
        changed=self.admin.get(url).json['cashup']
        self.assertIn('changed since cash-up',changed['status'])
        self.assertIsNone(changed['variance'])
        self.assertIn(b'id="pos-quick-summary-open"',self.admin.get('/admin/pos').data)
        staff=main.pos_staff_models[0](username='summary-cashier',name='Cashier',password_hash='unused',role='cashier')
        main.db.session.add(staff);main.db.session.commit()
        client=main.app.test_client()
        with client.session_transaction() as state:
            state.update(pos_staff_id=staff.id,pos_last_activity=now.timestamp(),pos_signed_in_at=now.timestamp())
        self.assertEqual(client.get(url).status_code,403)

    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_live_till_fills_the_viewport_and_shows_paid_extra_time(self):
        event = main.Event(name='Paint count', event_date=datetime.now(ZoneInfo('Europe/London')).date())
        main.db.session.add(event)
        main.db.session.commit()
        page = self.admin.get('/admin/pos')
        mocked = b'''<script>
        const fetchOther = window.fetch;
        window.fetch = (target, options) => String(target).includes('/event-progress') ? (window.failSync ? Promise.reject(Error('offline')) : Promise.resolve({ok:true,json:async()=>({
          name:'Paint count', setting:'Private', manual_allowed:true, total:4, automatic:3, adjustment:1, extended:true,
          history:[{actor:'Till staff',delta:1,time:'20 Dec, 14:05'}],
          scheduled:new Date(Date.now()-60000).toISOString(), finish:new Date(Date.now()+600000).toISOString(), warning_minutes:15
        })})) : fetchOther(target, options);
        </script>'''
        markup = page.data.replace(b'</head>', mocked + b'</head>', 1)
        BrowserChecks.browser(self, markup, '''
            await new Promise(resolve => setTimeout(resolve, 80));
            const till = document.getElementById('pos-popup').getBoundingClientRect();
            assert(till.left === 0 && till.top === 0 && till.width === innerWidth && till.height === innerHeight, 'till does not fill the viewport');
            const strip = document.getElementById('pos-event-progress');
            assert(strip.dataset.tone === 'orange' && strip.textContent.includes('Paid extension'), 'paid extension should display orange');
            assert(strip.textContent.includes('4 painted'), 'painted total is missing');
            assert(document.getElementById('pos-progress-history-list').textContent.includes('Till staff'), 'manual history is missing');
            window.failSync = true;
            const add = strip.querySelector('[data-delta="1"]');
            add.click();
            await new Promise(resolve => setTimeout(resolve, 80));
            assert(strip.textContent.includes('last synced') && strip.textContent.includes('4 painted') && add.disabled, 'offline till lost the last total or allowed another adjustment');
        ''', 1600)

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
            document.querySelector('#pos-extra-time-up').click();
            assert(form.elements.duration.value === '30:22.50', 'One more block should add 15 minutes');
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
        self.assertNotIn('1 card payment awaiting confirmation',page)
        self.assertNotIn(f'/admin/pos/sales/{pending.id}?review=1',page)
        history_pending = self.admin.get('/admin/pos?history_status=pending').get_data(as_text=True)
        self.assertIn('1 card payment awaiting confirmation',history_pending)
        self.assertIn(f'/admin/pos/sales/{pending.id}?review=1',history_pending)
        self.assertNotIn('· SumUp verified',history_pending.split('aria-label="Sale history records">',1)[1].split('</ul>',1)[0])
        self.assertNotIn('pos-pending-cards',history_pending)
        paid_list=page.split('aria-label="Sale history records">',1)[1].split('</ul>',1)[0]
        self.assertIn(f'Sale #{cash.id}',paid_list)
        self.assertIn(f'Sale #{card.id}',paid_list)
        self.assertNotIn(f'Sale #{pending.id}',paid_list)
        cash_only=self.admin.get('/admin/pos?history_method=Cash').data
        self.assertIn(b'data-payment-method="Cash"',cash_only)
        self.assertNotIn(b'data-payment-method="Card"',cash_only)
        self.assertIn(b'Awaiting confirmation (0)',cash_only)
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
        product = main.PosProduct(name='Low price tile', price=.99)
        main.db.session.add(product)
        main.db.session.commit()
        items = json.dumps([dict(name=product.name, quantity=1, price='0.99', product_id=product.id)])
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
