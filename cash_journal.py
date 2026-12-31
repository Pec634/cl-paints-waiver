"""Physical cash transfers, event denomination outcomes and combined cash history."""
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import secrets
from zoneinfo import ZoneInfo
from flask import abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError
from booking_cashup import CLOSE_FIELDS, DENOMINATIONS, money, read_counts
from staff_permissions import recorded_actor

LOCATIONS = {'till': 'Till', 'safe': 'Safe', 'bank': 'Bank', 'other': 'Other cash source / use'}
PAYMENT_LOCATIONS = dict(LOCATIONS, sumup='SumUp bank account')
FLOAT_OUTCOMES = {
    'short': 'Went ahead without the required denominations',
    'met': 'Went ahead with the required denominations',
    'plan_short': 'Decision to go ahead with a denomination shortage',
}


def define_model(db):
    class CashMovement(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        event_id = db.Column(db.Integer, db.ForeignKey('event.id'), nullable=True)
        token = db.Column(db.String(64), unique=True, nullable=False)
        kind = db.Column(db.String(20), nullable=False)
        source = db.Column(db.String(20), nullable=False)
        destination = db.Column(db.String(20), nullable=False)
        amount = db.Column(db.Numeric(10, 2), nullable=False)
        opening_till = db.Column(db.Numeric(10, 2))
        opening_safe = db.Column(db.Numeric(10, 2))
        reason = db.Column(db.String(1000), nullable=False)
        checked_by = db.Column(db.String(255), nullable=False)
        recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
        payment_date = db.Column(db.Date)
        payment_method = db.Column(db.String(30))
    return CashMovement


def define_till_count_model(db):
    class TillDenominationRecord(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        kind = db.Column(db.String(10), nullable=False, index=True)
        counts_json = db.Column(db.Text, nullable=False)
        total = db.Column(db.Numeric(10, 2), nullable=False)
        expected_total = db.Column(db.Numeric(10, 2))
        cash_version = db.Column(db.String(64), nullable=False)
        checked_by = db.Column(db.String(255), nullable=False)
        note = db.Column(db.String(1000), nullable=False, default='')
        recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

        @property
        def counts(self):
            return json.loads(self.counts_json)
    return TillDenominationRecord


def define_event_float_outcome_model(db):
    class EventFloatOutcome(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        event_key = db.Column(db.String(64), nullable=False)
        revision = db.Column(db.Integer, nullable=False)
        event_name = db.Column(db.Text, nullable=False)
        event_date = db.Column(db.Date, nullable=True)
        outcome = db.Column(db.String(10), nullable=False)
        note = db.Column(db.String(1000), nullable=False)
        recorded_by = db.Column(db.String(255), nullable=False)
        recorded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
        __table_args__ = (db.UniqueConstraint('event_key', 'revision'),)

    return EventFloatOutcome


def register(app, db, Movement, Cashup, Setting, TillCount, FloatOutcome, admin_required,
             Event, Booking, PaymentEntry, booking_schedule, Allocation=None):
    def lock():
        key = 'cash_journal_lock'
        if not db.session.get(Setting, key):
            # A savepoint preserves the caller's transaction if another worker creates it.
            try:
                with db.session.begin_nested():
                    db.session.add(Setting(key=key, value='1'))
                    db.session.flush()
            except IntegrityError:
                pass
        Setting.query.filter_by(key=key).with_for_update().one()

    def latest_checks():
        ids = db.session.query(db.func.max(Cashup.id)).group_by(Cashup.booking_id, Cashup.event_index, Cashup.event_date)
        return Cashup.query.filter(Cashup.id.in_(ids)).all()

    def position():
        physical = []
        checks = latest_checks()
        first_closed_ids = (db.session.query(db.func.min(Cashup.id)).filter_by(phase='Closed')
                            .group_by(Cashup.booking_id, Cashup.event_index, Cashup.event_date))
        first_closings = {(row.booking_id, row.event_index, row.event_date): (row.recorded_at, row.id)
                          for row in Cashup.query.filter(Cashup.id.in_(first_closed_ids))}
        for row in checks:
            if row.phase != 'Closed' or row.values.get('no_cash_handled'):
                continue
            first_at, first_id = first_closings[row.booking_id, row.event_index, row.event_date]
            physical.append((first_at, first_id, row))
        baseline = max(physical, key=lambda item: (item[0], item[1])) if physical else None
        opening = Movement.query.filter_by(kind='opening').order_by(Movement.id).first()
        if baseline:
            at, _, row = baseline
            till, safe = money(row.values['closing_till']), money(row.values['closing_safe'])
        elif opening:
            at, row = opening.recorded_at, None
            till, safe = opening.opening_till, opening.opening_safe
        else:
            at, row, till, safe = None, None, None, None
        physical_records = Movement.query.filter(db.or_(Movement.kind == 'opening',
            db.and_(Movement.kind.in_(('transfer', 'pitch_fee', 'cash_check')),
                db.or_(Movement.source.in_(('till', 'safe')), Movement.destination.in_(('till', 'safe'))))))
        moves = physical_records.filter(Movement.kind != 'opening')
        if at is not None:
            moves = moves.filter(Movement.recorded_at > at)
        applied = []
        till_changed = False
        for movement in moves.order_by(Movement.id).all():
            if till is None:
                raise ValueError('Record initial cash counts before adding transfers.')
            till += movement.amount * ((movement.destination == 'till') - (movement.source == 'till'))
            safe += movement.amount * ((movement.destination == 'safe') - (movement.source == 'safe'))
            applied.append(movement.id)
            till_changed |= 'till' in (movement.source, movement.destination)
        last = physical_records.order_by(Movement.id.desc()).first()
        version = f'{row.id if row else 0}:{last.id if last else 0}'
        pos_ledger = app.extensions.get('pos_ledger')
        pos_cash = pos_ledger.cash_since(at) if pos_ledger and till is not None else None
        if pos_cash and pos_cash['count']:
            till += pos_cash['amount']
            version += ':pos:'+pos_cash['version']
            till_changed = True
        return dict(till=till, safe=safe, version=version, movement_ids=applied, baseline=row,
                    till_changed=till_changed,
                    has_movements=last is not None or bool(pos_cash and pos_cash['count']),
                    active=any(item.phase != 'Closed' for item in checks))

    app.extensions['cash_journal_position'] = position
    app.extensions['cash_journal_lock'] = lock

    def till_view(state=None):
        state = state or position()
        target = TillCount.query.filter_by(kind='target').order_by(TillCount.id.desc()).first()
        counted = TillCount.query.filter_by(kind='count').order_by(TillCount.id.desc()).first()
        current = counted.counts if counted else None
        at = counted.recorded_at if counted else None
        source = 'Till count' if counted else ''
        fresh = bool(counted and counted.cash_version == state['version'] and not state['active'])
        baseline = state['baseline']
        if baseline and baseline.values.get('denominations', {}).get('closing_till') is not None and (not at or baseline.recorded_at > at):
            current = baseline.values['denominations']['closing_till']
            at, source = baseline.recorded_at, 'Event closing till count'
            fresh = not state['till_changed'] and not state['active']
        safe_counts = baseline.values.get('denominations', {}).get('closing_safe') if baseline else None
        safe_fresh = safe_counts is not None and not state['active']
        if safe_fresh and state['movement_ids']:
            safe_fresh = not Movement.query.filter(Movement.id.in_(state['movement_ids']),
                db.or_(Movement.source == 'safe', Movement.destination == 'safe')).first()
        rows = []
        for pence, label in DENOMINATIONS:
            desired = (target.counts if target else {}).get(str(pence), 0)
            actual = (current or {}).get(str(pence), 0)
            safe_quantity = safe_counts.get(str(pence), 0) if safe_counts is not None else None
            rows.append(dict(pence=pence, label=label, desired=desired, actual=actual,
                safe_quantity=safe_quantity, safe_value=Decimal(safe_quantity)*pence/100 if safe_quantity is not None else None,
                short=max(0, desired-actual), surplus=max(0, actual-desired)))
        current_total = sum(Decimal(row['actual'])*row['pence']/100 for row in rows) if current is not None else None
        return dict(target=target, counted=counted, current=current, current_at=at, source=source, fresh=fresh, rows=rows,
            active=state['active'], discrepancy=(current_total - state['till']
                if current_total is not None and state['till'] is not None else None),
            safe_fresh=safe_fresh, safe_count_at=baseline.recorded_at if safe_counts is not None else None,
            current_total=current_total,
            short_total=sum(Decimal(row['short'])*row['pence']/100 for row in rows))

    app.extensions['till_float_view'] = till_view

    def event_float_key(event):
        if event.booking_id and event.booking_day_number and event.event_date:
            return f'b:{event.booking_id}:{event.booking_day_number - 1}:{event.event_date.isoformat()}'
        return f'e:{event.id}'

    def event_float_choices(today, planning=False):
        saved_events = Event.query.filter(Event.event_date >= today if planning else
            db.or_(Event.event_date.is_(None), Event.event_date <= today))
        choices = {}
        for event in saved_events:
            key = event_float_key(event)
            choices[key] = dict(key=key, name=event.name, date=event.event_date)
        for booking in Booking.query.filter_by(status='Accepted'):
            for index, event in enumerate(booking_schedule(booking)):
                try:
                    day = date.fromisoformat(event.get('date', ''))
                except (TypeError, ValueError):
                    continue
                if (day >= today if planning else day <= today):
                    label = event.get('event_type') or 'Booking'
                    name = f'{label} · {booking.public_reference} · Day {index + 1}'
                    key = f'b:{booking.id}:{index}:{day.isoformat()}'
                    choices.setdefault(key, dict(key=key, name=name, date=day))
        choices = list(choices.values())
        choices.sort(key=lambda choice: choice['name'].casefold())
        choices.sort(key=lambda choice: choice['date'] or date.min, reverse=not planning)
        return choices

    def latest_outcome(event_key):
        return FloatOutcome.query.filter_by(event_key=event_key).order_by(FloatOutcome.revision.desc()).first()

    def event_float_view(today, *, selected_key='', show_recent=False, planning=False):
        choices = event_float_choices(today, planning)
        choice_keys = {choice['key'] for choice in choices}
        selected_key = selected_key if selected_key in choice_keys else ''
        recent = []
        if show_recent:
            latest = db.session.query(db.func.max(FloatOutcome.id)).group_by(FloatOutcome.event_key)
            recent = FloatOutcome.query.filter(FloatOutcome.id.in_(latest)).order_by(FloatOutcome.id.desc()).limit(5).all()
        return dict(choices=choices, choice_keys=choice_keys, recent=recent, labels=FLOAT_OUTCOMES, planning=planning,
                    selected_key=selected_key, selected_record=latest_outcome(selected_key) if selected_key else None,
                    csrf=session.setdefault('cash_journal_csrf', secrets.token_urlsafe(32)))

    app.extensions['event_float_view'] = event_float_view

    @app.post('/admin/cash-movements/event-float-outcome')
    @admin_required
    def admin_event_float_outcome():
        csrf = session.get('cash_journal_csrf', '')
        if not csrf or not secrets.compare_digest(csrf, request.form.get('csrf_token', '')):
            abort(400)
        dashboard = request.form.get('return_to') == 'dashboard'
        planning = request.form.get('return_to') == 'preflight'
        event_key = request.form.get('event_key', '')
        outcome = request.form.get('outcome', '')
        note = request.form.get('note', '').strip()
        today = datetime.now(ZoneInfo('Europe/London')).date()
        event = next((choice for choice in event_float_choices(today, planning) if choice['key'] == event_key), None)
        try:
            if not event:
                raise ValueError('Choose an upcoming event.' if planning else 'Choose an event scheduled for today or earlier.')
            if outcome not in (('plan_short',) if planning else ('short', 'met')) or len(note) > 1000:
                raise ValueError('Choose a denomination outcome and keep the note within 1,000 characters.')
            lock()
            if planning:
                view = till_view()
                if not view['target'] or not view['fresh'] or not view['short_total']:
                    raise ValueError('Save a current till count that shows a denomination shortage before recording this decision.')
            previous = latest_outcome(event_key)
            if planning and previous and previous.outcome != 'plan_short':
                raise ValueError('An outcome has already been recorded for this event.')
            if not previous or (previous.outcome, previous.note) != (outcome, note):
                db.session.add(FloatOutcome(event_key=event_key, revision=previous.revision + 1 if previous else 1,
                    event_name=event['name'], event_date=event['date'], outcome=outcome, note=note,
                    recorded_by=recorded_actor('Portal administrator')))
            db.session.commit()
            flash('Event denomination outcome saved.', 'event-float-success' if dashboard else 'success')
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            message = 'The event outcome changed. Review it and try again.' if isinstance(exc, IntegrityError) else str(exc)
            flash(message, 'event-float-error' if dashboard else 'error')
        return redirect(url_for('admin_dashboard' if dashboard else 'admin_cash_movements',
                                preflight=1 if planning else None, float_event=event['key'] if event else None,
                                _anchor='event-float-outcome'))

    @app.post('/admin/cash-movements/till-count')
    @admin_required
    def admin_till_denominations():
        csrf = session.get('cash_journal_csrf', '')
        if not csrf or not secrets.compare_digest(csrf, request.form.get('csrf_token', '')):
            abort(400)
        Cashup.query.order_by(Cashup.id).with_for_update().first()
        lock()
        state = position()
        kind = request.form.get('kind')
        if kind not in ('target', 'count'):
            abort(400)
        try:
            previous = TillCount.query.filter_by(kind=kind).order_by(TillCount.id.desc()).first()
            if request.form.get('record_version', '') != (str(previous.id) if previous else ''):
                raise ValueError('This denomination record changed. Reload before saving again.')
            if kind == 'count' and (state['active'] or request.form.get('cash_version') != state['version']):
                raise ValueError('Cash records changed or an event sheet is open. Close the event sheet and reload before counting here.')
            counts, total = read_counts(request.form, 'till')
            checker, note = request.form.get('checked_by', '').strip(), request.form.get('note', '').strip()
            if not checker or len(checker) > 255 or len(note) > 1000:
                raise ValueError('Enter the checker name (up to 255 characters) and keep notes within 1,000 characters.')
            if kind == 'count' and state['till'] is not None and total != state['till'] and not note:
                raise ValueError('Explain the difference between the counted till and expected balance in the notes.')
            db.session.add(TillCount(kind=kind, counts_json=json.dumps(counts), total=total,
                expected_total=state['till'] if kind == 'count' else None, cash_version=state['version'], checked_by=checker, note=note))
            db.session.commit()
            flash('Default till float saved.' if kind == 'target' else 'Till denomination count saved. Expected balances and money movements were not changed.', 'success')
        except (ValueError, IntegrityError) as exc:
            db.session.rollback()
            flash(str(exc) if not isinstance(exc, IntegrityError) else 'The count changed. Reload before saving.', 'error')
        if request.args.get('preflight') == '1':
            return redirect(url_for('admin_cash_movements', preflight=1, _anchor='till-float'))
        return redirect(url_for('admin_cash_movements'))

    @app.route('/admin/cash-movements', methods=['GET', 'POST'])
    @admin_required
    def admin_cash_movements():
        closed_event = None
        linked_event = None
        fee_booking = None
        fee_booking_id = request.args.get('fee_booking', type=int)
        if fee_booking_id:
            if Allocation is None or not app.extensions['pos_access'].allowed('admin_booking_detail'):
                abort(403)
            fee_booking = db.get_or_404(Booking, fee_booking_id)
        today = datetime.now(ZoneInfo('Europe/London')).date()

        preflight = request.args.get('preflight') == '1' and not request.args.get('closed_event')
        if request.args.get('event_id'):
            linked_event = db.get_or_404(Event, request.args.get('event_id', type=int))
        if request.args.get('closed_event'):
            if fee_booking:
                abort(400)
            closed_event = db.get_or_404(Event, request.args.get('closed_event', type=int))
            if closed_event.status != 'Closed' or not app.extensions['kiosk_public_event'](closed_event):
                abort(404)
            linked_event = closed_event
        csrf = session.setdefault('cash_journal_csrf', secrets.token_urlsafe(32))
        if request.method == 'POST':
            if not secrets.compare_digest(csrf, request.form.get('csrf_token', '')):
                abort(400)
            token = request.form.get('movement_token', '')
            if token != session.get('cash_movement_token'):
                abort(409, 'Reload the cash journal before recording a transfer.')
            Cashup.query.order_by(Cashup.id).with_for_update().first()
            lock()
            if Movement.query.filter_by(token=token).first():
                flash('This cash movement is already recorded.', 'success')
                return redirect(url_for('admin_cash_movements'))
            state = position()
            action = request.form.get('action')
            try:
                if request.form.get('version') != state['version']:
                    raise ValueError('Cash records changed. Review the latest balances before saving.')
                transfer_counts = None
                adjusted_count = None
                selected_allocations = []
                fee_uploads = []
                if action == 'pitch_link':
                    if not fee_booking:
                        abort(400)
                    existing = Movement.query.filter_by(id=request.form.get('existing_movement', type=int), kind='pitch_fee',
                        event_id=None).with_for_update().first()
                    if not existing or Allocation.query.filter_by(movement_id=existing.id).first():
                        raise ValueError('Choose an existing unallocated pitch fee record.')
                    selected = app.extensions['pitch_fee_allocate'](fee_booking, request.form, existing.amount)
                    app.extensions['pitch_fee_save_allocations'](fee_booking, existing, selected)
                    db.session.commit()
                    flash('Existing pitch fee linked. No new money movement was recorded.', 'success')
                    return redirect(url_for('admin_booking_detail', booking_id=fee_booking.id, _anchor='pitch-fee-tracker'))

                payment_event = None
                if action in ('pitch_fee', 'till_sheet') and request.form.get('event_id') and not fee_booking:
                    payment_event = db.session.get(Event, request.form.get('event_id', type=int))
                    if not payment_event:
                        raise ValueError('Choose a valid event for this payment.')
                bank_pitch = action in ('pitch_fee', 'till_sheet', 'pitch_refund') and request.form.get('source') in ('sumup','bank')
                if state['active'] and not bank_pitch:
                    raise ValueError('An event cash sheet is open or in draft. Record this movement on that sheet, or close it before making a non-event transfer.')
                reason, checker = request.form.get('reason', '').strip(), request.form.get('checked_by', '').strip()
                if action == 'float_transfer':
                    reason = 'Confirmed denomination movement for the till float'
                    checker = recorded_actor('Portal administrator')
                if not reason or len(reason) > 1000 or not checker or len(checker) > 255:
                    raise ValueError('Enter a reason (up to 1,000 characters) and the person recording/checking the cash (up to 255).')
                if action in ('pitch_fee', 'till_sheet', 'pitch_refund'):
                    source = request.form.get('source')
                    if source not in (('till', 'sumup', 'bank') if fee_booking else ('till', 'sumup')):
                        raise ValueError('Choose Till, Bank or SumUp bank account.')
                    if action == 'pitch_refund' and (not fee_booking or source == 'till'):
                        raise ValueError('Record refunds received into a bank account here. Cash refunds must be reconciled through the cash sheet.')
                    try:
                        payment_date = date.fromisoformat(request.form.get('payment_date') or today.isoformat())
                    except ValueError:
                        raise ValueError('Enter a valid payment date.')
                    if payment_date > today:
                        raise ValueError('The payment date cannot be in the future.')
                    if source == 'till' and payment_date != today:
                        raise ValueError('For prior till payments link the original record to avoid changing physical cash twice.')
                    method = request.form.get('payment_method') or ('Cash' if source == 'till' else 'Not specified')
                    if method not in ('Cash','Card','Bank transfer','Not specified') or (source == 'till' and method != 'Cash') or (source != 'till' and method == 'Cash'):
                        raise ValueError('Choose a payment method that matches the source.')

                    if source == 'till':
                        if state['till'] is None:
                            raise ValueError('Set initial cash balances before paying a pitch fee from the till.')
                        previous = TillCount.query.filter_by(kind='count').order_by(TillCount.id.desc()).first()
                        if request.form.get('pitch_count_version', '') != (str(previous.id) if previous else ''):
                            raise ValueError('The till count changed. Reload before recording this payment.')
                        if request.form.get('remaining_checked') != 'yes':
                            raise ValueError('Count and confirm the cash remaining in the till.')
                        used, amount = read_counts(request.form, 'pitch_used')
                        remaining, remaining_total = read_counts(request.form, 'pitch_remaining')
                        if amount <= 0 and action != 'till_sheet':
                            raise ValueError('Enter the notes and coins used to pay the pitch fee.')
                        if amount > state['till']:
                            raise ValueError('The pitch fee exceeds the expected till cash. Check the cash history first.')
                        discrepancy_note = request.form.get('discrepancy_note', '').strip()
                        if len(discrepancy_note) > 1000 or (remaining_total != state['till'] - amount and not discrepancy_note):
                            raise ValueError('Explain any difference in the remaining till count (up to 1,000 characters).')
                    else:
                        amount = money(request.form.get('amount'))
                        if amount <= 0:
                            raise ValueError('Enter a positive pitch fee.')
                    if fee_booking:
                        if action == 'till_sheet':
                            abort(400)
                        selected_allocations = app.extensions['pitch_fee_allocate'](fee_booking, request.form, amount, refund=action=='pitch_refund')
                    if app.extensions.get('pitch_fee_read_documents'):
                        fee_uploads = app.extensions['pitch_fee_read_documents']()
                        if not amount and fee_uploads:
                            raise ValueError('Record a positive pitch fee before attaching documents.')
                    movement = Movement(token=token, kind='pitch_refund' if action == 'pitch_refund' else 'cash_check' if source == 'till' and amount == 0 else 'pitch_fee',
                        source=source, destination='other', amount=amount, reason=reason, checked_by=checker,
                        event_id=payment_event.id if payment_event else None, payment_date=payment_date, payment_method=method)
                elif action == 'opening':
                    if state['till'] is not None:
                        raise ValueError('A cash starting point already exists. Record a transfer rather than replacing balances.')
                    movement = Movement(token=token, kind='opening', source='other', destination='other', amount=0,
                        opening_till=money(request.form.get('opening_till')), opening_safe=money(request.form.get('opening_safe')),
                        reason=reason, checked_by=checker)
                elif action in ('transfer', 'denomination_transfer', 'float_transfer'):
                    source, destination = request.form.get('source'), request.form.get('destination')
                    if action == 'float_transfer':
                        view = till_view(state)
                        pence = request.form.get('pence', type=int)
                        row = next((item for item in view['rows'] if item['pence'] == pence), None)
                        if (not view['fresh'] or not view['target'] or not row
                                or request.form.get('counted', type=int) != row['actual']
                                or request.form.get('target', type=int) != row['desired']):
                            raise ValueError('The float count or target changed. Review the latest figures before confirming.')
                        quantity = request.form.get('quantity', type=int)
                        remaining = row['short'] or row['surplus']
                        if request.form.get('moved') != 'yes' or quantity is None or not 1 <= quantity <= min(remaining, 999999):
                            raise ValueError('Enter how many notes or coins you moved, up to the quantity still needed, then tick Moved.')
                        source, destination = ('safe', 'till') if row['short'] else ('till', 'safe')
                        transfer_counts = {str(pence): quantity}
                        amount = money(Decimal(pence * quantity) / 100)
                    elif action == 'denomination_transfer':
                        if source not in ('till', 'safe'):
                            raise ValueError('Choose Till to Safe or Safe to Till.')
                        destination = 'safe' if source == 'till' else 'till'
                        checked_counts = {f'denom_transfer_{pence}': request.form.get(f'denom_transfer_{pence}', '0')
                            for pence, _ in DENOMINATIONS if request.form.get(f'transferred_{pence}') == 'yes'}
                        transfer_counts, amount = read_counts(checked_counts, 'transfer')
                        if amount <= 0:
                            raise ValueError('Enter a quantity and tick at least one denomination you moved.')
                    else:
                        amount = money(request.form.get('amount'))
                    if state['till'] is None or amount <= 0 or source not in LOCATIONS or destination not in LOCATIONS or source == destination:
                        raise ValueError('Choose different source/destination locations and enter a positive amount.')
                    if source not in ('till', 'safe') and destination not in ('till', 'safe'):
                        raise ValueError('A cash transfer must involve the till or safe.')
                    if transfer_counts is not None:
                        if action != 'float_transfer':
                            view = till_view(state)
                        if view['fresh']:
                            sign = 1 if destination == 'till' else -1
                            candidate = {str(pence): view['current'].get(str(pence), 0)
                                + sign * transfer_counts.get(str(pence), 0) for pence, _ in DENOMINATIONS}
                            if min(candidate.values()) >= 0:
                                adjusted_count = candidate
                    if source in ('till', 'safe') and amount > state[source]:
                        raise ValueError('The amount exceeds the expected cash available at the source. Check the cash history first.')
                    movement = Movement(token=token, kind='transfer', source=source, destination=destination,
                        amount=amount, reason=reason, checked_by=checker)
                else:
                    abort(400)
                db.session.add(movement)
                if fee_uploads:
                    app.extensions['pitch_fee_save_documents'](movement, fee_uploads)
                if selected_allocations:
                    app.extensions['pitch_fee_save_allocations'](fee_booking, movement, selected_allocations)
                if transfer_counts is not None:
                    db.session.flush()
                    db.session.add(TillCount(kind='transfer', counts_json=json.dumps(transfer_counts),
                        total=amount, cash_version=f'transfer:{movement.id}', checked_by=checker, note=reason))
                    if adjusted_count is not None:
                        version = state['version'].split(':')
                        version[1] = str(movement.id)
                        db.session.add(TillCount(kind='count', counts_json=json.dumps(adjusted_count),
                            total=sum(Decimal(key)*count/100 for key, count in adjusted_count.items()),
                            expected_total=state['till'] + sign * amount, cash_version=':'.join(version),
                            checked_by=checker, note=f'Till quantities updated by cash transfer #{movement.id}'))
                if action in ('pitch_fee', 'till_sheet') and source == 'till':
                    db.session.flush()
                    cash_version = position()['version']
                    db.session.add(TillCount(kind='fee_used', counts_json=json.dumps(used), total=amount,
                        expected_total=state['till'], cash_version=cash_version, checked_by=checker, note=reason))
                    db.session.add(TillCount(kind='count', counts_json=json.dumps(remaining), total=remaining_total,
                        expected_total=state['till'] - amount, cash_version=cash_version, checked_by=checker,
                        note=discrepancy_note or f'Till counted after cash record #{movement.id}'))
                db.session.commit()
                if fee_booking:
                    flash('Pitch fee refund recorded.' if action == 'pitch_refund' else 'Pitch fee payment recorded.', 'success')
                    return redirect(url_for('admin_booking_detail', booking_id=fee_booking.id, _anchor='pitch-fee-tracker'))
                flash('Till cash sheet saved. Review the float transfer guidance below.' if action == 'till_sheet' else 'Pitch fee payment recorded.' if action == 'pitch_fee' else 'Cash record saved. Booking payments and sales income were not changed.', 'success')
                if action == 'till_sheet':
                    return redirect(url_for('admin_cash_movements', show_float=1, _anchor='till-float'))
                if action in ('denomination_transfer', 'float_transfer'):
                    anchor = 'float-denomination-' + str(request.form.get('pence', type=int)) if action == 'float_transfer' else 'till-float'
                    return redirect(url_for('admin_cash_movements', show_float=1, preflight=1 if preflight else None, _anchor=anchor))
                return redirect(url_for('admin_cash_movements'))
            except (ValueError, IntegrityError) as exc:
                db.session.rollback()
                flash(str(exc) if not isinstance(exc, IntegrityError) else 'This movement was already saved. Reload the journal.', 'error')
                if action == 'float_transfer':
                    return redirect(url_for('admin_cash_movements', show_float=1, preflight=1 if preflight else None))
        state = position()
        float_view = till_view(state)
        direction = request.args.get('direction')
        denomination = request.args.get('pence', type=int)
        suggested_counts = {}
        if direction in ('safe', 'till') and float_view['fresh'] and float_view['target']:
            row = next((item for item in float_view['rows'] if item['pence'] == denomination), None)
            if row:
                quantity = row['short'] if direction == 'safe' else row['surplus']
                if direction == 'safe' and float_view['safe_fresh']:
                    quantity = min(quantity, row['safe_quantity'])
                suggested_counts[denomination] = quantity
        token = session.setdefault('cash_movement_token', secrets.token_urlsafe(32))
        # Keep the last submission token for retry detection; replace it only on a subsequent GET.
        if request.method == 'GET' and Movement.query.filter_by(token=token).first():
            token = session['cash_movement_token'] = secrets.token_urlsafe(32)
        history = []
        fee_counts = {}
        for used in TillCount.query.filter_by(kind='fee_used').all():
            remaining = TillCount.query.filter_by(kind='count', cash_version=used.cash_version).order_by(TillCount.id).first()
            fee_counts[int(used.cash_version.rsplit(':', 1)[1])] = dict(used=used, remaining=remaining)
        allocation_map = {}
        if Allocation is not None:
            for allocation in Allocation.query.all():
                allocation_map.setdefault(allocation.movement_id, []).append(allocation)
        zone = ZoneInfo('Europe/London')
        for item in Movement.query.all():
            at = datetime.combine(item.payment_date, datetime.min.time(), tzinfo=zone).astimezone(ZoneInfo('UTC')).replace(tzinfo=None) if item.payment_date else item.recorded_at
            history.append(dict(at=at, kind=item.kind, movement=item, sheet=None))
        transfer_counts_by_id = {int(item.cash_version.split(':')[-1]): item.counts
            for item in TillCount.query.filter_by(kind='transfer')}
        for sheet in latest_checks():
            history.append(dict(at=sheet.recorded_at, kind='event', movement=None, sheet=sheet))
        for count in TillCount.query.filter(TillCount.kind.in_(('target', 'count'))).all():
            history.append(dict(at=count.recorded_at, kind='denominations', movement=None, sheet=None, count=count))
        for outcome in FloatOutcome.query.all():
            history.append(dict(at=outcome.recorded_at, kind='float_outcome', movement=None, outcome=outcome))
        start, end = request.args.get('start', ''), request.args.get('end', '')
        receipts = db.session.query(PaymentEntry, Booking).join(
            Booking, Booking.id == PaymentEntry.booking_id).filter(PaymentEntry.kind == 'payment', PaymentEntry.method == 'Cash')
        try:
            zone = ZoneInfo('Europe/London')
            if start:
                first = datetime.strptime(start, '%Y-%m-%d').replace(tzinfo=zone).astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
                history = [item for item in history if item['at'] >= first]
                receipts = receipts.filter(PaymentEntry.paid_date >= datetime.strptime(start, '%Y-%m-%d').date())
            if end:
                last = (datetime.strptime(end, '%Y-%m-%d')+timedelta(days=1)).replace(tzinfo=zone).astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
                history = [item for item in history if item['at'] < last]
                receipts = receipts.filter(PaymentEntry.paid_date <= datetime.strptime(end, '%Y-%m-%d').date())
            if start and end and start > end:
                raise ValueError()
        except ValueError:
            abort(400, 'Choose a valid date range.')
        for entry, booking in receipts.order_by(PaymentEntry.id.desc()):
            received = datetime.combine(entry.paid_date, datetime.min.time(), tzinfo=zone)
            history.append(dict(at=received.astimezone(ZoneInfo('UTC')).replace(tzinfo=None),
                kind='booking_receipt', movement=None, entry=entry, reference=booking.public_reference))
        missing_only = request.args.get('fee_documents') == 'missing'
        if missing_only:
            from sqlalchemy import select
            Document = db.metadata.tables.get('pitch_fee_document')
            documented=set(db.session.scalars(select(Document.c.movement_id).distinct())) if Document is not None else set()
            history=[item for item in history if item.get('movement') and item['movement'].kind in ('pitch_fee','pitch_refund') and item['movement'].id not in documented]
        history.sort(key=lambda item: item['at'], reverse=True)
        page = max(1, request.args.get('page', 1, type=int))
        selected_float_event = request.args.get('float_event', '')
        if not selected_float_event and linked_event:
            selected_float_event = event_float_key(linked_event)
        response = app.make_response(render_template('admin_cash_movements.html', state=state,
            history=history[(page-1)*25:page*25], has_next=len(history)>page*25, page=page,
            start=start, end=end, missing_only=missing_only, csrf=csrf, movement_token=token, locations=PAYMENT_LOCATIONS,
            transfer_locations=LOCATIONS, cash_fields=CLOSE_FIELDS,
            till_float=float_view, fee_counts=fee_counts, denominations=DENOMINATIONS,
            suggested_counts=suggested_counts,
            transfer_counts_by_id=transfer_counts_by_id,
            preflight=preflight, event_float=event_float_view(datetime.now(zone).date(), selected_key=selected_float_event,
                                                            planning=preflight),
            closed_event=closed_event, linked_event=linked_event,
            fee_booking=fee_booking, fee_tracker=app.extensions['pitch_fee_tracker'](fee_booking) if fee_booking else None,
            fee_day=request.args.get('fee_day', type=int), fee_refund=request.args.get('refund') == '1',
            fee_today=today, fee_actor=recorded_actor('Portal administrator'), allocation_map=allocation_map,
            unallocated_fees=Movement.query.filter_by(kind='pitch_fee', event_id=None).filter(~Movement.id.in_(allocation_map)).order_by(Movement.recorded_at.desc()).all() if fee_booking else [],
            event_names={event.id: event.name for event in Event.query.all()},
            payment_events=Event.query.order_by(Event.event_date.desc(), Event.id.desc()).all()))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
