"""Isolated till tests, independent of the rest of the portal's integrations."""
import json
import os
import unittest
from unittest.mock import Mock, patch
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.error import URLError, HTTPError
from werkzeug.security import generate_password_hash
from functools import wraps
from flask import Flask, abort, session
from flask_sqlalchemy import SQLAlchemy
from jinja2 import ChoiceLoader, DictLoader
import pos
from test_admin_polish_browser import BrowserChecks, EDGE
from pos_loyalty import PosLoyalty
from loyalty import define_models as define_loyalty_models
from pos_finances import define_refund_model, PosLedger, register_refunds
import booking_cashup
import cash_journal
import daily_handovers
import pos_staff
import pos_operations


class PosLibraryTest(unittest.TestCase):
    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_saved_event_filters_and_variation_search(self):
        from zoneinfo import ZoneInfo
        from test_native_form_browser import NativeFormBrowserTest

        today = datetime.now(ZoneInfo('Europe/London')).date()
        self.db.session.add_all([
            self.Event(name='Fair', event_date=today, status='Open'),
            self.Event(name='Party', event_date=today, status='Open'),
        ])
        self.db.session.commit()
        self.client.post('/admin/pos/library', data=dict(
            csrf_token='token', name='Face paint', price='7.50', variations='Tiger', shortcut='1',
        ))
        page = self.client.get('/admin/pos')
        NativeFormBrowserTest.browser(self, page.data, '''
            const get = id => document.getElementById(id);
            const event = get('pos-trading-event');
            const quick = get('pos-shortcuts-only');
            event.selectedIndex = 1;
            change(event);
            quick.checked = true;
            change(quick);
            get('pos-save-event-menu').click();
            event.selectedIndex = 2;
            change(event);
            assert(!quick.checked, 'Other event should start with all items');
            event.selectedIndex = 1;
            change(event);
            assert(quick.checked, 'Saved event filters should be restored');
            get('pos-show-all-items').click();
            assert(!quick.checked, 'Show all should clear filters');
            const search = get('pos-library-search');
            const tile = document.querySelector('.pos-product');
            search.value = 'Tiger';
            input(search);
            assert(!tile.hidden, 'Variation should match search');
            search.value = 'missing';
            input(search);
            assert(tile.hidden, 'Unmatched item should be hidden');
        ''', viewport=(390, 844))

    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(SECRET_KEY='test', TESTING=True, SQLALCHEMY_DATABASE_URI='sqlite://')
        self.app.jinja_loader = ChoiceLoader([DictLoader({
            'base.html': '<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/static/styles.css"></head><body>{% block body %}{% endblock %}</body></html>',
            '_admin_sidebar.html': '<aside>Tools</aside>'}), self.app.jinja_loader])
        self.db = SQLAlchemy(self.app)
        self.Sale = pos.define_model(self.db)
        self.Product = pos.define_product_model(self.db)
        self.Refund = define_refund_model(self.db)
        self.staff_models=pos_staff.define_models(self.db)
        self.operation_models=pos_operations.define_models(self.db)
        class Waiver(self.db.Model):
            id = self.db.Column(self.db.Integer, primary_key=True)
            waiver_reference = self.db.Column(self.db.String(100))
            responsible_email = self.db.Column(self.db.String(100))
            responsible_account_id = self.db.Column(self.db.Integer)
            responsible_first_name = self.db.Column(self.db.String(100))
            responsible_last_name = self.db.Column(self.db.String(100))
            is_archived = self.db.Column(self.db.Boolean, default=False)
            signed_date = self.db.Column(self.db.DateTime, default=datetime.utcnow)
            expiry_date = self.db.Column(self.db.DateTime)
            status = self.db.Column(self.db.String(30), default='Valid')
            event_name = self.db.Column(self.db.String(100), default='Event')
            participants = self.db.relationship('Participant', backref='waiver')
        class Participant(self.db.Model):
            id = self.db.Column(self.db.Integer, primary_key=True)
            waiver_id = self.db.Column(self.db.Integer, self.db.ForeignKey('waiver.id'))
            first_name = self.db.Column(self.db.String(100))
            last_name = self.db.Column(self.db.String(100))
            age = self.db.Column(self.db.Integer, default=8)
            @property
            def paint_age_warning(self):
                from waiver_eligibility import paint_age_warning
                return paint_age_warning(self.age)
        class Event(self.db.Model):
            id = self.db.Column(self.db.Integer, primary_key=True)
            name = self.db.Column(self.db.String(100))
            event_date = self.db.Column(self.db.Date)
            status = self.db.Column(self.db.String(30))
            booking_id = self.db.Column(self.db.Integer)
            booking_day_number = self.db.Column(self.db.Integer)
        class Booking(self.db.Model):
            id = self.db.Column(self.db.Integer, primary_key=True)
            status = self.db.Column(self.db.String(30))
            public_reference = self.db.Column(self.db.String(40))
        class PaymentEntry(self.db.Model):
            id = self.db.Column(self.db.Integer, primary_key=True)
            booking_id = self.db.Column(self.db.Integer)
            kind = self.db.Column(self.db.String(20))
            method = self.db.Column(self.db.String(20))
            paid_date = self.db.Column(self.db.Date)
        class ClientAccount(self.db.Model):
            id = self.db.Column(self.db.Integer, primary_key=True)
            email = self.db.Column(self.db.String(255), unique=True)
            first_name = self.db.Column(self.db.String(100))
            last_name = self.db.Column(self.db.String(100))
        class MoodboardImage(self.db.Model):
            id = self.db.Column(self.db.Integer, primary_key=True)
        self.Waiver, self.Participant = Waiver, Participant
        self.Event, self.Account = Event, ClientAccount
        self.Booking = Booking
        self.Cashup = booking_cashup.define_model(self.db)
        self.Handover = daily_handovers.define_model(self.db)
        self.Movement = cash_journal.define_model(self.db)
        self.TillCount = cash_journal.define_till_count_model(self.db)
        self.FloatOutcome = cash_journal.define_event_float_outcome_model(self.db)
        class BusinessSetting(self.db.Model):
            key = self.db.Column(self.db.String(100),primary_key=True)
            value = self.db.Column(self.db.Text)
        self.ledger = PosLedger(self.app, self.db, self.Sale, self.Refund, Event)
        self.app.extensions['pos_ledger'] = self.ledger
        self.loyalty_models = define_loyalty_models(self.db)
        self.app.extensions['kiosk_public_event'] = lambda event: event.name != 'Private event'
        self.loyalty = PosLoyalty(self.app, self.db, self.loyalty_models, ClientAccount, Participant, Waiver, Event)
        def staff_only(function):
            @wraps(function)
            def wrapped(*args, **kwargs):
                if not session.get('staff'): abort(401)
                return function(*args, **kwargs)
            return wrapped
        self.mail = Mock(return_value=True)
        self.access=pos_staff.PosAccess(self.app,self.db,self.staff_models,staff_only)
        self.app.extensions['pos_access']=self.access
        self.access.register()
        pos.register(self.app, self.db, self.Sale, Waiver, Participant, self.access.required, self.Product, self.mail, self.loyalty)
        self.reader = Mock()
        register_refunds(self.app, self.db, self.Sale, self.Refund, self.access.required, self.reader,self.mail)
        pos_operations.register(self.app,self.db,self.operation_models,self.Sale,Waiver,self.access,self.ledger)
        cash_journal.register(self.app,self.db,self.Movement,self.Cashup,BusinessSetting,self.TillCount,
            self.FloatOutcome,staff_only,Event,Booking,PaymentEntry,lambda booking: [])
        daily_handovers.register(self.app,self.db,self.Handover,Booking,lambda booking:[],staff_only,self.Cashup)
        for endpoint in ('event_day_dashboard','connecteam_rota','payments_overview'):
            self.app.add_url_rule('/test/'+endpoint,endpoint,lambda:'Test')
        self.app.add_url_rule('/admin/waivers/<int:waiver_id>', 'admin_waiver_detail', lambda waiver_id: 'Waiver')
        self.app.add_url_rule('/admin/waivers/renew/<kind>/<int:source_id>', 'waiver_renewal_invite', lambda kind,source_id: 'Renewal')
        self.app.add_url_rule('/admin/login','admin_login',lambda:'Admin sign-in')
        self.app.add_url_rule('/admin/events/<int:event_id>/loyalty','loyalty.event_admin',lambda event_id:'Loyalty')
        self.context = self.app.app_context()
        self.context.push()
        self.db.create_all()
        self.client = self.app.test_client()
        with self.client.session_transaction() as state:
            state.update(staff=True, admin_authenticated=True, client_csrf='token')

    def tearDown(self):
        self.db.session.remove()
        self.db.drop_all()
        self.context.pop()

    def save(self, **values):
        return self.client.post('/admin/pos/library', data=dict(csrf_token='token', name='Face painting', price='7.50', **values))

    def saved_tile(self, name='Painting', price='7.50', quantity=1):
        product = self.Product.query.filter_by(name=name).first()
        if product is None:
            product = self.Product(name=name, price=Decimal(price))
            self.db.session.add(product)
            self.db.session.commit()
        return dict(name=product.name, quantity=quantity, price=str(product.price), product_id=product.id)

    def refundable_sale(self, method='Cash'):
        sale = self.Sale(reference='POS-refund-sale', items_json=json.dumps([dict(name='Painting',quantity=2,price='7.50')]),
            amount=Decimal('15.00'), method=method, status='Paid', cash_tender=Decimal('20') if method=='Cash' else None,
            paid_at=datetime.utcnow(), merchant='MERCHANT' if method=='Card' else '', transaction_code='TX-REFUND' if method=='Card' else None)
        self.db.session.add(sale); self.db.session.commit()
        self.reader.return_value = dict(id='transaction-id', currency='GBP', foreign_transaction_id=sale.reference,
            amount='15.00', transaction_code=sale.transaction_code, refunded_amount=0)
        data = dict(csrf_token='token', refund_token='r'*24, reason='Customer request', refund_quantity_0='1', refund_confirmed='yes')
        return sale, data

    def named_staff(self,role='cashier',username='cashier'):
        pin=str(self.staff_models[0].query.count()+1)
        hashed=generate_password_hash(pin)
        row=self.staff_models[0](username=username,name='Named '+role,password_hash=hashed,pin_hash=hashed,pin_digest=self.access.pin_digest(pin),role=role,enabled=True)
        self.db.session.add(row);self.db.session.commit()
        return row

    def as_staff(self,row):
        with self.client.session_transaction() as state:
            state.clear();state.update(pos_staff_id=row.id,pos_last_activity=datetime.utcnow().timestamp(),
                pos_signed_in_at=datetime.utcnow().timestamp(),client_csrf='token')

    def close_day(self,day):
        summary=self.ledger.summary(day)
        latest=self.operation_models[1].query.filter_by(day=day).order_by(self.operation_models[1].revision.desc()).first()
        return self.client.post('/admin/pos/reconciliation',data=dict(csrf_token='token',date=day.isoformat(),
            version=str(latest.id) if latest else '',ledger_version=summary['version'],action='close',checked='yes',
            opening_cash='100.00',other_cash_in='0.00',other_cash_out='0.00',
            counted_cash=str(100+Decimal(summary['cash_sales'])-Decimal(summary['cash_refunds'])),
            sumup_net=str(Decimal(summary['card_sales'])-Decimal(summary['card_refunds'])),notes=''))

    def test_waiver_search_names_and_explicit_recent_filter(self):
        with self.app.app_context():
            waiver = self.Waiver(waiver_reference='OLDER-LOOKUP', responsible_first_name='Alice',
                responsible_last_name='Smith', responsible_email='alice@example.com',
                signed_date=datetime.utcnow()-timedelta(days=4),
                expiry_date=datetime.utcnow()+timedelta(days=30))
            self.db.session.add(self.Participant(first_name='Jamie', last_name='Jones', waiver=waiver))
            self.db.session.commit()
        for query in ('  ALICE   smith  ', 'smith alice', 'JONES jamie', 'alice@example.com', 'OLDER-LOOKUP'):
            result = self.client.get('/admin/pos/waivers', query_string={'q':query}).get_json()
            self.assertEqual(result['count'], 1, query)
            self.assertIn('OLDER-LOOKUP', result['html'])
        result = self.client.get('/admin/pos/waivers?q=Alice&recent=1').get_json()
        self.assertEqual(result['count'], 0)
        self.assertIn('Search all waivers', result['html'])
        self.assertEqual(self.client.get('/admin/pos/waivers?q=Alice+Jones').get_json()['count'], 0)

    def test_variation_stock_counts_are_independent(self):
        self.client.post('/admin/pos/library', data=dict(csrf_token='token', name='Hair bows', price='5.00',
            variations='Large\nSmall', variation_stock=json.dumps({'Large': 1, 'Small': 3}),
            variation_prices=json.dumps({'Large': '7.50'})))
        product = self.Product.query.one()
        self.assertEqual(product.variation_stock, {'Large': 1, 'Small': 3})
        self.assertEqual(product.price_for('Small'), Decimal('5.00'))
        line = dict(name='Hair bows · Large', quantity=1, price='7.50', product_id=product.id, variation='Large')
        form = dict(csrf_token='token', sale_token='variation-stock-cash-001', method='Cash', cash_tender='7.50',
            items=json.dumps([line]))
        self.client.post('/admin/pos/sales', data=dict(form, items=json.dumps([dict(line, price='5.00')])))
        self.assertEqual(self.Sale.query.count(), 0)
        sold = self.client.post('/admin/pos/sales', data=form)
        self.assertIn('completed=', sold.location)
        self.assertEqual(sold.location, self.client.post('/admin/pos/sales', data=form).location)
        self.client.post('/admin/pos/sales', data=dict(form, sale_token='variation-stock-cash-002'))
        self.assertEqual(self.Sale.query.count(), 1)
        stock = self.client.get('/admin/pos/stock').json[str(product.id)]
        self.assertEqual(stock['variations'], {'Large': 0, 'Small': 3})

    def test_variant_loyalty_sale_redeems_reward_and_decrements_stock_once(self):
        with self.app.app_context():
            waiver = self.Waiver(waiver_reference='NEW-WAIVER', responsible_first_name='Jo',
                responsible_last_name='Paint', responsible_email='jo@example.com',
                expiry_date=datetime.utcnow() + timedelta(days=30))
            participant = self.Participant(first_name='Sam', last_name='Paint', waiver=waiver)
            product = self.Product(name='Face paint', price=Decimal('5.00'),
                variations_text='Rainbow\nTiger', stock_quantity=2, stock_warning=1, loyalty_reward=True)
            self.db.session.add_all([participant, product])
            self.db.session.flush()
            balance = self.loyalty_models[1](participant_id=participant.id, points=3)
            self.db.session.add(balance)
            self.db.session.commit()
            product_id, waiver_id, person_id = product.id, waiver.id, participant.id

        client = self.client
        self.assertIn(b'NEW-WAIVER', client.get('/admin/pos/waivers?recent=1').data)
        form = dict(csrf_token='token', sale_token='variant-cash-reward-001',
            waiver_id=waiver_id, participant_id=person_id, method='Loyalty', reward_discount='500',
            items=json.dumps([dict(name='Face paint · Rainbow', quantity=1, price='5.00',
                product_id=product_id, variation='Rainbow')]))
        first = client.post('/admin/pos/sales', data=form)
        with client.session_transaction() as state:
            messages = state.get('_flashes')
        self.assertIn('completed=', first.location, messages)
        second = client.post('/admin/pos/sales', data=form)
        self.assertEqual(first.location, second.location)
        with self.app.app_context():
            sale = self.Sale.query.one()
            self.assertEqual(sale.amount, Decimal('0.00'))
            self.assertEqual(sale.method, 'Loyalty')
            self.assertEqual(json.loads(sale.items_json)[0]['variation'], 'Rainbow')
            self.assertTrue(sale.loyalty_results[0]['redeemed'])
            self.assertEqual(self.db.session.get(self.loyalty_models[1], person_id).points, 0)
            product = self.db.session.get(self.Product, product_id)
            self.assertEqual(product.stock_quantity, 1)
            self.assertTrue(product.low_stock)
            report = self.ledger.summary(datetime.now().date())
            self.assertEqual(report['gross'], '0.00')
            self.assertEqual(report['transactions'][0]['method'], 'Loyalty')

    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_coloured_variations_open_from_till_tile(self):
        response = self.client.post('/admin/pos/library', data={
            'csrf_token': 'token', 'name': 'Bubble wand', 'price': '1.00',
            'variations': 'Red\nGreen', 'tile_colour': '#dcfce7',
            'variation_colours': json.dumps({'Red': '#ffe4e6'}),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.Product.query.one().variation_colours, {'Red': '#ffe4e6'})
        BrowserChecks.browser(self, self.client.get('/admin/pos').data, '''
            const tile = document.querySelector('[data-product-id]');
            tile.click();
            const picker = document.getElementById('pos-variation-picker');
            assert(picker.matches(':modal'), 'the tile did not open the variation picker');
            const [red, green] = picker.querySelectorAll('.pos-variation-tile');
            assert(red.textContent === 'Red' && getComputedStyle(red).backgroundColor === 'rgb(255, 228, 230)', 'red tile did not use its own colour');
            assert(getComputedStyle(green).backgroundColor === 'rgb(220, 252, 231)', 'unassigned variation did not inherit the item colour');
            assert(red.getBoundingClientRect().height >= 95, 'variation choices need a larger touch target');
            assert(JSON.parse(document.getElementById('pos-items').value).length === 0, 'item was added before variation selection');
            red.click();
            assert(picker.open && JSON.parse(document.getElementById('pos-items').value)[0].variation === 'Red', 'selection should add to the basket and leave the picker open');
            green.click();
            const added = JSON.parse(document.getElementById('pos-items').value);
            assert(picker.open && added.length === 2 && added[1].variation === 'Green', 'a second variation could not be added from the same picker');
            assert(document.getElementById('pos-variation-basket-status').textContent.includes('Green added'), 'no feedback for the last selection');
            picker.querySelector('[data-pos-library-close]').click();
            assert(!picker.open, 'Done did not dismiss the picker');
            document.querySelector('[data-pos-library-open=pos-library-manager]').click();
            const edit = document.querySelector('.pos-management-actions [data-pos-library-open]');
            edit.click();
            const form = document.getElementById(edit.dataset.posLibraryOpen).querySelector('form');
            const colour = form.querySelector('[data-pos-variation-colours] select');
            assert(colour.value === '#ffe4e6', 'manager could not see the assigned variation colour');
            colour.closest('label').nextElementSibling.click();
            const dialog = document.getElementById('pos-colour-dialog');
            assert(dialog.matches(':modal'), 'colour picker did not open a pop-up');
            const palette = document.getElementById('pos-colour-presets');
            assert(palette.querySelector('[data-colour="#ffe4e6"]').getAttribute('aria-pressed') === 'true', 'saved colour is not marked selected');
            const wheel = document.getElementById('pos-colour-wheel');
            const bounds = wheel.getBoundingClientRect();
            wheel.dispatchEvent(new MouseEvent('click', {bubbles:true, clientX: bounds.left + bounds.width * .6, clientY: bounds.top + bounds.height * .1}));
            const selected = document.getElementById('pos-colour-hex').value;
            assert(/^#[0-9a-f]{6}$/.test(selected) && selected !== '#ffe4e6', 'wheel did not preview a new colour');
            assert(colour.value === '#ffe4e6', 'preview changed the edit before applying');
            document.getElementById('pos-colour-apply').click();
            assert(!dialog.open && colour.value === selected, 'chosen colour was not applied');
            form.requestSubmit();
            edit.click();
            assert(form.querySelector('[data-pos-variation-colours] select').value === selected, 'queued variation colour did not survive reopening');
            form.querySelector('[data-pos-library-close]').click();
            document.getElementById('pos-library-manager').querySelector('.pos-library-dialog-heading button').click();
            tile.click();
            document.getElementById('pos-variation-edit-colours').click();
            picker.querySelector('.pos-variation-tile').click();
            assert(dialog.matches(':modal'), 'variation tile did not open the colour wheel in edit mode');
            palette.querySelector('[data-colour="#dbeafe"]').click();
            document.getElementById('pos-colour-apply').click();
            assert(getComputedStyle(picker.querySelector('.pos-variation-tile')).backgroundColor === 'rgb(219, 234, 254)', 'variation pop-up did not preview its new colour');
            assert(JSON.parse(document.getElementById('pos-items').value).length === 2, 'editing a variation added it to the basket');
            let saved;
            window.fetch = async (_, request) => {
                saved = JSON.parse(request.body.get('changes'));
                return {ok: true, json: async () => ({colours: saved})};
            };
            document.getElementById('pos-variation-save-colours').click();
            await new Promise(resolve => setTimeout(resolve, 25));
            assert(saved.Red === '#dbeafe' && Object.keys(saved).length === 1, 'save did not send just the changed colour');
            assert(document.getElementById('pos-variation-colour-status').textContent === 'Colours saved.', 'save confirmation is missing');
            document.getElementById('pos-variation-edit-colours').click();
            assert(getComputedStyle(picker.querySelector('.pos-variation-tile')).backgroundColor === 'rgb(219, 234, 254)', 'saved colour disappeared after editing');
        ''', 390)
        product = self.Product.query.one()
        url = f'/admin/pos/library/{product.id}/variation-colours'
        result = self.client.post(url, data={'csrf_token': 'token', 'changes': '{"Green":"#dcfce7"}'})
        self.assertEqual(result.get_json(), {'colours': {'Red': '#ffe4e6', 'Green': '#dcfce7'}})
        self.db.session.refresh(product)
        self.assertEqual(product.variation_colours, {'Red': '#ffe4e6', 'Green': '#dcfce7'})

    def test_batch_item_changes_commit_together(self):
        first = self.Product(name='Bubbles', price=Decimal('2.00'))
        second = self.Product(name='Face paint', price=Decimal('5.00'))
        self.db.session.add_all([first, second])
        self.db.session.commit()
        url = '/admin/pos/library/batch'
        edits = [dict(product_id=str(first.id), name='Bubble wand', price='3.00'),
            dict(product_id=str(second.id), name='Face paint', price='invalid')]
        response = self.client.post(url, data={'csrf_token': 'token', 'edits': json.dumps(edits)})
        self.assertEqual(response.status_code, 400)
        self.assertIn('Face paint', response.get_json()['error'])
        self.db.session.refresh(first)
        self.assertEqual(first.name, 'Bubbles')
        self.assertEqual(first.price, Decimal('2.00'))

        edits[1]['price'] = '6.50'
        data = {'csrf_token': 'token', 'edits': json.dumps(edits)}
        self.as_staff(self.named_staff())
        self.assertEqual(self.client.post(url, data=data).status_code, 403)
        self.as_staff(self.named_staff(role='manager', username='batch-manager'))
        self.assertEqual(self.client.post(url, data=data).status_code, 200)
        self.db.session.refresh(first)
        self.db.session.refresh(second)
        self.assertEqual(first.name, 'Bubble wand')
        self.assertEqual(first.price, Decimal('3.00'))
        self.assertEqual(second.price, Decimal('6.50'))

    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_multiple_popups_queue_changes_before_one_save(self):
        self.save()
        self.db.session.add(self.Product(name='Wand', price=Decimal('3.00'), category='Extras'))
        self.db.session.commit()
        BrowserChecks.browser(self, self.client.get('/admin/pos').data, '''
            document.querySelector('[data-pos-library-open=pos-library-manager]').click();
            assert(document.getElementById('pos-library-manager').matches(':modal'), 'saved items did not open as a modal');
            const editButtons = [...document.querySelectorAll('.pos-management-actions [data-pos-library-open]')];
            const row = editButtons[0].closest('tr');
            const batch = document.getElementById('pos-batch-editor');
            let sent;
            window.fetch = async (_, request) => {
                sent = JSON.parse(request.body.get('edits'));
                return {ok: false, json: async () => ({error: 'Try again'})};
            };
            editButtons.forEach((button, index) => {
                button.click();
                const editor = document.getElementById(button.dataset.posLibraryOpen).querySelector('form');
                editor.elements.price.value = String(index + 10);
                editor.requestSubmit();
                assert(!editor.closest('dialog').open, 'queue did not close the editor');
            });
            assert(!sent, 'queuing submitted a request');
            assert(batch.textContent.includes('2 items queued'), 'queue count is incorrect');
            assert(row.querySelector('[data-pos-inline-edit][name=price]').value === '10', 'row did not show popup edit');
            for (const [name, value] of Object.entries({price:'12', category:'Extras', tile_colour:'#dbeafe'})) {
                const field = row.querySelector(`[data-pos-inline-edit][name=${name}]`);
                field.value = value;
                field.dispatchEvent(new Event('input', {bubbles:true}));
            }
            editButtons[0].click();
            const editor = document.getElementById(editButtons[0].dataset.posLibraryOpen).querySelector('form');
            assert(editor.elements.price.value === '12' && editor.elements.category.value === 'Extras' &&
                editor.elements.tile_colour.value === '#dbeafe', 'popup lost the inline edits');
            editor.elements.price.value = '15';
            editor.querySelector('[data-pos-library-close]').click();
            batch.requestSubmit();
            await new Promise(resolve => setTimeout(resolve, 25));
            assert(sent.length === 2 && sent[0].price === '12' && sent[0].category === 'Extras' &&
                sent[0].tile_colour === '#dbeafe' && sent[1].price === '11', 'batch did not contain both queued edits');
            assert(batch.textContent.includes('Try again'), 'save failure was not shown');
            assert(!batch.querySelector('button').disabled, 'save failed and could not be retried');
        ''', 390)

    def test_tile_order_is_shared_and_requires_valid_manager_submission(self):
        first = self.Product(name='Bubbles', price=Decimal('2.00'))
        second = self.Product(name='Face paint', price=Decimal('5.00'))
        self.db.session.add_all([first, second])
        self.db.session.commit()
        ids = [second.id, first.id]
        url = '/admin/pos/library/order'
        self.assertEqual(self.client.post(url, data={'csrf_token': 'wrong', 'product_id': ids}).status_code, 400)
        self.assertEqual(self.client.post(url, data={'csrf_token': 'token', 'product_id': ids[:1]}).status_code, 409)
        self.assertEqual(self.client.post(url, data={'csrf_token': 'token', 'product_id': ids, 'columns': '4'}).status_code, 400)
        self.assertEqual(self.client.post(url, data={'csrf_token': 'token', 'product_id': [first.id] * 2}).status_code, 400)
        manager = self.named_staff(role='manager', username='tile-manager')
        self.as_staff(manager)
        result = self.client.post(url, data={'csrf_token': 'token', 'product_id': ids, 'columns': '3'})
        self.assertEqual(result.get_json(), {'product_ids': ids, 'columns': 3})
        self.db.session.add(self.Product(name='A new item', price=Decimal('1.00')))
        self.db.session.commit()
        self.as_staff(self.named_staff())
        self.assertEqual(self.client.post(url, data={'csrf_token': 'token', 'product_id': ids}).status_code, 403)
        page = self.client.get('/admin/pos').data
        self.assertIn(b'class="pos-product-grid" data-columns="3"', page)
        self.assertLess(page.index(b'data-product-name="Face paint"'), page.index(b'data-product-name="Bubbles"'))
        self.assertLess(page.index(b'data-product-name="Bubbles"'), page.index(b'data-product-name="A new item"'))

    @unittest.skipUnless(EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_item_editor_and_tile_order_dialogs_on_phone(self):
        self.save()
        self.db.session.add(self.Product(name='Wand', price=Decimal('3.00'), tile_colour='#dcfce7'))
        self.db.session.commit()
        BrowserChecks.browser(self, self.client.get('/admin/pos').data, '''
            document.querySelector('[data-pos-library-open=pos-library-manager]').click();
            assert(document.getElementById('pos-library-manager').matches(':modal'), 'saved items did not open as a modal');
            document.querySelector('[data-pos-library-open=pos-new-item]').click();
            const editor = document.getElementById('pos-new-item');
            assert(editor.matches(':modal'), 'new item editor is not modal');
            assert(document.activeElement.name === 'name', 'initial focus is not on the item name');
            assert(editor.getBoundingClientRect().width <= innerWidth, 'editor overflows phone');
            const price = editor.querySelector('[name=price]');
            const category = editor.querySelector('[name=category]');
            assert(price.getBoundingClientRect().top === category.getBoundingClientRect().top, 'price and category are vertically misaligned');
            assert(price.getBoundingClientRect().height === category.getBoundingClientRect().height, 'price and category have different heights');
            for (const control of [price, category]) {
                control.focus();
                const style = getComputedStyle(control);
                assert(parseFloat(style.outlineOffset) + parseFloat(style.outlineWidth) <= 0, 'focus outline extends outside the field');
            }
            const names = editor.querySelector('[name=variations]');
            names.value = 'Large\\nSmall';
            names.dispatchEvent(new Event('input'));
            const counts = editor.querySelectorAll('[data-pos-variation-colours] input[min="0"]');
            assert(counts.length === 2, 'each variation needs a stock field');
            counts[0].value = '2';
            counts[0].dispatchEvent(new Event('input'));
            counts[1].value = '5';
            counts[1].dispatchEvent(new Event('input'));
            const savedStock = JSON.parse(editor.querySelector('[name=variation_stock]').value);
            assert(savedStock.Large === 2 && savedStock.Small === 5, 'stock counts must be stored separately');
            const prices = editor.querySelectorAll('[data-pos-variation-colours] input[min="0.01"]');
            assert(prices.length === 2, 'each variation needs a price field');
            prices[0].value = '7.50';
            prices[0].dispatchEvent(new Event('input'));
            const savedPrices = JSON.parse(editor.querySelector('[name=variation_prices]').value);
            assert(savedPrices.Large === '7.50' && !Object.hasOwn(savedPrices, 'Small'), 'blank prices should use the item price');
            editor.querySelector('[data-pos-library-close]').click();
            assert(!editor.open, 'cancel did not dismiss the editor');
            const firstTile = document.querySelector('[data-product-id]');
            firstTile.click();
            const colour = document.querySelector('[data-pos-inline-edit][name=tile_colour]');
            colour.nextElementSibling.click();
            document.querySelector('#pos-colour-presets [data-colour="#dbeafe"]').click();
            document.getElementById('pos-colour-apply').click();
            assert(colour.value === '#dbeafe', 'inline swatch did not select its colour');
            const opener = document.querySelector('[data-pos-library-open=pos-tile-order]');
            opener.click();
            const order = document.getElementById('pos-tile-order');
            const form = order.querySelector('form');
            const [firstPreview, secondPreview] = order.querySelectorAll('li');
            assert(getComputedStyle(firstPreview).backgroundColor === 'rgb(219, 234, 254)', 'queued colour is missing from preview');
            assert(getComputedStyle(secondPreview).backgroundColor === 'rgb(220, 252, 231)', 'saved colour is missing from preview');
            order.querySelector('[data-pos-move=down]').click();
            assert(order.querySelector('[data-pos-drag]').textContent === 'Wand', 'move down failed');
            order.querySelector('[data-pos-library-close]').click();
            await new Promise(resolve => setTimeout(resolve, 25));
            opener.click();
            assert(order.querySelector('[data-pos-drag]').textContent === 'Face painting', 'cancel kept the unsaved order');
            const list = order.querySelector('ol');
            const columns = form.elements.columns;
            const previewFontSize = parseFloat(getComputedStyle(list.querySelector('[data-pos-drag]')).fontSize);
            const tillFontSize = parseFloat(getComputedStyle(firstTile.querySelector('strong')).fontSize);
            columns.value = '3';
            change(columns);
            assert(getComputedStyle(list).gridTemplateColumns.split(' ').length === 3, 'preview does not have three columns');
            assert(parseFloat(getComputedStyle(list.querySelector('[data-pos-drag]')).fontSize) < previewFontSize, 'preview wording did not adapt to narrower tiles');
            const [source, target] = list.querySelectorAll('[data-pos-drag]');
            const targetBox = target.getBoundingClientRect();
            list.setPointerCapture = () => {};
            source.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, pointerId: 1}));
            const point = {bubbles: true, pointerId: 1, clientX: targetBox.x + 10, clientY: targetBox.y + 10};
            list.dispatchEvent(new PointerEvent('pointermove', point));
            list.dispatchEvent(new PointerEvent('pointerup', point));
            assert(list.querySelector('[data-pos-drag]').textContent === 'Wand', 'drag failed to move tile');
            window.fetch = async (_, request) => ({
                ok: true, json: async () => ({
                    product_ids: request.body.getAll('product_id').map(Number), columns: Number(request.body.get('columns'))
                })
            });
            form.requestSubmit();
            await new Promise(resolve => setTimeout(resolve, 25));
            assert(!order.open, 'save did not dismiss rearrange dialog');
            assert(document.querySelector('[data-product-id]').dataset.productName === 'Wand', 'saved order did not update tiles');
            assert(getComputedStyle(firstTile).backgroundColor !== 'rgb(219, 234, 254)', 'saving the layout published the queued colour');
            assert(getComputedStyle(document.querySelector('.pos-product-grid')).gridTemplateColumns.split(' ').length === 3, 'saved till does not have three columns');
            assert(parseFloat(getComputedStyle(firstTile.querySelector('strong')).fontSize) < tillFontSize, 'till wording did not adapt to narrower tiles');
            assert(document.getElementById('pos-basket').children.length === 1, 'rearranging lost the basket');
        ''', 390)

    def test_named_cashier_permissions_prices_and_sale_attribution(self):
        self.save();product=self.Product.query.one()
        cashier=self.named_staff();self.as_staff(cashier)
        self.assertEqual(self.client.post('/admin/pos/library',data={'csrf_token':'token'}).status_code,403)
        self.assertEqual(self.client.get('/admin/pos/staff').status_code,403)
        self.assertEqual(self.client.get('/admin/pos/reconciliation').status_code,403)
        page=self.client.get('/admin/pos')
        self.assertEqual(page.status_code,200)
        self.assertNotIn(b'pos-library-manager',page.data)
        self.assertNotIn(b'id="pos-add-item"',page.data)
        data=dict(csrf_token='token',sale_token='c'*24,method='Cash',cash_tender='10.00')
        for item in (dict(name=product.name,quantity=1,price='5.00',product_id=product.id),dict(name='Custom',quantity=1,price='7.50')):
            self.client.post('/admin/pos/sales',data={**data,'items':json.dumps([item])})
            self.assertEqual(self.Sale.query.count(),0)
        self.client.post('/admin/pos/sales',data={**data,'items':json.dumps([dict(name=product.name,quantity=1,price='7.50',product_id=product.id)])})
        sale=self.Sale.query.one()
        self.assertEqual(sale.staff_id,cashier.id);self.assertEqual(sale.staff_name,'Named cashier');self.assertFalse(sale.price_override)
        self.assertEqual(self.client.post(f'/admin/pos/sales/{sale.id}/refund',data={'csrf_token':'token'}).status_code,403)
        cashier.enabled=False;self.db.session.commit()
        self.assertIn('/staff/login',self.client.get('/admin/pos').location)

    def test_staff_pin_login_throttling_and_manager_pin_storage(self):
        row=self.named_staff(role='manager',username='manager')
        client=self.app.test_client()
        page=client.get('/admin/pos/staff/login');self.assertEqual(page.status_code,200)
        with client.session_transaction() as state:csrf=state['pos_login_csrf']
        self.assertEqual(client.post('/admin/pos/staff/login',data={'csrf_token':'bad'}).status_code,400)
        result=client.post('/admin/pos/staff/login',data=dict(csrf_token=csrf,pin='1'))
        self.assertEqual(result.status_code,302)
        with client.session_transaction() as state:
            self.assertEqual(state['pos_staff_id'],row.id);self.assertNotIn('admin_authenticated',state)
        for index in range(5):
            self.client.post('/admin/pos/staff/login',data={'csrf_token':self.client.get('/admin/pos/staff/login').data.decode().split('name="csrf_token" value="')[1].split('"')[0],'pin':'999999'})
        with self.client.session_transaction() as state:csrf=state['pos_login_csrf']
        self.assertEqual(self.client.post('/admin/pos/staff/login',data=dict(csrf_token=csrf,pin='1')).status_code,429)
        self.assertNotEqual(row.pin_hash,'1')

    def test_manager_cannot_change_a_saved_price_at_checkout(self):
        manager=self.named_staff('manager','manager');self.as_staff(manager)
        result=self.client.post('/admin/pos/library',data=dict(csrf_token='token',name='Glitter',price='3.00',category='Extras',shortcut='yes'))
        self.assertEqual(result.status_code,302)
        product=self.Product.query.one();self.assertEqual(product.category,'Extras');self.assertTrue(product.shortcut)
        self.client.post('/admin/pos/sales',data=dict(csrf_token='token',sale_token='v'*24,method='Cash',cash_tender='5.00',
            items=json.dumps([dict(name='Glitter',quantity=1,price='2.00',product_id=product.id)])))
        self.assertEqual(self.Sale.query.count(), 0)
        self.client.post('/admin/pos/sales',data=dict(csrf_token='token',sale_token='v'*24,method='Cash',cash_tender='5.00',
            items=json.dumps([dict(name='Glitter',quantity=1,price='3.00',product_id=product.id)])))
        self.assertEqual(self.Sale.query.one().amount, Decimal('3.00'))
        self.assertFalse(self.Sale.query.one().price_override)
        self.assertEqual(self.Sale.query.one().staff_name,'Named manager')

    def test_manager_can_create_reset_and_disable_staff_pins(self):
        payload=dict(csrf_token='token',name='Till assistant',role='cashier',enabled='yes',pin='1')
        self.assertEqual(self.client.post('/admin/pos/staff',data=payload).status_code,302)
        row=self.staff_models[0].query.one()
        self.assertEqual(row.role,'cashier');self.assertTrue(row.enabled)
        old_hash=row.pin_hash
        self.client.post('/admin/pos/staff',data={**payload,'staff_id':row.id,'pin':'02','enabled':''})
        self.assertNotEqual(row.pin_hash,old_hash);self.assertFalse(row.enabled)
        self.assertEqual(pos_operations.money('999999.99'),Decimal('999999.99'))
        self.assertEqual(pos_operations.money('-999999.99',signed=True),Decimal('-999999.99'))

    def test_pins_are_unique_preserve_zeroes_and_have_no_minimum_length(self):
        first=dict(csrf_token='token',name='First staff',role='cashier',enabled='yes',pin='0')
        self.client.post('/admin/pos/staff',data=first)
        row=self.staff_models[0].query.one()
        self.client.post('/admin/pos/staff',data={**first,'name':'Second staff'})
        self.assertEqual(self.staff_models[0].query.count(),1)
        self.client.post('/admin/pos/staff',data={**first,'name':'Second staff','pin':'00'})
        self.assertEqual(self.staff_models[0].query.count(),2)
        self.assertNotEqual(row.pin_digest,self.access.pin_digest('00'))
        original=row.pin_hash
        self.client.post('/admin/pos/staff',data={**first,'staff_id':row.id,'pin':'','enabled':''})
        self.assertEqual(row.pin_hash,original)
        self.client.post('/admin/pos/staff',data={**first,'name':'Third staff'})
        self.assertEqual(self.staff_models[0].query.count(),2)
        for pin in ('','12a',' 1','1'*257):
            self.client.post('/admin/pos/staff',data={**first,'name':'Invalid staff','pin':pin})
        self.assertEqual(self.staff_models[0].query.count(),2)
        login=self.app.test_client()
        login.get('/admin/pos/staff/login')
        with login.session_transaction() as state:csrf=state['pos_login_csrf']
        self.assertEqual(login.post('/admin/pos/staff/login',data=dict(csrf_token=csrf,pin='0')).status_code,200)
        self.assertEqual(login.post('/admin/pos/staff/login',data=dict(csrf_token=csrf,pin='00')).status_code,302)
        with login.session_transaction() as state:
            self.assertEqual(state['pos_staff_id'],self.staff_models[0].query.filter_by(name='Second staff').one().id)
        page=self.client.get('/admin/pos/staff')
        self.assertNotIn(b'minlength=',page.data)
        self.assertNotIn(row.pin_hash.encode(),page.data)

    def test_existing_staff_accounts_upgrade_and_require_pin_allocation(self):
        self.db.session.remove()
        with self.db.engine.begin() as connection:
            connection.exec_driver_sql('DROP TABLE pos_staff')
            connection.exec_driver_sql('CREATE TABLE pos_staff (id INTEGER PRIMARY KEY,username VARCHAR(80) UNIQUE,name VARCHAR(120),password_hash TEXT NOT NULL,role VARCHAR(12),enabled BOOLEAN)')
            connection.execute(self.db.text('INSERT INTO pos_staff (id,username,name,password_hash,role,enabled) VALUES (1,:username,:name,:hash,:role,1)'),
                dict(username='legacy',name='Legacy staff',hash=generate_password_hash('old-password-123'),role='cashier'))
        pos.ensure_schema(self.db);pos.ensure_schema(self.db)
        row=self.staff_models[0].query.one()
        self.assertIsNone(row.pin_hash)
        self.client.post('/admin/pos/staff',data=dict(csrf_token='token',staff_id=row.id,name=row.name,role=row.role,enabled='yes',pin='7'))
        self.assertEqual(row.pin_digest,self.access.pin_digest('7'))

    def test_held_baskets_are_private_recoverable_and_reuse_sale_token(self):
        cashier=self.named_staff();self.as_staff(cashier)
        payload=dict(csrf_token='token',label='Waiting customer',items=[self.saved_tile()],waiver=None)
        self.assertEqual(self.client.post('/admin/pos/held',json={**payload,'csrf_token':'bad'}).status_code,400)
        saved=self.client.post('/admin/pos/held',json=payload)
        self.assertEqual(saved.status_code,200)
        held_id=saved.json['id']
        other=self.named_staff(username='other');self.as_staff(other)
        self.assertEqual(self.client.get('/admin/pos/held').json['baskets'],[])
        self.assertEqual(self.client.post(f'/admin/pos/held/{held_id}/resume',json={'csrf_token':'token'}).status_code,404)
        self.as_staff(cashier)
        resumed=self.client.post(f'/admin/pos/held/{held_id}/resume',json={'csrf_token':'token'})
        again=self.client.post(f'/admin/pos/held/{held_id}/resume',json={'csrf_token':'token'})
        self.assertEqual(resumed.json['sale_token'],again.json['sale_token'])
        self.assertEqual(resumed.json['payload']['items'][0]['price'],'7.50')

    def test_refund_receipt_and_loyalty_review_are_logged_once(self):
        sale,data=self.refundable_sale()
        sale.loyalty_result_json=json.dumps([dict(participant_id=1,name='Member',points=1,message='Point awarded')])
        self.db.session.commit()
        data.update(email_refund_receipt='yes',refund_receipt_email='customer@example.com')
        self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        refund=self.Refund.query.one()
        self.assertEqual(refund.receipt_status,'Sent');self.mail.assert_called_once()
        self.assertIn('Remaining paid',self.mail.call_args.args[2])
        self.assertEqual(refund.loyalty_review_status,'Needs review')
        result=self.client.post(f'/admin/pos/refunds/{refund.id}/loyalty-review',data=dict(csrf_token='token',review_note='Partial return; the painting was completed, so retain the point.'))
        self.assertEqual(result.status_code,302);self.assertEqual(refund.loyalty_review_status,'Reviewed')
        self.assertEqual(refund.loyalty_reviewed_by,'Portal administrator')

    def test_day_end_reconciliation_explains_variances_and_detects_later_sales(self):
        from zoneinfo import ZoneInfo
        sale,data=self.refundable_sale();today=datetime.now(ZoneInfo('Europe/London')).date()
        self.assertEqual(self.close_day(today).status_code,302)
        row=self.operation_models[1].query.one()
        self.assertEqual(row.values['expected_cash'],'115.00');self.assertEqual(row.values['cash_variance'],'0.00')
        self.assertIsNotNone(self.app.extensions['pos_reconciliation_closed'](today,self.ledger.summary(today)))
        self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        self.assertIsNone(self.app.extensions['pos_reconciliation_closed'](today,self.ledger.summary(today)))
        summary=self.ledger.summary(today)
        form=dict(csrf_token='token',date=today.isoformat(),version=str(row.id),ledger_version=summary['version'],action='close',checked='yes',
            opening_cash='100',other_cash_in='0',other_cash_out='0',counted_cash='1',sumup_net='0',notes='')
        self.assertEqual(self.client.post('/admin/pos/reconciliation',data=form).status_code,400)
        form['notes']='Counted short; manager investigating.'
        self.assertEqual(self.client.post('/admin/pos/reconciliation',data=form).status_code,302)
        self.assertEqual(self.operation_models[1].query.count(),2)
        self.assertEqual(row.values['cash_variance'],'0.00')

    def test_live_public_event_preview_is_only_recorded_on_close(self):
        from zoneinfo import ZoneInfo
        sale, _ = self.refundable_sale()
        today = datetime.now(ZoneInfo('Europe/London')).date()
        event = self.Event(name='Public fair', event_date=today, status='Open')
        private = self.Event(name='Private event', event_date=today, status='Open')
        self.db.session.add_all([event, private])
        self.db.session.flush()
        sale.trading_event_id = event.id
        self.db.session.commit()
        live = self.client.get(f'/admin/pos/event-summary?date={today.isoformat()}')
        self.assertEqual(live.status_code, 200)
        self.assertIn(b'Public fair', live.data)
        self.assertNotIn(b'Private event', live.data)
        self.assertEqual(self.operation_models[1].query.count(), 0)
        self.assertEqual(self.close_day(today).status_code, 302)
        saved, = self.operation_models[1].query.one().values['public_events']
        self.assertEqual(saved['event_id'], event.id)
        self.assertEqual(saved['ledger']['gross'], '15.00')

    def test_refund_email_failure_can_retry_without_repeating_refund(self):
        sale,data=self.refundable_sale()
        data.update(email_refund_receipt='yes',refund_receipt_email='customer@example.com')
        self.mail.return_value=False
        self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        refund=self.Refund.query.one();self.assertEqual(refund.status,'Refunded');self.assertEqual(refund.receipt_status,'Failed')
        self.mail.return_value=True
        self.client.post(f'/admin/pos/refunds/{refund.id}/receipt/retry',data={'csrf_token':'token'})
        self.assertEqual(refund.receipt_status,'Sent');self.assertEqual(self.Refund.query.count(),1)
        self.assertEqual(self.client.post(f'/admin/pos/refunds/{refund.id}/receipt/retry',data={'csrf_token':'token'}).status_code,409)

    @unittest.skipUnless(EDGE.is_file(),'Edge is not installed')
    def test_card_button_requires_server_settings_and_highlights_when_ready(self):
        self.save()
        for configured in (False,True):
            with patch.dict(os.environ,SUMUP_API_KEY='secret-test-value' if configured else '',
                    SUMUP_MERCHANT_CODE='MERCHANT' if configured else '',SUMUP_POS_AFFILIATE_KEY='affiliate-test-value' if configured else ''):
                page=self.client.get('/admin/pos', headers={'User-Agent': 'CLPaintsPOSAndroid/0.3.0 SumUpNative/2'})
                self.assertNotIn(b'secret-test-value',page.data)
                if not configured:
                    self.assertIn(b'SUMUP_POS_AFFILIATE_KEY',page.data)
                    self.assertIn(b'Missing',page.data)
                BrowserChecks.browser(self,page.data,'''
                    const card=document.getElementById('pos-card-pay');
                    assert(card.disabled,'empty basket can start card payment');
                    assert(card.closest('.pos-sale-panel') && card.form.id==='pos-checkout','card button missing from the basket checkout');
                    document.querySelector('[data-product-id]').click();
                    assert(card.disabled===EXPECTED_DISABLED,'card availability ignores server setup');
                    assert(card.classList.contains('pos-card-ready')===!EXPECTED_DISABLED,'ready card button not highlighted');
                    assert(document.getElementById('pos-card-status').textContent.includes(EXPECTED_DISABLED?'until SumUp is configured':'ready'),'card readiness explanation missing');
                    if (!EXPECTED_DISABLED) {
                        let method;
                        const form=document.getElementById('pos-checkout');
                        form.addEventListener('submit', event=>{
                            event.preventDefault();
                            method=new FormData(form,event.submitter).get('method');
                        },{once:true});
                        card.click();
                        assert(method==='Card','mobile card button did not submit the normal checkout');
                    }
                '''.replace('EXPECTED_DISABLED','false' if configured else 'true'),width=390)

    @unittest.skipUnless(EDGE.is_file(),'Edge is not installed')
    def test_phone_basket_shortcut_and_cash_use_the_shared_checkout(self):
        self.save()
        for index in range(7):
            self.saved_tile(name=f'Extra tile {index}', price='1.00')
        markup=self.client.get('/admin/pos').data
        for width in (320,390):
            with self.subTest(width=width):
                BrowserChecks.browser(self,markup,'''
                    const toggle=document.getElementById('pos-mobile-basket-toggle');
                    const panel=document.querySelector('.pos-sale-panel');
                    const browse=document.querySelector('.pos-browse');
                    const content=document.querySelector('.pos-popup-content');
                    assert(toggle.getClientRects().length && panel.getClientRects().length,'basket and shortcut should both be available');
                    assert(!browse.inert,'product library cannot be inert');
                    const firstTile=document.querySelector('[data-product-name="Face painting"]');
                    firstTile.click();
                    assert(document.getElementById('pos-mobile-basket-count').textContent==='1','basket count did not update');
                    assert(document.getElementById('pos-mobile-basket-total').textContent.includes('7.50'),'shortcut total did not update');
                    toggle.click();
                    assert(panel.contains(document.activeElement),'basket shortcut did not focus the basket');
                    const cash=document.getElementById('pos-cash-open');
                    assert(!cash.disabled && panel.contains(cash),'basket checkout is unavailable');
                    cash.click();
                    assert(document.activeElement===document.getElementById('pos-cash-tender'),'cash button did not open tender directly');
                    document.getElementById('pos-cash-cancel').click();
                    assert(document.activeElement===cash && !browse.inert,'cash cancel did not return to checkout');
                    for(const tile of [...document.querySelectorAll('.pos-product')].filter(tile => tile !== firstTile)) tile.click();
                    content.scrollTop=content.scrollHeight;
                    assert(content.scrollTop>0 && panel.scrollTop===0,'phone checkout does not share the till scroll area');
                    toggle.click();
                    assert(document.getElementById('pos-basket').children.length===8,'returning to basket lost items');
                    document.getElementById('pos-change-waiver').click();
                    assert(document.activeElement===document.getElementById('pos-query'),'change waiver did not focus basket search');
                    assert(document.documentElement.scrollWidth<=innerWidth,'mobile till overflows screen');
                ''',width=width)

    @unittest.skipUnless(EDGE.is_file(),'Edge is not installed')
    def test_phone_shortcuts_quantity_receipts_and_history(self):
        self.save()
        markup=self.client.get('/admin/pos').data
        for width in (320,390):
            with self.subTest(width=width):
                BrowserChecks.browser(self,markup,'''
                    const product=document.querySelector('[data-product-id]');
                    const nav=document.querySelector('.pos-till-shortcuts');
                    const select=name=>nav.querySelector('[data-pos-shortcut="'+name+'"]').click();
                    const visible=element=>element.getClientRects().length>0;
                    const form=document.getElementById('pos-checkout');
                    product.click();product.click();
                    assert(product.dataset.basketQuantity==='2','tile quantity feedback missing');
                    select('waivers');
                    assert(document.activeElement===document.getElementById('pos-query') && visible(product),'waiver shortcut did not focus search or hid items');
                    document.getElementById('pos-query').value='Customer';
                    document.querySelector('#pos-waiver-panel [data-pos-section-close]').click();
                    select('history');
                    assert(document.getElementById('pos-history').open && visible(document.getElementById('pos-sale-query')),'history search is unreachable');
                    document.querySelector('#pos-history [data-pos-section-close]').click();
                    select('basket');
                    const basket=document.getElementById('pos-basket');
                    assert(visible(basket) && visible(product),'basket shortcut hid items');
                    basket.querySelector('[data-quantity-step="1"]').click();
                    assert(document.getElementById('pos-mobile-basket-count').textContent==='3','quantity plus did not update shortcut');
                    assert(product.dataset.basketQuantity==='3','quantity plus did not update tile');
                    basket.querySelector('[data-quantity-step="-1"]').click();
                    assert(JSON.parse(document.getElementById('pos-items').value)[0].quantity===2,'quantity minus did not update checkout');
                    const options=document.getElementById('pos-sale-options');
                    options.open=true;
                    document.getElementById('pos-receipt-requested').click();
                    document.getElementById('pos-receipt-email').value='customer@example.com';
                    options.open=false;
                    select('items');select('basket');
                    assert(new FormData(form).get('receipt_email')==='customer@example.com','navigation lost receipt preference');
                    document.getElementById('pos-cash-open').click();
                    const shortcuts = [...document.querySelectorAll('[data-cash-tender]')];
                    assert(shortcuts.map(button => button.dataset.cashTender).join(',') === 'exact,5,10,20', 'cash shortcut order is incorrect');
                    shortcuts[1].click();
                    assert(document.getElementById('pos-cash-tender').value === '5.00', 'five pound shortcut set the wrong tender');
                    document.querySelector('[data-cash-tender="20"]').click();
                    assert(document.getElementById('pos-cash-tender').value==='20.00','cash shortcut set wrong tender');
                    assert(document.getElementById('pos-cash-change').textContent.includes('5.00'),'cash shortcut change is wrong');
                    document.querySelector('[data-cash-tender="10"]').click();
                    assert(document.getElementById('pos-cash-confirm').disabled,'underpaid shortcut can complete');
                    document.querySelector('[data-cash-tender="exact"]').click();
                    assert(!document.getElementById('pos-cash-confirm').disabled && document.getElementById('pos-cash-change').textContent.includes('0.00'),'exact cash shortcut failed');
                    const keypad = document.getElementById('pos-cash-keypad');
                    const tender = document.getElementById('pos-cash-tender');
                    assert(keypad.getBoundingClientRect().height > 0, 'cash keypad did not appear');
                    const tap = key => keypad.querySelector(`[data-cash-key="${key}"]`).click();
                    tap('clear');
                    assert(!tender.value && document.getElementById('pos-cash-confirm').disabled, 'clear did not reset tender');
                    for (const key of ['2', '0', '.', '5', '5', '9']) tap(key);
                    assert(tender.value === '20.55', 'keypad did not preserve decimal amounts');
                    tap('backspace');
                    assert(tender.value === '20.5' && document.getElementById('pos-cash-change').textContent.includes('5.50'), 'keypad did not update change');
                    const token=new FormData(form).get('sale_token');
                    select('waivers');
                    assert(document.getElementById('pos-query').value==='Customer','navigation cleared search');
                    select('items');
                    assert(new FormData(form).get('sale_token')===token,'navigation replaced sale token');
                    for(const shortcut of nav.querySelectorAll('[data-pos-shortcut]')){
                        const rect=shortcut.getBoundingClientRect();
                        assert(rect.height>=44 && rect.left>=0 && rect.right<=innerWidth,'shortcut is too small or outside screen');
                    }
                    assert(document.documentElement.scrollWidth<=innerWidth,'mobile layout overflows viewport');
                ''',width=width)

    @unittest.skipUnless(EDGE.is_file(),'Edge is not installed')
    def test_categories_shortcuts_and_held_baskets_on_tablet(self):
        self.db.session.add_all([self.Product(name='Painting',price=Decimal('7.50'),category='Faces',shortcut=True),
            self.Product(name='Glitter',price=Decimal('3.00'),category='Extras',shortcut=False)])
        self.db.session.commit()
        markup=self.client.get('/admin/pos').data
        for width in (1024,800):
            BrowserChecks.browser(self,markup,'''
                const category=document.getElementById('pos-product-category');
                category.value='Extras';change(category);
                assert([...document.querySelectorAll('[data-product-id]')].filter(button=>!button.hidden).length===1,'category filter incorrect');
                document.getElementById('pos-shortcuts-only').click();
                assert([...document.querySelectorAll('[data-product-id]')].every(button=>button.hidden),'quick item filter incorrect');
                category.value='';change(category);
                const product=[...document.querySelectorAll('[data-product-id]')].find(button=>!button.hidden);
                assert(product.dataset.productName==='Painting','wrong quick item shown');product.click();
                let heldPayload;
                window.fetch=async (url,options={})=>({ok:true,redirected:false,json:async()=>{
                    if(options.method==='POST'&&String(url).endsWith('/resume'))return {payload:heldPayload,sale_token:'hhhhhhhhhhhhhhhhhhhhhhhh'};
                    if(options.method==='POST'){heldPayload=JSON.parse(options.body);return {id:1,next_sale_token:'nnnnnnnnnnnnnnnnnnnnnnnn'};}
                    return {baskets:heldPayload?[{id:1,label:'Waiting family',status:'Held'}]:[]};
                }});
                document.getElementById('pos-held-controls').open=true;
                await new Promise(resolve=>setTimeout(resolve,0));
                document.getElementById('pos-hold-label').value='Waiting family';
                document.getElementById('pos-hold-basket').click();
                await new Promise(resolve=>setTimeout(resolve,0));
                assert(document.getElementById('pos-basket').children.length===0,'holding basket did not clear till');
                document.querySelector('#pos-held-list button').click();
                await new Promise(resolve=>setTimeout(resolve,0));
                assert(document.getElementById('pos-basket').children.length===1,'resume did not restore basket');
                assert(document.getElementById('pos-checkout').elements.sale_token.value==='hhhhhhhhhhhhhhhhhhhhhhhh','held sale identity changed');
                assert(JSON.parse(sessionStorage.getItem('clpaints-pos-draft')).saleToken==='hhhhhhhhhhhhhhhhhhhhhhhh','resumed sale identity will be lost on refresh');
                assert(document.documentElement.scrollWidth<=innerWidth,'tablet till overflows screen');
            ''',width=width)

    @unittest.skipUnless(EDGE.is_file(),'Edge is not installed')
    def test_cashier_controls_and_live_reconciliation_preview(self):
        self.save();cashier=self.named_staff();self.as_staff(cashier)
        markup=self.client.get('/admin/pos').data
        BrowserChecks.browser(self,markup,'''
            document.querySelector('[data-product-id]').click();
            assert(document.querySelectorAll('#pos-basket input').length === 1, 'cashier can edit unit price');
            assert(!document.querySelector('#pos-add-item'),'cashier can enter custom items');
            assert(document.getElementById('pos-cash-open') && !document.getElementById('pos-cash-open').disabled,'cashier cannot take cash');
        ''',width=1024)
        manager=self.named_staff('manager','manager');self.as_staff(manager)
        markup=self.client.get('/admin/pos/reconciliation').data
        BrowserChecks.browser(self,markup,'''
            const form=document.querySelector('[data-pos-reconciliation]');
            for(const name of ['opening_cash','other_cash_in','other_cash_out','counted_cash','sumup_net'])form.elements[name].value='0.00';
            form.elements.opening_cash.value='20.00';form.elements.counted_cash.value='19.00';form.dispatchEvent(new Event('input'));
            const variance=form.querySelector('[data-reconcile-value=cash_variance]');
            assert(variance.textContent.includes('1.00') && variance.classList.contains('pos-reconcile-difference'),'cash difference not highlighted');
            form.elements.counted_cash.value='20.00';form.dispatchEvent(new Event('input'));
            assert(!variance.classList.contains('pos-reconcile-difference'),'matched cash still flagged');
        ''',width=1024)

    def test_cash_refunds_are_itemised_bounded_idempotent_and_audited(self):
        sale, data = self.refundable_sale()
        path = f'/admin/pos/sales/{sale.id}/refund'
        self.assertEqual(self.app.test_client().post(path,data=data).status_code,401)
        self.assertEqual(self.client.post(path,data={**data,'csrf_token':'bad'}).status_code,400)
        for changes in ({'refund_quantity_0':'3'},{'refund_quantity_0':'-1'},{'refund_quantity_0':'1.5'},{'reason':''},{'refund_confirmed':''}):
            self.client.post(path,data={**data,**changes})
            self.assertEqual(self.Refund.query.count(),0)
        self.client.post(path,data=data)
        self.client.post(path,data=data)
        refund = self.Refund.query.one()
        self.assertEqual(refund.amount,Decimal('7.50'))
        self.assertEqual(refund.status,'Refunded')
        self.assertEqual(refund.items[0]['name'],'Painting')
        self.assertIsNotNone(refund.completed_at)
        self.assertEqual(sale.refunded_total,Decimal('7.50'))
        self.client.post(path,data={**data,'refund_token':'s'*24,'refund_quantity_0':'2'})
        self.assertEqual(self.Refund.query.count(),1)
        self.client.post(path,data={**data,'refund_token':'s'*24})
        self.assertEqual(sale.refunded_total,sale.amount)
        self.assertIn(b'Net paid: &pound;0.00',self.client.get(f'/admin/pos/sales/{sale.id}').data)

    def test_card_refund_success_and_unknown_response_verification(self):
        sale,data = self.refundable_sale('Card')
        path = f'/admin/pos/sales/{sale.id}/refund'
        with patch.dict(os.environ,SUMUP_API_KEY='test'), patch('pos_finances.post_reader_refund') as provider:
            provider.side_effect=URLError('Connection lost')
            self.client.post(path,data=data)
            refund=self.Refund.query.one()
            self.assertEqual(refund.status,'Awaiting verification')
            self.assertEqual(sale.refunded_total,0)
            self.assertEqual(self.client.post(path,data={**data,'refund_token':'u'*24}).status_code,409)
            self.client.post(path,data=data)
            provider.assert_called_once_with('MERCHANT','transaction-id',Decimal('7.50'))
            self.reader.return_value={**self.reader.return_value,'refunded_amount':'7.50'}
            verify=f'/admin/pos/refunds/{refund.id}/verify'
            self.client.post(verify,data={'csrf_token':'token'})
            self.assertEqual(refund.status,'Refunded')
            self.assertEqual(sale.refunded_total,Decimal('7.50'))
            self.assertEqual(self.client.post(verify,data={'csrf_token':'token'}).status_code,409)
            provider.side_effect=None
            self.client.post(path,data={**data,'refund_token':'u'*24})
            self.assertEqual(sale.refunded_total,Decimal('15.00'))

    def test_card_refund_rejection_does_not_reduce_takings(self):
        sale,data=self.refundable_sale('Card')
        with patch.dict(os.environ,SUMUP_API_KEY='test'),patch('pos_finances.post_reader_refund',side_effect=HTTPError('https://api.sumup.com',403,'Denied',{},None)):
            self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        self.assertEqual(self.Refund.query.one().status,'Failed')
        self.assertEqual(sale.refunded_total,0)
        self.assertIsNone(self.Refund.query.one().completed_at)

    def test_day_ledger_counts_refunds_on_refund_date_and_breaks_down_items(self):
        from zoneinfo import ZoneInfo
        sale,data=self.refundable_sale()
        today=datetime.now(ZoneInfo('Europe/London')).date()
        yesterday=today-timedelta(days=1)
        sale.paid_at=datetime.combine(yesterday,datetime.min.time())+timedelta(hours=12)
        self.db.session.commit()
        self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        before=self.ledger.summary(yesterday)
        after=self.ledger.summary(today)
        self.assertEqual((before['gross'],before['refunds']),('15.00','0.00'))
        self.assertEqual((after['gross'],after['refunds'],after['net']),('0.00','7.50','-7.50'))
        self.assertEqual((before['items'][0]['sold'],after['items'][0]['refunded']),(2,1))
        self.assertEqual(after['transactions'][0]['type'],'Refund')
        self.assertEqual(self.ledger.cash_since(sale.paid_at)['amount'],Decimal('-7.50'))

    def test_event_cashup_totals_include_only_allocated_pos_transactions(self):
        from booking_cashup import totals
        from zoneinfo import ZoneInfo
        sale,data=self.refundable_sale()
        booking=self.Booking(status='Accepted');self.db.session.add(booking);self.db.session.flush()
        sale.booking_id=booking.id;sale.event_index=0;self.db.session.commit()
        self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        summary=self.ledger.summary(datetime.now(ZoneInfo('Europe/London')).date(),booking.id,0)
        self.assertEqual(summary['net'],'7.50')
        self.assertEqual(self.ledger.summary(datetime.now(ZoneInfo('Europe/London')).date(),booking.id,1)['gross'],'0.00')
        values={**{'pos_'+key:summary[key] for key in ('cash_sales','card_sales','cash_refunds','card_refunds')},'opening_till':'20.00','closing_till':'27.50'}
        result=totals(values)
        self.assertEqual(result['expected_till'],Decimal('27.50'))
        self.assertEqual(result['net'],Decimal('7.50'))
        self.assertEqual(result['till_variance'],0)
        values['opening_till']='35.00';values['pos_cash_before_opening']='15.00'
        self.assertEqual(totals(values)['expected_till'],Decimal('27.50'))

    def test_daily_handover_retains_transaction_and_item_snapshot(self):
        from zoneinfo import ZoneInfo
        sale,data=self.refundable_sale()
        today=datetime.now(ZoneInfo('Europe/London')).date().isoformat()
        page=self.client.get('/admin/handovers?date='+today)
        self.assertEqual(page.status_code,200)
        self.assertIn(b'Till sales &amp; refunds',page.data)
        self.assertIn(b'Painting',page.data)
        self.assertIn(b'Open day-end till reconciliation', page.data)
        form=dict(csrf_token='token',handover_date=today,version='',action='complete',manager_name='Manager',
            business_today='Trading',am_notes='Opened',pm_notes='Closed',incident_status='none')
        self.assertEqual(self.client.post('/admin/handovers',data=form).status_code,400)
        self.assertEqual(self.close_day(datetime.now(ZoneInfo('Europe/London')).date()).status_code,302)
        self.assertNotIn(b'Open day-end till reconciliation', self.client.get('/admin/handovers?date='+today).data)
        result=self.client.post('/admin/handovers',data=form)
        self.assertEqual(result.status_code,302)
        saved=self.Handover.query.one()
        self.assertEqual(saved.details['pos_ledger']['gross'],'15.00')
        self.assertEqual(saved.details['pos_ledger']['items'][0]['sold'],2)
        self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        self.assertEqual(saved.details['pos_ledger']['refunds'],'0.00')
        live=self.client.get('/admin/handovers?date='+today)
        self.assertIn(b'REF-1',live.data)
        self.assertIn(b'Open day-end till reconciliation', live.data)
        printed=self.client.get('/admin/handovers?date='+today+'&print=1')
        self.assertEqual(printed.status_code,200)
        self.assertIn(b'Painting',printed.data)
        self.assertNotIn(b'REF-1',printed.data)

    def test_cash_position_accounts_for_till_sales_and_refunds_once(self):
        opening=self.Movement(token='opening',kind='opening',source='other',destination='till',amount=0,
            opening_till=Decimal('20'),opening_safe=Decimal('100'),reason='Opening',checked_by='Manager',
            recorded_at=datetime.utcnow()-timedelta(hours=1))
        self.db.session.add(opening);self.db.session.commit()
        sale,data=self.refundable_sale()
        state=self.app.extensions['cash_journal_position']()
        self.assertEqual(state['till'],Decimal('35.00'))
        before=state['version']
        self.client.post(f'/admin/pos/sales/{sale.id}/refund',data=data)
        state=self.app.extensions['cash_journal_position']()
        self.assertEqual(state['till'],Decimal('27.50'))
        self.assertNotEqual(before,state['version'])
        booking=self.Booking(status='Accepted');self.db.session.add(booking);self.db.session.flush()
        row=self.Cashup(booking_id=booking.id,event_index=0,event_date=datetime.utcnow().date().isoformat(),revision=1,phase='Closed',
            recorded_by='Manager',data_json=json.dumps(dict(closing_till='27.50',closing_safe='100.00')))
        self.db.session.add(row);self.db.session.commit()
        state=self.app.extensions['cash_journal_position']()
        self.assertEqual(state['till'],Decimal('27.50'))

    def test_refund_provider_request_uses_exact_major_units_and_expected_status(self):
        from pos_finances import post_reader_refund
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.status=204
        with patch.dict(os.environ,SUMUP_API_KEY='test'),patch('pos_finances.urlopen',return_value=response) as provider:
            post_reader_refund('MERCHANT','transaction/id',Decimal('7.50'))
        req=provider.call_args.args[0]
        self.assertEqual(req.full_url,'https://api.sumup.com/v0.1/me/refund/transaction%2Fid')
        self.assertEqual(req.data,b'{"amount":7.50}')
        self.assertEqual(req.method,'POST')

    @unittest.skipUnless(EDGE.is_file(),'Edge is not installed')
    def test_refund_quantities_preview_and_cash_confirmation(self):
        sale,data=self.refundable_sale()
        markup=self.client.get(f'/admin/pos/sales/{sale.id}').data
        BrowserChecks.browser(self,markup,'''
            const form=document.querySelector('[data-refund-form]');
            form.closest('details').open=true;
            form.querySelector('[data-refund-all]').click();
            assert(form.querySelector('[data-refund-total]').textContent.includes('15.00'),'refund preview incorrect');
            const field=form.querySelector('[data-refund-price]');
            assert(field.value==='2' && field.max==='2','remaining quantities incorrect');
            field.value='1';field.dispatchEvent(new Event('input'));
            assert(form.querySelector('[data-refund-total]').textContent.includes('7.50'),'partial preview incorrect');
            assert(form.querySelector('[name=refund_confirmed]').required,'cash returned confirmation missing');
            assert(document.documentElement.scrollWidth<=innerWidth,'refund popup overflows phone');
        ''',width=390)

    def loyalty_fixture(self, count=2):
        from zoneinfo import ZoneInfo
        waiver = self.Waiver(waiver_reference='LOYALTY-WAIVER', responsible_first_name='Loyalty', responsible_last_name='Customer',
            responsible_email='loyalty@example.com', expiry_date=datetime.utcnow()+timedelta(days=30))
        event = self.Event(name='Public event', event_date=datetime.now(ZoneInfo('Europe/London')).date(), status='Open')
        self.db.session.add_all([waiver, event]); self.db.session.flush()
        people = [self.Participant(waiver_id=waiver.id, first_name=f'Member{index}', last_name='Customer') for index in range(count)]
        self.db.session.add_all(people); self.db.session.commit()
        data = dict(csrf_token='token', sale_token='l'*24, method='Cash', cash_tender='20.00', waiver_id=str(waiver.id),
            loyalty_event_id=str(event.id), loyalty_participant_id=[str(person.id) for person in people],
            items=json.dumps([self.saved_tile(name='Painting', quantity=count, price='7.50')]))
        return waiver, people, event, data

    def test_painted_participants_saved_and_foreign_participants_rejected(self):
        waiver,people,event,data=self.loyalty_fixture()
        data.pop('loyalty_participant_id');data.pop('loyalty_event_id')
        data['painted_participant_id']=[str(person.id) for person in people]
        data['painted_participant_id'].append('999999')
        self.client.post('/admin/pos/sales',data=data)
        self.assertEqual(self.Sale.query.count(),0)
        data['painted_participant_id']=[str(person.id) for person in people]
        self.client.post('/admin/pos/sales',data=data)
        sale=self.Sale.query.one()
        self.assertEqual([person['id'] for person in sale.selected_participants],[person.id for person in people])
        self.assertIn(b'Being painted:',self.client.get(f'/admin/pos/sales/{sale.id}').data)
        self.assertEqual(self.loyalty_models[2].query.count(),0)

    def test_underage_participants_cannot_be_selected_even_by_forged_post(self):
        waiver,people,event,data=self.loyalty_fixture()
        data['items']=json.dumps([self.saved_tile(name='Face painting',quantity=2,price='7.50')])
        people[0].age=1;people[1].age=2;self.db.session.commit()
        html=self.client.get('/admin/pos/waivers?q=Member0').json['html']
        self.assertIn('UNDER 2 at signing',html)
        self.assertIn('UNDER 3 at signing',html)
        self.client.post('/admin/pos/sales',data=data)
        self.assertEqual(self.Sale.query.count(),0)
        data.pop('loyalty_participant_id'); data.pop('loyalty_event_id')
        data['painted_participant_id']=[str(person.id) for person in people]
        self.client.post('/admin/pos/sales',data=data)
        self.assertEqual(self.Sale.query.count(),0)
        people[1].age=3;self.db.session.commit()
        data['painted_participant_id']=[str(people[0].id)]
        self.client.post('/admin/pos/sales',data=data)
        self.assertEqual(self.Sale.query.count(),0)
        data.pop('painted_participant_id')
        data['participant_id']=str(people[0].id)
        data['items']=json.dumps([self.saved_tile(name='Souvenir pen',quantity=1,price='2.00')])
        self.client.post('/admin/pos/sales',data=data)
        self.assertEqual(self.Sale.query.count(),1)
        self.assertEqual(self.Sale.query.one().participant_id,people[0].id)

    def test_search_identifies_matched_person_and_expired_waiver(self):
        waiver,people,event,data=self.loyalty_fixture()
        result=self.client.get('/admin/pos/waivers?q=Member0').get_json()['html']
        self.assertIn('Participant match',result)
        self.assertIn('<mark>Member0 Customer</mark>',result)
        result=self.client.get('/admin/pos/waivers?q=Loyalty').get_json()['html']
        self.assertIn('Account holder match',result)
        waiver.expiry_date=datetime.utcnow()-timedelta(days=1);self.db.session.commit()
        result=self.client.get('/admin/pos/waivers?q=Loyalty').get_json()['html']
        self.assertIn('Obtain current consent',result)
        self.assertNotIn('data-waiver-id=',result)

    @unittest.skipUnless(EDGE.is_file(),'Edge is not installed')
    def test_select_two_people_warns_for_one_paint_and_pins_checkout(self):
        waiver,people,event,data=self.loyalty_fixture(count=3)
        self.save(loyalty_reward='yes',variations='')
        markup=self.client.get('/admin/pos?q=Loyalty').data
        BrowserChecks.browser(self,markup, '''
            const checks=[...document.querySelectorAll('.pos-paint-person')];
            checks.slice(0,2).forEach(field=>{field.checked=true;change(field);});
            document.querySelector('button[data-waiver-id]').click();
            document.querySelector('.pos-product').click();
            const form=new FormData(document.getElementById('pos-checkout'));
            assert(form.getAll('painted_participant_id').length===2,'Two selected people must be submitted');
            assert(document.getElementById('pos-total-customer').textContent.includes('Member1'),'Selected names missing');
            const warning=document.getElementById('pos-participant-quantity-warning');
            assert(!warning.hidden,'Quantity mismatch needs a warning');
            document.querySelector('.pos-product').click();
            assert(warning.hidden,'Matching quantity should clear warning: '+warning.textContent+' / '+document.getElementById('pos-items').value+' / '+document.querySelector('.pos-product').dataset.loyaltyReward);
            assert(getComputedStyle(document.querySelector('.pos-checkout-summary')).position==='sticky','Checkout must stay visible');
            assert(document.getElementById('pos-card-pay').form.id==='pos-checkout','Pinned payment button lost form association');
        ''',width=1280)

    def test_unified_event_drives_cashup_and_loyalty_and_ignores_legacy_event_fields(self):
        waiver,people,event,data=self.loyalty_fixture()
        private=self.Event(name='Private event',event_date=event.event_date,status='Open')
        self.db.session.add(private);self.db.session.commit()
        data.update(pos_event_id=str(event.id),trading_event_id=str(private.id),loyalty_event_id=str(private.id))
        self.assertEqual(self.client.post('/admin/pos/sales',data=data).status_code,302)
        sale=self.Sale.query.one()
        self.assertEqual(sale.trading_event_id,event.id)
        self.assertEqual(sale.loyalty_event_id,event.id)
        self.assertEqual(self.loyalty_models[2].query.count(),2)

    def test_private_event_cannot_receive_loyalty_but_still_receives_cashup_sales(self):
        waiver,people,event,data=self.loyalty_fixture()
        private=self.Event(name='Private event',event_date=event.event_date,status='Open')
        self.db.session.add(private);self.db.session.commit()
        data.update(pos_event_id=str(private.id))
        self.client.post('/admin/pos/sales',data=data)
        self.assertEqual(self.Sale.query.count(),0)
        data.pop('loyalty_participant_id')
        self.client.post('/admin/pos/sales',data=data)
        sale=self.Sale.query.one()
        self.assertEqual(sale.trading_event_id,private.id)
        self.assertIsNone(sale.loyalty_event_id)
        self.assertEqual(self.loyalty_models[2].query.count(),0)

    @unittest.skipUnless(EDGE.is_file(),'Edge is not installed')
    def test_single_visible_event_selector_controls_loyalty_options(self):
        waiver,people,event,data=self.loyalty_fixture()
        private=self.Event(name='Private event',event_date=event.event_date,status='Open')
        self.db.session.add(private);self.db.session.commit()
        markup=self.client.get('/admin/pos?q=Loyalty').data
        BrowserChecks.browser(self,markup, '''
            assert(document.querySelectorAll('select[name=pos_event_id]').length===1,'One event selector is required');
            assert(!document.querySelector('select[name=loyalty_event_id]'),'Duplicate loyalty event selector remains');
            const event=document.getElementById('pos-trading-event');event.value='PUBLIC_ID';change(event);
            document.querySelector('button[data-waiver-id]').click();
            const fields=document.getElementById('pos-loyalty-fields');
            assert(!fields.hidden,'Public event should allow loyalty recipients');
            assert(document.getElementById('pos-loyalty-event').value==='PUBLIC_ID','Loyalty must follow the event selector');
            const checks=[...fields.querySelectorAll('input[type=checkbox]')];checks.forEach(check=>check.checked=true);
            event.value='PRIVATE_ID';change(event);
            assert(fields.hidden&&checks.every(check=>check.disabled&&!check.checked),'Private event must disable loyalty');
            const form=new FormData(document.getElementById('pos-checkout'));
            assert(form.get('pos_event_id')==='PRIVATE_ID'&&!form.getAll('loyalty_participant_id').length,'Private cashup selection must not submit loyalty');
        '''.replace('PUBLIC_ID',str(event.id)).replace('PRIVATE_ID',str(private.id)),width=390)

    def test_till_links_single_open_event_and_remembers_choice_across_sales(self):
        waiver,people,event,data=self.loyalty_fixture()
        page=self.client.get('/admin/pos').get_data(as_text=True)
        self.assertLess(page.index('id="pos-trading-event"'),page.index('class="panel pos-sale-panel"'))
        self.assertIn('form="pos-checkout"',page)
        with self.client.session_transaction() as state:self.assertEqual(state['pos_till_event']['id'],str(event.id))
        private=self.Event(name='Private event',event_date=event.event_date,status='Open')
        self.db.session.add(private);self.db.session.commit()
        self.assertEqual(self.client.post('/admin/pos/till-event',data=dict(csrf_token='token',pos_event_id=private.id)).json,{'saved':True})
        self.client.get('/admin/pos')
        with self.client.session_transaction() as state:self.assertEqual(state['pos_till_event']['id'],str(private.id))
        data.pop('loyalty_participant_id');data['pos_event_id']=str(private.id)
        self.client.post('/admin/pos/sales',data=data)
        self.client.get('/admin/pos')
        with self.client.session_transaction() as state:self.assertEqual(state['pos_till_event']['id'],str(private.id))
        self.assertEqual(self.Sale.query.one().trading_event_id,private.id)

    def test_till_event_requires_csrf_valid_open_event_and_preserves_daily_choice(self):
        waiver,people,event,data=self.loyalty_fixture()
        endpoint='/admin/pos/till-event'
        self.assertEqual(self.client.post(endpoint,data=dict(csrf_token='bad',pos_event_id=event.id)).status_code,400)
        self.assertEqual(self.client.post(endpoint,data=dict(csrf_token='token',pos_event_id='999999')).status_code,400)
        self.client.post(endpoint,data=dict(csrf_token='token',pos_event_id=''))
        self.client.get('/admin/pos')
        with self.client.session_transaction() as state:self.assertEqual(state['pos_till_event']['id'],'')
        event.status='Closed';self.db.session.commit()
        self.assertEqual(self.client.post(endpoint,data=dict(csrf_token='token',pos_event_id=event.id)).status_code,400)

    def test_paid_sales_credit_individual_members_once_per_event(self):
        waiver, people, event, data = self.loyalty_fixture()
        _, Balance, Visit, _, _ = self.loyalty_models
        response = self.client.post('/admin/pos/sales', data=data)
        sale = self.Sale.query.one()
        self.assertEqual([self.db.session.get(Balance, person.id).points for person in people], [1, 1])
        self.assertEqual(Visit.query.count(), 2)
        self.assertTrue(all(visit.pos_sale_id == sale.id for visit in Visit.query.all()))
        self.assertEqual(self.Account.query.count(), 1)
        self.assertEqual([row['points'] for row in sale.loyalty_results], [1, 1])
        self.assertIn(b'1 point added', self.client.get(response.location).data)
        self.client.post('/admin/pos/sales', data=data)
        self.client.post('/admin/pos/sales', data={**data, 'sale_token':'m'*24})
        self.assertEqual(Visit.query.count(), 2)
        self.assertEqual([self.db.session.get(Balance, person.id).points for person in people], [1, 1])
        self.assertIn('Already checked in', self.Sale.query.order_by(self.Sale.id.desc()).first().loyalty_results[0]['message'])
        # The QR flow sees these exact same visits and its event uniqueness applies.
        self.assertIsNotNone(Visit.query.filter_by(participant_id=people[0].id, event_id=event.id).first())

    def test_qr_visits_and_full_balances_do_not_receive_extra_pos_points(self):
        waiver, people, event, data = self.loyalty_fixture()
        _, Balance, Visit, _, _ = self.loyalty_models
        account = self.Account(email=waiver.responsible_email, first_name='Loyalty', last_name='Customer')
        self.db.session.add(account); self.db.session.flush()
        self.db.session.add_all([Balance(participant_id=people[0].id, points=1), Balance(participant_id=people[1].id, points=3),
            Visit(participant_id=people[0].id, event_id=event.id, client_id=account.id, status='point')])
        self.db.session.commit()
        self.client.post('/admin/pos/sales', data=data)
        self.assertEqual([self.db.session.get(Balance, person.id).points for person in people], [1, 3])
        self.assertEqual(Visit.query.count(), 1)
        self.assertEqual([row['points'] for row in self.Sale.query.one().loyalty_results], [0, 0])

    def test_pos_loyalty_requires_eligible_event_and_members(self):
        waiver, people, event, data = self.loyalty_fixture(1)
        for changes in ({'loyalty_event_id':''}, {'loyalty_event_id':'9999'}, {'waiver_id':''}, {'loyalty_participant_id':['9999']}):
            self.client.post('/admin/pos/sales', data={**data, **changes})
            self.assertEqual(self.Sale.query.count(), 0)
        event.name = 'Private event'; self.db.session.commit()
        self.client.post('/admin/pos/sales', data=data)
        self.assertEqual(self.Sale.query.count(), 0)
        event.name = 'Public event'; event.status = 'Closed'; self.db.session.commit()
        self.client.post('/admin/pos/sales', data=data)
        self.assertEqual(self.Sale.query.count(), 0)

    def test_live_waiver_endpoint_supports_one_character_and_protects_results(self):
        waiver, people, event, data = self.loyalty_fixture(1)
        endpoint = '/admin/pos/waivers'
        self.assertEqual(self.app.test_client().get(endpoint+'?q=L').status_code, 401)
        page = self.client.get(endpoint, query_string={'q':'L'})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['Cache-Control'], 'no-store')
        self.assertEqual(page.json['count'], 1)
        self.assertIn('LOYALTY-WAIVER', page.json['html'])
        self.assertNotIn('pos-checkout', page.json['html'])
        self.assertEqual(self.client.get(endpoint+'?q=').json['count'], 0)
        self.assertEqual(self.client.get(endpoint+'?q=%25').json['count'], 0)
        waiver.expiry_date = datetime.utcnow()-timedelta(days=1)
        self.db.session.commit()
        self.assertNotIn('Link to sale', self.client.get(endpoint+'?q=L').json['html'])
        waiver.is_archived = True; self.db.session.commit()
        self.assertEqual(self.client.get(endpoint+'?q=L').json['count'], 0)

    def test_card_loyalty_waits_for_successful_payment(self):
        waiver, people, event, data = self.loyalty_fixture(1)
        _, Balance, Visit, _, _ = self.loyalty_models
        with patch.dict(os.environ, SUMUP_API_KEY='test', SUMUP_MERCHANT_CODE='test', SUMUP_POS_AFFILIATE_KEY='test'):
            self.client.post('/admin/pos/sales', data={**data, 'method':'Card'})
            sale = self.Sale.query.one()
            self.assertEqual(Visit.query.count(), 0)
            sale.status = 'Awaiting verification'; self.db.session.commit()
            verify = f'/admin/pos/sales/{sale.id}/verify'
            with patch('pos.reader_transaction', return_value={'status':'FAILED'}):
                self.client.post(verify, data={'csrf_token':'token'})
            self.assertEqual(Visit.query.count(), 0)
            event.status = 'Closed'; self.db.session.commit()
            result = dict(status='SUCCESSFUL', currency='GBP', foreign_transaction_id=sale.reference, amount='7.50', transaction_code='loyalty-tx')
            with patch('pos.reader_transaction', return_value=result):
                self.client.post(verify, data={'csrf_token':'token'})
                self.client.post(verify, data={'csrf_token':'token'})
            self.assertEqual(Visit.query.count(), 1)
            self.assertEqual(self.db.session.get(Balance, people[0].id).points, 1)

    def test_unpaid_checkout_times_out_and_only_verified_sales_enter_history(self):
        with patch.dict(os.environ, SUMUP_API_KEY='test', SUMUP_MERCHANT_CODE='test', SUMUP_POS_AFFILIATE_KEY='test'):
            self.client.post('/admin/pos/sales', data=dict(csrf_token='token', sale_token='t'*24, method='Card',
                items=json.dumps([self.saved_tile(name='Painting', quantity=1, price='7.50')])))
            sale = self.Sale.query.one()
            path = f'/admin/pos/sales/{sale.id}'
            self.assertIn(b'data-payment-time-left=', self.client.get(path).data)
            self.assertNotIn(f'Sale #{sale.id}'.encode(), self.client.get('/admin/pos', query_string={'sale_q': sale.id}).data)
            sale.created_at -= timedelta(seconds=31)
            self.db.session.commit()
            self.assertEqual(self.client.get(path).location, '/admin/pos')
            self.assertEqual(self.client.post(path+'/start', data={'csrf_token':'token'}).location, '/admin/pos')
            self.assertIn(b'Checkout expired before payment started', self.client.get('/admin/pos').data)
            self.assertIn(b'Restore basket', self.client.get(path+'?review=1').data)
            sale.status = 'Awaiting verification'
            self.db.session.commit()
            pending_page = self.client.get(path).data
            self.assertIn(b'data-payment-verify', pending_page)
            self.assertNotIn(b'data-payment-time-left=', pending_page)
            result = dict(status='SUCCESSFUL', currency='GBP', foreign_transaction_id=sale.reference,
                amount='7.50', transaction_code='late-card-payment')
            with patch('pos.reader_transaction', return_value=result):
                self.client.post(path+'/verify', data={'csrf_token':'token'})
            self.assertIn(f'Sale #{sale.id}'.encode(), self.client.get('/admin/pos', query_string={'sale_q': sale.id}).data)

    def test_prepare_sumup_payment_renders_handoff_once(self):
        with patch.dict(os.environ,SUMUP_API_KEY='private-key',SUMUP_MERCHANT_CODE='MERCHANT',SUMUP_POS_AFFILIATE_KEY='affiliate-key'):
            self.client.post('/admin/pos/sales',data=dict(csrf_token='token',sale_token='p'*24,method='Card',
                items=json.dumps([self.saved_tile(name='Painting', quantity=1, price='7.50')])))
            sale=self.Sale.query.one()
            response=self.client.post(f'/admin/pos/sales/{sale.id}/start',data={'csrf_token':'token'})
            self.assertEqual(response.status_code,200)
            self.assertEqual(sale.status,'Awaiting verification')
            self.assertIn(b'sumupmerchant://pay/1.0?',response.data)
            self.assertIn(b'merchant-code=MERCHANT',response.data)
            self.assertIn(b'Open card reader',response.data)
            self.assertNotIn(b'private-key',response.data)
            self.assertLessEqual(len(sale.status),self.Sale.__table__.c.status.type.length)
            repeated=self.client.post(f'/admin/pos/sales/{sale.id}/start',data={'csrf_token':'token'})
            self.assertEqual(repeated.status_code,302)
            self.assertEqual(self.Sale.query.count(),1)

    def test_native_reader_preparation_matches_saved_sale(self):
        from urllib.parse import parse_qs, urlparse
        from html import unescape
        import re
        with patch.dict(os.environ,SUMUP_API_KEY='private-key',SUMUP_MERCHANT_CODE='MERCHANT',SUMUP_POS_AFFILIATE_KEY='affiliate-key'):
            self.client.post('/admin/pos/sales',data=dict(csrf_token='token',sale_token='n'*24,method='Card',
                items=json.dumps([self.saved_tile(name='Painting', quantity=2, price='7.50')])))
            sale=self.Sale.query.one()
            response=self.client.post(f'/admin/pos/sales/{sale.id}/start',data={'csrf_token':'token'},
                headers={'User-Agent':'CLPaintsPOSAndroid/0.3.0 SumUpNative/2'})
            self.assertEqual(response.status_code,200)
            self.assertIn(b'Opening card reader',response.data)
            self.assertIn(b'data-reader-launch data-native-auto="true"',response.data)
            uri=unescape(re.search(r'href="(sumupmerchant:[^"]+)"',response.get_data(as_text=True)).group(1))
            parameters=parse_qs(urlparse(uri).query)
            self.assertEqual(parameters['total'],['15.00'])
            self.assertEqual(parameters['merchant-code'],[sale.merchant])
            self.assertEqual(parameters['foreign-tx-id'],[sale.reference])
            self.assertEqual(parameters['app-id'],['com.clpaints.pos.preview'])
            self.assertNotIn(b'private-key',response.data)
            self.assertEqual(sale.status,'Awaiting verification')

    def test_postgresql_upgrade_widens_payment_status_column(self):
        from sqlalchemy import inspect
        engine=self.db.engine
        inspector=inspect(engine)
        tables=inspector.get_table_names()
        columns={table:inspector.get_columns(table) for table in tables}
        for column in columns['pos_sale']:
            if column['name']=='status':column['type']=self.db.String(20)
        mocked=Mock()
        mocked.get_columns.side_effect=lambda name:columns[name]
        mocked.get_table_names.return_value=tables
        with patch('pos.inspect',return_value=mocked),patch.object(engine.dialect,'name','postgresql'),patch.object(engine,'begin') as begin:
            connection=begin.return_value.__enter__.return_value
            pos.ensure_schema(self.db)
        statements=[call.args[0] for call in connection.exec_driver_sql.call_args_list]
        self.assertIn('ALTER TABLE pos_sale ALTER COLUMN status TYPE VARCHAR(32)',statements)

    def test_library_crud_and_sale_price_snapshot(self):
        self.assertEqual(self.save().status_code, 302)
        product = self.Product.query.one()
        self.assertEqual(str(product.price), '7.50')
        self.client.post('/admin/pos/sales', data=dict(csrf_token='token', sale_token='a'*24, method='Cash',
            cash_tender='20.00',
            items=json.dumps([dict(name=product.name, quantity=2, price='6.00', product_id=product.id)])))
        self.assertEqual(self.Sale.query.count(), 0)
        self.client.post('/admin/pos/sales', data=dict(csrf_token='token', sale_token='a'*24,
            method='Cash', cash_tender='20.00', items=json.dumps([self.saved_tile(name=product.name, quantity=2)])))
        self.client.post('/admin/pos/library', data=dict(csrf_token='token', product_id=product.id, name='Painting', price='8.00'))
        self.assertEqual(str(product.price), '8.00')
        self.assertEqual(str(self.Sale.query.one().amount), '15.00')
        self.assertEqual(self.client.get('/admin/pos').status_code, 200)
        self.client.post(f'/admin/pos/library/{product.id}/delete', data=dict(csrf_token='token'))
        self.assertIsNotNone(self.Product.query.one().archived_at)
        self.assertEqual(self.Sale.query.count(), 1)
        self.assertNotIn(b'data-product-name="Painting"', self.client.get('/admin/pos').data)
        self.client.post('/admin/pos/sales', data=dict(csrf_token='token', sale_token='z'*24, method='Cash',
            cash_tender='20.00', items=json.dumps([dict(name='Painting', price='8.00', quantity=1, product_id=product.id)])))
        self.assertEqual(self.Sale.query.count(), 1)
        self.db.session.add_all([self.Product(name='Sold-out bow', price=Decimal('3.50'), stock_quantity=0),
            self.Product(name='New wand', price=Decimal('2.50'))])
        self.db.session.commit()
        history = self.client.get('/admin/pos/product-history', query_string={'product': f'p{product.id}'})
        self.assertEqual(history.status_code, 200)
        self.assertIn(b'2 units sold', history.data)
        self.assertIn(b'&pound;7.50', history.data)
        self.assertIn(b'&pound;8.00', history.data)
        self.assertIn(b'Archived', history.data)
        self.assertIn(b'Sold-out bow', history.data)
        self.assertIn(b'>Sold out</td>', history.data)
        self.assertIn(b'New wand', history.data)

    def test_cash_tender_validation_inline_receipt_and_retry(self):
        data = dict(csrf_token='token', sale_token='b'*24, method='Cash',
            items=json.dumps([self.saved_tile(name='Painting', quantity=3, price='2.10')]))
        self.assertEqual(self.client.post('/admin/pos/sales', data={**data, 'csrf_token':'bad', 'cash_tender':'10.00'}).status_code, 400)
        for tender in ('', 'NaN', 'Infinity', '6.29', '-1', '6.301', '1000000'):
            response = self.client.post('/admin/pos/sales', data={**data, 'cash_tender':tender})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(self.Sale.query.count(), 0)
        response = self.client.post('/admin/pos/sales', data={**data, 'cash_tender':'10.00'})
        sale = self.Sale.query.one()
        self.assertEqual(str(sale.change_due), '3.70')
        self.assertIn('/admin/pos?completed=', response.location)
        receipt = self.client.get(response.location)
        self.assertIn(b'Change to give:', receipt.data)
        self.assertIn(b'3.70', receipt.data)
        self.client.post('/admin/pos/sales', data={**data, 'cash_tender':'20.00'})
        self.assertEqual(self.Sale.query.count(), 1)
        self.assertEqual(str(sale.cash_tender), '10.00')
        self.assertEqual(self.app.test_client().get(f'/admin/pos/sales/{sale.id}').status_code, 401)

    def test_sale_timestamps_use_uk_time_and_show_seconds(self):
        self.assertEqual(pos.format_sale_time(datetime(2026, 7, 1, 12, 34, 56)), '01/07/2026 13:34:56 BST')
        self.assertEqual(pos.format_sale_time(datetime(2026, 11, 17, 12, 34, 56)), '17/11/2026 12:34:56 GMT')
        self.client.post('/admin/pos/sales', data=dict(csrf_token='token', sale_token='t'*24,
            method='Cash', cash_tender='10.00', items=json.dumps([self.saved_tile(name='Painting', quantity=1, price='7.50')])))
        sale = self.Sale.query.one()
        sale.created_at = datetime(2026, 7, 1, 12, 34, 56)
        sale.paid_at = datetime(2026, 7, 1, 12, 35, 10)
        self.db.session.commit()
        for path in ('/admin/pos', f'/admin/pos/sales/{sale.id}', f'/admin/pos?completed={sale.id}'):
            page = self.client.get(path)
            self.assertIn(b'01/07/2026 13:34:56 BST', page.data)
            self.assertIn(b'01/07/2026 13:35:10 BST', page.data)

    def test_optional_cash_receipt_is_sent_once_and_contains_totals(self):
        data = dict(csrf_token='token', sale_token='e'*24, method='Cash', cash_tender='10.00',
            items=json.dumps([self.saved_tile(name='<Painting>', quantity=1, price='7.50')]))
        self.client.post('/admin/pos/sales', data={**data, 'receipt_email':'not-an-email'})
        self.mail.assert_not_called()
        self.assertIsNone(self.Sale.query.one().receipt_email)
        opted = {**data, 'sale_token':'f'*24, 'receipt_requested':'1', 'receipt_email':'customer@example.com'}
        self.client.post('/admin/pos/sales', data=opted)
        self.mail.assert_called_once()
        recipient, subject, text, html = self.mail.call_args.args
        self.assertEqual(recipient, 'customer@example.com')
        self.assertIn('7.50', text)
        self.assertIn('2.50', text)
        self.assertIn('&lt;Painting&gt;', html)
        self.assertNotIn('/admin/', html)
        sale = self.Sale.query.filter_by(reference='POS-'+'f'*24).one()
        self.assertEqual(sale.receipt_status, 'Sent')
        self.assertIsNotNone(sale.receipt_sent_at)
        self.client.post('/admin/pos/sales', data=opted)
        self.mail.assert_called_once()
        self.assertEqual(self.client.post(f'/admin/pos/sales/{sale.id}/receipt/retry', data={'csrf_token':'token'}).status_code, 409)

    def test_bad_receipt_email_prevents_sale_and_failure_can_retry(self):
        data = dict(csrf_token='token', sale_token='g'*24, method='Cash', cash_tender='10.00', receipt_requested='1',
            receipt_email='invalid', items=json.dumps([self.saved_tile(name='Painting', quantity=1, price='7.50')]))
        self.client.post('/admin/pos/sales', data=data)
        self.assertEqual(self.Sale.query.count(), 0)
        self.mail.return_value = False
        data['receipt_email'] = 'customer@example.com'
        response = self.client.post('/admin/pos/sales', data=data)
        sale = self.Sale.query.one()
        self.assertEqual(sale.status, 'Paid')
        self.assertEqual(sale.receipt_status, 'Failed')
        self.assertIn(b'Retry email receipt', self.client.get(response.location).data)
        self.client.post('/admin/pos/sales', data=data)
        self.assertEqual(self.mail.call_count, 1)
        retry = f'/admin/pos/sales/{sale.id}/receipt/retry'
        self.assertEqual(self.client.post(retry, data={'csrf_token':'bad'}).status_code, 400)
        self.assertEqual(self.app.test_client().post(retry).status_code, 401)
        self.mail.return_value = True
        self.client.post(retry, data={'csrf_token':'token'})
        self.assertEqual(sale.receipt_status, 'Sent')
        self.assertEqual(self.mail.call_count, 2)

    def test_card_receipt_waits_for_verified_payment(self):
        with patch.dict(os.environ, SUMUP_API_KEY='test', SUMUP_MERCHANT_CODE='test', SUMUP_POS_AFFILIATE_KEY='test'):
            self.client.post('/admin/pos/sales', data=dict(csrf_token='token', sale_token='h'*24, method='Card',
                receipt_requested='1', receipt_email='customer@example.com',
                items=json.dumps([self.saved_tile(name='Painting', quantity=1, price='7.50')])))
            sale = self.Sale.query.one()
            self.mail.assert_not_called()
            retry = f'/admin/pos/sales/{sale.id}/receipt/retry'
            self.assertEqual(self.client.post(retry, data={'csrf_token':'token'}).status_code, 409)
            sale.status = 'Awaiting verification'; self.db.session.commit()
            verify = f'/admin/pos/sales/{sale.id}/verify'
            with patch('pos.reader_transaction', return_value={'status':'FAILED'}):
                self.client.post(verify, data={'csrf_token':'token'})
            self.mail.assert_not_called()
            result = dict(status='SUCCESSFUL', currency='GBP', foreign_transaction_id=sale.reference, amount='7.50', transaction_code='receipt-tx')
            with patch('pos.reader_transaction', return_value=result):
                self.client.post(verify, data={'csrf_token':'token'})
                self.client.post(verify, data={'csrf_token':'token'})
            self.mail.assert_called_once()
            self.assertEqual(sale.receipt_status, 'Sent')

    def test_existing_sales_schema_upgrade_preserves_records(self):
        self.db.session.remove()
        with self.db.engine.begin() as connection:
            connection.exec_driver_sql('DROP TABLE pos_sale')
            connection.exec_driver_sql('''CREATE TABLE pos_sale (id INTEGER PRIMARY KEY, reference VARCHAR(64),
                created_at DATETIME, items_json TEXT, amount NUMERIC(10,2), waiver_id INTEGER,
                method VARCHAR(12), status VARCHAR(20), merchant VARCHAR(100), transaction_code VARCHAR(100), paid_at DATETIME)''')
            connection.exec_driver_sql("""INSERT INTO pos_sale (id, reference, created_at, items_json, amount, method, status, merchant)
                VALUES (1, 'POS-legacy', '2026-01-01 12:00:00', '[]', 7.50, 'Cash', 'Paid', '')""")
        pos.ensure_schema(self.db)
        pos.ensure_schema(self.db)
        sale = self.Sale.query.one()
        self.assertEqual(sale.reference, 'POS-legacy')
        self.assertEqual(str(sale.amount), '7.50')
        self.assertIsNone(sale.cash_tender)
        self.assertIsNone(sale.change_due)

    def test_pending_cards_are_verified_in_the_background_without_opening_history(self):
        recorded_at = datetime(2026, 7, 5, 14, 30)
        items = json.dumps([dict(name='Painting', quantity=1, price='7.50')])
        successful = self.Sale(reference='POS-success', method='Card', status='Awaiting verification',
            amount=Decimal('7.50'), items_json=items, created_at=recorded_at, merchant='MERCHANT',
            receipt_email='customer@example.com', receipt_status='Requested')
        cancelled = self.Sale(reference='POS-cancelled', method='Card', status='Awaiting verification',
            amount=Decimal('7.50'), items_json=items, created_at=recorded_at, merchant='MERCHANT',
            reserved_stock_json='{}')
        unresolved = self.Sale(reference='POS-unknown', method='Card', status='Awaiting verification',
            amount=Decimal('7.50'), items_json=items, created_at=recorded_at, merchant='MERCHANT')
        self.db.session.add_all([successful, cancelled, unresolved])
        self.db.session.commit()
        self.mail.return_value = True
        approved = dict(status='SUCCESSFUL', currency='GBP', amount='7.50', transaction_code='TX123',
            foreign_transaction_id=successful.reference, timestamp='2026-07-05T15:30:00+01:00')
        declined = dict(approved, status='CANCELLED', foreign_transaction_id=cancelled.reference)
        verification = self.app.extensions['pos_verify_pending_cards']
        with patch.dict(os.environ, SUMUP_API_KEY='test'), patch('pos.reader_transaction',
                side_effect=[approved, declined, ValueError('No matching transaction')]) as provider:
            verification()
            verification()
        self.assertEqual(provider.call_count, 3)
        self.assertEqual(successful.status, 'Paid')
        self.assertEqual(successful.paid_at, recorded_at)
        self.assertEqual(successful.receipt_status, 'Sent')
        self.mail.assert_called_once()
        self.assertEqual(cancelled.status, 'Cancelled')
        self.assertEqual(unresolved.status, 'Awaiting verification')
        self.assertGreater(unresolved.next_verification_at, datetime.utcnow())

    def test_cancelled_order_history_distinguishes_processor_results_and_unconfirmed_order(self):
        product = self.Product(name='Sample paint', price=Decimal('7.50'), stock_quantity=10)
        self.db.session.add(product); self.db.session.commit()
        def checkout(reference):
            result = self.client.post('/admin/pos/sales', data=dict(csrf_token='token',
                sale_token=reference, method='Card',
                items=json.dumps([dict(name=product.name, quantity=1, price='7.50', product_id=product.id)])))
            sale = self.Sale.query.filter_by(reference='POS-'+reference).one()
            path = f'/admin/pos/sales/{sale.id}'
            self.assertEqual(result.status_code, 302)
            self.assertEqual(self.client.post(path+'/start', data={'csrf_token':'token'}).status_code, 200)
            return sale, path
        def provider(sale, status, transaction='TX-cancel-test'):
            return dict(status=status, currency='GBP', amount='7.50',
                foreign_transaction_id=sale.reference, transaction_code=transaction)
        with patch.dict(os.environ, SUMUP_API_KEY='test', SUMUP_MERCHANT_CODE='MERCHANT',
                        SUMUP_POS_AFFILIATE_KEY='test', POS_BACKGROUND_VERIFICATION='false'):
            cancelled,path = checkout('c'*24)
            self.assertEqual(product.stock_quantity, 9)
            with patch('pos.reader_transaction', return_value=provider(cancelled,'CANCELLED')):
                self.client.post(path+'/verify', data={'csrf_token':'token'})
                self.client.post(path+'/verify', data={'csrf_token':'token'})
            self.assertEqual(cancelled.status, 'Cancelled')
            self.assertEqual(product.stock_quantity, 10)
            self.assertIsNone(cancelled.reserved_stock_json)
            self.assertIsNone(cancelled.paid_at)
            self.assertIn(b'Order cancelled', self.client.get(path).data)

            unknown,unknown_path = checkout('u'*24)
            self.assertEqual(product.stock_quantity, 9)
            cancel = unknown_path+'/cancel-order'
            self.assertEqual(self.client.post(cancel, data={'csrf_token':'token'}).status_code,400)
            self.assertEqual(self.client.post(cancel, data={'csrf_token':'wrong','confirm_order_cancelled':'yes'}).status_code,400)
            self.assertEqual(unknown.status, 'Awaiting verification')
            confirmation = {'csrf_token':'token','confirm_order_cancelled':'yes'}
            with patch('pos.reader_transaction', side_effect=ValueError('No matching transaction')) as lookup:
                self.assertEqual(self.client.post(cancel, data=confirmation).status_code,302)
                self.assertEqual(self.client.post(cancel, data=confirmation).status_code,302)
            lookup.assert_called_once()
            self.assertEqual(unknown.status, 'Cancellation review')
            self.assertIsNotNone(unknown.order_cancelled_at)
            self.assertTrue(unknown.order_cancelled_by)
            self.assertEqual(product.stock_quantity, 9)
            self.assertIsNone(unknown.paid_at)
            self.assertIsNotNone(unknown.reserved_stock_json)

            page = self.client.get('/admin/pos').get_data(as_text=True)
            till, history = page.split('id="pos-history"',1)
            self.assertNotIn('awaiting confirmation', till)
            self.assertNotIn(f'Sale #{unknown.id}', till)
            self.assertIn('Cancelled orders (2)', history)
            archived = self.client.get('/admin/pos?history_status=cancelled').get_data(as_text=True)
            self.assertIn(f'Sale #{unknown.id}', archived)
            self.assertIn(f'Sale #{cancelled.id}', archived)
            self.assertIn('Order cancelled · payment check outstanding', archived)
            self.assertNotIn('data-payment-method="Card">Card · SumUp verified', archived)
            pending = self.client.get('/admin/pos?history_status=pending').data
            self.assertIn(b'0 card payments awaiting confirmation', pending)

            # A late success still becomes paid, including stock already reserved;
            # it is not refunded, lost or counted twice.
            unknown.next_verification_at = datetime.utcnow() - timedelta(seconds=1)
            self.db.session.commit()
            with patch('pos.reader_transaction', return_value=provider(unknown,'SUCCESSFUL','TX-late-success')):
                self.app.extensions['pos_verify_pending_cards']()
            self.assertEqual(unknown.status, 'Paid')
            self.assertEqual(unknown.transaction_code, 'TX-late-success')
            self.assertIsNone(unknown.reserved_stock_json)
            self.assertEqual(product.stock_quantity,9)
            self.assertEqual(self.client.post(cancel,data=confirmation).status_code,409)
            self.assertIn(f'Sale #{unknown.id}'.encode(), self.client.get('/admin/pos?history_status=paid').data)

    def test_cancel_order_requires_manager_and_detects_verified_payment(self):
        with patch.dict(os.environ, SUMUP_API_KEY='test', SUMUP_MERCHANT_CODE='MERCHANT',
                        SUMUP_POS_AFFILIATE_KEY='test', POS_BACKGROUND_VERIFICATION='false'):
            self.client.post('/admin/pos/sales', data=dict(csrf_token='token', sale_token='a'*24, method='Card',
                items=json.dumps([self.saved_tile()])))
            sale = self.Sale.query.one()
            path = f'/admin/pos/sales/{sale.id}'
            self.client.post(path+'/start',data={'csrf_token':'token'})
            confirmation = {'csrf_token':'token','confirm_order_cancelled':'yes'}
            self.as_staff(self.named_staff('cashier'))
            self.assertEqual(self.client.post(path+'/cancel-order',data=confirmation).status_code,403)
            self.assertNotIn(b'Record order cancellation',self.client.get(path+'?review=1').data)
            self.as_staff(self.named_staff('manager', 'mgr'))
            self.assertIn(b'Record order cancellation',self.client.get(path+'?review=1').data)
            good=dict(status='SUCCESSFUL', currency='GBP', amount='7.50',foreign_transaction_id=sale.reference,
                      transaction_code='TX-already-paid')
            with patch('pos.reader_transaction',return_value=good):
                self.assertEqual(self.client.post(path+'/cancel-order',data=confirmation).status_code,302)
            self.assertEqual(sale.status,'Paid')
            self.assertIsNone(sale.order_cancelled_at)
            self.assertIsNotNone(sale.paid_at)
            self.assertEqual(self.client.post(path+'/cancel-order',data=confirmation).status_code,409)

    def test_order_can_be_cancelled_before_checkout_without_processor_call(self):
        with patch.dict(os.environ,SUMUP_API_KEY='test',SUMUP_MERCHANT_CODE='MERCHANT',SUMUP_POS_AFFILIATE_KEY='test'):
            self.client.post('/admin/pos/sales',data=dict(csrf_token='token',sale_token='r'*24,method='Card',
                items=json.dumps([self.saved_tile()])))
            sale=self.Sale.query.one()
            path=f'/admin/pos/sales/{sale.id}'
            with patch('pos.reader_transaction') as reader:
                response=self.client.post(path+'/cancel-order', data={'csrf_token':'token','confirm_order_cancelled':'yes'})
                self.assertEqual(response.status_code,302)
                self.assertEqual(self.client.post(path+'/start', data={'csrf_token':'token'}).status_code,302)
                reader.assert_not_called()
            self.assertEqual(sale.status,'Cancelled')
            self.assertIsNotNone(sale.order_cancelled_at)
            self.assertIsNone(sale.paid_at)

    def test_bulk_card_check_brings_forward_pending_reader_payments(self):
        later = datetime.utcnow() + timedelta(hours=1)
        pending = self.Sale(reference='POS-pending', method='Card', status='Awaiting verification',
            amount=Decimal('7.50'), items_json='[]', merchant='MERCHANT', next_verification_at=later)
        paid = self.Sale(reference='POS-paid', method='Card', status='Paid',
            amount=Decimal('7.50'), items_json='[]', merchant='MERCHANT', next_verification_at=later)
        self.db.session.add_all([pending, paid])
        self.db.session.commit()
        path = '/admin/pos/check-pending-cards'
        with patch.dict(os.environ, SUMUP_API_KEY='test', POS_BACKGROUND_VERIFICATION='true'):
            self.assertEqual(self.client.post(path).status_code, 400)
            response = self.client.post(path, data={'csrf_token': 'token'})
        self.assertEqual(response.status_code, 302)
        self.assertLess(pending.next_verification_at, later)
        self.assertEqual(pending.status, 'Awaiting verification')
        self.assertEqual(paid.next_verification_at, later)

    def test_waiver_participant_history_and_snapshot(self):
        waiver = self.Waiver(waiver_reference='WAIVER-123', responsible_first_name='Taylor', responsible_last_name='Green',
            responsible_email='taylor@example.com', expiry_date=datetime.utcnow()+timedelta(days=30))
        other = self.Waiver(waiver_reference='OTHER', responsible_first_name='Other', responsible_last_name='Person',
            responsible_email='other@example.com', expiry_date=datetime.utcnow()+timedelta(days=30))
        self.db.session.add_all([waiver, other]); self.db.session.flush()
        participant = self.Participant(waiver_id=waiver.id, first_name='Robin', last_name='Green')
        wrong = self.Participant(waiver_id=other.id, first_name='Other', last_name='Child')
        self.db.session.add_all([participant, wrong]); self.db.session.commit()
        data = dict(csrf_token='token', sale_token='c'*24, method='Cash', cash_tender='10.00', waiver_id=waiver.id,
            items=json.dumps([self.saved_tile(name='Painting', quantity=1, price='7.50')]))
        self.client.post('/admin/pos/sales', data={**data, 'participant_id':wrong.id})
        self.assertEqual(self.Sale.query.count(), 0)
        self.client.post('/admin/pos/sales', data={**data, 'participant_id':participant.id})
        sale = self.Sale.query.one()
        self.assertEqual(sale.participant_id, participant.id)
        self.assertEqual(sale.participant_name, 'Robin Green')
        participant.first_name = 'Renamed'; waiver.responsible_email = 'changed@example.com'; waiver.is_archived = True
        self.db.session.commit()
        for query in ('Robin Green', 'Renamed Green', 'taylor@example.com', 'WAIVER-123', sale.reference, str(sale.id)):
            page = self.client.get('/admin/pos', query_string={'sale_q':query})
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'1 order', page.data)
        self.assertIn(b'0 orders', self.client.get('/admin/pos?sale_q=absent').data)
        self.assertIn(b'0 orders', self.client.get('/admin/pos', query_string={'history_waiver':other.id}).data)
        self.assertIn(b'Robin Green', self.client.get(f'/admin/pos/sales/{sale.id}').data)

    @unittest.skipUnless(EDGE.is_file(), 'Edge is not installed')
    def test_live_search_retains_basket_handles_new_links_and_ignores_old_responses(self):
        self.save()
        waiver, people, event, data = self.loyalty_fixture(1)
        fixture = self.client.get('/admin/pos/waivers?q=L').json
        markup = self.client.get('/admin/pos').data
        seed = '<script>window.posSearchFixture = '+json.dumps(fixture).replace('<', '\\u003c')+';</script>'
        markup = markup.replace(b'<head>', b'<head>'+seed.encode(), 1)
        BrowserChecks.browser(self, markup, '''
            const requests = [];
            const fetchOtherRequests = window.fetch.bind(window);
            const searchForm = document.getElementById('pos-search');
            const searchPath = new URL(searchForm.dataset.searchUrl, location.href).pathname;
            window.fetch = (url, options) => {
                if (new URL(url, location.href).pathname !== searchPath) {
                    return fetchOtherRequests(url, options);
                }
                return new Promise((resolve, reject) => requests.push({url, options, resolve, reject}));
            };
            const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
            document.querySelector('[data-product-id]').click();
            document.getElementById('pos-change-waiver').click();
            const search = document.getElementById('pos-query');
            search.focus(); search.value = 'L'; search.dispatchEvent(new Event('input'));
            await pause(250);
            assert(requests.length === 1 && new URL(requests[0].url).searchParams.get('q') === 'L', 'first character did not trigger search');
            search.value = 'Lo'; search.dispatchEvent(new Event('input'));
            await pause(250);
            assert(requests.length === 2 && requests[0].options.signal.aborted, 'superseded search was not cancelled');
            requests[1].resolve({ok:true, redirected:false, json:async () => window.posSearchFixture});
            await pause(0);
            assert(document.querySelector('#pos-waiver-results button[data-waiver-id]'), 'live results missing');
            assert(document.activeElement === search, 'live results stole typing focus');
            requests[0].resolve({ok:true, redirected:false, json:async () => ({html:'<p>Old results</p>', count:99})});
            await pause(0);
            assert(!document.getElementById('pos-waiver-results').textContent.includes('Old results'), 'stale response replaced newer results');
            const link = document.querySelector('#pos-waiver-results button[data-waiver-id]');
            link.click();
            assert(document.getElementById('pos-waiver-id').value === link.dataset.waiverId, 'new search result cannot link to basket');
            assert(!document.getElementById('pos-waiver-panel').open, 'new link did not close search results');
            assert(document.getElementById('pos-basket').children.length === 1, 'search lost basket');
            search.value = ''; search.dispatchEvent(new Event('input'));
            assert(!document.getElementById('pos-waiver-results').children.length, 'cleared search left old results');
            assert(document.getElementById('pos-waiver-id').value, 'clearing search unlinked waiver');
            search.value = 'Error';
            searchForm.dispatchEvent(new Event('submit', {cancelable:true}));
            requests[2].reject(new Error('Offline')); await pause(0);
            assert(document.getElementById('pos-waiver-search-status').textContent.includes('try Search again'), 'search failure gave no retry guidance');
            assert(document.getElementById('pos-basket').children.length === 1, 'failed search lost basket');
        ''', width=390)

    @unittest.skipUnless(EDGE.is_file(), 'Edge is not installed')
    def test_popup_reopens_without_losing_basket_and_scrolls_inside_screen(self):
        self.save()
        for index in range(6):
            self.saved_tile(name=f'Extra item {index}', price='1.00')
        for index in range(12):
            self.db.session.add(self.Sale(reference=f'POS-history-{index}', items_json='[]', amount=7.50, method='Cash', status='Paid'))
        self.db.session.commit()
        markup = self.client.get('/admin/pos').data
        for width in (1280, 390):
            BrowserChecks.browser(self, markup, '''
                const popup = document.getElementById('pos-popup');
                assert(popup.open && popup.matches(':modal'), 'till did not open as a modal');
                assert(popup.contains(document.getElementById('pos-library')) && popup.contains(document.getElementById('pos-history')), 'POS features remain outside popup');
                document.querySelector('[data-product-id]').click();
                document.getElementById('pos-popup-close').click();
                assert(!popup.open, 'close till failed');
                document.getElementById('pos-popup-open').click();
                assert(popup.open && popup.matches(':modal'), 'reopen till failed');
                assert(document.getElementById('pos-basket').children.length === 1, 'closing popup lost basket');
                assert(document.documentElement.classList.contains('pos-modal-open'), 'background scroll is not locked');
                const content = popup.querySelector(innerWidth>=720 ? '.pos-browse' : '.pos-popup-content');
                const history = document.getElementById('pos-history');
                assert(!history.open, 'sale history should start folded');
                popup.querySelector('[data-pos-shortcut=history]').click();
                assert(history.open, 'sale history dropdown did not open');
                const historyList = history.querySelector('.pos-history-list');
                if(innerWidth>=720){historyList.scrollTop = historyList.scrollHeight;
                    assert(historyList.scrollTop > 0, 'sale history list cannot scroll');}
                history.querySelector('[data-pos-section-close]').click();
                const basketPanel = popup.querySelector('.pos-sale-panel');
                const basketTop = basketPanel.getBoundingClientRect().top;
                content.scrollTop = content.scrollHeight;
                assert(content.scrollTop > 0, 'popup content cannot scroll');
                if (innerWidth >= 720) {
                    assert(Math.abs(basketPanel.getBoundingClientRect().top - basketTop) < 1, 'basket moved while browsing');
                    for (const tile of [...popup.querySelectorAll('.pos-product')].slice(1)) tile.click();
                    basketPanel.scrollTop = basketPanel.scrollHeight;
                    assert(basketPanel.scrollTop > 0, 'long basket cannot scroll independently');
                    assert(Math.abs(basketPanel.getBoundingClientRect().top - basketTop) < 1, 'basket position changed while scrolling its contents');
                }
                const rect = popup.getBoundingClientRect();
                assert(rect.left >= 0 && rect.right <= innerWidth + 1 && rect.top >= 0 && rect.bottom <= innerHeight + 1, 'popup exceeds screen');
            ''', width=width)

    @unittest.skipUnless(EDGE.is_file(), 'Edge is not installed')
    def test_loyalty_member_selection_stays_with_basket_when_waiver_folds(self):
        for count in (1, 2):
            waiver, people, event, data = self.loyalty_fixture(count)
            markup = self.client.get('/admin/pos?q=Loyalty').data
            assertions = '''
                const select = [...document.querySelectorAll('.pos-participant')].find(field => field.options.length === MEMBER_COUNT + 1);
                const button = select.closest('.pos-waiver').querySelector('button[data-waiver-id]');
                document.getElementById('pos-trading-event').value='EVENT_ID';change(document.getElementById('pos-trading-event'));
                button.click();
                const fields = document.getElementById('pos-loyalty-fields');
                assert(!fields.hidden && !document.getElementById('pos-waiver-panel').open, 'loyalty controls were hidden with waiver results');
                const choices = [...fields.querySelectorAll('input[type=checkbox]')];
                assert(choices.length === MEMBER_COUNT, 'loyalty people missing');
                assert(choices.filter(field => field.checked).length === (MEMBER_COUNT === 1 ? 1 : 0), 'wrong default loyalty selection');
                choices.forEach(field => { field.checked = true; });
                document.getElementById('pos-trading-event').value = 'EVENT_ID';change(document.getElementById('pos-trading-event'));
                const data = new FormData(document.getElementById('pos-checkout'));
                assert(data.getAll('loyalty_participant_id').length === MEMBER_COUNT, 'selected people missing from checkout');
                assert(data.get('loyalty_event_id') === 'EVENT_ID', 'event missing from checkout');
                document.getElementById('pos-clear-waiver').click();
                assert(fields.hidden && !new FormData(document.getElementById('pos-checkout')).has('loyalty_participant_id'), 'clearing waiver left loyalty recipients');
            '''.replace('MEMBER_COUNT', str(count)).replace('EVENT_ID', str(event.id))
            BrowserChecks.browser(self, markup, assertions, width=390)

    @unittest.skipUnless(EDGE.is_file(), 'Edge is not installed')
    def test_individual_and_collective_waivers_fold_after_linking(self):
        for count in (1, 2):
            waiver = self.Waiver(waiver_reference=f'FOLD-{count}', responsible_first_name='Test', responsible_last_name='Customer',
                responsible_email='customer@example.com', expiry_date=datetime.utcnow()+timedelta(days=30))
            self.db.session.add(waiver); self.db.session.flush()
            for index in range(count):
                self.db.session.add(self.Participant(waiver_id=waiver.id, first_name=f'Child{index}', last_name='Customer'))
        self.db.session.commit()
        markup = self.client.get('/admin/pos?q=Test').data
        BrowserChecks.browser(self, markup, '''
            const fold = document.getElementById('pos-waiver-panel');
            assert(fold.open, 'waiver search must start expanded');
            const links = [...document.querySelectorAll('button[data-waiver-id]')];
            assert(links.length === 2, 'individual and collective fixtures missing');
            for (const button of links) {
                if (!fold.open) document.getElementById('pos-change-waiver').click();
                button.click();
                assert(!document.getElementById('pos-waiver-panel').open, 'whole waiver link did not close results');
                assert(document.getElementById('pos-waiver-id').value === button.dataset.waiverId, 'waiver link lost');
                assert(!document.getElementById('pos-waiver-selection').hidden, 'linked summary missing');
                document.getElementById('pos-change-waiver').click(); assert(fold.open, 'waiver search cannot reopen');
                const participant = button.closest('.pos-waiver').querySelector('select');
                participant.selectedIndex = 1; change(participant);
                assert(!document.getElementById('pos-waiver-panel').open, 'selected participant did not close results');
                assert(document.getElementById('pos-participant-id').value === participant.value, 'participant link lost');
                document.getElementById('pos-clear-waiver').click();
                assert(!fold.open && !document.getElementById('pos-waiver-id').value, 'clear waiver reopened search or kept the waiver');
            }
        ''', width=390)

    @unittest.skipUnless(EDGE.is_file(), 'Edge is not installed')
    def test_completed_cash_clears_draft_and_keeps_change_on_till(self):
        response = self.client.post('/admin/pos/sales', data=dict(csrf_token='token', sale_token='d'*24,
            method='Cash', cash_tender='10.00', items=json.dumps([self.saved_tile(name='Painting', quantity=1, price='7.50')])))
        markup = self.client.get(response.location).data
        seed = b'''<script>sessionStorage.setItem('clpaints-pos-submitted', 'dddddddddddddddddddddddd');
            sessionStorage.setItem('clpaints-pos-draft', JSON.stringify({items:[{name:'Painting', quantity:1, pence:750}]}));</script>'''
        markup = markup.replace(b'<head>', b'<head>'+seed, 1)
        BrowserChecks.browser(self, markup, '''
            assert(document.querySelector('#pos-cash-receipt').textContent.includes('2.50'), 'completed cash receipt lost change');
            assert(document.getElementById('pos-basket').children.length === 0, 'completed basket was restored');
            assert(document.getElementById('pos-cash-open').disabled, 'completed basket can be paid again');
            assert(!sessionStorage.getItem('clpaints-pos-submitted'), 'submitted marker remains');
            assert(document.getElementById('pos-library'), 'completion is not on the till');
        ''', width=390)

    def test_validation_and_staff_protection(self):
        for price in ('0', '-1', 'NaN', '1.001', '100000'):
            self.client.post('/admin/pos/library', data=dict(csrf_token='token', name='Painting', price=price))
        self.assertEqual(self.Product.query.count(), 0)
        self.assertEqual(self.client.post('/admin/pos/library', data=dict(csrf_token='bad')).status_code, 400)
        self.assertEqual(self.app.test_client().post('/admin/pos/library').status_code, 401)
        self.save()
        product = self.Product.query.one()
        self.assertEqual(self.client.post(f'/admin/pos/library/{product.id}/delete', data=dict(csrf_token='bad')).status_code, 400)
        self.assertEqual(self.Product.query.count(), 1)

    @unittest.skipUnless(EDGE.is_file(), 'Edge is not installed')
    def test_tapping_editing_removing_and_mobile_layout(self):
        self.save()
        markup = self.client.get('/admin/pos').data
        for width in (1280, 390):
            with self.subTest(width=width):
                BrowserChecks.browser(self, markup, '''
                    const product = document.querySelector('[data-product-id]');
                    const receiptOption = document.getElementById('pos-receipt-requested');
                    const receiptEmail = document.getElementById('pos-receipt-email');
                    assert(!receiptOption.checked && receiptEmail.disabled, 'email receipt was opted in automatically');
                    receiptOption.click();
                    assert(!receiptEmail.disabled && receiptEmail.required, 'email receipt input did not activate');
                    receiptEmail.value = 'customer@example.com';
                    assert(new FormData(document.getElementById('pos-checkout')).get('receipt_requested') === '1', 'receipt consent missing from sale');
                    receiptOption.click();
                    assert(!new FormData(document.getElementById('pos-checkout')).has('receipt_email'), 'opted-out email still submitted');
                    document.querySelector('[data-pos-library-open=pos-library-manager]').click();
                    assert(document.getElementById('pos-library-manager').matches(':modal'), 'saved items did not open as a modal');
                    const editForm = document.querySelector('.pos-management-actions form');
                    document.querySelector('.pos-management-actions [data-pos-library-open]').click();
                    assert(editForm.closest('dialog').matches(':modal'), 'edit did not open as a modal');
                    const editData = new FormData(editForm);
                    assert(editData.get('name') === 'Face painting' && editData.get('price') === '7.50', 'editor did not load existing values');
                    editForm.querySelector('[data-pos-library-close]').click();
                    const deleteForm = document.querySelectorAll('.pos-management-actions form')[1];
                    assert(!new FormData(deleteForm).has('price'), 'remove form includes edit fields');
                    assert(document.documentElement.scrollWidth <= innerWidth, 'management table overflows phone');
                    document.getElementById('pos-library-manager').querySelector('[data-pos-library-close]').click();
                    document.querySelector('.pos-sale-panel').scrollTop = 0;
                    const libraryRect = document.querySelector('.pos-library').getBoundingClientRect();
                    const basketRect = document.querySelector('.pos-sale-panel').getBoundingClientRect();
                    if (innerWidth >= 720) {
                        assert(libraryRect.right <= basketRect.left, 'basket must sit beside the library');
                    } else {
                        assert(libraryRect.bottom <= basketRect.top, 'basket must follow the library on a phone');
                        assert(document.getElementById('pos-mobile-basket-toggle').getClientRects().length, 'phone basket shortcut missing');
                    }
                    product.click(); product.click();
                    const basket = document.getElementById('pos-basket');
                    assert(basket.children.length === 1, 'repeated tap created duplicate lines');
                    assert(basket.querySelector('input').value === '2', 'repeated tap did not increase quantity');
                    assert(basket.querySelectorAll('input').length === 1, 'manager can edit unit price');
                    assert(basket.querySelector('.pos-unit-price').textContent.includes('7.50'), 'unit price is missing');
                    assert(document.getElementById('pos-total').textContent.includes('15.00'), 'saved price total is incorrect');
                    const quantity = basket.querySelector('input'); quantity.value = '3'; change(quantity);
                    assert(document.getElementById('pos-total').textContent.includes('22.50'), 'quantity total wrong');
                    document.getElementById('pos-cash-open').click();
                    const tender = document.getElementById('pos-cash-tender');
                    assert(!document.getElementById('pos-cash-panel').hidden && document.activeElement === tender, 'cash panel did not open inline');
                    tender.value = '10.00'; tender.dispatchEvent(new Event('input'));
                    assert(document.getElementById('pos-cash-confirm').disabled, 'underpaid cash can complete');
                    assert(document.getElementById('pos-cash-change').textContent.includes('12.50'), 'shortfall incorrect');
                    tender.value = '25.00'; tender.dispatchEvent(new Event('input'));
                    assert(!document.getElementById('pos-cash-confirm').disabled, 'valid cash cannot complete');
                    assert(document.getElementById('pos-cash-change').textContent.includes('2.50'), 'change incorrect');
                    const cashData = new FormData(document.getElementById('pos-checkout'));
                    assert(cashData.get('cash_tender') === '25.00', 'cash tender missing from checkout');
                    document.getElementById('pos-cash-cancel').click();
                    assert(document.getElementById('pos-cash-panel').hidden && tender.disabled, 'cash cancel failed');
                    const items = JSON.parse(document.getElementById('pos-items').value);
                    assert(items[0].price === '7.50' && items[0].quantity === 3, 'checkout values wrong');
                    basket.querySelector('button').click();
                    assert(basket.children.length === 0, 'remove failed');
                    assert(document.getElementById('pos-cash-open').disabled, 'empty checkout enabled');
                    assert(document.getElementById('pos-clear-basket').disabled, 'empty basket clear button enabled');
                    product.click();
                    assert(!document.getElementById('pos-add-item'), 'custom item entry must be unavailable');
                    assert(basket.children.length === 1, 'saved item missing');
                    document.getElementById('pos-clear-basket').click();
                    assert(basket.children.length === 0, 'clear all left basket lines');
                    assert(document.getElementById('pos-items').value === '[]', 'clear all left checkout items');
                    assert(document.getElementById('pos-total').textContent.includes('0.00'), 'clear all left total');
                    assert(document.getElementById('pos-cash-open').disabled, 'clear all left checkout enabled');
                    assert(JSON.parse(sessionStorage.getItem('clpaints-pos-draft')).items.length === 0, 'clear all left saved draft items');
                    const search = document.getElementById('pos-library-search'); search.value='missing'; search.dispatchEvent(new Event('input'));
                    assert(product.hidden, 'library search failed');
                    assert(document.documentElement.scrollWidth <= innerWidth, 'till overflows screen');
                ''', width=width)


if __name__ == '__main__':
    unittest.main()
