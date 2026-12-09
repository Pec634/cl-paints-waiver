"""Operational tools: payment ledger, availability, reminders and enquiry workflow."""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from contextlib import closing
from io import BytesIO
import json
import os
import secrets
import sqlite3
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo
from flask import abort, flash, redirect, render_template, request, session, url_for, send_file
from sqlalchemy.exc import IntegrityError
import click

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

        @property
        def calendar_label(self):
            if self.kind == 'client_hold':
                return 'Provisional hold' + (f' · {self.client.account_number}' if self.client else '')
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
    def summary(booking):
        plan = db.session.get(Plan, booking.id)
        entries = Entry.query.filter_by(booking_id=booking.id).order_by(Entry.recorded_at.desc()).all()
        total = booking.total_event_cost + booking.travel_charge
        paid = sum((e.amount if e.kind == 'payment' else -e.amount for e in entries), Decimal(0))
        from payment_workflow import standard_deposit
        deposit = plan.deposit if plan else standard_deposit(total) if booking.payment_preference == '50% deposit' else Decimal(0)
        balance_due_override = plan.balance_due if plan else None
        return dict(total=total, paid=paid, outstanding=max(Decimal(0), total-paid), credit=max(Decimal(0), paid-total),
            has_plan=plan is not None,
            deposit=deposit, deposit_due=plan.deposit_due if plan else None,
            balance_due=balance_due_override or booking.event_date, balance_due_override=balance_due_override, entries=entries)
    def payment_fields(booking):
        data = summary(booking)
        return {'Payments received': f'£{data["paid"]:.2f}', 'Balance outstanding': f'£{data["outstanding"]:.2f}',
                'Deposit requested': f'£{data["deposit"]:.2f}', 'Deposit due': str(data['deposit_due'] or 'Not set'),
                'Balance due': str(data['balance_due'] or 'Not set')}
    app.extensions['payment_summary'] = summary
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
        booking = Booking.query.filter_by(id=booking_id).with_for_update().first_or_404()
        if request.method == 'POST':
            check()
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
                if request.form.get('action') == 'plan':
                    deposit = money(request.form.get('deposit','0'))
                    if deposit > summary(booking)['total']:
                        raise ValueError('Deposit cannot exceed the estimated total.')
                    plan = db.session.get(Plan, booking.id)
                    if not plan:
                        plan = Plan(booking_id=booking.id)
                        db.session.add(plan)
                    plan.deposit = deposit
                    plan.deposit_due = parse_date(request.form.get('deposit_due',''))
                    plan.balance_due = parse_date(request.form.get('balance_due',''))
                    balance_due = plan.balance_due or booking.event_date
                    if plan.deposit_due and balance_due and plan.deposit_due > balance_due:
                        raise ValueError('The deposit due date must be before the balance due date.')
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
                    if method not in ('SumUp', 'Cash'):
                        raise ValueError('Choose SumUp or Cash as the payment method.')
                    note = request.form.get('note','').strip()
                    reference = request.form.get('receipt_reference', '').strip()
                    if reference:
                        if len(reference) > 200 or len(reference.splitlines()) != 1:
                            raise ValueError('Enter the receipt or transfer reference on one line using up to 200 characters.')
                        note = f'Receipt or transfer reference: {reference}' + (f'\n{note}' if note else '')
                    paid_date = parse_date(request.form.get('paid_date',''))
                    if not method or len(method)>100 or len(note)>500 or not paid_date or paid_date>datetime.now(ZoneInfo('Europe/London')).date():
                        raise ValueError('Enter a payment method and valid past or current payment date; keep notes under 501 characters.')
                    db.session.add(Entry(booking_id=booking.id,token=token,amount=amount,kind=kind,method=method,note=note,paid_date=paid_date))
                else:
                    abort(400)
                db.session.commit()
                app.extensions['client_booking_updated'](booking,before,schedule)
                flash('Payment records saved; the client has an updated balance.', 'success')
                return redirect(url_for('admin_payments',booking_id=booking.id))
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
            proof_ids=payment_proof_ids(booking.id), show_confirmation=show_confirmation, confirmation_blocker=blocker)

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

        today = datetime.now(ZoneInfo('Europe/London')).date()
        selected = request.args.get('filter', 'outstanding')
        if selected not in ('all','outstanding','deposit','overdue','follow_up','invoice_mismatch','finance_review'): abort(400)
        pending_checkouts = set()
        invoice_sync_issues = {}
        extension_issues = {}
        if selected == 'finance_review':
            pending_checkouts = set(db.session.scalars(db.select(Checkout.booking_id).where(
                Checkout.recorded.is_(False), Checkout.provider_id.is_not(None)).distinct()))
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
        bookings = Booking.query.order_by(Booking.submitted_at.desc()).all()
        invoices = app.extensions['booking_invoices_by_id']([booking.id for booking in bookings])
        for booking in bookings:
            payment = summary(booking)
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
                if booking.id in pending_checkouts:
                    finance_issues.append('An online checkout needs a payment status check.')
            totals['received'] += payment['paid']
            if active: totals['outstanding'] += payment['outstanding']
            if deposit_due: totals['deposits'] += remaining
            if overdue: totals['overdue'] += payment['outstanding']
            match = selected == 'all' or (selected == 'outstanding' and active and payment['outstanding'] > 0) or (selected == 'deposit' and deposit_due) or (selected == 'overdue' and overdue) or (selected == 'invoice_mismatch' and warnings)
            if match or (selected == 'follow_up' and follow_up) or (selected == 'finance_review' and (warnings or finance_issues)):
                rows.append(dict(booking=booking, payment=payment, deposit_remaining=remaining, overdue=overdue,
                                 deposit_due=deposit_due, invoice_amount_warnings=warnings,
                                 follow_up=sorted(follow_up, key=lambda item: item['date']),
                                 finance_issues=finance_issues,
                                 last_reminder=reminders.get(str(booking.id))))
        if selected == 'follow_up':
            rows.sort(key=lambda row: row['follow_up'][0]['date'])
        return render_template('admin_payments_overview.html', rows=rows, totals=totals, selected=selected,
                               today=today, client_csrf=csrf())

    def calendar_rows():
        buffer = int(settings().get('calendar_buffer_minutes','60'))
        rows=[]
        for booking in Booking.query.filter(Booking.status.in_(['Accepted','Under Review','Awaiting Payment'])).all():
            for index, event in enumerate(schedule(booking),1):
                try:
                    start=datetime.fromisoformat(event['date']+'T'+event['start_time'])
                    end=datetime.fromisoformat(event['date']+'T'+event['finish_time'])
                except (KeyError,ValueError,TypeError):
                    continue
                rows.append(dict(booking=booking,event=event,label=booking.public_reference,start=start,end=end,
                    occupied_start=start-timedelta(minutes=buffer),occupied_end=end+timedelta(minutes=buffer),day=index,conflicts=[]))
        for block in Block.query.all():
            label = block.calendar_label if not block.reason else f'{block.calendar_label}: {block.reason}'
            rows.append(dict(booking=None,label=label,block_status=block.calendar_label.split(' · ', 1)[0],
                start=block.starts_at,end=block.ends_at,
                hold_email=block.client.email.strip().lower() if block.kind == 'client_hold' and block.client else None,
                occupied_start=block.starts_at,occupied_end=block.ends_at,day=None,conflicts=[]))
        # Collection games are calendar information, not full-team availability blocks.
        collection_rows=[]
        if 'creates_collection_slots' in app.extensions:
            for slot in app.extensions['creates_collection_slots']():
                start=slot.starts_at.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo('Europe/London')).replace(tzinfo=None)
                end=slot.ends_at.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo('Europe/London')).replace(tzinfo=None)
                collection_rows.append(dict(booking=None,label='CL Creates collection · '+slot.title,start=start,end=end,
                    occupied_start=start,occupied_end=end,day=None,conflicts=[],collection=True))
        def own_hold(block_row, booking_row):
            return (block_row.get('hold_email') and booking_row['booking']
                    and block_row['hold_email'] == (booking_row['booking'].email or '').strip().lower())

        for row in rows:
            if row['booking'] and row['booking'].status in ('Under Review', 'Awaiting Payment'):
                others=[other for other in rows if not other['booking'] or other['booking'].status=='Accepted']
            else:
                others=rows
            row['conflicts']=[other['label'] for other in others if other is not row
                and not own_hold(row, other) and not own_hold(other, row)
                and not (row['booking'] and other['booking'] and row['booking'].id==other['booking'].id and row['day']==other['day'])
                and row['occupied_start']<other['occupied_end'] and other['occupied_start']<row['occupied_end']]
        return sorted(rows+collection_rows,key=lambda row:row['start'])
    app.extensions['calendar_rows']=calendar_rows

    def blocked_time(start, end, client_id=None):
        query = Block.query.filter(Block.starts_at < end, Block.ends_at > start)
        if client_id is not None:
            query = query.filter(db.or_(Block.kind != 'client_hold', Block.client_id.is_(None),
                                        Block.client_id != client_id))
        return query.first() is not None

    def booking_client_id(booking):
        return db.session.query(Account.id).filter(
            db.func.lower(db.func.trim(Account.email)) == booking.email.strip().lower()
        ).scalar() if booking.email else None

    app.extensions.update(blocked_booking_time=blocked_time, booking_calendar_client_id=booking_client_id)

    @app.get('/booking/calendar')
    def client_availability_calendar():
        return render_template('client/availability_calendar.html', today=datetime.now(ZoneInfo('Europe/London')).date().isoformat(), google_maps_api_key=os.environ.get('GOOGLE_MAPS_API_KEY',''))

    @app.route('/admin/calendar',methods=['GET','POST'])
    @admin_required
    def admin_calendar():
        if request.method=='POST':
            check()
            try:
                start=datetime.fromisoformat(request.form.get('starts_at',''))
                end=datetime.fromisoformat(request.form.get('ends_at',''))
                reason=request.form.get('reason','').strip()
                kind = request.form.get('kind', 'unavailable')
                client_id = request.form.get('client_id', type=int) if kind == 'client_hold' else None
                if start.tzinfo or end.tzinfo or end<=start or len(reason)>200:
                    raise ValueError('Choose an end time after the start time and keep notes to 200 characters.')
                if kind not in ('unavailable', 'annual_leave', 'client_hold'):
                    raise ValueError('Choose a valid block reason.')
                if kind == 'client_hold' and (client_id is None or db.session.get(Account, client_id) is None):
                    raise ValueError('Choose the client account this date is held for.')
                db.session.add(Block(starts_at=start,ends_at=end,reason=reason,kind=kind,client_id=client_id))
                db.session.commit()
                flash('Unavailable time added.', 'success')
            except ValueError as error:
                flash(str(error),'error')
            return redirect(url_for('admin_calendar'))
        import calendar
        today = datetime.now(ZoneInfo('Europe/London')).date()
        try:
            month=datetime.strptime(request.args.get('month',today.strftime('%Y-%m')),'%Y-%m')
            if not 1900 <= month.year <= 2100: raise ValueError()
        except ValueError: abort(400)
        rows = sorted(calendar_rows() + app.extensions['booking_drafts'].calendar_rows(today), key=lambda row: row['start'])
        weeks=[]
        for week in calendar.Calendar().monthdatescalendar(month.year,month.month):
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
        clients = Account.query.order_by(Account.first_name, Account.last_name, Account.id).all()
        return render_template('admin_calendar.html',client_csrf=csrf(),blocks=Block.query.order_by(Block.starts_at).all(),
                               block_clients=clients,**context)
    @app.post('/admin/calendar/blocks/<int:block_id>/delete')
    @admin_required
    def delete_availability_block(block_id):
        check()
        block=db.session.get(Block,block_id)
        if block:
            db.session.delete(block)
            db.session.commit()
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
