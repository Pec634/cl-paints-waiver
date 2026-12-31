"""Allocate outgoing pitch-fee journal records to individual booking dates."""
from datetime import date, datetime
import json
import secrets
from zoneinfo import ZoneInfo
from flask import abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError
from staff_permissions import recorded_actor
from decimal import Decimal
from booking_cashup import money

ZERO = Decimal('0.00')


def define_model(db):
    class PitchFeeAllocation(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        movement_id = db.Column(db.Integer, db.ForeignKey('cash_movement.id'), nullable=False, index=True)
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), nullable=False, index=True)
        day_number = db.Column(db.Integer, nullable=False)
        event_date = db.Column(db.Date, nullable=False)
        amount = db.Column(db.Numeric(10,2), nullable=False)
        __table_args__ = (db.UniqueConstraint('movement_id', 'booking_id', 'day_number', 'event_date'),)
    return PitchFeeAllocation


def define_extra_models(db):
    class PitchFeeDeadline(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), nullable=False, index=True)
        day_number = db.Column(db.Integer, nullable=False)
        event_date = db.Column(db.Date, nullable=False)
        due_date = db.Column(db.Date, nullable=False)
        __table_args__ = (db.UniqueConstraint('booking_id','day_number','event_date'),)

    class PitchFeeCorrection(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        movement_id = db.Column(db.Integer, db.ForeignKey('cash_movement.id'), nullable=False, index=True)
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), nullable=False, index=True)
        before_json = db.Column(db.Text, nullable=False)
        after_json = db.Column(db.Text, nullable=False)
        reason = db.Column(db.String(500), nullable=False)
        actor = db.Column(db.String(255), nullable=False)
        created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    return PitchFeeDeadline, PitchFeeCorrection


