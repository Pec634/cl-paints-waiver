"""Operational tools: payment ledger, availability, reminders and enquiry workflow."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from collections import defaultdict
from functools import wraps
from contextlib import closing
from io import BytesIO
import json
import os
import re
import secrets
import sqlite3
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo
from flask import abort, flash, redirect, render_template, request, session, url_for, send_file
from staff_permissions import recorded_actor
from hashlib import sha256
from sqlalchemy.exc import IntegrityError
import click
from payment_workflow import BOOKING_RECEIPT_METHODS, BOOKING_RECEIPT_REFERENCE_LIMIT, booking_receipt_reference, standard_deposit
from record_ids import reference_record_id

PLANNING_KINDS = ('provisional', 'enquiry_note')
EXCLUSIVE_HOLDS = ('client_hold', 'giveaway_hold')


def calendar_phone_digits(value):
    digits = re.sub(r'\D', '', value or '')
    for prefix in ('0044', '44'):
        if digits.startswith(prefix) and len(digits) >= len(prefix) + 10:
            return '0' + digits[len(prefix):].removeprefix('0')
    return digits


def booking_search_date(text):
    for date_format in ('%d/%m/%Y', '%Y-%m-%d', '%d %b %Y', '%d %B %Y'):
        try:
            return datetime.strptime(text, date_format).date()
        except ValueError:
            continue
    return None


def booking_search_filter(db, Booking, query, *, include_notes=True):
    day = booking_search_date(query)
    if day:
        return db.or_(Booking.event_date == day, Booking.event_schedule.contains(day.isoformat(), autoescape=True))
    reference = re.sub(r'\s*-\s*', ' - ', query).upper()
    identity = reference_record_id(reference, 'B')
    if identity is not None and identity <= 2_147_483_647:
        after = datetime.strptime(reference.split(' - ', 1)[0], '%d/%m/%Y')
        return db.and_(Booking.id == identity, Booking.submitted_at >= after,
                       Booking.submitted_at < after + timedelta(days=1))
    fields = (Booking.first_name, Booking.last_name, Booking.business_name, Booking.email,
              Booking.phone, Booking.event_type, Booking.theme, Booking.event_address,
              Booking.status, Booking.event_schedule)
    if include_notes:
        fields += (Booking.internal_notes,)
    matches = db.and_(*(db.or_(*(field.icontains(term, autoescape=True) for field in fields))
                        for term in query.split()))
    number = re.fullmatch(r'(?:booking\s*#?\s*|#)?(\d+)', query, re.IGNORECASE)
    if number and int(number[1]) <= 2_147_483_647:
        matches = db.or_(matches, Booking.id == int(number[1]))
    phone = calendar_phone_digits(query) if re.fullmatch(r'[+\d() -]+', query) else ''
    if len(phone) >= 4:
        digits = Booking.phone
        for punctuation in ' +()-':
            digits = db.func.replace(digits, punctuation, '')
        alternatives = (phone, '44' + phone[1:]) if phone.startswith('0') else (phone,)
        matches = db.or_(matches, *(digits.contains(value, autoescape=True) for value in alternatives))
    return matches


def booking_dates_filter(db, Booking, first, last):
    """Select records that could have an occurrence in the inclusive UK dates."""
    month = first.replace(day=1)
    months = []
    while month <= last:
        months.append(month.strftime('%Y-%m-'))
        month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
    return db.or_(Booking.event_date.between(first, last),
                  *(Booking.event_schedule.contains(prefix, autoescape=True) for prefix in months))


def calendar_booking_entries(rows, query, today):
    booking_rows = [row for row in rows if row['booking'] is not None]

    text = query.casefold()
    terms = text.split()
    day = booking_search_date(text)
    reference = re.sub(r'\s*-\s*', '-', text)
    full_reference = re.fullmatch(r'\d{2}/\d{2}/\d{4}-b-[0-9a-z]{4,}', reference)
    phone = calendar_phone_digits(text) if re.fullmatch(r'[+\d() -]+', text) else ''

    def matches(row, booking):
        if day is not None:
            return row['start'].date() == day
        if full_reference:
            return reference == re.sub(r'\s*-\s*', '-', row['label'].casefold())
        if len(phone) >= 4 and phone in calendar_phone_digits(booking.phone):
            return True
        event = row['event']
        start = row['start']
        fields = (
            booking.first_name, booking.last_name, booking.business_name,
            booking.email, booking.phone, row['label'], f'Booking #{booking.id}', booking.status,
            event.get('event_type') or booking.event_type, event.get('theme') or booking.theme,
            event.get('event_address', booking.event_address),
            start.strftime('%d/%m/%Y'), start.strftime('%d %B %Y'), start.date().isoformat(),
        )
        searchable = ' '.join(' '.join(str(value).split()) for value in fields if value).casefold()
        return all(term in searchable for term in terms)

    upcoming, past = [], []
    for row in sorted(booking_rows, key=lambda row: row['start']):
        if not query or matches(row, row['booking']):
            section = upcoming if row['start'].date() >= today else past
            section.append(dict(row=row))
    return upcoming + past[::-1]


def define_models(db):
    class PaymentPlan(db.Model):
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), primary_key=True)
        deposit = db.Column(db.Numeric(10, 2), nullable=False, default=0)
        deposit_due = db.Column(db.Date)
        balance_due = db.Column(db.Date)
    class PaymentEntry(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), nullable=False, index=True)
        token = db.Column(db.String(64), unique=True, nullable=False)
        amount = db.Column(db.Numeric(10, 2), nullable=False)
        kind = db.Column(db.String(20), nullable=False)
        method = db.Column(db.String(100), nullable=False)
        note = db.Column(db.String(500), nullable=False, default='')
        paid_date = db.Column(db.Date, nullable=False)
        recorded_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    class AvailabilityBlock(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        starts_at = db.Column(db.DateTime, nullable=False)
        ends_at = db.Column(db.DateTime, nullable=False)
        reason = db.Column(db.String(200), nullable=False)
        kind = db.Column(db.String(24), nullable=False, server_default='unavailable')
        client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'))
        client = db.relationship('ClientAccount')
        contact_name = db.Column(db.String(200))
        contact_email = db.Column(db.String(255))
        expires_at = db.Column(db.DateTime)
        converted_booking_id = db.Column(db.Integer)

        @property
        def planning(self):
            return self.kind in PLANNING_KINDS

        @property
        def expired(self):
            return self.kind == 'provisional' and self.expires_at is not None and self.expires_at <= datetime.utcnow()

        @property
        def expiry_local(self):
            return self.expires_at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo('Europe/London')) if self.expires_at else None

        @property
        def calendar_label(self):
            if self.kind in EXCLUSIVE_HOLDS:
                return ('Giveaway winner hold' if self.kind == 'giveaway_hold' else 'Provisional hold') + (f' · {self.client.account_number}' if self.client else '')
            if self.kind == 'provisional':
                return 'Provisional interest (expired)' if self.expired else 'Provisional interest'
            if self.kind == 'enquiry_note':
                return 'Potential booking note'
            return 'Annual leave' if self.kind == 'annual_leave' else 'Unavailable'
    class EnquiryWorkflow(db.Model):
        enquiry_id = db.Column(db.Integer, db.ForeignKey('client_enquiry.id'), primary_key=True)
        status = db.Column(db.String(20), nullable=False, default='new')
        reply = db.Column(db.Text, nullable=False, default='')
        updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    class ReminderSend(db.Model):
        key = db.Column(db.String(150), primary_key=True)
        sent_at = db.Column(db.DateTime)
        claimed_at = db.Column(db.DateTime)
    class LoyaltyCorrection(db.Model):
        visit_id = db.Column(db.Integer, db.ForeignKey('loyalty_visit.id'), primary_key=True)
        reason = db.Column(db.String(500), nullable=False)
        corrected_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    class BookingPaymentProof(db.Model):
        entry_id = db.Column(db.Integer, db.ForeignKey('payment_entry.id'), primary_key=True)
        filename = db.Column(db.String(150), nullable=False)
        mime = db.Column(db.String(50), nullable=False)
        content = db.deferred(db.Column(db.LargeBinary, nullable=False))
    return PaymentPlan, PaymentEntry, AvailabilityBlock, EnquiryWorkflow, ReminderSend, LoyaltyCorrection, BookingPaymentProof

def register_tools(app, db, models, Booking, Account, Enquiry, Participant, loyalty_models, notification_models,
                   current_client, admin_required, settings, send_email, schedule, Checkout):
    Plan, Entry, Block, Workflow, Reminder, Correction, Proof = models
    class CalendarBlockChange(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        block_id = db.Column(db.Integer, nullable=False)
        action = db.Column(db.String(12), nullable=False)
        before = db.Column(db.JSON)
        after = db.Column(db.JSON)
        actor = db.Column(db.String(255), nullable=False)
        recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    app.extensions['calendar_block_change_model'] = CalendarBlockChange

    def block_snapshot(block):
        return dict(starts=block.starts_at.isoformat(sep=' '), ends=block.ends_at.isoformat(sep=' '),
                    reason=block.reason, label=block.calendar_label, kind=block.kind, contact_name=block.contact_name, contact_email=block.contact_email, expires_at=block.expires_at.isoformat() if block.expires_at else None, converted_booking_id=block.converted_booking_id)

    def log_block_change(block, action, before=None, after=None):
        db.session.add(CalendarBlockChange(block_id=block.id, action=action, before=before, after=after,
                     actor=recorded_actor('Portal administrator')))
    app.extensions['booking_payment_proof_model'] = Proof
    _, Balance, Visit, Custodian, _ = loyalty_models
    _, Notice = notification_models
    app.extensions['loyalty_correction_model'] = Correction
    def csrf():
        return session.setdefault('client_csrf', secrets.token_urlsafe(32))
    def check():
        if not secrets.compare_digest(csrf(), request.form.get('csrf_token', '')):
            abort(400)
    def money(value):
        amount = Decimal(value)
        if not amount.is_finite() or not 0 <= amount <= Decimal('999999.99') or amount != amount.quantize(Decimal('.01')):
            raise ValueError('Use a non-negative amount with no more than two decimal places.')
        return amount
    def parse_date(value):
        return datetime.strptime(value, '%Y-%m-%d').date() if value else None
    def payment_totals(booking, plan, paid, entries):
        total = (booking.total_event_cost or Decimal(0)) + (booking.travel_charge or Decimal(0))
        deposit = plan.deposit if plan else standard_deposit(total) if booking.payment_preference == '50% deposit' else Decimal(0)
        balance_due_override = plan.balance_due if plan else None
        return dict(total=total, paid=paid, outstanding=max(Decimal(0), total-paid), credit=max(Decimal(0), paid-total),
            has_plan=plan is not None,
            deposit=deposit, deposit_due=plan.deposit_due if plan else None,
            balance_due=balance_due_override or booking.event_date, balance_due_override=balance_due_override, entries=entries)

    def summaries(bookings, *, include_entries=False):
        by_id = {booking.id: booking for booking in bookings}
        result = {}
        identities = list(by_id)
        for offset in range(0, len(identities), 500):
            batch = identities[offset:offset + 500]
            plans = {plan.booking_id: plan for plan in Plan.query.filter(Plan.booking_id.in_(batch))}
            entries = defaultdict(list)
            amounts = defaultdict(Decimal)
            if include_entries:
                for entry in Entry.query.filter(Entry.booking_id.in_(batch)).order_by(Entry.recorded_at.desc(), Entry.id.desc()):
                    entries[entry.booking_id].append(entry)
                    amounts[entry.booking_id] += entry.amount if entry.kind == 'payment' else -entry.amount
            else:
                signed_amount = db.case((Entry.kind == 'payment', Entry.amount), else_=-Entry.amount)
                amounts.update(db.session.execute(db.select(Entry.booking_id, db.func.sum(signed_amount))
                    .where(Entry.booking_id.in_(batch)).group_by(Entry.booking_id)).all())
            for identity in batch:
                result[identity] = payment_totals(by_id[identity], plans.get(identity), amounts[identity], entries[identity])
        return result

    def summary(booking):
        return summaries([booking], include_entries=True)[booking.id]
    def payment_fields(booking):
        data = summary(booking)
        return {'Payments received': f'£{data["paid"]:.2f}', 'Balance outstanding': f'£{data["outstanding"]:.2f}',
                'Deposit requested': f'£{data["deposit"]:.2f}', 'Deposit due': str(data['deposit_due'] or 'Not set'),
                'Balance due': str(data['balance_due'] or 'Not set')}
    app.extensions['payment_summary'] = summary
    app.extensions['booking_payment_summaries'] = summaries
    app.extensions['payment_fields'] = payment_fields

    def payment_proof_ids(booking_id):
        return set(db.session.scalars(db.select(Proof.entry_id).join(Entry).where(
            Entry.booking_id == booking_id, Entry.kind == 'payment')))

    app.extensions['payment_proof_ids'] = payment_proof_ids

    @app.context_processor
    def tools_context():
        result = {}
        if request.endpoint == 'client.booking_detail':
            account = current_client()
            booking = db.session.get(Booking, request.view_args['booking_id'])
            if account and booking and booking.email.strip().casefold() == account.email:
                result['payment'] = summary(booking)
        if request.endpoint in ['admin_clients', 'client.contact']:
            result['enquiry_workflows'] = {w.enquiry_id:w for w in Workflow.query.all()}
            if request.endpoint == 'client.contact':
                account = current_client()
                result['own_enquiries'] = Enquiry.query.filter_by(client_id=account.id).order_by(Enquiry.id.desc()).all() if account else []
        if request.endpoint in ['loyalty.event_admin','loyalty.scan']:
            result['loyalty_corrections'] = {c.visit_id:c for c in Correction.query.all()}
        return result

    @app.route('/admin/bookings/<int:booking_id>/payments', methods=['GET','POST'])
    @admin_required
    def admin_payments(booking_id):
        if request.method == 'GET' and request.args.get('income_detail') == '1':
            booking = db.get_or_404(Booking, booking_id)
            entries = Entry.query.filter_by(booking_id=booking.id)
            if 'payment_entry' in request.args:
                entries = [entries.filter_by(id=request.args.get('payment_entry', type=int)).first_or_404()]
            else:
                entries = entries.order_by(Entry.paid_date.desc(), Entry.id.desc()).all()
            response = app.make_response(render_template('admin_income_booking_payment.html',
                booking=booking, entries=entries, events=schedule(booking), totals=summaries([booking])[booking.id]))
            response.cache_control.no_store = True
            return response
        if request.method=='POST':lock_booking_slots(booking_id)
        booking = Booking.query.filter_by(id=booking_id).with_for_update().first_or_404()
        if request.method == 'POST':
            check()
            if request.form.get('action') == 'email_cash_receipt':
                entry = Entry.query.filter_by(id=request.form.get('entry_id', type=int),
                    booking_id=booking.id, kind='payment', method='Cash').first_or_404()
                recipient = (booking.email or '').strip()
                if not recipient:
                    flash('Add the client’s email address to the booking before sending a receipt.', 'error')
                else:
                    body = (
                        f'Hello {booking.first_name},\n\n'
                        'Thank you for your cash payment to CL Paints.\n\n'
                        f'Booking reference: {booking.public_reference}\n'
                        f'Receipt reference: CASH-{entry.id}\n'
                        f'Amount received: £{entry.amount:,.2f}\n'
                        f'Payment date: {entry.paid_date:%d %B %Y}\n'
                        'Payment method: Cash\n\n'
                        'CL Paints'
                    )
                    if send_email(recipient, f'CL Paints cash receipt for {booking.public_reference}', body):
                        flash('Cash receipt emailed to the booking client.', 'success')
                    else:
                        flash('Cash receipt email failed. You can try again from Payment history.', 'error')
                return redirect(url_for('admin_payments', booking_id=booking.id, _anchor=f'payment-{entry.id}'))
            if request.form.get('action') == 'log_payment_reminder':
                from payment_workflow import ACTIVE_PAYMENT_STATUSES
                if booking.status not in ACTIVE_PAYMENT_STATUSES or summary(booking)['outstanding'] <= 0:
                    abort(400)
                today = datetime.now(ZoneInfo('Europe/London')).date()
                key = f'{booking.id}:{today.isoformat()}:payment-reminder'
                if db.session.get(Reminder, key) is None:
                    db.session.add(Reminder(key=key, sent_at=datetime.utcnow()))
                    try:
                        db.session.commit()
                    except IntegrityError:
                        db.session.rollback()
                        if db.session.get(Reminder, key) is None:
                            raise
                flash('Payment reminder recorded.', 'success')
                return redirect(url_for('payments_overview', filter='follow_up'))
            if request.form.get('action') == 'proof':
                from invoice_documents import read_document_upload
                entry = Entry.query.filter_by(id=request.form.get('entry_id', type=int), booking_id=booking.id, kind='payment').first_or_404()
                try:
                    filename, mime, content = read_document_upload(request.files.get('payment_proof'), 'payment-proof')
                    db.session.merge(Proof(entry_id=entry.id, filename=filename, mime=mime, content=content))
                    db.session.commit()
                    flash('Payment proof saved.', 'success')
                except ValueError:
                    flash('Choose a PDF, JPG, PNG or WebP receipt up to 10 MB.', 'error')
                return redirect(url_for('admin_payments', booking_id=booking.id))
            from client_notifications import booking_snapshot
            before = booking_snapshot(booking, schedule)
            try:
                if request.form.get('action') == 'correct_payment':
                    entry = Entry.query.filter_by(id=request.form.get('entry_id', type=int), booking_id=booking.id).first_or_404()
                    app.extensions['correct_manual_booking_payment'](booking, entry)
                    db.session.commit()
                    app.extensions['client_booking_updated'](booking, before, schedule)
                    flash('Payment amount corrected. The original amount is in the booking activity history.', 'success')
                    return redirect(url_for('admin_payments', booking_id=booking.id, _anchor=f'payment-{entry.id}'))
                elif request.form.get('action') == 'plan':
                    deposit = money(request.form.get('deposit','0'))
                    if deposit > summary(booking)['total']:
                        raise ValueError('Deposit cannot exceed the estimated total.')
                    plan = db.session.get(Plan, booking.id)
                    if not plan:
                        plan = Plan(booking_id=booking.id)
                        db.session.add(plan)
                    first_deposit=not plan.deposit and bool(deposit)
                    plan.deposit = deposit
                    plan.deposit_due = parse_date(request.form.get('deposit_due',''))
                    plan.balance_due = parse_date(request.form.get('balance_due',''))
                    balance_due = plan.balance_due or booking.event_date
                    if plan.deposit_due and balance_due and plan.deposit_due > balance_due:
                        raise ValueError('The deposit due date must be before the balance due date.')
                    emit=app.extensions.get('emit_workflow_event')
                    if emit and first_deposit:
                        db.session.flush()
                        emit('deposit',booking.id)
                elif request.form.get('action') == 'entry':
                    token = request.form.get('entry_token','')
                    if token != session.get(f'payment_entry_{booking.id}'):
                        raise ValueError('This payment form is out of date. Reload and try again.')
                    if Entry.query.filter_by(token=token).first():
                        flash('This payment entry is already recorded.', 'success')
                        return redirect(url_for('admin_payments',booking_id=booking.id))
                    amount = money(request.form.get('amount',''))
                    kind = request.form.get('kind','')
                    if amount <= 0 or kind not in ['payment','refund']:
                        raise ValueError('Choose a payment or refund and enter a positive amount.')
                    if kind == 'refund' and amount > summary(booking)['paid']:
                        raise ValueError('A refund cannot exceed payments received.')
                    method = request.form.get('method','').strip()
                    if method not in BOOKING_RECEIPT_METHODS:
                        raise ValueError('Choose SumUp, Cash or Bank transfer as the payment method.')
                    note = request.form.get('note','').strip()
                    reference = booking_receipt_reference(request.form.get('receipt_reference', ''))
                    if reference:
                        note = f'Receipt or transfer reference: {reference}' + (f'\n{note}' if note else '')
                    paid_date = parse_date(request.form.get('paid_date',''))
                    if len(note) > 500 or not paid_date or paid_date > datetime.now(ZoneInfo('Europe/London')).date():
                        raise ValueError('Enter a valid payment date. Keep the reference and notes within 500 characters combined.')
                    db.session.add(Entry(booking_id=booking.id,token=token,amount=amount,kind=kind,method=method,note=note,paid_date=paid_date))
                else:
                    abort(400)
                db.session.commit()
                app.extensions['client_booking_updated'](booking,before,schedule)
                flash('Payment records saved; the client has an updated balance.', 'success')
                return redirect(url_for('admin_payments', booking_id=booking.id,
                                        _anchor='payment-schedule' if request.form.get('action') == 'plan' else None))
            except (ValueError, InvalidOperation, IntegrityError) as error:
                db.session.rollback()
                flash(str(error) if not isinstance(error, IntegrityError) else 'This payment was already recorded.', 'error')
        token = secrets.token_urlsafe(32)
        session[f'payment_entry_{booking.id}'] = token
        payment = summary(booking)
        invoices = app.extensions['booking_invoices_by_id']([booking_id]).get(booking_id, ())
        warnings = app.extensions['invoice_amount_warnings'](invoices, payment)
        can_manage = not session.get('pos_staff_id') or app.extensions['pos_access'].allowed('admin_manage_booking')
        show_confirmation = can_manage and booking.status in ('Under Review', 'Awaiting Payment')
        blocker = app.extensions['booking_confirmation_blocker'](booking, payment) if show_confirmation else None
        return render_template('admin_payments.html', booking=booking, payment=payment, client_csrf=csrf(),
            entry_token=token, today=datetime.now(ZoneInfo('Europe/London')).date(), invoice_amount_warnings=warnings,
            proof_ids=payment_proof_ids(booking.id), show_confirmation=show_confirmation, confirmation_blocker=blocker,
            payment_methods=BOOKING_RECEIPT_METHODS, receipt_reference_limit=BOOKING_RECEIPT_REFERENCE_LIMIT,
            can_correct_payment=app.extensions['can_correct_manual_booking_payment'])

    @app.get('/admin/bookings/<int:booking_id>/payments/<int:entry_id>/proof')
    @admin_required
    def admin_payment_proof(booking_id, entry_id):
        return download_payment_proof(booking_id, entry_id)

    def download_payment_proof(booking_id, entry_id):
        Entry.query.filter_by(id=entry_id, booking_id=booking_id, kind='payment').first_or_404()
        proof = db.get_or_404(Proof, entry_id)
        response = send_file(BytesIO(proof.content), mimetype=proof.mime, download_name=proof.filename, as_attachment=True)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    app.extensions['download_payment_proof'] = download_payment_proof

    @app.get('/admin/payments')
    @admin_required
    def payments_overview():
        from payment_workflow import ACTIVE_PAYMENT_STATUSES
        from sumup_checkout import unresolved_booking_checkouts

        today = datetime.now(ZoneInfo('Europe/London')).date()
        selected = request.args.get('filter', 'outstanding')
        if selected not in ('all','outstanding','deposit','overdue','follow_up','invoice_mismatch','finance_review'): abort(400)
        pending_checkouts = defaultdict(list)
        invoice_sync_issues = {}
        extension_issues = {}
        if selected == 'finance_review':
            for checkout in unresolved_booking_checkouts(db, Checkout):
                pending_checkouts[checkout.booking_id].append(checkout)
            invoice_sync_issues = app.extensions['invoice_reconciliation_issues']()
            extension_issues = app.extensions['booking_extensions'].finance_issues()
        due_soon = today + timedelta(days=7)
        reminders = {}
        if selected == 'follow_up':
            for reminder in Reminder.query.filter(Reminder.key.endswith(':payment-reminder'), Reminder.sent_at.is_not(None)
                                                  ).order_by(Reminder.sent_at.desc()):
                booking_id, reminder_date, _ = reminder.key.split(':')
                reminders.setdefault(booking_id, date.fromisoformat(reminder_date))
        rows = []
        totals = dict(received=Decimal(0), outstanding=Decimal(0), deposits=Decimal(0), overdue=Decimal(0))
        bookings = Booking.query.order_by(Booking.submitted_at.desc(), Booking.id.desc()).all()
        payments = summaries(bookings)
        invoices = app.extensions['booking_invoices_by_id']([booking.id for booking in bookings])
        for booking in bookings:
            payment = payments[booking.id]
            active = booking.status in ACTIVE_PAYMENT_STATUSES
            remaining = min(payment['outstanding'], max(Decimal(0), payment['deposit']-payment['paid'])) if active else Decimal(0)
            deposit_due = bool(remaining and payment['deposit_due'] and payment['deposit_due'] <= today)
            overdue = active and payment['outstanding'] > 0 and bool(payment['balance_due']) and payment['balance_due'] < today
            follow_up = []
            if (remaining and payment['deposit_due'] and payment['deposit_due'] <= due_soon
                    and (not payment['balance_due'] or payment['deposit_due'] <= payment['balance_due'])):
                follow_up.append(dict(label='Deposit', amount=remaining, date=payment['deposit_due']))
            balance_remaining = payment['outstanding'] - (remaining if follow_up else Decimal(0))
            if active and balance_remaining > 0 and payment['balance_due'] and payment['balance_due'] <= due_soon:
                follow_up.append(dict(label='Balance', amount=balance_remaining, date=payment['balance_due']))
            warnings = app.extensions['invoice_amount_warnings'](invoices.get(booking.id, ()), payment) if active else []
            finance_issues = invoice_sync_issues.get(booking.id, []) + extension_issues.get(booking.id, [])
            if selected == 'finance_review':
                if payment['total'] == 0 and payment['paid'] > 0:
                    finance_issues.append('Money received on a booking with a £0.00 total.')
            totals['received'] += payment['paid']
            if active: totals['outstanding'] += payment['outstanding']
            if deposit_due: totals['deposits'] += remaining
            if overdue: totals['overdue'] += payment['outstanding']
            match = selected == 'all' or (selected == 'outstanding' and active and payment['outstanding'] > 0) or (selected == 'deposit' and deposit_due) or (selected == 'overdue' and overdue) or (selected == 'invoice_mismatch' and warnings)
            checkouts = pending_checkouts.get(booking.id, ())
            if match or (selected == 'follow_up' and follow_up) or (selected == 'finance_review' and (warnings or finance_issues or checkouts)):
                rows.append(dict(booking=booking, payment=payment, deposit_remaining=remaining, overdue=overdue,
                                 deposit_due=deposit_due, invoice_amount_warnings=warnings,
                                 follow_up=sorted(follow_up, key=lambda item: item['date']),
                                 finance_issues=finance_issues, pending_checkouts=checkouts,
                                 last_reminder=reminders.get(str(booking.id))))
        if selected == 'follow_up':
            rows.sort(key=lambda row: row['follow_up'][0]['date'])
        page_size = 30
        pages = max(1, (len(rows) + page_size - 1) // page_size)
        page = min(pages, max(1, request.args.get('page', 1, type=int)))
        status = app.extensions.get('payment_reconciliation_status')
        return render_template('admin_payments_overview.html', rows=rows[(page-1)*page_size:page*page_size],
            totals=totals, selected=selected, today=today, client_csrf=csrf(), page=page, pages=pages,
            provider_ready=bool(os.getenv('SUMUP_API_KEY')),
            reconciliation=status() if selected == 'finance_review' and status else None)

    def calendar_rows(window_start=None, window_end=None, *, conflicts=True, query='', include_all_bookings=False):
        from sqlalchemy.orm import joinedload

        buffer = timedelta(minutes=int(settings().get('calendar_buffer_minutes', '60')))
        planning_statuses = ('Accepted', 'Under Review', 'Awaiting Payment')
        bookings = Booking.query
        if include_all_bookings:
            bookings = bookings.filter(Booking.status != 'Declined')
        else:
            bookings = bookings.filter(Booking.status.in_(planning_statuses))
        blocks = Block.query.options(joinedload(Block.client))
        if window_start is not None and window_end is not None:
            lower, upper = window_start - 2 * buffer, window_end + 2 * buffer
            bookings = bookings.filter(booking_dates_filter(db, Booking, lower.date(), upper.date()))
            blocks = blocks.filter(Block.starts_at < upper, Block.ends_at > lower)
        else:
            lower = upper = None
        if query:
            bookings = bookings.filter(booking_search_filter(db, Booking, query, include_notes=False))
        rows = []
        for booking in bookings:
            for index, event in enumerate(schedule(booking), 1):
                try:
                    start=datetime.fromisoformat(event['date']+'T'+event['start_time'])
                    end=datetime.fromisoformat(event['date']+'T'+event['finish_time'])
                except (KeyError,ValueError,TypeError):
                    continue
                if lower is not None and (start >= upper or end <= lower):
                    continue
                rows.append(dict(booking=booking,event=event,label=booking.public_reference,start=start,end=end,
                    occupied_start=start-buffer,occupied_end=end+buffer,day=index,conflicts=[],
                    calendar_inactive=booking.status not in planning_statuses))
        for block in blocks if conflicts else ():
            if block.converted_booking_id or (block.planning and block.expired):
                continue
            label = block.calendar_label if block.planning or not block.reason else f'{block.calendar_label}: {block.reason}'
            rows.append(dict(booking=None,label=label,block_id=block.id,block_status=block.calendar_label.split(' · ', 1)[0],
                start=block.starts_at,end=block.ends_at,
                hold_email=block.client.email.strip().lower() if block.kind in EXCLUSIVE_HOLDS and block.client else None,
                calendar_inactive=block.planning, planning=block.planning, block=block, block_kind=block.kind,
                occupied_start=block.starts_at,occupied_end=block.ends_at,day=None,conflicts=[]))
        # Collection games are calendar information, not full-team availability blocks.
        collection_rows=[]
        if conflicts and 'creates_collection_slots' in app.extensions:
            for slot in app.extensions['creates_collection_slots'](window_start, window_end):
                start=slot.starts_at.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo('Europe/London')).replace(tzinfo=None)
                end=slot.ends_at.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo('Europe/London')).replace(tzinfo=None)
                collection_rows.append(dict(booking=None,label='CL Creates collection · '+slot.title,start=start,end=end,
                    occupied_start=start,occupied_end=end,day=None,conflicts=[],collection=True))
        def own_hold(block_row, booking_row):
            return (block_row.get('hold_email') and booking_row['booking']
                    and block_row['hold_email'] == (booking_row['booking'].email or '').strip().lower())

        if conflicts:
            overlapping = []
            tentative = ('Under Review', 'Awaiting Payment')
            for row in sorted(rows, key=lambda row: row['occupied_start']):
                if row.get('calendar_inactive'):
                    continue
                overlapping = [other for other in overlapping if other['occupied_end'] > row['occupied_start']]
                for other in overlapping:
                    if row['occupied_end'] <= other['occupied_start'] or own_hold(row, other) or own_hold(other, row):
                        continue
                    if (row['booking'] and row['booking'].status in tentative
                            and other['booking'] and other['booking'].status in tentative):
                        continue
                    row['conflicts'].append(other['label'])
                    other['conflicts'].append(row['label'])
                overlapping.append(row)
        combined = rows + collection_rows
        if window_start is not None:
            combined = [row for row in combined if row['start'] < window_end and row['end'] > window_start]
        return sorted(combined, key=lambda row: row['start'])
    app.extensions['calendar_rows']=calendar_rows

    def blocked_time(start, end, client_id=None):
        query = Block.query.filter(Block.starts_at < end, Block.ends_at > start, ~Block.kind.in_(PLANNING_KINDS),Block.converted_booking_id.is_(None))
        if client_id is not None:
            query = query.filter(db.or_(~Block.kind.in_(EXCLUSIVE_HOLDS), Block.client_id.is_(None),
                                        Block.client_id != client_id))
        return query.first() is not None

    def booking_client_id(booking):
        return db.session.query(Account.id).filter(
            db.func.lower(db.func.trim(Account.email)) == booking.email.strip().lower()
        ).scalar() if booking.email else None

    def slot_reservations(exclude_booking_id=None):
        from sumup_checkout import unresolved_booking_checkouts
        open_ids={row.booking_id for row in unresolved_booking_checkouts(db, Checkout)}
        pending=Booking.query.filter(Booking.status.in_(('Under Review','Awaiting Payment'))).all()
        paid={identity for identity,data in summaries(pending).items() if data['paid']>0}
        protected=open_ids|paid
        # Even a declined/cancelled booking must protect an unresolved provider link
        # until SumUp verifies closure, since an already-issued link may still charge.
        bookings=Booking.query.filter(db.or_(Booking.status=='Accepted',Booking.id.in_(protected))).all()
        buffer=timedelta(minutes=int(settings().get('calendar_buffer_minutes','60')))
        intervals=[]
        for booking in bookings:
            if booking.id==exclude_booking_id:continue
            for item in schedule(booking):
                try:
                    start=datetime.fromisoformat(item['date']+'T'+item['start_time'])
                    end=datetime.fromisoformat(item['date']+'T'+item['finish_time'])
                except (ValueError,KeyError,TypeError):continue
                if end>start: intervals.append((start-buffer,end+buffer))
        return intervals

    def slot_reserved(start,end,exclude_booking_id=None):
        return any(start<finish and end>begin for begin,finish in slot_reservations(exclude_booking_id))

    def lock_booking_slots(booking_id):
        # Serialize payment and confirmation checks across different overlapping bookings.
        if db.engine.dialect.name=='postgresql':
            from sqlalchemy import text
            db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'),{'key':73920542})
        elif db.engine.dialect.name=='sqlite':
            Booking.query.filter_by(id=booking_id).update({Booking.status:Booking.status},synchronize_session=False)

    app.extensions.update(booking_slot_reservations=slot_reservations,
        booking_slot_reserved=slot_reserved,lock_booking_slots=lock_booking_slots)

    def planning_dashboard_actions():
        now=datetime.utcnow()
        records=Block.query.filter(Block.kind=='provisional',Block.expires_at!=None,
            Block.expires_at<=now+timedelta(hours=12),Block.expires_at>=now-timedelta(days=1),
            Block.converted_booking_id==None).order_by(Block.expires_at).limit(15).all()
        return [dict(label='Provisional interest expired' if block.expired else 'Provisional interest expiring',
            detail=block.contact_name or 'Potential client',due=block.expiry_local.date(),
            link=url_for('edit_availability_block',block_id=block.id),priority=3) for block in records]

    def convert_planning_entry(block,booking):
        if not block.planning or block.converted_booking_id:raise ValueError('This calendar entry is no longer available for conversion.')
        before=block_snapshot(block)
        block.converted_booking_id=booking.id
        log_block_change(block,'Converted',before=before,after=block_snapshot(block))

    def replace_giveaway_hold(booking):
        try:meta=json.loads(booking.event_schedule or '{}')
        except (ValueError,TypeError):return
        if not isinstance(meta,dict) or not meta.get('giveaway_prize'):return
        account_id=booking_client_id(booking)
        if not account_id:return
        for block in Block.query.filter_by(kind='giveaway_hold',client_id=account_id,converted_booking_id=None):
            for event in schedule(booking):
                start=datetime.fromisoformat(event['date']+'T'+event['start_time'])
                end=datetime.fromisoformat(event['date']+'T'+event['finish_time'])
                if start<block.ends_at and end>block.starts_at:
                    before=block_snapshot(block);block.converted_booking_id=booking.id
                    log_block_change(block,'Converted',before=before,after=block_snapshot(block))
                    break

    app.extensions.update(blocked_booking_time=blocked_time, booking_calendar_client_id=booking_client_id,
        planning_dashboard_actions=planning_dashboard_actions,convert_planning_entry=convert_planning_entry,
        replace_giveaway_hold=replace_giveaway_hold)


    @app.get('/booking/calendar')
    def client_availability_calendar():
        return render_template('client/availability_calendar.html', today=datetime.now(ZoneInfo('Europe/London')).date().isoformat(), google_maps_api_key=os.environ.get('GOOGLE_MAPS_API_KEY',''))

    def read_block_details():
        try:
            start = datetime.fromisoformat(request.form.get('starts_at', ''))
            end = datetime.fromisoformat(request.form.get('ends_at', ''))
        except ValueError:
            raise ValueError('Enter a valid start and end date and time.') from None
        reason = request.form.get('reason', '').strip()
        if start.tzinfo or end.tzinfo or end <= start or len(reason) > 200:
            raise ValueError('Choose an end time after the start time and keep notes to 200 characters.')
        return start, end, reason

    def can_view_calendar_clients():
        return not session.get('pos_staff_id') or app.extensions['pos_access'].allowed('admin_clients')

    def planning_details(kind, start, existing=None):
        if not can_view_calendar_clients():
            abort(403)
        from email_validator import validate_email, EmailNotValidError
        name = request.form.get('contact_name','').strip()
        raw_email = request.form.get('contact_email','').strip()
        if not name or len(name)>200:
            raise ValueError('Enter the potential client’s name.')
        try:
            email = validate_email(raw_email,check_deliverability=False).normalized
        except EmailNotValidError:
            raise ValueError('Enter a valid contact email address.') from None
        client_id = request.form.get('client_id',type=int)
        account = db.session.get(Account,client_id) if client_id else None
        if request.form.get('client_id') and (not account or account.email.strip().casefold()!=email.casefold()):
            raise ValueError('Choose an account matching this email, or leave the account unlinked.')
        expires = existing.expires_at if existing and kind=='provisional' else None
        if kind=='provisional':
            hours=request.form.get('hold_hours','').strip()
            if hours or existing is None:
                try: count=int(hours or '48')
                except ValueError: count=0
                if not 1<=count<=168:
                    raise ValueError('Choose a provisional interest period from 1 to 168 hours.')
                now=datetime.utcnow()
                start_utc=start.replace(tzinfo=ZoneInfo('Europe/London')).astimezone(timezone.utc).replace(tzinfo=None)
                expires=min(now+timedelta(hours=count),start_utc)
                if expires<=now:raise ValueError('Choose a future provisional date.')
        return dict(contact_name=name,contact_email=email,client_id=client_id,expires_at=expires)

    @app.route('/admin/calendar',methods=['GET','POST'])
    @admin_required
    def admin_calendar():
        may_view_clients = can_view_calendar_clients()
        if request.method=='POST':
            check()
            try:
                start, end, reason = read_block_details()
                kind = request.form.get('kind', 'unavailable')
                client_id = request.form.get('client_id', type=int) if kind in EXCLUSIVE_HOLDS else None
                if kind not in ('unavailable', 'annual_leave', *EXCLUSIVE_HOLDS, *PLANNING_KINDS):
                    raise ValueError('Choose a valid block reason.')
                if kind in EXCLUSIVE_HOLDS and not may_view_clients:
                    abort(403)
                if kind in EXCLUSIVE_HOLDS and (client_id is None or db.session.get(Account, client_id) is None):
                    raise ValueError('Choose the client account this date is held for.')
                if kind=='giveaway_hold':
                    lock_booking_slots(0)
                    if slot_reserved(start,end) or blocked_time(start,end,client_id):
                        raise ValueError('This date and time is already reserved or unavailable.')
                fields = planning_details(kind,start) if kind in PLANNING_KINDS else dict(client_id=client_id)
                block = Block(starts_at=start, ends_at=end, reason=reason, kind=kind, **fields)
                db.session.add(block)
                db.session.flush()
                log_block_change(block, 'Added', after=block_snapshot(block))
                db.session.commit()
                flash('Calendar entry added. Availability remains open.' if block.planning else 'Unavailable time added.', 'success')
            except ValueError as error:
                flash(str(error),'error')
            return redirect(url_for('admin_calendar',month=start.strftime('%Y-%m') if 'start' in locals() else None,_anchor='calendar-entries'))
        import calendar
        today = datetime.now(ZoneInfo('Europe/London')).date()
        try:
            month=datetime.strptime(request.args.get('month',today.strftime('%Y-%m')),'%Y-%m')
            if not 1900 <= month.year <= 2100: raise ValueError()
        except ValueError: abort(400)
        month_weeks = calendar.Calendar().monthdatescalendar(month.year, month.month)
        window_start = datetime.combine(month_weeks[0][0], datetime.min.time())
        window_end = datetime.combine(month_weeks[-1][-1] + timedelta(days=1), datetime.min.time())
        drafts = app.extensions['booking_drafts'].calendar_rows(today, window_start, window_end)
        rows = sorted(calendar_rows(window_start, window_end, include_all_bookings=True) + drafts,
                      key=lambda row: row['start'])
        if not may_view_clients:rows=[row for row in rows if not row.get('planning')]
        weeks=[]
        for week in month_weeks:
            cells=[]
            for date in week:
                start=datetime.combine(date,datetime.min.time())
                cells.append(dict(date=date,in_month=date.month==month.month,items=[row for row in rows if row['start']<start+timedelta(days=1) and row['end']>start]))
            weeks.append(cells)
        previous=(month-timedelta(days=1)).strftime('%Y-%m') if month.strftime('%Y-%m') != '1900-01' else None
        next_month=(month.replace(day=28)+timedelta(days=4)).strftime('%Y-%m') if month.strftime('%Y-%m') != '2100-12' else None
        fragment = request.args.get('fragment') == 'month'
        context = dict(rows=rows, weeks=weeks, month=month, previous=previous, next_month=next_month, today=today)
        if fragment:
            visible = {id(row) for week in weeks for cell in week if cell['in_month'] for row in cell['items']}
            context['rows'] = [row for row in rows if id(row) in visible]
            return render_template('_admin_calendar_month.html', fragment=True, **context)
        query = ' '.join(request.args.get('q', '').replace('\x00', '').split())[:150]
        month_only = request.args.get('scope') == 'month'
        past_only = request.args.get('period') == 'past'
        calendar_filters = dict(q=query or None, scope='month' if month_only else None,
                                period='past' if past_only else None)
        search_day = booking_search_date(query) if query else None
        if search_day is not None and 1900 <= search_day.year <= 2100:
            after = datetime.combine(search_day, datetime.min.time())
            search_rows = calendar_rows(after, after + timedelta(days=1), conflicts=False, include_all_bookings=True)
        elif search_day is not None:
            search_rows = []
        else:
            search_rows = calendar_rows(conflicts=False, query=query, include_all_bookings=True)
        matches = calendar_booking_entries(search_rows, query, today)
        matches = [item for item in matches if (item['row']['start'].date() <= today) == past_only]
        if month_only:
            matches = [item for item in matches
                       if (item['row']['start'].year, item['row']['start'].month) == (month.year, month.month)]
        page_size = 25
        search_pages = (len(matches) + page_size - 1) // page_size
        search_page = min(max(request.args.get('search_page', 1, type=int), 1), max(search_pages, 1))
        offset = (search_page - 1) * page_size
        visible_matches = matches[offset:offset + page_size]
        clients = Account.query.order_by(Account.first_name, Account.last_name, Account.id).all() if may_view_clients else []
        can_open_bookings=not session.get('pos_staff_id') or app.extensions['pos_access'].allowed('admin_bookings')
        # Preserve old date-search links while defaulting to the canonical booking list in the combined workspace.
        date_view=(not can_open_bookings or request.args.get('booking_view')=='dates' or
                   (request.endpoint=='admin_calendar' and request.args.get('booking_view')!='bookings'))
        combined_context=app.extensions['admin_bookings_context']() if can_open_bookings else {}
        account_ids=app.extensions['booking_account_ids'](match['row']['booking'] for match in visible_matches)
        account_ids.update(combined_context.pop('booking_account_ids',{}))
        response = app.make_response(render_template(
            'admin_calendar.html',client_csrf=csrf(),combined_bookings=can_open_bookings,calendar_date_view=date_view,
            blocks=Block.query.filter(
                Block.starts_at < window_end, Block.ends_at > window_start,
                *([] if may_view_clients else [~Block.kind.in_(PLANNING_KINDS)])).order_by(Block.starts_at).all(),
            block_clients=clients, may_view_clients=may_view_clients, calendar_query=query, calendar_matches=visible_matches,
            booking_account_ids=account_ids,
            calendar_search_total=len(matches), calendar_search_page=search_page, calendar_search_pages=search_pages,
            calendar_booking_offset=offset,
            calendar_filters=calendar_filters,
            **context,**combined_context,
        ))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    @app.get('/admin/calendar/blocks/history')
    @admin_required
    def availability_block_history():
        page = max(1, request.args.get('page', 1, type=int))
        changes = CalendarBlockChange.query.order_by(CalendarBlockChange.id.desc()).paginate(
            page=page, per_page=25, error_out=False)
        return render_template('admin_availability_block_history.html', changes=changes, may_view_clients=can_view_calendar_clients())

    @app.route('/admin/calendar/blocks/<int:block_id>/edit', methods=['GET', 'POST'])
    @admin_required
    def edit_availability_block(block_id):
        if request.method == 'POST':
            check()
        block = db.get_or_404(Block, block_id)
        if block.planning and not can_view_calendar_clients():abort(403)
        overlaps = []
        checked = False
        if request.method == 'POST':
            try:
                start, end, reason = read_block_details()
                fields=planning_details(block.kind,start,block) if block.planning else {}
                reclassify=request.form.get('reclassify','')
                if reclassify:
                    if block.kind!='client_hold' or not can_view_calendar_clients() or reclassify not in ('provisional','giveaway_hold'):
                        raise ValueError('Choose a valid classification for this existing hold.')
                    if not block.client or not block.client.email or not (block.client.first_name or block.client.last_name):
                        raise ValueError('The existing hold needs a valid linked client before reclassification.')
                    fields['kind']=reclassify
                    if reclassify=='provisional':
                        from email_validator import validate_email,EmailNotValidError
                        try:contact_email=validate_email(block.client.email,check_deliverability=False).normalized
                        except EmailNotValidError:raise ValueError('Update the linked account email before reclassifying.') from None
                        start_utc=start.replace(tzinfo=ZoneInfo('Europe/London')).astimezone(timezone.utc).replace(tzinfo=None)
                        expires=min(datetime.utcnow()+timedelta(hours=48),start_utc)
                        if expires<=datetime.utcnow():raise ValueError('Choose a future date for provisional interest.')
                        fields.update(contact_name=f'{block.client.first_name or ""} {block.client.last_name or ""}'.strip(),contact_email=contact_email,expires_at=expires)
                if not 1900 <= start.year <= end.year <= 2100:
                    raise ValueError('Choose dates within the calendar range of 1900 to 2100.')
            except ValueError as error:
                flash(str(error), 'error')
            else:
                checked = True
                if not block.planning and reclassify!='provisional' and (start, end) != (block.starts_at, block.ends_at):
                    overlaps = [row for row in calendar_rows(start, end)
                                if row['booking'] and row['booking'].status == 'Accepted']
                matches = sorted((row['booking'].id, row['day'], row['start'].isoformat(), row['end'].isoformat())
                                 for row in overlaps)
                preview = sha256(repr((block.id, start, end, matches)).encode()).hexdigest()
                if request.form.get('action') == 'preview' or (overlaps and (
                        request.form.get('confirm_overlap') != 'yes' or session.get('block_overlap_preview') != preview)):
                    session['block_overlap_preview'] = preview
                else:
                    session.pop('block_overlap_preview', None)
                    before = block_snapshot(block)
                    block.starts_at, block.ends_at, block.reason = start, end, reason
                    for key,value in fields.items():setattr(block,key,value)
                    after = block_snapshot(block)
                    if before != after:
                        log_block_change(block, 'Edited', before=before, after=after)
                    db.session.commit()
                    flash('Calendar entry updated.', 'success')
                    return redirect(url_for('admin_calendar', month=start.strftime('%Y-%m')))
        return render_template('admin_edit_availability_block.html', block=block, client_csrf=csrf(),
                               overlaps=overlaps, checked=checked, block_clients=Account.query.order_by(Account.first_name,Account.last_name).all() if can_view_calendar_clients() else [],may_view_clients=can_view_calendar_clients())

    @app.post('/admin/calendar/blocks/<int:block_id>/delete')
    @admin_required
    def delete_availability_block(block_id):
        check()
        block=db.session.get(Block,block_id)
        if block:
            if block.planning and not can_view_calendar_clients():abort(403)
            month = block.starts_at.strftime('%Y-%m')
            log_block_change(block, 'Deleted', before=block_snapshot(block))
            db.session.delete(block)
            db.session.commit()
            flash('Unavailable time deleted.', 'success')
            return redirect(url_for('admin_calendar', month=month))
        return redirect(url_for('admin_calendar'))

    @app.post('/admin/enquiries/<int:enquiry_id>/update')
    @admin_required
    def update_enquiry(enquiry_id):
        check()
        enquiry=db.session.get(Enquiry,enquiry_id)
        if not enquiry: abort(404)
        status=request.form.get('status','')
        reply=request.form.get('reply','').strip()
        if status not in ['new','replied','resolved'] or len(reply)>3000:
            abort(400)
        workflow=db.session.get(Workflow,enquiry.id)
        if not workflow:
            workflow=Workflow(enquiry_id=enquiry.id)
            db.session.add(workflow)
        changed=reply and reply!=workflow.reply
        workflow.status=status
        workflow.reply=reply
        workflow.updated_at=datetime.utcnow()
        db.session.commit()
        if changed:
            account=db.session.get(Account,enquiry.client_id)
            from client_notifications import render_notification
            subject,plain,_,message=render_notification(settings(),account.first_name,'portal_enquiry',f'Enquiry #{enquiry.id}',reply,url_for('client.contact',_external=True))
            attachments=app.extensions['email_media_attachments']('portal_enquiry')
            sent=send_email(account.email,subject,plain,message,attachments)
            db.session.add(Notice(email=account.email,kind='enquiry',reference=f'Enquiry #{enquiry.id}',details=reply,email_sent=sent))
            db.session.commit()
            flash('Reply saved and emailed.' if sent else 'Reply saved; email delivery failed. Contact the client.', 'success' if sent else 'error')
        else:
            flash('Enquiry status saved.','success')
        return redirect((url_for('communications_messages',view='enquiries') if request.form.get('return_to')=='communications' else url_for('admin_clients'))+'#enquiry-'+str(enquiry.id))

    @app.post('/admin/loyalty/visits/<int:visit_id>/reverse')
    @admin_required
    def reverse_loyalty(visit_id):
        check()
        visit=Visit.query.filter_by(id=visit_id).with_for_update().first_or_404()
        reason=request.form.get('reason','').strip()
        if not reason or len(reason)>500: abort(400)
        if db.session.get(Correction,visit.id):
            flash('This visit has already been reversed.','error')
        else:
            later=Visit.query.filter(Visit.participant_id==visit.participant_id,Visit.id>visit.id).all()
            if any(not db.session.get(Correction,v.id) for v in later):
                flash('Reverse later visits first so the point history stays consistent.','error')
                return redirect(url_for('loyalty.event_admin',event_id=visit.event_id))
            balance=db.session.get(Balance,visit.participant_id)
            expected=0 if visit.status=='free' else balance.points
            if visit.status not in ['point','free'] or (visit.status=='point' and expected<1): abort(409)
            updated=Balance.query.filter_by(participant_id=visit.participant_id,points=expected).update({'points':3 if visit.status=='free' else expected-1},synchronize_session=False)
            if not updated: db.session.rollback(); abort(409)
            db.session.add(Correction(visit_id=visit.id,reason=reason))
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                abort(409)
            person=db.session.get(Participant,visit.participant_id)
            owner=db.session.get(Custodian,person.id)
            account=db.session.get(Account,owner.client_id if owner else visit.client_id)
            app.extensions['client_reward_notice'](account.email,account.first_name,person.loyalty_reference,f'Loyalty visit corrected: {reason}. Check Rewards for the updated balance.')
            flash('Visit reversed with its reason recorded. The event cannot be scanned again for this member.','success')
        return redirect(url_for('loyalty.event_admin',event_id=visit.event_id))

    @app.get('/admin/email-history')
    @admin_required
    def email_history():
        return app.view_functions['communications_history']()

    @app.get('/admin/email-preview/<kind>')
    @admin_required
    def email_preview(kind):
        from client_notifications import EMAIL_KINDS, render_notification
        if kind not in EMAIL_KINDS: abort(404)
        if 'enquiry' in kind:
            subject,body,footer,message=render_notification(settings(),'Sample visitor',kind,'Enquiry #1','Thank you for getting in touch. We would love to help with your event.',
                '' if kind=='website_enquiry' else url_for('client.contact',_external=True),preview=True)
            response=app.make_response(render_template('email_preview_embed.html' if request.args.get('embed')=='1' else 'admin_email_preview.html',subject=subject,message=message))
            response.headers['Cache-Control']='private, no-store'
            return response
        subject, body, footer, message=render_notification(settings(),'Sample client',kind,'05/10/2026 - B - 0001' if kind=='booking' else '05/10/2026 - L - 0001',
            'Travel charge: £0.00 → £15.00' if kind=='booking' else 'One loyalty point earned. Current balance: 1/3.',url_for('client.login',_external=True),preview=True)
        response=app.make_response(render_template('email_preview_embed.html' if request.args.get('embed')=='1' else 'admin_email_preview.html',subject=subject,message=message))
        response.headers['Cache-Control']='private, no-store'
        return response

    def reminders(dry_run=True):
        if settings().get('event_reminder_enabled', 'yes') != 'yes':
            return []
        today=datetime.now(ZoneInfo('Europe/London')).date()
        days=int(settings().get('reminder_days','2'))
        base=settings().get('public_app_url','').rstrip('/')
        if not dry_run and not base.startswith('https://'):
            raise ValueError('Set an HTTPS public app URL in Settings before sending reminders.')
        due=[]
        for booking in Booking.query.filter_by(status='Accepted').all():
            for event in schedule(booking):
                try: date=datetime.strptime(event['date'],'%Y-%m-%d').date()
                except (KeyError,TypeError,ValueError): continue
                key=f'{booking.id}:{date.isoformat()}:event-reminder'
                existing=db.session.get(Reminder,key)
                if not today<=date<=today+timedelta(days=days) or (existing and existing.sent_at): continue
                due.append(booking.public_reference+' · '+date.isoformat())
                if dry_run: continue
                if not existing:
                    existing=Reminder(key=key)
                    db.session.add(existing)
                    try: db.session.commit()
                    except IntegrityError: db.session.rollback(); existing=db.session.get(Reminder,key)
                cutoff=datetime.utcnow()-timedelta(minutes=10)
                claimed=Reminder.query.filter_by(key=key,sent_at=None).filter(db.or_(Reminder.claimed_at.is_(None),Reminder.claimed_at<cutoff)).update({'claimed_at':datetime.utcnow()},synchronize_session=False)
                db.session.commit()
                if not claimed: continue
                balance=summary(booking)
                body=(f'Hello {booking.first_name},\n\nYour CL Paints event is coming up on {date:%d/%m/%Y}.\n'
                    f'Time: {event.get("start_time", "")}–{event.get("finish_time", "")}\nAddress: {event.get("event_address", "")}\n'
                    f'Balance outstanding: £{balance["outstanding"]:.2f}\n\nPlease confirm access and a suitable setup space with us.\n'
                    f'View your booking: {base}/client/bookings/{booking.id}\n\nBringing colour to life - One face at time')
                sent=send_email(booking.email,'CL Paints: your event reminder',body)
                db.session.add(Notice(email=booking.email,kind='reminder',reference=booking.public_reference,details=f'Event reminder for {date:%d/%m/%Y}',email_sent=sent))
                Reminder.query.filter_by(key=key).update({'sent_at':datetime.utcnow() if sent else None,'claimed_at':None},synchronize_session=False)
                db.session.commit()
        return due
    app.extensions['send_due_reminders']=reminders
    @app.cli.command('send-booking-reminders')
    @click.option('--send',is_flag=True,help='Send due reminders; default is a dry run.')
    def send_reminders(send):
        try:
            due=reminders(dry_run=not send)
            click.echo(('Processed: ' if send else 'Dry run: ')+str(len(due)))
            for row in due: click.echo(row)
        except ValueError as error: raise click.ClickException(str(error))

    @app.route('/admin/backups',methods=['GET','POST'])
    @admin_required
    def backups():
        if request.method=='POST':
            check()
            if db.engine.dialect.name!='sqlite':
                abort(400,'Use your PostgreSQL provider backups and point-in-time recovery.')
            database=Path(db.engine.url.database).resolve()
            output=BytesIO()
            with tempfile.TemporaryDirectory() as folder:
                target=Path(folder)/'backup.db'
                raw=db.engine.raw_connection()
                try:
                    with closing(sqlite3.connect(str(target))) as destination:
                        raw.driver_connection.backup(destination)
                        if destination.execute('PRAGMA integrity_check').fetchone()[0]!='ok': abort(500)
                finally:
                    raw.close()
                output.write(target.read_bytes())
            output.seek(0)
            return send_file(output,mimetype='application/octet-stream',as_attachment=True,download_name='cl-paints-backup-'+datetime.utcnow().strftime('%Y%m%d-%H%M%S')+'.db')
        return render_template('admin_backups.html',sqlite=db.engine.dialect.name=='sqlite',client_csrf=csrf())
