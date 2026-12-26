"""Event finish times and painted attendance shared by the till and event day."""
from datetime import datetime, time, timezone
from uuid import UUID, uuid4
import json
import secrets
from zoneinfo import ZoneInfo

from flask import abort, flash, jsonify, redirect, request, session, url_for
from sqlalchemy.exc import IntegrityError


UK = ZoneInfo('Europe/London')
DEFAULT_WARNING_MINUTES = 15


def define_model(db):
    class EventProgress(db.Model):
        event_id = db.Column(db.Integer, db.ForeignKey('event.id', ondelete='CASCADE'), primary_key=True)
        finish_time = db.Column(db.Time)
        warning_minutes = db.Column(db.Integer, nullable=False, default=DEFAULT_WARNING_MINUTES)
        adjustment = db.Column(db.Integer, nullable=False, default=0)

    class EventPaintAdjustment(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        request_id = db.Column(db.String(36), nullable=False, unique=True)
        event_id = db.Column(db.Integer, db.ForeignKey('event.id', ondelete='CASCADE'), nullable=False, index=True)
        delta = db.Column(db.Integer, nullable=False)
        actor = db.Column(db.String(255), nullable=False)
        recorded_at = db.Column(db.DateTime, nullable=False)

    return EventProgress, EventPaintAdjustment


def register(app, db, Progress, Adjustment, Event, Booking, Sale, Visit, original_schedule, effective_schedule, admin_required):
    def automatic_count(event_id):
        correction = app.extensions['loyalty_correction_model']
        people = {person_id for person_id, in db.session.query(Visit.participant_id).outerjoin(
            correction, correction.visit_id == Visit.id).filter(
                Visit.event_id == event_id, Visit.confirmed_at.is_not(None),
                Visit.status.in_(('point', 'free')), correction.visit_id.is_(None))}
        sales = db.session.query(Sale.selected_participants_json).filter(
            Sale.trading_event_id == event_id, Sale.status == 'Paid', Sale.selected_participants_json.is_not(None))
        for raw, in sales:
            try:
                selected = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if isinstance(selected, list):
                people.update(row['id'] for row in selected if isinstance(row, dict) and type(row.get('id')) is int)
        return len(people)

    def finish(day):
        try:
            return datetime.fromisoformat(f"{day['date']}T{day['finish_time']}").replace(tzinfo=UK)
        except (KeyError, TypeError, ValueError):
            return None

    def event_setting(event):
        if not event.booking_id:
            return 'Public'
        booking = db.session.get(Booking, event.booking_id)
        days = original_schedule(booking) if booking else []
        index = (event.booking_day_number or 1) - 1
        if 0 <= index < len(days):
            setting = days[index].get('publicity_type') or booking.publicity_type
            if setting in ('Public', 'Private'):
                return setting
        return 'Setting unknown'

    app.jinja_env.globals['till_event_setting'] = event_setting

    def snapshot(event):
        saved = db.session.get(Progress, event.id)
        scheduled = effective = None
        extension_billed = False
        booking = db.session.get(Booking, event.booking_id) if event.booking_id else None
        if booking:
            index = (event.booking_day_number or 1) - 1
            original_days = original_schedule(booking)
            if 0 <= index < len(original_days) and original_days[index].get('date') == str(event.event_date):
                scheduled = finish(original_days[index])
                effective_day = effective_schedule(booking)[index]
                effective = finish(effective_day) or scheduled
                extension_billed = effective_day.get('extension_billed', False)
        elif saved and saved.finish_time and event.event_date:
            scheduled = effective = datetime.combine(event.event_date, saved.finish_time, UK)
        automatic = automatic_count(event.id)
        adjustment = saved.adjustment if saved else 0
        history = Adjustment.query.filter_by(event_id=event.id).order_by(Adjustment.id.desc()).limit(12)
        setting = event_setting(event)
        return dict(event_id=event.id, name=event.name, setting=setting, manual_allowed=setting == 'Private',
                    automatic=automatic, adjustment=adjustment,
                    history=[dict(delta=row.delta, actor=row.actor,
                                  at=row.recorded_at.replace(tzinfo=timezone.utc).isoformat(),
                                  time=row.recorded_at.replace(tzinfo=timezone.utc).astimezone(UK).strftime('%d %b, %H:%M'))
                             for row in history],
                    total=max(0, automatic + adjustment), scheduled=scheduled.isoformat() if scheduled else None,
                    finish=effective.isoformat() if effective else None,
                    extended=bool(scheduled and effective and effective > scheduled),
                    extension_billed=extension_billed,
                    warning_minutes=saved.warning_minutes if saved else DEFAULT_WARNING_MINUTES)

    app.extensions['event_progress'] = snapshot

    def check_csrf():
        token = session.get('client_csrf')
        if not token or not secrets.compare_digest(token.encode(), request.form.get('csrf_token', '').encode()):
            abort(400)

    def get_or_create(event_id):
        row = db.session.get(Progress, event_id)
        if row is None:
            try:
                with db.session.begin_nested():
                    db.session.add(Progress(event_id=event_id))
            except IntegrityError:
                pass
            row = db.session.get(Progress, event_id)
        return row

    @app.route('/admin/pos/event-progress', methods=['GET', 'POST'])
    @admin_required
    def pos_event_progress():
        event_id = request.values.get('event_id', type=int)
        event = next((item for item in app.extensions['pos_ledger'].events() if item.id == event_id), None)
        if event is None:
            abort(404)
        if request.method == 'POST':
            check_csrf()
            # Private groups may be painted as part of the prepaid booking
            # without individual waivers or till sales. Public event totals
            # come from recorded sales/visits; retain historical adjustments.
            if event_setting(event) != 'Private':
                return jsonify(error='Manual counting is available for private bookings only.'), 403
            delta = request.form.get('delta', type=int)
            if delta not in (-1, 1):
                abort(400)
            try:
                request_id = str(UUID(request.form['request_id'])) if 'request_id' in request.form else str(uuid4())
            except ValueError:
                abort(400)
            existing = Adjustment.query.filter_by(request_id=request_id).first()
            if existing:
                if (existing.event_id, existing.delta) != (event.id, delta):
                    abort(409)
                return jsonify(snapshot(event))
            get_or_create(event.id)
            query = Progress.query.filter_by(event_id=event.id)
            if delta < 0:
                query = query.filter(Progress.adjustment + automatic_count(event.id) > 0)
            try:
                changed = query.update({Progress.adjustment: Progress.adjustment + delta}, synchronize_session=False)
                if changed:
                    db.session.add(Adjustment(event_id=event.id, request_id=request_id, delta=delta,
                        actor=app.extensions['pos_access'].actor(), recorded_at=datetime.now(timezone.utc).replace(tzinfo=None)))
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                duplicate = Adjustment.query.filter_by(request_id=request_id).first()
                if duplicate is None:
                    raise
                if (duplicate.event_id, duplicate.delta) != (event.id, delta):
                    abort(409)
        return jsonify(snapshot(event))

    @app.post('/admin/event-day/<int:event_id>/progress')
    @admin_required
    def event_progress_settings(event_id):
        check_csrf()
        event = db.get_or_404(Event, event_id)
        warning = request.form.get('warning_minutes', type=int)
        try:
            if warning is None or not 1 <= warning <= 180:
                raise ValueError
            raw = request.form.get('finish_time', '')
            standalone_finish = time.fromisoformat(raw) if raw and not event.booking_id else None
            if standalone_finish and standalone_finish.tzinfo:
                raise ValueError
        except ValueError:
            flash('Enter a valid finish time and a warning between 1 and 180 minutes.', 'error')
        else:
            row = get_or_create(event_id)
            row.warning_minutes = warning
            row.finish_time = standalone_finish
            db.session.commit()
            flash('Event countdown settings saved.')
        return redirect(url_for('event_day_dashboard', date=event.event_date, _anchor=f'event-progress-{event.id}'))
