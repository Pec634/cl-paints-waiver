"""Staff till, consent lookup and independently verified reader payments."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import csv
import hashlib
from io import StringIO
import json
import os
import re
import secrets
from threading import Event, Lock, Thread
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from urllib.error import URLError
from zoneinfo import ZoneInfo
from waiver_eligibility import signed_waiver_status as waiver_status, valid_signed_waiver, paint_age_eligible
from pos_receipt_templates import render_receipt

from flask import abort, flash, has_request_context, redirect, render_template, request, session, url_for, jsonify, Response
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import and_, or_, func, inspect
from sqlalchemy.exc import IntegrityError
from email_validator import validate_email, EmailNotValidError

# A cancelled order with no verified processor outcome remains in reconciliation.
UNVERIFIED_CARD_STATES = ('Awaiting verification', 'Cancellation review')
HISTORY_STATES = {
    'paid': ('Paid',),
    'pending': ('Awaiting verification',),
    'cancelled': ('Cancelled', 'Cancellation review'),
    'failed': ('Failed',),
    'all': ('Paid', 'Awaiting verification', 'Cancellation review', 'Cancelled', 'Failed'),
}


def format_sale_time(value):
    if value is None:
        return 'Not recorded'
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(ZoneInfo('Europe/London')).strftime('%d/%m/%Y %H:%M:%S %Z')


def define_model(db):
    class PosSale(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        reference = db.Column(db.String(64), nullable=False, unique=True)
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
        items_json = db.Column(db.Text, nullable=False)
        amount = db.Column(db.Numeric(10, 2), nullable=False)
        waiver_id = db.Column(db.Integer, db.ForeignKey('waiver.id'), nullable=True)
        method = db.Column(db.String(12), nullable=False)
        status = db.Column(db.String(32), nullable=False)
        merchant = db.Column(db.String(100), nullable=False, default='')
        transaction_code = db.Column(db.String(100), unique=True, nullable=True)
        paid_at = db.Column(db.DateTime, nullable=True)
        order_cancelled_at = db.Column(db.DateTime, nullable=True)
        order_cancelled_by = db.Column(db.String(255), nullable=True)
        next_verification_at = db.Column(db.DateTime, nullable=True)
        cash_tender = db.Column(db.Numeric(10, 2), nullable=True)
        participant_id = db.Column(db.Integer, db.ForeignKey('participant.id', ondelete='SET NULL'), nullable=True)
        participant_name = db.Column(db.String(255), nullable=True)
        selected_participants_json = db.Column(db.Text, nullable=True)
        customer_label = db.Column(db.Text, nullable=True)
        customer_search = db.Column(db.Text, nullable=True)
        receipt_email = db.Column(db.String(320), nullable=True)
        receipt_status = db.Column(db.String(20), nullable=True)
        receipt_sent_at = db.Column(db.DateTime, nullable=True)
        loyalty_event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=True)
        loyalty_participants_json = db.Column(db.Text, nullable=True)
        loyalty_result_json = db.Column(db.Text, nullable=True)
        trading_event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=True)
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), nullable=True)
        event_index = db.Column(db.Integer, nullable=True)
        refund_version = db.Column(db.Integer, nullable=False, default=0)
        staff_id = db.Column(db.Integer, db.ForeignKey('pos_staff.id'), nullable=True)
        staff_name = db.Column(db.String(255), nullable=True)
        reserved_stock_json = db.Column(db.Text)
        price_override = db.Column(db.Boolean, nullable=False, default=False)
        refunds = db.relationship('PosRefund', lazy='select', order_by='PosRefund.id')

        @property
        def refunded_total(self):
            return sum((row.amount for row in self.refunds if row.status=='Refunded'), Decimal('0.00'))

        @property
        def loyalty_results(self):
            return json.loads(self.loyalty_result_json or '[]')

        @property
        def selected_participants(self):
            return json.loads(self.selected_participants_json or '[]')

        @property
        def change_due(self):
            return self.cash_tender - self.amount if self.cash_tender is not None else None
    from pos_cash_exports import define_models as define_cash_exports
    from booking_extensions import define_model as define_booking_extension
    PosSale.CashExport, PosSale.CashExportLine = define_cash_exports(db)
    PosSale.Extension = define_booking_extension(db, PosSale)
    return PosSale


def ensure_schema(db):
    sale_columns = inspect(db.engine).get_columns('pos_sale')
    columns = {column['name'] for column in sale_columns}
    status_column = next(column for column in sale_columns if column['name']=='status')
    status_length = getattr(status_column['type'],'length',None)
    if db.engine.dialect.name=='postgresql' and status_length is not None and status_length<32:
        with db.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE pos_sale ALTER COLUMN status TYPE VARCHAR(32)')
    additions = {'cash_tender': 'NUMERIC(10, 2)',
        'participant_id': 'INTEGER REFERENCES participant(id) ON DELETE SET NULL',
        'participant_name': 'VARCHAR(255)', 'selected_participants_json': 'TEXT', 'customer_label': 'TEXT', 'customer_search': 'TEXT',
        'receipt_email': 'VARCHAR(320)', 'receipt_status': 'VARCHAR(20)', 'receipt_sent_at': 'TIMESTAMP',
        'loyalty_event_id':'INTEGER REFERENCES event(id)', 'loyalty_participants_json':'TEXT', 'loyalty_result_json':'TEXT',
        'trading_event_id':'INTEGER REFERENCES event(id)', 'booking_id':'INTEGER REFERENCES booking(id)',
        'event_index':'INTEGER', 'reserved_stock_json':'TEXT', 'refund_version':'INTEGER NOT NULL DEFAULT 0',
        'next_verification_at':'TIMESTAMP', 'order_cancelled_at':'TIMESTAMP', 'order_cancelled_by':'VARCHAR(255)',
        'staff_id':'INTEGER REFERENCES pos_staff(id)', 'staff_name':'VARCHAR(255)', 'price_override':'BOOLEAN NOT NULL DEFAULT FALSE'}
    with db.engine.begin() as connection:
        for name, definition in additions.items():
            if name not in columns:
                connection.exec_driver_sql(f'ALTER TABLE pos_sale ADD COLUMN {name} {definition}')
        connection.exec_driver_sql('CREATE INDEX IF NOT EXISTS ix_pos_sale_payment_verification ON pos_sale (status, method, next_verification_at)')
    if 'loyalty_visit' in inspect(db.engine).get_table_names() and 'pos_sale_id' not in {
            column['name'] for column in inspect(db.engine).get_columns('loyalty_visit')}:
        with db.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE loyalty_visit ADD COLUMN pos_sale_id INTEGER REFERENCES pos_sale(id)')
    product_columns = {column['name'] for column in inspect(db.engine).get_columns('pos_product')}
    with db.engine.begin() as connection:
        for name,definition in {'category':"VARCHAR(60) NOT NULL DEFAULT 'General'",'shortcut':'BOOLEAN NOT NULL DEFAULT FALSE', 'variations_text':'TEXT', 'variation_colours_json':'TEXT', 'tile_colour':'VARCHAR(7)', 'tile_position':'INTEGER', 'stock_quantity':'INTEGER', 'stock_warning':'INTEGER', 'loyalty_reward':'BOOLEAN NOT NULL DEFAULT FALSE'}.items():
            if name not in product_columns:
                connection.exec_driver_sql(f'ALTER TABLE pos_product ADD COLUMN {name} {definition}')
    if 'pos_refund' in inspect(db.engine).get_table_names():
        refund_columns = {column['name'] for column in inspect(db.engine).get_columns('pos_refund')}
        with db.engine.begin() as connection:
            for name,definition in {'receipt_email':'VARCHAR(320)','receipt_status':'VARCHAR(20)','receipt_sent_at':'TIMESTAMP',
                    'loyalty_review_status':'VARCHAR(30)','loyalty_review_note':'TEXT','loyalty_reviewed_by':'VARCHAR(255)',
                    'loyalty_reviewed_at':'TIMESTAMP'}.items():
                if name not in refund_columns:
                    connection.exec_driver_sql(f'ALTER TABLE pos_refund ADD COLUMN {name} {definition}')
            if 'loyalty_review_status' not in refund_columns:
                rows=connection.execute(db.text("SELECT r.id,s.loyalty_result_json FROM pos_refund r JOIN pos_sale s ON s.id=r.sale_id WHERE r.status='Refunded' AND s.loyalty_result_json IS NOT NULL")).all()
                for identity,raw in rows:
                    try: awarded=any(item.get('points',0)>0 for item in json.loads(raw))
                    except (ValueError,TypeError,AttributeError): awarded=False
                    if awarded:
                        connection.execute(db.text("UPDATE pos_refund SET loyalty_review_status='Needs review' WHERE id=:identity"),{'identity':identity})
    if 'pos_staff' in inspect(db.engine).get_table_names():
        staff_columns={column['name'] for column in inspect(db.engine).get_columns('pos_staff')}
        with db.engine.begin() as connection:
            for name,definition in {'pin_hash':'TEXT','pin_digest':'VARCHAR(64)','permissions_json':'TEXT'}.items():
                if name not in staff_columns:
                    connection.exec_driver_sql(f'ALTER TABLE pos_staff ADD COLUMN {name} {definition}')
            connection.exec_driver_sql('CREATE UNIQUE INDEX IF NOT EXISTS uq_pos_staff_pin_digest ON pos_staff(pin_digest)')


def parse_tender(raw, total):
    try:
        tender = Decimal(raw)
        if (not tender.is_finite() or tender < total or tender > Decimal('999999.99')
                or tender != tender.quantize(Decimal('.01'))):
            raise ValueError()
        return tender
    except (ValueError, InvalidOperation, TypeError):
        raise ValueError('Enter cash received covering the total, with at most two decimal places (maximum £999,999.99).')


def define_product_model(db):
    class PosProduct(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        name = db.Column(db.String(120), nullable=False)
        price = db.Column(db.Numeric(10, 2), nullable=False)
        category = db.Column(db.String(60), nullable=False, default='General')
        shortcut = db.Column(db.Boolean, nullable=False, default=False)
        variations_text = db.Column(db.Text)
        variation_colours_json = db.Column(db.Text)
        variation_stock_json = db.Column(db.Text)
        variation_prices_json = db.Column(db.Text)
        archived_at = db.Column(db.DateTime)
        tile_colour = db.Column(db.String(7))
        tile_position = db.Column(db.Integer)
        stock_quantity = db.Column(db.Integer)
        stock_warning = db.Column(db.Integer)
        loyalty_reward = db.Column(db.Boolean, nullable=False, default=False)

        @property
        def painting_item(self):
            # Existing face-paint reward flag plus recognisable face-paint
            # names/categories. No product records need to be rewritten.
            return bool(self.loyalty_reward or re.search(r'\bface[\s_-]*paint(?:ing|s)?\b',
                f'{self.name} {self.category}', re.IGNORECASE))

        @property
        def variations(self):
            return (self.variations_text or '').splitlines()

        @property
        def variation_colours(self):
            return json.loads(self.variation_colours_json or '{}')

        @property
        def variation_stock(self):
            return json.loads(self.variation_stock_json or '{}')

        @property
        def variation_prices(self):
            return json.loads(self.variation_prices_json or '{}')

        def price_for(self, variation):
            override = self.variation_prices.get(variation)
            return Decimal(override) if override is not None else self.price

        @property
        def available_stock(self):
            stocks = self.variation_stock
            if not stocks or not self.variations:
                return self.stock_quantity
            counts = [stocks[name] for name in self.variations if name in stocks]
            if len(counts) < len(self.variations):
                counts.append(self.stock_quantity)
            return sum(counts) if None not in counts else None

        @property
        def low_stock(self):
            available = self.available_stock
            return available is not None and available <= (self.stock_warning or 0)

    class PosCategory(db.Model):
        name = db.Column(db.String(60), primary_key=True)

    class PosTileLayout(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        columns = db.Column(db.Integer, nullable=False)

    PosProduct.Category = PosCategory
    PosProduct.Layout = PosTileLayout
    return PosProduct


def reader_transaction(merchant, reference, *, transaction_code=None):
    path = 'https://api.sumup.com/v2.1/merchants/' + quote(merchant, safe='') + '/transactions?'
    lookup = {'transaction_code': transaction_code} if transaction_code else {'foreign_transaction_id': reference}
    req = Request(path + urlencode(lookup), headers={
        'Authorization': 'Bearer ' + os.environ['SUMUP_API_KEY'], 'Accept': 'application/json'})
    try:
        with urlopen(req, timeout=10) as response:
            data = json.loads(response.read(100001))
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (URLError, TimeoutError, ValueError):
        raise ValueError('Payment is not yet verified. Check SumUp before taking another payment.')


def reader_payment_time(timestamp):
    if isinstance(timestamp, str):
        try:
            recorded = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
            if recorded.tzinfo is not None:
                return recorded.astimezone(timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError):
            pass
    return datetime.utcnow()


def parse_items(raw):
    try:
        items = json.loads(raw)
        if not isinstance(items, list) or not 1 <= len(items) <= 50:
            raise ValueError()
        cleaned, total = [], Decimal('0.00')
        for item in items:
            name = item['name'].strip()
            quantity = int(str(item['quantity']))
            price = Decimal(str(item['price']))
            if (not name or len(name) > 120 or not 1 <= quantity <= 999
                    or not price.is_finite() or price <= 0 or price > 99999
                    or price != price.quantize(Decimal('.01'))):
                raise ValueError()
            cleaned.append(dict(name=name, quantity=quantity, price=str(price)))
            if item.get('product_id') is not None:
                cleaned[-1]['product_id'] = int(str(item['product_id']))
            if item.get('variation'):
                variation = item['variation']
                if not isinstance(variation, str) or len(variation) > 60:
                    raise ValueError()
                cleaned[-1]['variation'] = variation
            total += quantity * price
        if total > Decimal('99999.99'):
            raise ValueError()
        return cleaned, total
    except (ValueError, TypeError, KeyError, AttributeError, InvalidOperation, OverflowError):
        raise ValueError('Add an item with a name, whole quantity and a positive price with at most two decimal places.')


def register(app, db, Sale, Waiver, Participant, admin_required, Product, send_email=None, loyalty=None, *, save_waiver=None):
    from pos_cash_exports import register as register_cash_exports
    register_cash_exports(app, db, Sale, admin_required)
    app.add_template_filter(format_sale_time, 'pos_timestamp')
    ledger = app.extensions.get('pos_ledger')
    access = app.extensions.get('pos_access')
    if not access:
        @app.context_processor
        def default_pos_permissions():
            return dict(pos_manager=True,pos_actor='Portal administrator')
    queue = app.extensions.get('email_delivery_queue')

    def deliver_receipt(sale, retry=False, *, queued=False):
        # Claim delivery before contacting the provider so concurrent requests cannot send twice.
        states = ['Requested', 'Failed', 'Sending'] if queued else ['Requested', 'Failed'] if retry else ['Requested']
        claimed = Sale.query.filter(Sale.id == sale.id, Sale.status == 'Paid',
            Sale.receipt_email.isnot(None), Sale.receipt_status.in_(states)).update(
                {'receipt_status':'Sending'}, synchronize_session=False)
        db.session.commit()
        if not claimed:
            return True if sale.receipt_status == 'Sent' else None
        db.session.refresh(sale)
        try:
            items = json.loads(sale.items_json)
            subject, plain, html = render_receipt(app, sale, items)
            accepted = send_email and send_email(sale.receipt_email, subject, plain, html)
        except Exception:
            app.logger.warning('POS receipt sending failed for sale %s', sale.id)
            accepted = False
        sale.receipt_status = 'Sent' if accepted else 'Failed'
        sale.receipt_sent_at = datetime.utcnow() if accepted else None
        db.session.commit()
        if not accepted and has_request_context():
            flash('Payment is recorded, but the email receipt could not be sent. Retry from the saved sale.', 'error')
        return bool(accepted)

    def send_receipt(sale, retry=False):
        if sale.status != 'Paid' or not sale.receipt_email or sale.receipt_status not in ('Requested', 'Failed'):
            return None
        if queue:
            return queue.send('pos_sale', sale.id, retry=retry)
        return deliver_receipt(sale, retry=retry)

    if queue:
        def queued_receipt(sale_id):
            sale = db.session.get(Sale, sale_id)
            return deliver_receipt(sale, queued=True) if sale else None

        def recover_pos_receipts():
            jobs = db.select(queue.Job.target_id).where(queue.Job.kind == 'pos_sale')
            for sale in Sale.query.filter(Sale.status == 'Paid', Sale.receipt_email.isnot(None),
                Sale.receipt_status.in_(('Requested', 'Failed', 'Sending')), Sale.id.notin_(jobs)).order_by(Sale.id).limit(100):
                queue.stage('pos_sale', sale.id, status='review' if sale.receipt_status == 'Sending' else 'pending')

        queue.handlers['pos_sale'] = queued_receipt
        queue.references['pos_sale'] = lambda sale_id: f'Sale #{sale_id}'
        queue.recoveries.append(recover_pos_receipts)

    def verify_card_sale(sale, transaction_code=None):
        if not os.getenv('SUMUP_API_KEY'):
            raise ValueError('SumUp verification is not configured.')
        data = None
        if transaction_code:
            try:
                by_code = reader_transaction(sale.merchant, sale.reference, transaction_code=transaction_code)
                if by_code.get('foreign_transaction_id') == sale.reference and by_code.get('transaction_code') == transaction_code:
                    data = by_code
            except ValueError:
                pass
        if data is None:
            data = reader_transaction(sale.merchant, sale.reference)
        status = data.get('status')
        provider_code = data.get('transaction_code')
        if (status not in ('SUCCESSFUL', 'FAILED', 'CANCELLED') or data.get('currency') != 'GBP'
                or data.get('foreign_transaction_id') != sale.reference
                or data.get('merchant_code', sale.merchant) != sale.merchant
                or Decimal(str(data.get('amount'))) != sale.amount
                or (status == 'SUCCESSFUL' and (not isinstance(provider_code, str) or not 1 <= len(provider_code) <= 100))):
            raise ValueError('Payment is not confirmed. Check SumUp before taking another payment.')

        # A foreground check and a background retry can observe the same transaction.
        settled = Sale.query.filter(Sale.id == sale.id, Sale.status.in_(UNVERIFIED_CARD_STATES)).update(
            {'status': {'SUCCESSFUL': 'Paid', 'CANCELLED': 'Cancelled', 'FAILED': 'Failed'}[status],
             'next_verification_at': None})
        if not settled:
            db.session.rollback()
            return False

        items = json.loads(sale.items_json)
        if status == 'SUCCESSFUL':
            sale.transaction_code = provider_code
            sale.paid_at = reader_payment_time(data.get('timestamp'))
            emit=app.extensions.get('emit_workflow_event')
            if emit: emit('sale',sale.id)
            if loyalty:
                loyalty.award(sale)
        else:
            for identity, quantity in json.loads(sale.reserved_stock_json or '{}').items():
                if identity.startswith('['):
                    product_id, variation = json.loads(identity)
                    product = Product.query.filter_by(id=product_id).populate_existing().with_for_update().first()
                    if product and variation in product.variation_stock:
                        stock = product.variation_stock
                        stock[variation] += quantity
                        save_variation_stock(product, stock)
                    continue
                Product.query.filter_by(id=int(identity)).update(
                    {Product.stock_quantity: Product.stock_quantity + quantity}, synchronize_session=False)
            if loyalty:
                for item in items:
                    if item.get('reward_participant_id'):
                        loyalty.release_reward(sale, item['reward_participant_id'])
        sale.reserved_stock_json = None
        extensions = app.extensions.get('booking_extensions')
        if extensions:
            extensions.settle(sale)
        db.session.commit()
        return True

    def matching_waivers(query):
        from waiver_search import native_matches
        return native_matches(db, Waiver, Participant, getattr(loyalty, 'Account', None),
                              getattr(loyalty, 'Custodian', None), query)

    def search_pattern(value):
        return '%' + value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'

    def waiver_search_context(waiver_id=None):
        from waiver_search import search_query
        query = search_query(request.args.get('q', ''))
        recent = request.args.get('recent') == '1'
        records = Waiver.query.filter(Waiver.is_archived.is_(False), Waiver.status != 'Superseded')
        if waiver_id is not None:
            matches = records.filter_by(id=waiver_id).all()
        else:
            if query:
                records = records.filter(matching_waivers(query))
            if recent:
                records = records.filter(Waiver.signed_date >= datetime.utcnow() - timedelta(hours=24))
            matches = records.order_by(Waiver.signed_date.desc(), Waiver.id.desc()).limit(30).all() if query or recent else []
        waiver_people = {waiver.id:(loyalty.people(waiver) if loyalty else list(waiver.participants)) for waiver in matches}
        people = [person for records in waiver_people.values() for person in records]
        def name_matches(first, last):
            name = f'{first or ""} {last or ""}'.casefold()
            return bool(query) and all(token.casefold() in name for token in query.split())
        renewal_events = ledger.events() if ledger else (loyalty.events() if loyalty else [])
        selected_event = str((session.get('pos_till_event') or {}).get('id') or '')
        renewal_event = next((event for event in renewal_events if str(event.id) == selected_event), None)
        if not renewal_event and len(renewal_events) == 1:
            renewal_event = renewal_events[0]
        renewal_url = url_for('waiver_event', event_id=renewal_event.id) if renewal_event and 'waiver_event' in app.view_functions else None
        return dict(q=query, recent=recent, matches=matches, waiver_people=waiver_people,
            name_matches=name_matches, renewal_url=renewal_url,
            loyalty_balances=loyalty.balances(people) if loyalty else {}, waiver_status=waiver_status)

    @app.get('/admin/pos/connection')
    @admin_required
    def pos_connection():
        response = jsonify(connected=True)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/admin/pos/waivers')
    @admin_required
    def pos_waiver_search():
        waiver_id = request.args.get('waiver_id', type=int)
        if 'waiver_id' in request.args and not (waiver_id and 1 <= waiver_id <= 2_147_483_647):
            return jsonify(error='Choose a valid waiver.'), 400
        context = waiver_search_context(waiver_id)
        response = jsonify(html=render_template('_pos_waiver_results.html', **context), count=len(context['matches']))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/admin/pos/waivers/<int:waiver_id>')
    @admin_required
    def pos_waiver_detail(waiver_id):
        waiver=db.get_or_404(Waiver,waiver_id)
        response = app.make_response(render_template('pos_waiver_detail.html',waiver=waiver,status=waiver_status(waiver),
            people=loyalty.people(waiver) if loyalty else waiver.participants))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    def till_event_selection(events, day):
        linked = session.get('pos_till_event', {})
        valid_ids = {str(event.id) for event in events}
        if linked.get('day') != day or (linked.get('id') and linked['id'] not in valid_ids):
            linked = dict(day=day, id=str(events[0].id) if len(events) == 1 else '', manual=False)
            session['pos_till_event'] = linked
        elif not linked.get('manual') and not linked.get('id') and len(events) == 1:
            linked = dict(day=day, id=str(events[0].id), manual=False)
            session['pos_till_event'] = linked
        return linked

    @app.route('/admin/pos/waivers/new', methods=['GET', 'POST'])
    @admin_required
    def pos_waiver_new():
        if save_waiver is None:
            abort(404)
        csrf_token = session.setdefault('client_csrf', secrets.token_urlsafe(32))
        signer = URLSafeTimedSerializer(app.secret_key, salt='pos-waiver:' + csrf_token)
        day = datetime.now(ZoneInfo('Europe/London')).date().isoformat()
        events = ledger.events() if ledger else (loyalty.events() if loyalty else [])

        if request.method == 'GET':
            selected = till_event_selection(events, day)['id']
            event = next((item for item in events if str(item.id) == selected), None)
            # The signed reference is unique per form and is also the key for safe retries.
            reference = f"CLP-W-{day.replace('-', '')}-{secrets.token_hex(7).upper()}"
            return render_template('waiver.html', current_event=event, pos_waiver=True, client_csrf=csrf_token,
                pos_waiver_token=signer.dumps([reference, day, selected]),
                pos_waiver_embedded=request.args.get('embedded') == '1')

        if not secrets.compare_digest(csrf_token.encode(), request.headers.get('X-CSRF-Token', '').encode()):
            return jsonify(success=False, error='The waiver form has expired. Open a new waiver from the till.'), 400
        try:
            reference, opened_day, selected = signer.loads(request.headers.get('X-Waiver-Token', ''), max_age=8 * 60 * 60)
        except BadSignature:
            return jsonify(success=False, error='The waiver form has expired. Open a new waiver from the till.'), 400
        event = next((item for item in events if str(item.id) == selected), None)
        linked = session.get('pos_till_event', {})
        if opened_day != day or linked.get('day') != day or selected != linked.get('id') or (selected and not event):
            return jsonify(success=False, error='The till event changed or closed. Open a new waiver from the till.'), 409
        return save_waiver(request.get_json(silent=True), event, till_reference=reference)

    def sale_destination(sale):
        if sale.method in ('Cash', 'Loyalty'):
            return redirect(url_for('pos_home', completed=sale.id, _anchor='pos-cash-receipt'))
        return redirect(url_for('pos_sale', sale_id=sale.id, start_reader=1 if sale.status == 'Ready' else None))

    def payment_time_left(sale):
        if sale.status != 'Ready':
            return None
        return max(0, int((sale.created_at + timedelta(seconds=30) - datetime.utcnow()).total_seconds() * 1000))

    def recovery_permitted(sale):
        # Cashiers may restore their own unsuccessful checkout; managers/owner
        # can help recover another staff member's basket. Never disclose consent.
        return not session.get('pos_staff_id') or (access and access.manager()) or sale.staff_id == session.get('pos_staff_id')

    def recoverable_sale(sale, *, allow_expired=False):
        if (sale.method != 'Card' or sale.booking_extension or sale.paid_at is not None
                or sale.transaction_code is not None or sale.reserved_stock_json is not None
                or sale.next_verification_at is not None):
            return False
        if sale.status in ('Failed', 'Cancelled'):
            return True
        # Only a manager may abandon an expired Ready checkout, following the
        # same cancellation rule as the existing never-started order flow.
        return bool(allow_expired and sale.status == 'Ready' and payment_time_left(sale) == 0
                    and (not session.get('pos_staff_id') or access and access.manager()))

    def recovery_token(sale):
        # One distinctly NEW reference per unsuccessful source. Restoring the
        # same source on two terminals cannot generate two replacement sales.
        digest = hashlib.sha256(('clpaints-pos-retry:' + sale.reference).encode()).hexdigest()[:24]
        return f'retry-{sale.id}-{digest}'

    def recovery_source(token):
        match = re.fullmatch(r'retry-([1-9][0-9]{0,18})-([a-f0-9]{24})', token)
        if not match or int(match.group(1)) > 2147483647:
            return None
        source = db.session.get(Sale, int(match.group(1)))
        return source if source and secrets.compare_digest(token, recovery_token(source)) else None

    def recovery_payload(sale):
        # Use only saved item and variation identifiers, not stored client,
        # waiver, email, discount, name or price data. Reprice from today's
        # library and check availability; checkout validates it all again.
        raw = json.loads(sale.items_json)
        if not isinstance(raw, list) or not raw or len(raw) > 51:
            raise ValueError('This older basket cannot be restored. Add saved items to a new basket.')
        grouped = {}
        for line in raw:
            if (not isinstance(line, dict) or type(line.get('product_id')) is not int
                    or line['product_id'] < 1 or type(line.get('quantity')) is not int
                    or not 1 <= line['quantity'] <= 999 or not isinstance(line.get('variation', ''), str)):
                raise ValueError('This basket contains an older or unsupported item. Add saved items to a new basket.')
            key = (line['product_id'], line.get('variation', ''))
            grouped[key] = grouped.get(key, 0) + line['quantity']
        restored, shared, changed = [], {}, False
        for (product_id, variation), quantity in grouped.items():
            product = db.session.get(Product, product_id)
            if not product or product.archived_at is not None:
                raise ValueError('A saved item is no longer available. Review the item library before starting another sale.')
            if (product.variations or variation) and variation not in product.variations:
                raise ValueError(f'A saved variation of {product.name} is no longer available. Review the item library.')
            available = product.variation_stock.get(variation)
            if available is not None and quantity > available:
                raise ValueError(f'Insufficient stock for {product.name} · {variation}. Review the item library.')
            if available is None and product.stock_quantity is not None:
                shared[product_id] = shared.get(product_id, 0) + quantity
                if shared[product_id] > product.stock_quantity:
                    raise ValueError(f'Insufficient stock for {product.name}. Review the item library.')
            price = product.price_for(variation or None)
            current_name = f'{product.name} · {variation}' if variation else product.name
            changed = changed or any(str(line.get('name')) != current_name or Decimal(str(line.get('price'))) != price
                                     for line in raw if (line['product_id'], line.get('variation', '')) == (product_id, variation))
            # Reward lines are restored at the normal current item price, not
            # a free sale; linking a valid waiver recomputes eligibility anew.
            while quantity:
                count = min(999, quantity)
                restored.append(dict(product_id=product_id, name=current_name, quantity=count, price=str(price), variation=variation))
                quantity -= count
        cleaned, total = parse_items(json.dumps(restored))
        return dict(sale_id=sale.id, sale_token=recovery_token(sale),
                    items=[dict(product_id=item['product_id'], name=item['name'], quantity=item['quantity'],
                                pence=int(Decimal(item['price'])*100), variation=item.get('variation','')) for item in cleaned],
                    changed=changed or total != sale.amount)

    @app.post('/admin/pos/sales/<int:sale_id>/restore-basket')
    @admin_required
    def pos_restore_basket(sale_id):
        check()
        sale = db.get_or_404(Sale, sale_id)
        if not recovery_permitted(sale):
            abort(403)
        if not recoverable_sale(sale, allow_expired=True):
            abort(409, 'This card payment is not confirmed unpaid. Check SumUp before taking another payment.')
        if sale.status == 'Ready':
            # The normal reader start is a compare-and-set against Ready and
            # the same cutoff. Abandon only if it never started, atomically.
            updated = Sale.query.filter_by(id=sale.id, method='Card', status='Ready').filter(
                Sale.created_at <= datetime.utcnow() - timedelta(seconds=30),
                Sale.paid_at.is_(None), Sale.transaction_code.is_(None), Sale.reserved_stock_json.is_(None),
                Sale.next_verification_at.is_(None)).update({'status':'Cancelled', 'order_cancelled_at':datetime.utcnow(),
                    'order_cancelled_by':access.actor() if access else 'Portal administrator'})
            if not updated:
                db.session.rollback()
                abort(409, 'Payment status changed. Check SumUp before taking another payment.')
            db.session.commit()
        previous = Sale.query.filter_by(reference='POS-'+recovery_token(sale)).first()
        if previous:
            flash('This basket already has a replacement sale. Review its outcome before taking payment.')
            return redirect(url_for('pos_sale', sale_id=previous.id, review=1))
        return redirect(url_for('pos_home', restore_sale=sale.id, _anchor='pos-basket'))

    def card_settings():
        return [dict(key=key,label=label,present=bool(os.getenv(key,'').strip())) for key,label in (
            ('SUMUP_API_KEY','SumUp API key'),('SUMUP_MERCHANT_CODE','SumUp merchant code'),('SUMUP_POS_AFFILIATE_KEY','SumUp Affiliate Key'))]

    def configured():
        return all(setting['present'] for setting in card_settings())

    def check():
        token = session.get('client_csrf', '')
        if not token or not secrets.compare_digest(token, request.form.get('csrf_token', '')):
            abort(400)

    @app.route('/admin/pos/extra-time', methods=['GET', 'POST'])
    @admin_required
    def pos_booking_extra_time():
        from booking_extensions import BILLED_TO_BOOKING

        extensions = app.extensions.get('booking_extensions')
        if not extensions:
            abort(404)
        session.setdefault('client_csrf', secrets.token_urlsafe(32))
        duration, _, quoted_amount = request.form.get('duration', '').partition(':')
        minutes = int(duration) if duration.isascii() and duration.isdigit() and len(duration) <= 4 else 15
        if request.method == 'POST':
            check()
            booking_id, separator, index = request.form.get('booking_day', '').partition(':')
            payment_route = request.form.get('payment_route', 'reader')
            reference = request.form.get('extension_reference', '')
            if payment_route not in ('reader', 'balance'):
                abort(400)
            bill_later = payment_route == 'balance'
            try:
                if (not separator or not booking_id.isascii() or not booking_id.isdigit() or len(booking_id) > 10
                        or not index.isascii() or not index.isdigit() or len(index) > 2):
                    raise ValueError('Choose a booking day.')
                if request.form.get('client_agreed') != 'yes':
                    raise ValueError('Confirm that the client has agreed the extra time and charge.')
                if bill_later:
                    if not re.fullmatch(r'extra-[a-f0-9]{48}', reference):
                        abort(400)
                    saved = Sale.query.filter_by(reference=reference).first()
                    if saved:
                        if saved.booking_id != int(booking_id) or saved.event_index != int(index) or saved.status != BILLED_TO_BOOKING:
                            abort(400)
                        flash('This extra-time charge is already on the booking balance.', 'success')
                        return redirect(url_for('pos_booking_extra_time', booking_day=f'{booking_id}:{index}'))
                elif not configured():
                    raise ValueError('SumUp reader payments need configuration before use.')
                booking, amount, extension = extensions.reserve(int(booking_id), int(index), minutes,
                    quoted_amount, bill_later=bill_later)
                if amount is None:
                    if bill_later:
                        raise ValueError('An extra-time reader sale is open. Finish or cancel it before adding a charge to the balance.')
                    return sale_destination(extension)
                if bill_later:
                    extensions.add_to_balance(booking, int(index), extension, amount)
                elif amount < Decimal('1.00'):
                    raise ValueError('Card payments start at £1.00.')
                receipt_email = booking.email if not bill_later and request.form.get('email_receipt') == 'yes' else None
                name = f'{booking.first_name} {booking.last_name}'
                trading_event = next((event for event in ledger.events()
                    if event.booking_id == booking.id and (event.booking_day_number or 1) == int(index) + 1), None) if ledger else None
                sale = Sale(reference=reference if bill_later else secrets.token_urlsafe(24), amount=amount,
                    method='Booking' if bill_later else 'Card', status=BILLED_TO_BOOKING if bill_later else 'Ready',
                    merchant='' if bill_later else os.environ['SUMUP_MERCHANT_CODE'],
                    items_json=json.dumps([dict(name=f'Booking extension · {minutes} minutes', quantity=1,
                                                price=f'{amount:.2f}')]),
                    booking_id=booking.id, event_index=int(index), customer_label=name,
                    trading_event_id=trading_event.id if trading_event else None,
                    customer_search=f'{name}\n{booking.email}\n{booking.public_reference}',
                    receipt_email=receipt_email, receipt_status='Requested' if receipt_email else None,
                    staff_id=session.get('pos_staff_id'), staff_name=access.actor() if access else 'Portal administrator')
                extension.sale = sale
                db.session.add(extension)
                db.session.commit()
                if bill_later:
                    flash(f'£{amount:.2f} added to the booking balance. New finish {extension.confirmed_finish:%H:%M}. The client can pay the updated balance in their portal.', 'success')
                    if not session.get('pos_staff_id') or access and access.allowed('admin_payments'):
                        return redirect(url_for('admin_payments', booking_id=booking.id, _anchor='payment-tools'))
                    return redirect(url_for('pos_booking_extra_time', booking_day=f'{booking_id}:{index}'))
                return sale_destination(sale)
            except IntegrityError:
                db.session.rollback()
                flash('An extra-time sale is already open. Check the till history before retrying.', 'error')
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), 'error')
        return render_template('pos_booking_extra_time.html', choices=extensions.choices(),
            selected=request.form.get('booking_day') or request.args.get('booking_day'),
            minutes=minutes, rate=extensions.rate(), durations=range(15, 24 * 60, 15),
            reader_configured=configured(), extra_time_reference='extra-' + secrets.token_hex(24))

    @app.after_request
    def pos_no_cache(response):
        if request.path.startswith('/admin/pos'):
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @app.get('/admin/pos')
    @admin_required
    def pos_home():
        session.setdefault('client_csrf', secrets.token_urlsafe(32))
        search_context = waiver_search_context()
        sale_query = request.args.get('sale_q', '').strip()[:150]
        history = Sale.query
        event_model = ledger.Event if ledger else loyalty.Event if loyalty else None
        history_events = []
        if event_model is not None:
            history_events = event_model.query.filter(event_model.id.in_(
                db.session.query(Sale.trading_event_id).filter(Sale.trading_event_id.is_not(None))
            )).order_by(event_model.event_date.desc(), event_model.name, event_model.id).all()
        event_names = {event.id: event.name for event in history_events}
        history_event = request.args.get('history_event', '')
        if history_event == 'unallocated':
            history = history.filter(Sale.trading_event_id.is_(None))
        else:
            event_id = request.args.get('history_event', type=int)
            history_event = str(event_id) if event_id in event_names else ''
            if history_event:
                history = history.filter_by(trading_event_id=event_id)
        history_method = request.args.get('history_method', '')
        if history_method not in ('Cash', 'Card', 'Loyalty'):
            history_method = ''
        if history_method:
            history = history.filter_by(method=history_method)
        if sale_query:
            pattern = search_pattern(sale_query)
            criteria = [Sale.reference.ilike(pattern, escape='\\'),
                Sale.transaction_code.ilike(pattern, escape='\\'),
                Sale.customer_search.ilike(pattern, escape='\\'),
                Sale.waiver_id.in_(db.session.query(Waiver.id).filter(matching_waivers(sale_query)))]
            if sale_query.isdecimal() and len(sale_query) <= 18:
                criteria.append(Sale.id == int(sale_query))
            history = history.filter(or_(*criteria))
        history_waiver = request.args.get('history_waiver', type=int)
        if history_waiver:
            history = history.filter_by(waiver_id=history_waiver)
        history_status = request.args.get('history_status', 'pending' if request.args.get('pending_page') else 'paid')
        if history_status not in HISTORY_STATES:
            history_status = 'paid'
        def history_status_filter(key):
            condition = Sale.status.in_(HISTORY_STATES[key])
            if key == 'cancelled':
                return or_(condition, and_(Sale.status == 'Failed', Sale.order_cancelled_at.is_not(None)))
            return condition
        history_counts = {key: history.filter(history_status_filter(key)).count()
                          for key in HISTORY_STATES if key != 'all'}
        sales_page = history.filter(history_status_filter(history_status)).order_by(
            Sale.id.desc()).paginate(page=max(1, request.args.get('sales_page', request.args.get('pending_page', 1, type=int), type=int)), per_page=25, error_out=False)
        completed = db.session.get(Sale, request.args.get('completed', type=int)) if request.args.get('completed', type=int) else None
        if completed and (completed.method not in ('Cash', 'Loyalty') or completed.status != 'Paid'):
            completed = None
        timed_out_id = request.args.get('timed_out', type=int)
        timed_out = db.session.get(Sale, timed_out_id) if timed_out_id else None
        if timed_out and (timed_out.status != 'Awaiting verification' or payment_time_left(timed_out) != 0):
            timed_out = None
        expired_id = request.args.get('expired_ready', type=int) or timed_out_id or session.pop('pos_expired_ready_sale', None)
        expired_sale = db.session.get(Sale, expired_id) if expired_id and 0 < expired_id <= 2147483647 else None
        if expired_sale and (expired_sale.status != 'Ready' or not recovery_permitted(expired_sale)
                             or not recoverable_sale(expired_sale, allow_expired=True)):
            expired_sale = None
        recovery = None
        restore_id = request.args.get('restore_sale', type=int)
        if restore_id:
            source = db.get_or_404(Sale, restore_id)
            if not recovery_permitted(source):
                abort(403)
            if not recoverable_sale(source):
                abort(409, 'This card payment is not confirmed unpaid. Check SumUp before taking another payment.')
            previous = Sale.query.filter_by(reference='POS-'+recovery_token(source)).first()
            if previous:
                flash('This basket already has a replacement sale. Review its outcome before taking payment.')
                return redirect(url_for('pos_sale', sale_id=previous.id, review=1))
            try:
                recovery = recovery_payload(source)
            except (ValueError, TypeError, InvalidOperation, KeyError) as error:
                flash(str(error) if isinstance(error, ValueError) else 'This basket could not be restored. Review the saved item library.', 'error')
        tile_layout = db.session.get(Product.Layout, 1)
        public_events = loyalty.events() if loyalty else []
        till_events = ledger.events() if ledger else public_events
        day = datetime.now(ZoneInfo('Europe/London')).date().isoformat()
        linked = till_event_selection(till_events, day)
        return render_template('admin_pos.html', **search_context,
            pos_can_create_waiver=save_waiver is not None,
            tile_columns=tile_layout.columns if tile_layout else 2,
            loyalty_events=public_events, loyalty_enabled=bool(loyalty),
            trading_events=till_events, till_event_id=linked['id'],
            event_progress_url=url_for('pos_event_progress') if 'event_progress' in app.extensions else None,
            pos_quick_summary_url=url_for('pos_quick_event_summary') if 'pos_quick_event_summary' in app.view_functions else None,
            event_timers=till_timing(till_events, day), timer_day=day,
            pending_loyalty_reviews=ledger.Refund.query.filter_by(loyalty_review_status='Needs review').order_by(ledger.Refund.id.desc()).limit(50).all() if ledger else [],
            products=Product.query.filter_by(archived_at=None).order_by(Product.tile_position.is_(None), Product.tile_position,
                Product.name, Product.id).all(),
            product_categories=sorted({'General'} | {row.name for row in Product.Category.query.all()} |
                {row[0] for row in db.session.query(Product.category).distinct().all()}, key=str.casefold),
            configured=configured(),card_settings=card_settings(),
            library_open=request.args.get('manage') == '1', sale_token=secrets.token_urlsafe(24),
            sales=sales_page.items, sales_page=sales_page, sale_q=sale_query,
            history_waiver=history_waiver, history_method=history_method, history_event=history_event,
            history_events=history_events, event_names=event_names, history_status=history_status, history_counts=history_counts,
            completed_sale=completed, timed_out_sale=timed_out, recovery=recovery, expired_ready_sale=expired_sale,
            automatic_card_checks=background_verification_enabled())

    def till_timing(events, today):
        lookup = app.extensions.get('event_till_timers')
        return lookup(events, today) if lookup else dict(trading={}, bookings=[])

    @app.get('/admin/pos/product-history')
    @admin_required
    def pos_product_history():
        if access:
            access.require_manager()
        from pos_product_history import product_history
        selected = request.args.get('product', '')
        month = request.args.get('month', '')
        page = max(1, request.args.get('page', 1, type=int))
        recorded_at = func.coalesce(Sale.paid_at, Sale.created_at)
        sales = db.session.query(recorded_at, Sale.items_json).filter(
            Sale.status == 'Paid', ~Sale.booking_extension.has()).order_by(recorded_at.desc(), Sale.id.desc()).yield_per(200)
        report = product_history(Product.query.all(), sales, selected, month, page)
        return render_template('admin_pos_product_history.html', **report, selected=selected, month=month, page=page)

    @app.get('/admin/pos/event-timing')
    @admin_required
    def pos_event_timing():
        events = ledger.events() if ledger else (loyalty.events() if loyalty else [])
        today = datetime.now(ZoneInfo('Europe/London')).date().isoformat()
        return jsonify(day=today, **till_timing(events, today))

    @app.post('/admin/pos/till-event')
    @admin_required
    def pos_till_event():
        check()
        selected=request.form.get('pos_event_id','')
        events=ledger.events() if ledger else (loyalty.events() if loyalty else [])
        if selected and selected not in {str(event.id) for event in events}:
            return jsonify(error='Choose an open event for today.'),400
        session['pos_till_event']=dict(day=datetime.now(ZoneInfo('Europe/London')).date().isoformat(),id=selected,manual=True)
        return jsonify(saved=True)

    @app.post('/admin/pos/library/order')
    @admin_required
    def pos_library_order():
        check()
        if access:
            access.require_manager()
        raw_ids = request.form.getlist('product_id')
        ids = request.form.getlist('product_id', type=int)
        raw_columns = request.form.get('columns')
        if raw_columns is not None and raw_columns not in ('2', '3'):
            return jsonify(error='Choose two or three columns.'), 400
        if len(raw_ids) != len(ids) or len(set(ids)) != len(ids):
            return jsonify(error='The tile order is invalid.'), 400
        products = {product.id: product for product in Product.query.filter_by(archived_at=None)
            .order_by(Product.id).with_for_update().all()}
        if not ids or set(ids) != products.keys():
            db.session.rollback()
            return jsonify(error='The library changed. Reopen the till page before rearranging tiles.'), 409
        for position, identity in enumerate(ids):
            products[identity].tile_position = position
        layout = db.session.get(Product.Layout, 1)
        if raw_columns is not None:
            if layout is None:
                layout = Product.Layout(id=1)
                db.session.add(layout)
            layout.columns = int(raw_columns)
        db.session.commit()
        return jsonify(product_ids=ids, columns=layout.columns if layout else 2)

    @app.post('/admin/pos/library/<int:product_id>/favourite')
    @admin_required
    def pos_library_favourite(product_id):
        check()
        if access:
            access.require_manager()
        enabled = request.form.get('favourite')
        if enabled not in ('yes', 'no'):
            return jsonify(error='Choose whether this product is a favourite.'), 400
        product = Product.query.filter_by(id=product_id, archived_at=None).with_for_update().first_or_404()
        product.shortcut = enabled == 'yes'
        db.session.commit()
        return jsonify(product_id=product.id, favourite=product.shortcut)

    @app.get('/admin/pos/stock')
    @admin_required
    def pos_stock():
        return jsonify({product.id: {'available': product.available_stock, 'low': product.low_stock,
            'variations': product.variation_stock, 'shared': product.stock_quantity, 'archived': product.archived_at is not None}
            for product in Product.query.filter(db.or_(Product.stock_quantity.isnot(None),
                Product.variation_stock_json.isnot(None), Product.archived_at.isnot(None))).all()})

    @app.get('/admin/pos/cash-export')
    @admin_required
    def pos_cash_export():
        if access:
            access.require_manager()
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(['CL Paints reference', 'Paid (UK time)', 'Currency', 'Total', 'Tender', 'Change', 'Refunded'])
        for sale in Sale.query.filter_by(method='Cash', status='Paid').order_by(Sale.id):
            writer.writerow([sale.reference, format_sale_time(sale.paid_at or sale.created_at),
                'GBP', sale.amount, sale.cash_tender, sale.change_due, sale.refunded_total])
        return Response(output.getvalue(), mimetype='text/csv',
            headers={'Content-Disposition': 'attachment; filename="cl-paints-cash-sales.csv"'})

    @app.post('/admin/pos/library/categories')
    @admin_required
    def pos_category_save():
        check()
        if access:
            access.require_manager()
        name = request.form.get('category', '').strip()
        if not name or len(name) > 60:
            flash('Enter a category name of up to 60 characters.', 'error')
        elif name != 'General' and not db.session.get(Product.Category, name):
            db.session.add(Product.Category(name=name))
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
        return redirect(url_for('pos_home', manage=1, _anchor='pos-library'))

    def save_variation_stock(product, stock):
        updated = Product.query.filter_by(id=product.id, variation_stock_json=product.variation_stock_json).update(
            {Product.variation_stock_json: json.dumps(stock) if stock else None}, synchronize_session=False)
        if not updated:
            raise ValueError('Variation stock changed. Check the latest quantities and try again.')
        db.session.expire(product, ['variation_stock_json'])

    def take_stock(items):
        quantities = {}
        for item in items:
            identity = item.get('product_id')
            if identity:
                counts = quantities.setdefault(identity, {})
                variation = item.get('variation', '')
                counts[variation] = counts.get(variation, 0) + item['quantity']
        reserved = {}
        for identity, counts in sorted(quantities.items()):
            product = Product.query.filter_by(id=identity).populate_existing().with_for_update().first()
            if product is None:
                raise ValueError('An item is no longer in the library.')
            stock = product.variation_stock
            allocated = counts.keys() & stock.keys()
            for variation in allocated:
                quantity = counts[variation]
                if stock[variation] < quantity:
                    raise ValueError(f'Insufficient stock for {product.name} · {variation}.')
                stock[variation] -= quantity
                reserved[json.dumps([identity, variation])] = quantity
            quantity = sum(counts[name] for name in counts.keys() - allocated)
            if quantity and product.stock_quantity is not None:
                updated = Product.query.filter(Product.id == identity, Product.stock_quantity >= quantity,
                    Product.variation_stock_json == product.variation_stock_json).update(
                    {Product.stock_quantity: Product.stock_quantity - quantity}, synchronize_session=False)
                if not updated:
                    raise ValueError('Insufficient stock for an item in this basket. Check the library and adjust the quantity.')
                reserved[identity] = quantity
            if allocated:
                save_variation_stock(product, stock)
        return reserved

    def valid_tile_colour(colour):
        return isinstance(colour, str) and len(colour) == 7 and colour[0] == '#' and all(
            digit in '0123456789abcdefABCDEF' for digit in colour[1:])

    @app.post('/admin/pos/library/<int:product_id>/variation-colours')
    @admin_required
    def pos_variation_colours_save(product_id):
        check()
        if access:
            access.require_manager()
        try:
            changes = json.loads(request.form.get('changes', ''))
        except ValueError:
            return jsonify(error='Choose valid variation colours.'), 400
        if not isinstance(changes, dict) or not changes or any(
                colour is not None and not valid_tile_colour(colour) for colour in changes.values()):
            return jsonify(error='Choose valid variation colours.'), 400
        product = Product.query.filter_by(id=product_id, archived_at=None).with_for_update().first_or_404()
        if not changes.keys() <= set(product.variations):
            db.session.rollback()
            return jsonify(error='The variations changed. Reopen the till before saving colours.'), 409
        colours = product.variation_colours
        for variation, colour in changes.items():
            if colour is None:
                colours.pop(variation, None)
            else:
                colours[variation] = colour
        product.variation_colours_json = json.dumps(colours)
        db.session.commit()
        return jsonify(colours=colours)

    def update_library_item(product, fields):
        items, _ = parse_items(json.dumps([dict(name=fields.get('name', ''),
            quantity=1, price=fields.get('price', ''))]))
        product.name = items[0]['name']
        product.price = Decimal(items[0]['price'])
        category = fields.get('category','General').strip() or 'General'
        if len(category)>60: raise ValueError('Use a category of up to 60 characters.')
        product.category = category
        product.shortcut = fields.get('shortcut')=='yes'
        if 'variations' in fields:
            options = list(dict.fromkeys(line.strip() for line in fields['variations'].splitlines() if line.strip()))
            if len(options) > 50 or any(len(option) > 60 or len(product.name) + len(option) + 3 > 120 for option in options):
                raise ValueError('Use up to 50 variations with names that fit the 120-character sale line.')
            product.variations_text = '\n'.join(options)
            colour = fields.get('tile_colour', '')
            if colour and not valid_tile_colour(colour):
                raise ValueError('Choose a valid tile colour.')
            product.tile_colour = colour or None
            colours = json.loads(fields['variation_colours']) if 'variation_colours' in fields else product.variation_colours
            if not isinstance(colours, dict) or any(not valid_tile_colour(value) for value in colours.values()):
                raise ValueError('Choose a valid colour for each variation.')
            product.variation_colours_json = json.dumps({name: colours[name] for name in options if name in colours})
            prices = json.loads(fields['variation_prices']) if 'variation_prices' in fields else product.variation_prices
            if not isinstance(prices, dict) or any(not isinstance(price, str) for price in prices.values()):
                raise ValueError('Enter a valid price for each variation, or leave it blank to use the item price.')
            checked_prices = {}
            for name in options:
                if name in prices:
                    parsed, _ = parse_items(json.dumps([dict(name=name, quantity=1, price=prices[name])]))
                    checked_prices[name] = parsed[0]['price']
            product.variation_prices_json = json.dumps(checked_prices) if checked_prices else None
            current_stock = product.variation_stock
            stock = json.loads(fields['variation_stock']) if 'variation_stock' in fields else current_stock
            if not isinstance(stock, dict) or any(type(value) is not int or not 0 <= value <= 9999999 for value in stock.values()):
                raise ValueError('Variation stock must be a whole number from 0 to 9,999,999.')
            original_stock = json.loads(fields.get('original_variation_stock', '{}'))
            if 'variation_stock' in fields and stock == original_stock:
                stock = current_stock
            stock = {name: stock[name] for name in options if name in stock}
            if stock != current_stock:
                if product.id is None:
                    product.variation_stock_json = json.dumps(stock)
                else:
                    if 'variation_stock' in fields and original_stock != current_stock:
                        raise ValueError('Variation stock changed while the library was open. Reload before editing stock.')
                    save_variation_stock(product, stock)
            for field in ('stock_quantity', 'stock_warning'):
                raw = fields.get(field, '').strip()
                if raw and (not raw.isascii() or not raw.isdecimal() or len(raw) > 7):
                    raise ValueError('Stock values must be whole numbers from 0 to 9,999,999.')
                value = int(raw) if raw else None
                original = fields.get('original_stock_quantity')
                if field != 'stock_quantity' or product.id is None or original is None:
                    setattr(product, field, value)
                elif raw != original:
                    if original and (not original.isascii() or not original.isdecimal() or len(original) > 7):
                        raise ValueError('Reload the library before changing stock.')
                    updated = Product.query.filter_by(id=product.id,
                        stock_quantity=int(original) if original else None).update(
                        {Product.stock_quantity: value}, synchronize_session=False)
                    if not updated:
                        raise ValueError('Stock changed while the library was open. Check the latest quantity and try again.')
                    db.session.expire(product, ['stock_quantity'])
            if product.stock_quantity is None and not stock and product.stock_warning is not None:
                raise ValueError('Enter stock on hand to use a low-stock warning.')
            product.loyalty_reward = fields.get('loyalty_reward') == 'yes'

    @app.post('/admin/pos/library')
    @admin_required
    def pos_library_save():
        check()
        if access:
            access.require_manager()
        product_id = request.form.get('product_id')
        product = Product.query.filter_by(id=product_id, archived_at=None).with_for_update().first_or_404() if product_id else Product()
        try:
            update_library_item(product, request.form)
            db.session.add(product)
            db.session.commit()
            flash('Library item saved.', 'success')
        except ValueError as error:
            db.session.rollback()
            flash(str(error), 'error')
        return redirect(url_for('pos_home', manage=1, _anchor='pos-library'))

    @app.post('/admin/pos/library/batch')
    @admin_required
    def pos_library_batch():
        check()
        if access:
            access.require_manager()
        try:
            edits = json.loads(request.form.get('edits', ''))
            if not isinstance(edits, list) or not edits:
                raise ValueError()
            updates = {}
            for fields in edits:
                if not isinstance(fields, dict) or not all(isinstance(value, str) for value in fields.values()):
                    raise ValueError()
                identity = int(fields.get('product_id', ''))
                if identity < 1 or identity > 2147483647 or identity in updates:
                    raise ValueError()
                updates[identity] = fields
        except ValueError:
            return jsonify(error='The item changes are invalid.'), 400

        products = Product.query.filter(Product.id.in_(updates), Product.archived_at.is_(None)).order_by(Product.id).with_for_update().all()
        if len(products) != len(updates):
            db.session.rollback()
            return jsonify(error='An edited item has been removed. Discard its changes before saving.'), 409
        for product in products:
            name = product.name
            try:
                update_library_item(product, updates[product.id])
            except ValueError as error:
                db.session.rollback()
                return jsonify(error=f'{name}: {error}'), 400
        db.session.commit()
        flash(f"Changes saved to {len(products)} {'item' if len(products) == 1 else 'items'}.", 'success')
        return jsonify(location=url_for('pos_home', manage=1, _anchor='pos-library'))

    @app.post('/admin/pos/library/<int:product_id>/delete')
    @admin_required
    def pos_library_delete(product_id):
        check()
        if access: access.require_manager()
        product = Product.query.filter_by(id=product_id).with_for_update().first_or_404()
        if product.archived_at is None:
            product.archived_at = datetime.utcnow()
        db.session.commit()
        flash('Item archived. You can find it in Product history.', 'success')
        return redirect(url_for('pos_home', manage=1, _anchor='pos-library'))

    @app.post('/admin/pos/sales')
    @admin_required
    def pos_create_sale():
        check()
        token = request.form.get('sale_token', '')
        if not 20 <= len(token) <= 50 or not all(c.isalnum() or c in '-_' for c in token):
            abort(400)
        if token.startswith('retry-'):
            source = recovery_source(token)
            if not source or not recoverable_sale(source):
                abort(409, 'This recovery no longer has a confirmed unpaid source. Check the sale history.')
            if not recovery_permitted(source):
                abort(403)
        reference = 'POS-' + token
        existing = Sale.query.filter_by(reference=reference).first()
        if existing:
            send_receipt(existing)
            return sale_destination(existing)
        try:
            items, total = parse_items(request.form.get('items', ''))
            sale_form = request.form.copy()
            if 'pos_event_id' in request.form:
                selected = request.form.get('pos_event_id', '')
                sale_form['trading_event_id'] = selected
                eligible_ids = {str(event.id) for event in loyalty.events()} if loyalty else set()
                sale_form['loyalty_event_id'] = selected if selected in eligible_ids else ''
            original_total = total
            reward_index = None
            painting_quantity = 0
            product_ids = {item['product_id'] for item in items if 'product_id' in item}
            products = {product.id: product for product in Product.query.filter(
                Product.id.in_(product_ids), Product.archived_at.is_(None)).order_by(Product.id).with_for_update()}
            for index, item in enumerate(items):
                if 'product_id' not in item:
                    raise ValueError('Remove the custom item and add a saved item from the till tiles.')
                product = products.get(item['product_id'])
                if not product:
                    raise ValueError('A basket item was removed from the library. Remove it from the basket to continue.')
                variation = item.get('variation')
                if (product.variations or variation) and variation not in product.variations:
                    raise ValueError('Choose a saved variation for this item.')
                expected_name = f'{product.name} · {variation}' if variation else product.name
                if Decimal(item['price']) != product.price_for(variation) or item['name'] != expected_name:
                    raise ValueError('A basket item differs from its saved details. Remove it and add it again from the library.')
                if product.painting_item:
                    painting_quantity += item['quantity']
                if product.loyalty_reward and reward_index is None:
                    reward_index = index
            method = request.form.get('method')
            if method not in ('Cash', 'Card', 'Loyalty'):
                raise ValueError('Choose cash or card.')
            receipt_email = None
            if request.form.get('receipt_requested') == '1':
                try:
                    receipt_email = validate_email(request.form.get('receipt_email', '').strip(), check_deliverability=False).normalized
                except EmailNotValidError:
                    raise ValueError('Enter a valid customer email address for the requested receipt.')
            waiver_id = request.form.get('waiver_id', '')
            waiver = db.session.get(Waiver, int(waiver_id)) if waiver_id else None
            if waiver_id and not valid_signed_waiver(waiver):
                raise ValueError('Select a current, valid waiver or clear the selection.')
            participant_id = request.form.get('participant_id', '')
            participant = db.session.get(Participant, int(participant_id)) if participant_id else None
            allowed_people = loyalty.people(waiver) if loyalty and waiver else (list(waiver.participants) if waiver else [])
            if participant_id and (not participant or participant.id not in {person.id for person in allowed_people}):
                raise ValueError('Choose a participant belonging to the linked waiver.')
            if painting_quantity and waiver and not any(paint_age_eligible(person) for person in allowed_people):
                raise ValueError('This waiver has no participants eligible for face painting. Minimum age is 3.')
            selected_ids = {int(value) for value in request.form.getlist('painted_participant_id')}
            if not selected_ids.issubset({person.id for person in allowed_people}):
                raise ValueError('Choose painted participants belonging to the linked waiver.')
            if painting_quantity and participant and not paint_age_eligible(participant):
                raise ValueError('Participant is not eligible for face painting: minimum age 3. Use a current accurate waiver.')
            if painting_quantity and any(person.id in selected_ids and not paint_age_eligible(person) for person in allowed_people):
                raise ValueError('A selected participant is under 3 or age is not verified. Do not paint.')
            event_id, loyalty_ids = loyalty.prepare(waiver, sale_form) if loyalty else (None, [])
            trading_id, booking_id, event_index = ledger.prepare(sale_form) if ledger else (None, None, None)
            # Gate only a public event's face-painting sale, not private/prepaid
            # event counts, non-paint merchandise or unallocated daily sales.
            trading_event = db.session.get(ledger.Event, trading_id) if ledger and trading_id else None
            public_event = app.extensions.get('kiosk_public_event')
            public_painting = bool(painting_quantity and trading_event and public_event and public_event(trading_event))
            if public_painting:
                if not valid_signed_waiver(waiver):
                    raise ValueError('Link a current, valid waiver before taking payment for face painting.')
                if not selected_ids:
                    # Existing till flows allow people selected for loyalty or
                    # a single selected participant to identify the painted guests.
                    selected_ids = set(loyalty_ids)
                    if not selected_ids and painting_quantity == 1 and participant:
                        selected_ids = {participant.id}
                if len(selected_ids) != painting_quantity:
                    raise ValueError(f'Choose {painting_quantity} participant(s) being painted on the linked waiver before taking payment. Selected: {len(selected_ids)}.')
                if any(person.id in selected_ids and not paint_age_eligible(person) for person in allowed_people):
                    raise ValueError('A selected participant is under 3 or age is not verified. Do not paint.')
                if not set(loyalty_ids) <= selected_ids:
                    raise ValueError('Only selected painted participants may receive loyalty points for this sale.')
            selected_people = [dict(id=person.id, name=f'{person.first_name} {person.last_name}')
                               for person in allowed_people if person.id in selected_ids]
            reward_person = None
            if loyalty and reward_index is not None and participant and loyalty.balances([participant]).get(participant.id) == 3:
                if not paint_age_eligible(participant):
                    raise ValueError('This participant is not eligible for a free face paint. Minimum age is 3.')
                if public_painting and participant.id not in selected_ids:
                    raise ValueError('The free face-paint recipient must be one of the painted participants.')
                reward_person = participant
                line = items[reward_index]
                total -= Decimal(line['price'])
                reward_line = dict(line, quantity=1, price='0.00', reward_participant_id=participant.id)
                if line['quantity'] == 1:
                    items[reward_index] = reward_line
                else:
                    line['quantity'] -= 1
                    items.insert(reward_index, reward_line)
                loyalty_ids = [identity for identity in loyalty_ids if identity != participant.id]
                if event_id is None:
                    selected_event = sale_form.get('loyalty_event_id', type=int)
                    if selected_event in {event.id for event in loyalty.events()}:
                        event_id = selected_event
            expected_discount = request.form.get('reward_discount')
            if expected_discount is not None and expected_discount != str(int((original_total - total) * 100)):
                raise ValueError('The loyalty discount changed. Link the waiver again and check the total before payment.')
            if total == 0 and reward_person:
                method = 'Loyalty'
            elif method == 'Loyalty':
                raise ValueError('Choose a payment method for the remaining balance.')
            if method == 'Card':
                if not configured():
                    raise ValueError('SumUp reader payments need configuration before use.')
                if total < Decimal('1.00'):
                    raise ValueError('Card payments start at £1.00.')
            tender = parse_tender(request.form.get('cash_tender', ''), total) if method == 'Cash' else None
            if method != 'Card':
                take_stock(items)
            customer_label = f'{waiver.waiver_reference} — {waiver.responsible_first_name} {waiver.responsible_last_name}' if waiver else None
            customer_search = '\n'.join([customer_label, waiver.responsible_email or ''] +
                [f'{person.first_name} {person.last_name}' for person in allowed_people]) if waiver else None
            sale = Sale(reference=reference, items_json=json.dumps(items), amount=total,
                cash_tender=tender, participant_id=participant.id if participant else None,
                selected_participants_json=json.dumps(selected_people),
                receipt_email=receipt_email, receipt_status='Requested' if receipt_email else None,
                loyalty_event_id=event_id, loyalty_participants_json=json.dumps(loyalty_ids),
                trading_event_id=trading_id, booking_id=booking_id, event_index=event_index,
                staff_id=session.get('pos_staff_id'), staff_name=access.actor() if access else app.config.get('ADMIN_EMAIL') or 'Portal administrator',
                participant_name=f'{participant.first_name} {participant.last_name}' if participant else None,
                customer_label=customer_label, customer_search=customer_search,
                waiver_id=waiver.id if waiver else None, method=method,
                status='Ready' if method == 'Card' else 'Paid',
                merchant=os.getenv('SUMUP_MERCHANT_CODE', '') if method == 'Card' else '',
                paid_at=None if method == 'Card' else datetime.utcnow())
            db.session.add(sale)
            db.session.flush()
            if loyalty:
                if reward_person and method != 'Card':
                    loyalty.claim_reward(sale, reward_person.id)
                loyalty.award(sale)
            db.session.commit()
            if 'pos_event_id' in request.form:
                session['pos_till_event']=dict(day=datetime.now(ZoneInfo('Europe/London')).date().isoformat(),id=request.form['pos_event_id'],manual=True)
        except IntegrityError:
            db.session.rollback()
            existing = Sale.query.filter_by(reference=reference).first()
            if not existing:
                flash('Stock or loyalty changed. Review the basket and try again.', 'error')
                return redirect(url_for('pos_home'))
            send_receipt(existing)
            return sale_destination(existing)
        except ValueError as error:
            db.session.rollback()
            flash(str(error), 'error')
            return redirect(url_for('pos_home'))
        send_receipt(sale)
        return sale_destination(sale)

    @app.post('/admin/pos/sales/<int:sale_id>/receipt/retry')
    @admin_required
    def pos_retry_receipt(sale_id):
        check()
        sale = db.get_or_404(Sale, sale_id)
        if sale.status != 'Paid' or not sale.receipt_email or sale.receipt_status not in ('Failed', 'Requested'):
            abort(409)
        send_receipt(sale, retry=True)
        return sale_destination(sale)

    @app.get('/admin/pos/sales/<int:sale_id>')
    @admin_required
    def pos_sale(sale_id):
        sale = db.get_or_404(Sale, sale_id)
        session.setdefault('client_csrf', secrets.token_urlsafe(32))
        if sale.method == 'Card' and sale.status == 'Paid' and request.args.get('reader_return') == '1':
            return redirect(url_for('pos_sale', sale_id=sale.id, confirmed=1))
        time_left = payment_time_left(sale)
        if time_left == 0 and sale.status == 'Ready' and request.args.get('review') != '1':
            session['pos_expired_ready_sale'] = sale.id
            return redirect(url_for('pos_home'))
        from pos_finances import refund_lines
        event_model = ledger.Event if ledger else loyalty.Event if loyalty else None
        sale_event = db.session.get(event_model, sale.trading_event_id) if event_model is not None and sale.trading_event_id else None
        return render_template('pos_sale.html', sale=sale, items=json.loads(sale.items_json),
            sale_event=sale_event, payment_time_left=None if request.args.get('review') == '1' else time_left,
            recovery_allowed=recovery_permitted(sale) and recoverable_sale(sale, allow_expired=True),
            expired_ready=time_left == 0 and sale.status == 'Ready',
            recovered_source=recovery_source(sale.reference[4:]) if sale.reference.startswith('POS-retry-') else None,
            refund_items=refund_lines(sale), refund_token=secrets.token_urlsafe(24),
            refund_blocked=any(row.status in ('Processing','Awaiting verification') for row in sale.refunds),
            waiver=db.session.get(Waiver, sale.waiver_id) if sale.waiver_id else None, payment_uri=None)

    @app.post('/admin/pos/sales/<int:sale_id>/start')
    @admin_required
    def pos_start_payment(sale_id):
        check()
        sale = db.get_or_404(Sale, sale_id)
        if not configured() or sale.merchant != os.getenv('SUMUP_MERCHANT_CODE'):
            abort(409)
        if sale.status == 'Ready' and sale.amount < Decimal('1.00'):
            flash('Card payments start at £1.00.', 'error')
            return redirect(url_for('pos_home'))
        if sale.status == 'Ready' and sale.booking_extension:
            try:
                app.extensions['booking_extensions'].check_start(sale)
            except ValueError as error:
                db.session.rollback()
                flash(str(error), 'error')
                return redirect(url_for('pos_booking_extra_time', booking_day=f'{sale.booking_id}:{sale.event_index}'))
        # A lost response must never silently create a second card charge.
        cutoff = datetime.utcnow() - timedelta(seconds=30)
        changed = Sale.query.filter_by(id=sale.id, method='Card', status='Ready').filter(
            Sale.created_at > cutoff).update({'status': 'Awaiting verification',
                'next_verification_at': datetime.utcnow() + timedelta(seconds=15)})
        if changed:
            try:
                items = json.loads(sale.items_json)
                # Recheck a still-unstarted public face-painting checkout before
                # opening the reader. Already-started payments must be reconciled,
                # never blocked from verification by a later consent change.
                catalog = {product.id: product for product in Product.query.filter(
                    Product.id.in_([item.get('product_id') for item in items if item.get('product_id')]))}
                quantity = sum(item['quantity'] for item in items
                               if item.get('product_id') in catalog and catalog[item['product_id']].painting_item)
                if ledger and sale.trading_event_id and app.extensions.get('kiosk_public_event'):
                    trading = db.session.get(ledger.Event, sale.trading_event_id)
                    if trading and app.extensions['kiosk_public_event'](trading):
                        if quantity:
                            current = db.session.get(Waiver, sale.waiver_id) if sale.waiver_id else None
                            ids = {row['id'] for row in sale.selected_participants}
                            permitted = {person.id for person in (loyalty.people(current) if loyalty and current else
                                          list(current.participants) if current else []) if paint_age_eligible(person)}
                            if not valid_signed_waiver(current) or len(ids) != quantity or not ids <= permitted:
                                raise ValueError('The linked waiver or selected participants changed. Review the checkout before taking payment.')
                if quantity and sale.waiver_id:
                    current = db.session.get(Waiver, sale.waiver_id)
                    selected = {row['id'] for row in sale.selected_participants}
                    if sale.participant_id: selected.add(sale.participant_id)
                    allowed_age_ids = {person.id for person in (loyalty.people(current) if loyalty and current else
                        list(current.participants) if current else []) if paint_age_eligible(person)}
                    if not allowed_age_ids or not selected <= allowed_age_ids:
                        raise ValueError('A selected participant is under 3 or age is not verified. Review the checkout before taking payment.')
                sale.reserved_stock_json = json.dumps(take_stock(items))
                for item in items:
                    if loyalty and item.get('reward_participant_id'):
                        waiver = db.session.get(Waiver, sale.waiver_id)
                        if not valid_signed_waiver(waiver) or item['reward_participant_id'] not in {p.id for p in loyalty.people(waiver) if paint_age_eligible(p)}:
                            raise ValueError('The participant needs a current linked waiver to redeem their reward.')
                        loyalty.claim_reward(sale, item['reward_participant_id'])
                db.session.commit()
            except (ValueError, IntegrityError) as error:
                db.session.rollback()
                flash(str(error) if isinstance(error, ValueError) else 'Stock or loyalty changed. Review the basket and try again.', 'error')
                return redirect(url_for('pos_home'))
        else:
            db.session.rollback()
            if sale.status == 'Ready' and payment_time_left(sale) == 0:
                session['pos_expired_ready_sale'] = sale.id
                return redirect(url_for('pos_home'))
            flash('Check the existing payment with SumUp before taking another payment.', 'error')
            return redirect(url_for('pos_sale', sale_id=sale.id))
        uri = 'sumupmerchant://pay/1.0?' + urlencode({
            'affiliate-key': os.environ['SUMUP_POS_AFFILIATE_KEY'],
            'app-id': os.getenv('SUMUP_POS_APP_ID', 'com.clpaints.pos.preview'),
            'total': str(sale.amount), 'currency': 'GBP', 'title': 'CL Paints ' + sale.reference,
            'merchant-code': sale.merchant,
            'foreign-tx-id': sale.reference, 'callback': 'clpaintspos://sumup-callback', 'skip-screen-success': 'true'})
        return render_template('pos_sale.html', sale=sale, items=json.loads(sale.items_json),
            payment_time_left=payment_time_left(sale),
            waiver=db.session.get(Waiver, sale.waiver_id) if sale.waiver_id else None, payment_uri=uri)

    @app.post('/admin/pos/sales/<int:sale_id>/verify')
    @admin_required
    def pos_verify_payment(sale_id):
        check()
        sale = db.get_or_404(Sale, sale_id)
        automatic = request.accept_mimetypes.best == 'application/json'
        def result():
            confirmed = 1 if sale.status == 'Paid' and request.args.get('review') != '1' else None
            if automatic:
                return jsonify(status=sale.status, next_url=url_for('pos_sale', sale_id=sale.id, confirmed=confirmed) if sale.status == 'Paid' else None)
            return redirect(url_for('pos_sale', sale_id=sale.id, confirmed=confirmed))
        if sale.method != 'Card' or sale.status == 'Ready':
            abort(409)
        if sale.status in UNVERIFIED_CARD_STATES:
            try:
                hint = request.form.get('transaction_code', '')
                if verify_card_sale(sale, hint if re.fullmatch(r'[A-Za-z0-9_-]{1,100}', hint) else None):
                    if sale.status in ('Failed', 'Cancelled'):
                        flash('SumUp confirmed that payment was cancelled.' if sale.status == 'Cancelled' else 'SumUp confirmed that payment failed.', 'error')
                        return result()
                    flash('Card payment verified with SumUp.', 'success')
            except (ValueError, InvalidOperation, IntegrityError) as error:
                db.session.rollback()
                if not automatic:
                    flash(str(error) if not isinstance(error, IntegrityError) else 'Transaction already belongs to another sale.', 'error')
        send_receipt(sale)
        return result()

    @app.post('/admin/pos/sales/<int:sale_id>/cancel-order')
    @admin_required
    def pos_cancel_order(sale_id):
        check()
        if access:
            access.require_manager()
        if request.form.get('confirm_order_cancelled') != 'yes':
            abort(400, 'Confirm that the customer cancelled this order.')
        sale = db.get_or_404(Sale, sale_id)
        if sale.method != 'Card' or sale.status not in ('Ready', 'Awaiting verification', 'Cancellation review'):
            abort(409, 'Only an unpaid or unverified card order can be marked cancelled.')
        if sale.status == 'Cancellation review':
            return redirect(url_for('pos_sale', sale_id=sale.id, review=1))

        # Always check the processor before recording the cancellation of a started
        # checkout. Absence of a transaction (or a network failure) is not proof of
        # nonpayment; a late successful charge must still be settled normally.
        if sale.status == 'Awaiting verification':
            try:
                verify_card_sale(sale)
            except (ValueError, InvalidOperation, IntegrityError):
                db.session.rollback()
            db.session.refresh(sale)
            if sale.status == 'Paid':
                send_receipt(sale)
                flash('SumUp confirmed payment. This order cannot be cancelled as unpaid; use the refund process if needed.', 'error')
                return redirect(url_for('pos_sale', sale_id=sale.id, review=1))
            if sale.status in ('Cancelled', 'Failed'):
                Sale.query.filter(Sale.id == sale.id, Sale.status.in_(('Cancelled', 'Failed')),
                    Sale.order_cancelled_at.is_(None)).update({
                        'order_cancelled_at': datetime.utcnow(),
                        'order_cancelled_by': access.actor() if access else 'Portal administrator',
                    })
                db.session.commit()
                flash('SumUp confirmed that this payment did not succeed. The order is in History.', 'success')
                return redirect(url_for('pos_sale', sale_id=sale.id, review=1))

        current = sale.status
        changes = {
            'status': 'Cancelled' if current == 'Ready' else 'Cancellation review',
            'order_cancelled_at': datetime.utcnow(),
            'order_cancelled_by': access.actor() if access else 'Portal administrator',
        }
        if current == 'Ready':
            changes['next_verification_at'] = None
        # Compare-and-set prevents a concurrent start or verification being lost.
        changed = Sale.query.filter_by(id=sale.id, method='Card', status=current).filter(
            Sale.status.in_(('Ready', 'Awaiting verification'))).update(changes)
        if not changed:
            db.session.rollback()
            flash('The payment status changed. Please review the sale before taking another payment.', 'error')
            return redirect(url_for('pos_sale', sale_id=sale.id, review=1))
        if current == 'Ready':
            extensions = app.extensions.get('booking_extensions')
            if extensions:
                extensions.settle(sale)
        db.session.commit()
        flash('Order cancelled and saved in History.' if current == 'Ready' else
              'Order cancellation recorded in History. SumUp payment checks will continue until the outcome is confirmed.')
        return redirect(url_for('pos_sale', sale_id=sale.id, review=1))

    def background_verification_enabled():
        return bool(os.getenv('SUMUP_API_KEY')) and os.getenv(
            'POS_BACKGROUND_VERIFICATION', 'true').lower() not in ('false', '0')

    def pending_reader_payments():
        return Sale.query.filter(Sale.method == 'Card', Sale.status.in_(UNVERIFIED_CARD_STATES), Sale.merchant != '')

    @app.post('/admin/pos/check-pending-cards')
    @admin_required
    def pos_check_pending_cards():
        check()
        if background_verification_enabled():
            pending = pending_reader_payments()
            # Leave time for any lookup already claimed by a worker to finish.
            retry_by = datetime.utcnow() + timedelta(seconds=15)
            pending.filter(Sale.next_verification_at > retry_by).update(
                {'next_verification_at': retry_by}, synchronize_session=False)
            db.session.commit()
            flash('SumUp checks are queued for all pending card payments. Refresh to see the latest results.')
        else:
            flash('Automatic SumUp checks are unavailable. Open a pending sale to check it individually.')
        return redirect(url_for('pos_home', history_status='pending', _anchor='pos-history'))

    def verify_pending_cards():
        if not os.getenv('SUMUP_API_KEY'):
            return None
        report = dict(checked=0, recorded=0, errors=[])
        now = datetime.utcnow()
        pending = pending_reader_payments()
        due = pending.filter(or_(Sale.next_verification_at.is_(None), Sale.next_verification_at <= now))
        batch = due.order_by(func.coalesce(Sale.next_verification_at, Sale.created_at), Sale.id).with_entities(Sale.id, Sale.created_at).limit(5).all()
        for sale_id, created_at in batch:
            age = now - created_at
            if age < timedelta(minutes=10):
                delay = timedelta(seconds=30)
            elif age < timedelta(days=1):
                delay = timedelta(minutes=5)
            else:
                delay = timedelta(hours=1)
            # Commit the retry time before the provider call so restarts and other workers can resume safely.
            claimed = due.filter(Sale.id == sale_id).update(
                {'next_verification_at': datetime.utcnow() + delay}, synchronize_session=False)
            db.session.commit()
            if not claimed:
                continue
            sale = db.session.get(Sale, sale_id)
            if sale.status not in UNVERIFIED_CARD_STATES:
                continue
            report['checked'] += 1
            try:
                if verify_card_sale(sale) and sale.status == 'Paid':
                    report['recorded'] += 1
                    send_receipt(sale)
            except (ValueError, InvalidOperation):
                db.session.rollback()
                report['errors'].append(f'Till sale #{sale_id}')
            except IntegrityError:
                db.session.rollback()
                report['errors'].append(f'Till sale #{sale_id}')
                app.logger.warning('SumUp transaction could not be posted to POS sale %s', sale_id)
        return report

    app.extensions['pos_verify_pending_cards'] = verify_pending_cards
    worker_lock = Lock()
    worker_started = False
    worker_stop = Event()
    app.extensions['pos_verification_stop'] = worker_stop

    def verification_worker():
        while not worker_stop.is_set():
            try:
                with app.app_context():
                    verify_pending_cards()
            except Exception:
                app.logger.exception('POS card verification pass failed')
            if worker_stop.wait(10):
                return

    @app.before_request
    def start_pos_verification_worker():
        nonlocal worker_started
        if (worker_started or app.testing or not background_verification_enabled()
                or db.engine.url.database in (None, '', ':memory:')):
            return
        with worker_lock:
            if not worker_started:
                Thread(target=verification_worker, name='pos-card-verification', daemon=True).start()
                worker_started = True
