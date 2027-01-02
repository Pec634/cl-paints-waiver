"""Booking checkouts verified through SumUp before ledger posting."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
import os
import secrets
from urllib.request import Request, urlopen
from urllib.parse import quote, urlsplit
from urllib.error import URLError
from zoneinfo import ZoneInfo
from flask import abort, flash, jsonify, make_response, redirect, render_template, request, send_file, session, url_for
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sumup_invoices import validate_link
from sumup_receipts import attach_receipt
from payment_workflow import AWAITING_PAYMENT, payments_allowed

CLOSED_CHECKOUT_STATUSES = ('FAILED', 'EXPIRED')

def checkout_identity(data, *, hex_only=True):
    identity = data.get('id', '') if isinstance(data, dict) else ''
    if (not isinstance(identity, str) or not identity or len(identity) > 100
            or (hex_only and any(char not in '0123456789abcdefABCDEF-' for char in identity))):
        raise ValueError('SumUp did not return a valid checkout identity.')
    return identity


def payment_date(data, *, fallback=True):
    london = ZoneInfo('Europe/London')
    transactions = data.get('transactions')
    if isinstance(transactions, list):
        successful = [
            item for item in transactions
            if isinstance(item, dict) and item.get('status') == 'SUCCESSFUL'
            and (not data.get('transaction_id') or item.get('id') == data['transaction_id'])
        ]
        if len(successful) == 1 and isinstance(successful[0].get('timestamp'), str):
            try:
                paid_at = datetime.fromisoformat(successful[0]['timestamp'].replace('Z', '+00:00'))
                if paid_at.tzinfo is not None:
                    return paid_at.astimezone(london).date()
            except (ValueError, OverflowError):
                pass
    return datetime.now(london).date() if fallback else None


def validate_checkout_response(data, *, provider_id, reference, merchant, amount, mismatch, hex_only=True):
    try:
        identity = checkout_identity(data, hex_only=hex_only)
        valid = ((not provider_id or provider_id == identity) and data.get('checkout_reference') == reference
                 and data.get('merchant_code') == merchant and data.get('currency') == 'GBP'
                 and Decimal(str(data.get('amount'))) == amount)
    except (InvalidOperation, ValueError):
        valid = False
    if not valid:
        raise ValueError(mismatch)
    return data


def verified_checkout(request_provider, *, provider_id, reference, merchant, amount, unresolved, mismatch,
                      fetch_matched=False, hex_only=True):
    """Retrieve a single checkout and validate its identity and monetary details."""
    if provider_id:
        data = request_provider('checkouts/' + quote(provider_id, safe=''))
    else:
        candidates = request_provider('checkouts?checkout_reference=' + quote(reference, safe=''))
        if not isinstance(candidates, list) or len(candidates) != 1:
            raise ValueError(unresolved)
        data = candidates[0]
        if fetch_matched:
            provider_id = checkout_identity(data, hex_only=hex_only)
            hosted_url = data.get('hosted_checkout_url')
            data = request_provider('checkouts/' + quote(provider_id, safe=''))
            if isinstance(data, dict) and hosted_url and not data.get('hosted_checkout_url'):
                data = dict(data, hosted_checkout_url=hosted_url)
    return validate_checkout_response(data, provider_id=provider_id, reference=reference,
        merchant=merchant, amount=amount, mismatch=mismatch, hex_only=hex_only)


def define_model(db):
    class SumupCheckout(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        booking_id=db.Column(db.Integer,db.ForeignKey('booking.id'),nullable=False,index=True)
        token=db.Column(db.String(64),nullable=False,unique=True)
        provider_id=db.Column(db.String(100),unique=True)
        reference=db.Column(db.String(64),nullable=False,unique=True)
        amount=db.Column(db.Numeric(10,2),nullable=False)
        purpose=db.Column(db.String(20),nullable=False)
        merchant=db.Column(db.String(100),nullable=False)
        payment_url=db.Column(db.String(1000))
        recorded=db.Column(db.Boolean,nullable=False,default=False)
        provider_status = db.Column(db.String(20))
        checked_at = db.Column(db.DateTime)
        created_at=db.Column(db.DateTime,nullable=False,default=datetime.utcnow)
    return SumupCheckout


def ensure_schema(db):
    with db.engine.begin() as connection:
        existing = {column['name'] for column in inspect(connection).get_columns('sumup_checkout')}
        if 'provider_status' not in existing:
            connection.exec_driver_sql('ALTER TABLE sumup_checkout ADD COLUMN provider_status VARCHAR(20)')
        if 'checked_at' not in existing:
            connection.exec_driver_sql('ALTER TABLE sumup_checkout ADD COLUMN checked_at TIMESTAMP')


def unresolved_booking_checkouts(db, Checkout, booking_id=None):
    latest_ids = db.session.query(db.func.max(Checkout.id))
    if booking_id is not None:
        latest_ids = latest_ids.filter(Checkout.booking_id == booking_id)
    latest_ids = latest_ids.group_by(Checkout.booking_id, Checkout.purpose)
    return Checkout.query.filter(Checkout.id.in_(latest_ids), Checkout.recorded.is_(False),
        db.or_(Checkout.provider_status.is_(None), Checkout.provider_status.not_in(CLOSED_CHECKOUT_STATUSES)))


def provider_request(path,payload=None,method=None):
    key=os.getenv('SUMUP_API_KEY','')
    if not key:raise ValueError('SumUp online payments have not been configured.')
    req=Request('https://api.sumup.com/v0.1/'+path,data=json.dumps(payload).encode() if payload is not None else None,
        headers={'Authorization':'Bearer '+key,'Content-Type':'application/json','Accept':'application/json'},method=method or ('POST' if payload is not None else 'GET'))
    try:
        with urlopen(req,timeout=10) as response:
            data=json.loads(response.read(100001))
            if not isinstance(data,(dict,list)):raise ValueError()
            return data
    except (URLError,TimeoutError,ValueError):
        raise ValueError('SumUp could not be reached or returned an invalid response. Please try again.')


def register(app,db,Checkout,Booking,Entry,current_client,admin_required,settings):
    app.extensions['booking_has_open_checkout'] = lambda booking_id: (
        unresolved_booking_checkouts(db, Checkout, booking_id).first() is not None
    )
    def configured():return bool(os.getenv('SUMUP_API_KEY') and os.getenv('SUMUP_MERCHANT_CODE'))
    def check():
        if not session.get('client_csrf') or not secrets.compare_digest(session['client_csrf'],request.form.get('csrf_token','')):abort(400)
    def booking_owner(booking):
        account = current_client()
        if account and booking and account.email.casefold() == booking.email.casefold():
            return account

    def widget_page(booking, checkout, account, *, payment_approved=False):
        response = make_response(render_template('client/booking_checkout.html', booking=booking, checkout=checkout,
            client_account=account, client_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)),
            payment_approved=payment_approved,
            payment=None if payment_approved else app.extensions['payment_summary'](booking)))
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    def checkout_data(row):
        data = verified_checkout(provider_request, provider_id=row.provider_id, reference=row.reference,
            merchant=row.merchant, amount=row.amount, fetch_matched=True,
            unresolved='Checkout creation is still unresolved. Check SumUp before retrying.',
            mismatch='Payment details did not match this booking. Contact CL Paints to investigate.')
        if not row.provider_id:
            row.provider_id = data['id']
            if data.get('hosted_checkout_url'):
                row.payment_url = validate_link(data['hosted_checkout_url'])
        return data

    def note_check(row, data):
        status = data.get('status')
        row.provider_status = status if status in ('PAID', 'PENDING', *CLOSED_CHECKOUT_STATUSES) else 'UNKNOWN'
        row.checked_at = datetime.now(timezone.utc).replace(tzinfo=None)

    def save_checkout_receipt(row, data):
        transaction_id = data.get('transaction_id')
        transaction_code = data.get('transaction_code')
        transactions = data.get('transactions')
        if isinstance(transactions, list):
            successful = [item for item in transactions
                          if isinstance(item, dict) and item.get('status') == 'SUCCESSFUL'
                          and (not transaction_id or item.get('id') == transaction_id)]
            if len(successful) == 1:
                transaction_id = transaction_id or successful[0].get('id')
                transaction_code = successful[0].get('transaction_code') or transaction_code
        token = 'sumup-' + row.token
        for identity in dict.fromkeys(value for value in (transaction_code, transaction_id) if isinstance(value, str) and value):
            if attach_receipt(app, db, Entry, token, row.merchant, identity):
                return True
        return False

    def record_payment(row, data):
        note_check(row, data)
        if data.get('status') != 'PAID':
            return False
        token = 'sumup-' + row.token
        claimed = Checkout.query.filter_by(id=row.id, recorded=False).update({'recorded': True}, synchronize_session=False)
        if claimed:
            db.session.add(Entry(booking_id=row.booking_id, token=token, amount=row.amount, kind='payment',
                method='SumUp', note=f'Verified online {row.purpose} checkout {row.reference}',
                paid_date=payment_date(data)))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if not Entry.query.filter_by(token=token).first():
                raise
        if claimed:
            save_checkout_receipt(row, data)
        return True

    def verify(row):
        if row.recorded:
            return True
        if record_payment(row, checkout_data(row)):
            return True
        db.session.commit()
        return False

    def payment_amounts(booking):
        summary = app.extensions['payment_summary'](booking)
        deposit = min(summary['outstanding'], max(Decimal(0), summary['deposit'] - summary['paid']))
        balance = Decimal(0) if booking.status == AWAITING_PAYMENT and deposit > 0 else summary['outstanding']
        return {'Deposit': deposit, 'Balance': balance}

    def shareable_checkout(checkout, amounts, allowed):
        return (allowed and checkout.payment_url and not checkout.recorded
                and checkout.provider_status not in CLOSED_CHECKOUT_STATUSES
                and checkout.amount > 0 and amounts.get(checkout.purpose) == checkout.amount)

    def create(booking, purpose, *, client_payment=False):
        if not configured():raise ValueError('Online payments have not been enabled yet. Please contact CL Paints to arrange payment.')
        app.extensions['lock_booking_slots'](booking.id)
        db.session.refresh(booking, with_for_update={'key_share': True})
        if not payments_allowed(booking):raise ValueError('CL Paints must review this booking and mark it Awaiting Payment before online payment is available.')
        if booking.status == AWAITING_PAYMENT and app.extensions['booking_confirmation_time_blocked'](booking):
            raise ValueError('This date and time is no longer available or is reserved during another payment. Contact CL Paints before paying.')
        widget = client_payment and booking.status == AWAITING_PAYMENT
        amount = payment_amounts(booking)[purpose]
        if amount <= 0:
            raise ValueError('This payment option is unavailable. Use the amount shown on the booking.')
        # Changing the amount must check both purposes. A replacement within
        # either purpose was only created after the previous checkout closed.
        active = []
        for attempt in unresolved_booking_checkouts(db, Checkout, booking.id):
            data = checkout_data(attempt)
            if record_payment(attempt, data):
                raise ValueError('A payment was verified and recorded. Refresh the booking before paying again.')
            if data.get('status') not in CLOSED_CHECKOUT_STATUSES:
                active.append(attempt)
        if active:
            old = active[0]
            if len(active) != 1 or old.purpose != purpose or old.amount != amount:
                raise ValueError('An earlier SumUp checkout is still open. Complete that payment or wait for it to expire before changing the amount.')
            if not old.payment_url and not widget:
                raise ValueError('A client checkout is still open. Wait for it to expire before creating a new link.')
            db.session.commit()
            return old
        base=settings().get('public_app_url','').rstrip('/')
        parsed=urlsplit(base)
        if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Online payment is not ready. Contact CL Paints to arrange another payment method.')
        token=secrets.token_hex(24)
        row=Checkout(booking_id=booking.id,token=token,reference='CL-'+token,amount=amount,purpose=purpose,merchant=os.environ['SUMUP_MERCHANT_CODE'])
        db.session.add(row);db.session.commit()
        payload = dict(checkout_reference=row.reference, amount=float(amount), currency='GBP',
            merchant_code=row.merchant, description='CL Paints '+purpose+' - '+booking.public_reference,
            return_url=base+url_for('sumup_payment_callback', token=token))
        if widget:
            payload['redirect_url'] = base+url_for('client_booking_widget',
                booking_id=booking.id, checkout_id=row.id, returned=1)
            payload['valid_until'] = (datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat()
        else:
            payload['hosted_checkout'] = {'enabled': True}
            payload['redirect_url'] = base+url_for('client.booking_detail', booking_id=booking.id)
        data = provider_request('checkouts', payload)
        row.provider_id = checkout_identity(data)
        if not widget:
            row.payment_url = validate_link(data.get('hosted_checkout_url', ''))
        note_check(row, {'status': 'PENDING'})
        db.session.commit()
        return row

    @app.context_processor
    def context():
        base_context = dict(booking_payments_allowed=payments_allowed)
        if request.endpoint not in ('admin_payments','client.booking_detail'):return base_context
        booking=db.session.get(Booking,request.view_args['booking_id'])
        if not booking:return {}
        if request.endpoint=='client.booking_detail' and not booking_owner(booking):return {}
        checkouts = Checkout.query.filter_by(booking_id=booking.id).order_by(Checkout.id.desc()).all()
        latest = {}
        for checkout in checkouts:
            latest.setdefault(checkout.purpose, checkout)
        unconfirmed = [checkout for checkout in latest.values() if not checkout.recorded and not checkout.provider_id]
        amounts = payment_amounts(booking)
        allowed = payments_allowed(booking)
        shareable = {row.id for row in checkouts if shareable_checkout(row, amounts, allowed)} if configured() else set()
        return dict(base_context,sumup_online_ready=configured(),sumup_payment_allowed=allowed,
                    sumup_amounts=amounts, sumup_checkouts=checkouts, unconfirmed_checkouts=unconfirmed,
                    shareable_checkout_ids=shareable)

    @app.post('/client/bookings/<int:booking_id>/pay')
    def client_booking_pay(booking_id):
        booking=db.get_or_404(Booking,booking_id)
        if not booking_owner(booking):abort(404)
        check();purpose=request.form.get('purpose')
        if purpose not in ('Deposit','Balance'):abort(400)
        try:
            checkout = create(booking, purpose, client_payment=True)
            return redirect(checkout.payment_url or url_for('client_booking_widget', booking_id=booking.id, checkout_id=checkout.id))
        except ValueError as error:
            db.session.rollback();flash(str(error),'error');return redirect(url_for('client.booking_detail',booking_id=booking.id))

    @app.get('/client/bookings/<int:booking_id>/pay/<int:checkout_id>')
    def client_booking_widget(booking_id, checkout_id):
        booking = db.get_or_404(Booking, booking_id)
        row = db.get_or_404(Checkout, checkout_id)
        account = booking_owner(booking)
        if row.booking_id != booking.id or not account or row.payment_url:
            abort(404)
        if row.recorded:
            return widget_page(booking, row, account, payment_approved=True)
        booking_url = url_for('client.booking_detail', booking_id=booking.id)
        returned = request.args.get('returned') == '1'
        widget_allowed = configured() and booking.status == AWAITING_PAYMENT and payments_allowed(booking)
        if not (returned or widget_allowed):
            return redirect(booking_url)
        try:
            data = checkout_data(row)
            if record_payment(row, data):
                return widget_page(booking, row, account, payment_approved=True)
            db.session.commit()
            if row.recorded:
                return widget_page(booking, row, account, payment_approved=True)
            if data.get('status') in ('FAILED', 'EXPIRED'):
                flash('SumUp did not complete this payment. Choose a payment option to try again.', 'error')
                return redirect(booking_url)
            if returned:
                flash('SumUp has not confirmed the payment yet. Use Check payment status to check again.', 'success')
                return redirect(booking_url)
            if row.payment_url or booking.status != AWAITING_PAYMENT or not payments_allowed(booking):
                return redirect(booking_url)
            if data.get('status') != 'PENDING':
                raise ValueError('SumUp could not confirm that this checkout is open. Contact CL Paints before paying.')
            if row.amount != payment_amounts(booking)[row.purpose]:
                raise ValueError('The amount due for this booking has changed. Contact CL Paints before paying.')
            return widget_page(booking, row, account)
        except ValueError as error:
            db.session.rollback()
            flash(str(error), 'error')
            return redirect(booking_url)

    @app.post('/admin/bookings/<int:booking_id>/online-payment')
    @admin_required
    def admin_online_payment(booking_id):
        booking=db.get_or_404(Booking,booking_id);check();purpose=request.form.get('purpose')
        if purpose not in ('Deposit','Balance'):abort(400)
        try:
            checkout = create(booking, purpose)
            flash('Payment link ready to share.', 'success')
            return redirect(url_for('admin_payments', booking_id=booking.id, _anchor=f'payment-link-{checkout.id}'))
        except ValueError as error:db.session.rollback();flash(str(error),'error')
        return redirect(url_for('admin_payments',booking_id=booking.id))

    @app.get('/admin/bookings/<int:booking_id>/online-payment/<int:checkout_id>/qr.svg')
    @admin_required
    def admin_online_payment_qr(booking_id, checkout_id):
        import qrcode
        from qrcode.image.svg import SvgPathImage

        booking = db.get_or_404(Booking, booking_id)
        checkout = Checkout.query.filter_by(id=checkout_id, booking_id=booking.id).first_or_404()
        if not configured() or not shareable_checkout(checkout, payment_amounts(booking), payments_allowed(booking)):
            abort(404)
        image = BytesIO()
        qrcode.make(checkout.payment_url, image_factory=SvgPathImage).save(image)
        image.seek(0)
        response = send_file(image, mimetype='image/svg+xml', download_name='booking-payment-qr.svg')
        response.cache_control.no_store = True
        return response

    @app.post('/payments/sumup/callback/<token>')
    def sumup_payment_callback(token):
        row=Checkout.query.filter_by(token=token).first_or_404()
        try:return jsonify(recorded=verify(row))
        except ValueError:db.session.rollback();return jsonify(error='Payment could not be verified. Retry later.'),503

    @app.post('/admin/bookings/<int:booking_id>/online-payment/<int:checkout_id>/receipt')
    @admin_required
    def sumup_booking_receipt(booking_id, checkout_id):
        check()
        row = Checkout.query.filter_by(id=checkout_id, booking_id=booking_id, recorded=True).first_or_404()
        try:
            data = checkout_data(row)
            saved = data.get('status') == 'PAID' and save_checkout_receipt(row, data)
        except ValueError:
            db.session.rollback()
            saved = False
        flash('SumUp receipt is available in Payment history.' if saved else
              'The payment is recorded. The portal could not retrieve the receipt from SumUp. If you have a copy, attach it to the existing payment in Payment history.',
              'success' if saved else 'error')
        return redirect(url_for('admin_payments', booking_id=booking_id))

    @app.post('/bookings/<int:booking_id>/online-payment/<int:checkout_id>/refresh')
    def sumup_payment_refresh(booking_id,checkout_id):
        row=db.get_or_404(Checkout,checkout_id);booking=db.get_or_404(Booking,booking_id)
        from staff_permissions import admin_session
        admin=admin_session() and (session.get('pos_staff_id') or datetime.utcnow().timestamp()-session.get('admin_last_activity',0)<1800)
        account = booking_owner(booking)
        if row.booking_id != booking.id or not (admin or account):
            abort(404)
        check()
        from_widget = bool(account and not row.payment_url and request.form.get('return_to_checkout') == 'yes')
        try:
            paid = verify(row)
            if paid and account and not row.payment_url and (from_widget or not admin):
                return redirect(url_for('client_booking_widget', booking_id=booking_id, checkout_id=checkout_id), code=303)
            flash('Payment verified and recorded.' if paid else 'Payment is not yet marked paid by SumUp.', 'success')
        except ValueError as error:db.session.rollback();flash(str(error),'error')
        if admin and request.form.get('return_to') == 'finance_checks':
            return redirect(url_for('payments_overview', filter='finance_review'))
        target = 'admin_payments' if admin and not from_widget else 'client.booking_detail'
        return redirect(url_for(target, booking_id=booking_id))

    app.extensions['sumup_verify_checkout']=verify

    def reconcile():
        from payment_reconciliation import reconcile_checkouts
        if not configured():
            return None
        unresolved = unresolved_booking_checkouts(db, Checkout)

        def note_failure(identity):
            row = db.session.get(Checkout, identity)
            if row and not row.recorded:
                row.checked_at = datetime.now(timezone.utc).replace(tzinfo=None)
                db.session.commit()

        priority = db.case((Checkout.checked_at.is_(None), 0), else_=1)
        return reconcile_checkouts(db, unresolved.order_by(priority, Checkout.checked_at, Checkout.id).limit(50),
                                   verify, lambda row: f'Booking checkout #{row.id}', note_failure)

    app.extensions['booking_payment_reconciliation'] = reconcile