def register(app, db, Allocation, Movement, Event, schedule, Booking, Deadline, Correction, admin_required):
    def today():
        return datetime.now(ZoneInfo('Europe/London')).date()

    def rows(booking, exclude=None):
        days = []
        all_allocations = db.session.query(Allocation, Movement).join(Movement, Allocation.movement_id == Movement.id).filter(
            Allocation.booking_id == booking.id).order_by(Movement.recorded_at, Movement.id).all()
        events = {e.booking_day_number: e for e in Event.query.filter_by(booking_id=booking.id)}
        assigned_ids = {a.movement_id for a, m in all_allocations}
        legacy = Movement.query.join(Event, Movement.event_id == Event.id).filter(
            Event.booking_id == booking.id, Movement.kind.in_(('pitch_fee','pitch_refund'))).order_by(Movement.id).all()
        unmatched = set(a.id for a, m in all_allocations if m.id != exclude)
        deadlines = {(r.day_number,r.event_date):r.due_date for r in Deadline.query.filter_by(booking_id=booking.id)}
        cutoff = today()
        unmatched_movements = {}
        for number, day in enumerate(schedule(booking), 1):
            required = str(day.get('pitch_fee_required', '')).lower() in ('true','yes','1')
            try:
                event_date = date.fromisoformat(day.get('date',''))
            except (ValueError, TypeError):
                continue
            due = None
            if required and day.get('pitch_fee_amount') not in (None,''):
                try:
                    due = money(day['pitch_fee_amount'])
                except ValueError:
                    pass
            entries = []
            for allocation, movement in all_allocations:
                if movement.id != exclude and allocation.day_number == number and allocation.event_date == event_date:
                    unmatched.discard(allocation.id)
                    entries.append(dict(movement=movement, amount=allocation.amount))
            linked = events.get(number)
            if linked and linked.event_date == event_date:
                entries.extend(dict(movement=m, amount=m.amount if m.kind == 'pitch_fee' else -m.amount)
                               for m in legacy if m.id != exclude and m.event_id == linked.id and m.id not in assigned_ids)
            if not required and not entries:
                continue
            if not required:
                due = ZERO
            paid = sum((item['amount'] for item in entries), ZERO)
            remaining = max(ZERO, due-paid) if due is not None else None
            status = ('unknown' if due is None else 'overpaid' if paid > due else
                      'none' if due == ZERO else 'paid' if remaining == ZERO else
                      'partial' if paid > ZERO else 'unpaid')
            deadline = deadlines.get((number,event_date))
            days.append(dict(number=number, date=event_date, due=due, paid=paid, remaining=remaining,
                             deadline=deadline, overdue=bool(deadline and deadline < cutoff and remaining is not None and remaining > ZERO),
                             status=status, entries=entries, day=day,
                             key=f'{number}_{event_date.isoformat()}'))
        for allocation, movement in all_allocations:
            if allocation.id in unmatched:
                unmatched_movements[movement.id] = movement
        return dict(rows=days, total=sum((r['due'] or ZERO for r in days),ZERO),
                    paid=sum((r['paid'] for r in days),ZERO),
                    remaining=sum((r['remaining'] or ZERO for r in days),ZERO),
                    unknown=sum(r['due'] is None for r in days), unmatched=len(unmatched),
                    unmatched_movements=list(unmatched_movements.values()), overdue=sum(r['overdue'] for r in days))

    def allocate(booking, form, total, refund=False, exclude=None):
        """Validate all submitted allocations against the current schedule under journal lock."""
        current = rows(booking, exclude=exclude)
        allowed = {f"fee_{row['key']}": row for row in current['rows'] if row['due'] is not None}
        if any(key.startswith('fee_') and key not in allowed for key in form):
            raise ValueError('The booking dates or pitch fees changed. Reload before saving.')
        selected = []
        for key, row in allowed.items():
            if not form.get(key):
                continue
            amount = money(form[key])
            if amount == ZERO:
                continue
            limit = row['paid'] if refund else row['remaining']
            if amount > limit:
                raise ValueError(f"Day {row['number']}: amount exceeds the {'recorded payment' if refund else 'outstanding fee'}.")
            selected.append((row, -amount if refund else amount))
        if not selected or sum((abs(amount) for _, amount in selected),ZERO) != total:
            raise ValueError('The amounts allocated to the dates must equal the payment or refund total.')
        if exclude is not None:
            proposed={(r['number'],r['date']):amount for r,amount in selected}
            if any(r['paid'] + proposed.get((r['number'],r['date']),ZERO) < ZERO for r in current['rows']):
                raise ValueError('This correction would leave a date with more refunds than payments. Review those refunds first.')
        return selected

    def save(booking, movement, selected):
        db.session.flush()
        for row, amount in selected:
            db.session.add(Allocation(movement_id=movement.id, booking_id=booking.id, day_number=row['number'],
                                     event_date=row['date'], amount=amount))

    def can_bookings():
        if not app.extensions['pos_access'].allowed('admin_booking_detail'):
            abort(403)

    def check_token():
        token = session.get('pitch_fee_edit_csrf','')
        if not token or not secrets.compare_digest(token, request.form.get('csrf_token','')):
            abort(400)

    def original_allocations(booking, movement):
        allocations = Allocation.query.filter_by(movement_id=movement.id).order_by(Allocation.day_number,Allocation.event_date).all()
        if allocations:
            if any(r.booking_id != booking.id for r in allocations):
                abort(404)
            return [dict(day=r.day_number,date=r.event_date.isoformat(),amount=str(r.amount)) for r in allocations]
        event = db.session.get(Event,movement.event_id) if movement.event_id else None
        if not event or event.booking_id != booking.id or not event.booking_day_number or not event.event_date:
            abort(404)
        return [dict(day=event.booking_day_number,date=event.event_date.isoformat(),
                     amount=str(-movement.amount if movement.kind=='pitch_refund' else movement.amount))]

    @app.context_processor
    def edit_context():
        if request.endpoint == 'admin_booking_detail' and app.extensions['pos_access'].allowed('admin_cash_movements'):
            return dict(pitch_fee_edit_csrf=session.setdefault('pitch_fee_edit_csrf',secrets.token_urlsafe(32)))
        return {}

    @app.post('/admin/bookings/<int:booking_id>/pitch-fees/deadline')
    @admin_required
    def admin_pitch_fee_deadline(booking_id):
        can_bookings()
        check_token()
        app.extensions['cash_journal_lock']()
        booking=Booking.query.filter_by(id=booking_id).with_for_update().first_or_404()
        day=next((r for r in rows(booking)['rows'] if r['key']==request.form.get('day_key')),None)
        if not day or day['due'] is None or day['due'] <= ZERO:
            abort(400)
        deadline=Deadline.query.filter_by(booking_id=booking.id,day_number=day['number'],event_date=day['date']).first()
        try:
            raw=request.form.get('due_date','').strip()
            if raw:
                value=date.fromisoformat(raw)
                if deadline:
                    deadline.due_date=value
                else:
                    db.session.add(Deadline(booking_id=booking.id,day_number=day['number'],event_date=day['date'],due_date=value))
            elif deadline:
                db.session.delete(deadline)
            db.session.commit()
            flash('Pitch fee deadline saved.' if raw else 'Pitch fee deadline removed.','success')
        except (ValueError,IntegrityError):
            db.session.rollback()
            flash('Enter a valid deadline or leave it blank.','error')
        return redirect(url_for('admin_booking_detail',booking_id=booking.id,_anchor='pitch-fee-tracker'))

    @app.route('/admin/bookings/<int:booking_id>/pitch-fees/<int:movement_id>/correct',methods=['GET','POST'])
    @admin_required
    def admin_pitch_fee_correct(booking_id,movement_id):
        can_bookings()
        if request.method=='POST':
            check_token()
            app.extensions['cash_journal_lock']()
        booking=Booking.query.filter_by(id=booking_id).with_for_update().first_or_404() if request.method=='POST' else db.get_or_404(Booking,booking_id)
        movement=Movement.query.filter_by(id=movement_id).with_for_update().first_or_404() if request.method=='POST' else db.get_or_404(Movement,movement_id)
        if movement.kind not in ('pitch_fee','pitch_refund'):
            abort(404)
        before=original_allocations(booking,movement)
        revision=Correction.query.filter_by(movement_id=movement.id).order_by(Correction.id.desc()).first()
        version=str(revision.id if revision else 0)
        refund=movement.kind=='pitch_refund'
        if request.method=='POST':
            reason=request.form.get('reason','').strip()
            try:
                if request.form.get('revision')!=version:
                    raise ValueError('This allocation was corrected elsewhere. Reload before saving.')
                if not reason or len(reason)>500:
                    raise ValueError('Enter a reason for the correction.')
                selected=allocate(booking,request.form,movement.amount,refund=refund,exclude=movement.id)
                after=[dict(day=r['number'],date=r['date'].isoformat(),amount=f'{amount:.2f}') for r,amount in selected]
                if before==after:
                    raise ValueError('No allocation changed.')
                Allocation.query.filter_by(movement_id=movement.id).delete(synchronize_session='fetch')
                # Legacy event_id is retained as an audit reference. Explicit allocation takes precedence.
                save(booking,movement,selected)
                db.session.add(Correction(movement_id=movement.id,booking_id=booking.id,
                    before_json=json.dumps(before),after_json=json.dumps(after),reason=reason,
                    actor=recorded_actor('Portal administrator')))
                db.session.commit()
                flash('Payment allocation corrected. Original payment and documents retained.','success')
                return redirect(url_for('admin_booking_detail',booking_id=booking.id,_anchor='pitch-fee-tracker'))
            except (ValueError,IntegrityError) as exc:
                db.session.rollback()
                flash(str(exc) if isinstance(exc,ValueError) else 'Another correction was saved. Reload and retry.','error')
                return redirect(url_for('admin_pitch_fee_correct',booking_id=booking.id,movement_id=movement.id))
        correction_rows=rows(booking,exclude=movement.id)['rows']
        old_amounts={f"{r['day']}_{r['date']}":abs(Decimal(r['amount'])) for r in before}
        history=[dict(record=r,before=json.loads(r.before_json),after=json.loads(r.after_json)) for r in
                 Correction.query.filter_by(movement_id=movement.id).order_by(Correction.id.desc())]
        result=app.make_response(render_template('admin_pitch_fee_correct.html',booking=booking,movement=movement,
            fee_rows=correction_rows,old_amounts=old_amounts,refund=refund,history=history,revision=version,
            csrf=session.setdefault('pitch_fee_edit_csrf',secrets.token_urlsafe(32))))
        result.headers['Cache-Control']='private, no-store'
        return result

    app.extensions['pitch_fee_tracker'] = rows
    app.extensions['pitch_fee_allocate'] = allocate
    app.extensions['pitch_fee_save_allocations'] = save
