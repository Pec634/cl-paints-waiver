"""A read-only customer screen and authorised staff controls for one public event."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO
import base64
import json
import re
import secrets

from flask import abort, jsonify, redirect, render_template, request, session, url_for
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError
import qrcode

from event_countdown import UK, timing_payload

DISPLAY_MAX_AGE = 18 * 60 * 60
MODES = ('normal', 'paused', 'last_customers')
WAIVER_MODES = ('automatic','starting','open','closing','closed')
BASIC_OPTIONS = ('show_waiver', 'show_social', 'show_designs', 'show_prices')
ADVANCED_OPTIONS = ('show_times', 'show_countdown', 'show_prices_outside_session', 'show_designs_outside_session')
OPTIONS = BASIC_OPTIONS + ADVANCED_OPTIONS
LAYOUTS = ('balanced','qr_focus','event_focus')
STATUS_FIELDS = {'starting':'Starting Soon','open':'Open','closing':'Closing Soon','paused':'Paused','last':'Last Customers','closed':'Closed'}
DEFAULTS = dict(mode='normal', waiver_mode='automatic', announcement='', starting_soon_minutes=15, closing_soon_minutes=15,
                layout='balanced', status_messages_json='{}', **dict.fromkeys(OPTIONS, True))

def status_messages(raw):
    try:
        values = json.loads(raw or '{}')
        if not isinstance(values, dict): return {}
        return {status: values[status] for status in STATUS_FIELDS.values()
                if isinstance(values.get(status),str) and 0 < len(values[status]) <= 120}
    except (ValueError,TypeError): return {}


def define_model(db):
    class EventDisplaySettings(db.Model):
        event_id = db.Column(db.Integer, db.ForeignKey('event.id', ondelete='CASCADE'), primary_key=True)
        mode = db.Column(db.String(24), nullable=False, default='normal')
        waiver_mode = db.Column(db.String(12), nullable=False, default='automatic', server_default='automatic')
        show_waiver = db.Column(db.Boolean, nullable=False, default=True)
        show_social = db.Column(db.Boolean, nullable=False, default=True)
        show_designs = db.Column(db.Boolean, nullable=False, default=True)
        show_prices = db.Column(db.Boolean, nullable=False, default=True)
        announcement = db.Column(db.String(180), nullable=False, default='')
        starting_soon_minutes = db.Column(db.Integer, nullable=False, default=15, server_default='15')
        closing_soon_minutes = db.Column(db.Integer, nullable=False, default=15)
        show_times = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
        show_countdown = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
        show_prices_outside_session = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
        show_designs_outside_session = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
        layout = db.Column(db.String(20), nullable=False, default='balanced', server_default='balanced')
        status_messages_json = db.Column(db.Text, nullable=False, default='{}', server_default='{}')
    return EventDisplaySettings


def public_prices(products):
    found = {}
    for product in products:
        name = re.sub(r'[^a-z ]', ' ', product.name.lower()).split()
        for variant in list(product.variations) or ['']:
            words = name + variant.lower().split()
            if 'face' not in words or not any(w in words for w in ('paint', 'painting', 'paints')):
                continue
            sizes = [size for size in ('small', 'large') if size in words]
            if len(sizes) != 1:
                continue
            try:
                amount = Decimal(product.price_for(variant))
                if amount.is_finite() and amount > 0:
                    found.setdefault(sizes[0], set()).add(amount)
            except (ValueError, TypeError, InvalidOperation):
                continue
    return [{'label': size.title() + ' face paint', 'price': f'£{next(iter(found[size])):.2f}'}
            for size in ('small', 'large') if len(found.get(size, ())) == 1]


def display_payload(event, timing, prices, now, options=None):
    settings = dict(DEFAULTS, **(options or {}))
    date = event.event_date
    start = datetime.fromisoformat(timing['start']) if timing['start'] else None
    finish = datetime.fromisoformat(timing['finish']) if timing['finish'] else None
    status = 'Closed'
    if date == now.astimezone(UK).date() and event.status in ('Closed', 'Open', 'Closing Soon'):
        # Booked and standalone events start Closed by default. The pre-start
        # sign reflects the scheduled opening only; it must not open the event.
        if start and now < start:
            if settings['starting_soon_minutes'] > 0 and (start - now).total_seconds() <= settings['starting_soon_minutes'] * 60:
                status = 'Starting Soon'
        elif event.status in ('Open', 'Closing Soon') and (not finish or now < finish):
            status = 'Closing Soon' if event.status == 'Closing Soon' or (finish and (finish - now).total_seconds() <= settings['closing_soon_minutes'] * 60) else 'Open'
            if settings['mode'] == 'paused': status = 'Paused'
            elif settings['mode'] == 'last_customers': status = 'Last Customers'
    return dict(name=event.name, date=date.strftime('%A %d %B %Y') if date else 'Date not set',
                status=status, event_waiver_available=(status in ('Open','Closing Soon') or (status == 'Starting Soon' and event.status in ('Open','Closing Soon'))), start=timing['start'], finish=timing['finish'],
                start_label=start.astimezone(UK).strftime('%H:%M') if start else '',
                finish_label=finish.astimezone(UK).strftime('%H:%M') if finish else '',
                server_time=now.isoformat(), starting_soon_minutes=settings['starting_soon_minutes'], closing_soon_minutes=settings['closing_soon_minutes'], prices=prices if settings['show_prices'] else [],
                **{key:settings[key] for key in OPTIONS}, announcement=settings['announcement'],
                layout=settings['layout'] if settings['layout'] in LAYOUTS else 'balanced',
                status_messages=status_messages(settings['status_messages_json']))



def waiver_schedule_state(event, timing, now, options=None, public=True):
    """Status informs customers; signing remains available for valid public events."""
    settings = dict(DEFAULTS, **(options or {}))
    mode = settings['waiver_mode'] if settings['waiver_mode'] in WAIVER_MODES else 'automatic'
    start = datetime.fromisoformat(timing['start']) if timing['start'] else None
    finish = datetime.fromisoformat(timing['finish']) if timing['finish'] else None
    today = now.astimezone(UK).date()
    valid = bool(start and finish and start < finish and event.event_date)
    accepting = bool(event.status != 'Archived' and public)
    status = 'Closed'
    if accepting:
        if mode == 'closed':
            status = 'Closed'
        elif mode in ('starting','open','closing') and event.event_date == today:
            status = {'starting':'Starting Soon','open':'Open','closing':'Closing Soon'}[mode]
        elif mode == 'automatic':
            if valid and event.event_date == today:
                if start <= now < finish:
                    status = 'Closing Soon' if (finish-now).total_seconds() <= settings['closing_soon_minutes']*60 else 'Open'
                elif now < start and settings['starting_soon_minutes'] > 0 and (start-now).total_seconds() <= settings['starting_soon_minutes']*60:
                    status = 'Starting Soon'
            elif not valid and event.status in ('Open','Closing Soon') and (event.event_date is None or event.event_date == today):
                # Legacy unscheduled events continue to reflect staff's event status.
                status = event.status
    return dict(status=status, accepting=accepting, mode=mode, start=timing['start'], finish=timing['finish'],
                date=event.event_date.strftime('%A %d %B %Y') if event.event_date else '',
                start_label=start.astimezone(UK).strftime('%H:%M') if start else '',
                finish_label=finish.astimezone(UK).strftime('%H:%M') if finish else '',
                server_time=now.isoformat(), schedule_valid=valid, same_day=event.event_date==today,
                starting_soon_minutes=settings['starting_soon_minutes'], closing_soon_minutes=settings['closing_soon_minutes'])


def register(app, db, Event, Booking, Progress, Product, Settings, schedule, business_settings, has_designs, admin_required):
    app.jinja_env.globals["display_controls_enabled"] = True
    def signer():
        return URLSafeTimedSerializer(app.secret_key, salt='clpaints-public-event-display-v1')

    def eligible(event, till=False):
        return (event and event.status != 'Archived' and app.extensions['kiosk_public_event'](event)
                and (not till or event.event_date == datetime.now(UK).date() and event.status in ('Open','Closing Soon')))

    def selected(token):
        try:
            event_id = signer().loads(token, max_age=DISPLAY_MAX_AGE)
        except BadSignature:
            abort(404)
        if type(event_id) is not int: abort(404)
        event = db.session.get(Event, event_id)
        if not eligible(event): abort(404)
        return event

    def stored(event):
        row = db.session.get(Settings, event.id)
        values = {key:getattr(row,key) for key in DEFAULTS} if row else dict(DEFAULTS)
        return dict(values,status_messages=status_messages(values['status_messages_json']))

    def event_timing(event):
        if event.booking_id:
            booking = db.session.get(Booking, event.booking_id)
            days = schedule(booking) if booking else []
            index = (event.booking_day_number or 1) - 1
            day = days[index] if 0 <= index < len(days) else {}
            timing = timing_payload(day.get('date'), day.get('start_time'), day.get('finish_time')) if day.get('date') == str(event.event_date) else timing_payload(None, None, None)
        else:
            progress = db.session.get(Progress, event.id)
            finish = progress.finish_time if progress and progress.finish_time else event.finish_time
            timing = timing_payload(event.event_date, event.start_time, finish)
        return timing

    def waiver_state(event):
        return waiver_schedule_state(event,event_timing(event),datetime.now(timezone.utc),stored(event),bool(app.extensions['kiosk_public_event'](event)))

    app.extensions['event_waiver_state'] = waiver_state
    app.extensions['event_waiver_accepting'] = lambda event: bool(event and waiver_state(event)['accepting'])

    def payload(event):
        options = stored(event)
        timing=event_timing(event)
        now=datetime.now(timezone.utc)
        prices = public_prices(Product.query.filter(Product.archived_at.is_(None)).all()) if options['show_prices'] else []
        data=dict(display_payload(event,timing,prices,now,options),has_designs=bool(has_designs(event.id)))
        waiver=waiver_schedule_state(event,timing,now,options)
        # Event waiver QR remains usable even outside trading. This does not open the till.
        data['event_waiver_available'] = waiver['accepting']
        data['waiver_status'] = waiver['status']
        return data

    def safe(response):
        response = app.make_response(response)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Robots-Tag'] = 'noindex, nofollow'
        response.headers['X-Frame-Options'] = 'DENY'
        return response

    def admin_event(event_id, till=False):
        event = db.session.get(Event,event_id)
        if not eligible(event,till): abort(404)
        return event

    def launch(event):
        return safe(redirect(url_for('customer_event_display', token=signer().dumps(event.id))))

    def controls(event, till=False):
        if request.method == 'POST':
            csrf = session.get('client_csrf','')
            if not csrf or not secrets.compare_digest(csrf,request.form.get('csrf_token','')): abort(400)
            action = request.form.get('action')
            if action == 'mode':
                mode = request.form.get('mode','')
                if mode not in MODES: abort(400)
                # Never pretend a closed event opened: the override applies only to an active session.
                if mode != 'normal' and event.status not in ('Open','Closing Soon'): abort(409)
                changes = {'mode':mode}
            elif action == 'preferences':
                announcement = request.form.get('announcement','').strip()
                if len(announcement)>180: abort(400)
                changes = dict(announcement=announcement, **{key:request.form.get(key)=='1' for key in BASIC_OPTIONS})
                if request.form.get('advanced_display') == '1':
                    changes.update({key:request.form.get(key)=='1' for key in ADVANCED_OPTIONS})
                    layout = request.form.get('layout','')
                    if layout not in LAYOUTS: abort(400)
                    messages = {}
                    for field,status in STATUS_FIELDS.items():
                        value = request.form.get('message_'+field,'').strip()
                        if len(value)>120: abort(400)
                        if value: messages[status] = value
                    changes.update(layout=layout, status_messages_json=json.dumps(messages,ensure_ascii=False))
                if 'waiver_mode' in request.form:
                    waiver_mode=request.form.get('waiver_mode')
                    if waiver_mode not in WAIVER_MODES: abort(400)
                    if waiver_mode in ('starting','open','closing') and not waiver_state(event)['same_day']:
                        abort(400,'Only today’s event can display an active-status override.')
                    changes['waiver_mode']=waiver_mode
                for field in ('starting_soon_minutes','closing_soon_minutes'):
                    if field in request.form:
                        raw = request.form.get(field, '')
                        if not re.fullmatch(r'[0-9]{1,3}', raw) or not 0 <= int(raw) <= 180: abort(400)
                        changes[field] = int(raw)
            elif action == 'timing':
                raw = request.form.get('closing_soon_minutes', '')
                if not re.fullmatch(r'[0-9]{1,3}', raw): abort(400)
                minutes = int(raw)
                if not 0 <= minutes <= 180: abort(400)
                changes = {'closing_soon_minutes':minutes}
            else: abort(400)
            row = db.session.get(Settings,event.id)
            if not row:
                try:
                    with db.session.begin_nested():
                        db.session.add(Settings(event_id=event.id, **DEFAULTS))
                except IntegrityError: pass
                row = db.session.get(Settings,event.id)
            for key,value in changes.items(): setattr(row,key,value)
            db.session.commit()
            if request.headers.get('Accept') == 'application/json': return safe(jsonify(settings=stored(event), state=payload(event)))
            return safe(redirect(request.path))
        if request.headers.get('Accept') == 'application/json':
            return safe(jsonify(settings=stored(event),state=payload(event)))
        return safe(render_template('admin_event_display_controls.html', event=event, options=stored(event),state=payload(event),
                    csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)), till=till,
                    launch_url=url_for('pos_event_display_launch' if till else 'admin_event_display',event_id=event.id),
                    back_url=url_for('pos_home' if till else 'admin_events',**({} if till else {'_anchor':f'event-{event.id}'}))))

    @app.get('/admin/events/<int:event_id>/customer-display')
    @admin_required
    def admin_event_display(event_id): return launch(admin_event(event_id))

    @app.route('/admin/events/<int:event_id>/customer-display-controls',methods=['GET','POST'])
    @admin_required
    def admin_event_display_controls(event_id): return controls(admin_event(event_id))

    @app.get('/admin/pos/customer-display/<int:event_id>')
    @admin_required
    def pos_event_display_launch(event_id): return launch(admin_event(event_id,True))

    @app.route('/admin/pos/customer-display/<int:event_id>/controls',methods=['GET','POST'])
    @admin_required
    def pos_event_display_controls(event_id): return controls(admin_event(event_id,True),True)

    @app.get('/event-display/<token>')
    def customer_event_display(token):
        event = selected(token)
        origin = business_settings()['public_app_url'].rstrip('/')
        def qr(endpoint, **params):
            buf = BytesIO(); qrcode.make(origin + url_for(endpoint, **params)).save(buf, format='PNG')
            return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        return safe(render_template('customer_event_display.html', state=payload(event), qr=qr('waiver_event', event_id=event.id),
                    social_qr=qr('social_media_waiver'), designs_qr=qr('event_moodboard',event_id=event.id),
                    status_url=url_for('customer_event_display_status',token=token)))

    @app.get('/event-display/<token>/status')
    def customer_event_display_status(token): return safe(jsonify(payload(selected(token))))
