"""Persisted customer notifications and editable, safely rendered email layouts."""
import html
import json
import re
from datetime import datetime
from decimal import Decimal
from string import Formatter
from flask import abort, current_app, redirect, request, session, url_for, has_app_context, g
import secrets
from sqlalchemy import inspect

EMAIL_KINDS = ('booking', 'reward', 'portal_enquiry', 'website_enquiry')
BOOKING_ACKNOWLEDGEMENT = "Please open your booking and select ‘I've reviewed these updates’ to acknowledge these changes."

EMAIL_DEFAULTS = {
    'notification_booking_added_subject': 'A booking has been added to your CL Paints account - {reference}',
    'notification_booking_added_body': 'Hello {name},\n\n{details}',
    'notification_booking_subject': 'Your CL Paints booking {reference} has been updated',
    'notification_booking_body': 'Hello {name},\n\nWe have updated your booking {reference}.\n\n{details}\n\nPlease open your booking to review the highlighted changes.',
    'notification_reward_subject': 'A rewards update from CL Paints',
    'notification_reward_body': 'Hello {name},\n\n{details}\n\nOpen your Rewards page to see your codes and points.',
    'notification_portal_enquiry_subject': 'CL Paints: reply to your enquiry {reference}',
    'notification_portal_enquiry_body': 'Hello {name},\n\n{details}\n\nKind regards,\nCL Paints',
    'notification_website_enquiry_subject': 'CL Paints: reply to your enquiry {reference}',
    'notification_website_enquiry_body': 'Hello {name},\n\n{details}\n\nKind regards,\nCL Paints',
    'notification_heading': 'A little update from CL Paints',
    'notification_footer': 'Bringing colour to life - One face at time',
    'notification_colour': '#f52f83',
    'notification_layout': 'card',
}

def validate_email_settings(values):
    for key, value in values.items():
        if key.endswith('colour'):
            if not re.fullmatch(r'#[0-9a-fA-F]{6}', value):
                raise ValueError('Choose a valid six-digit email colour.')
        elif key.endswith('layout'):
            if value not in ['card', 'simple']:
                raise ValueError('Choose a supported email layout.')
        else:
            if not value or len(value) > (200 if 'subject' in key else 5000):
                raise ValueError('Email subjects allow 200 characters; other text allows 5,000.')
            if 'subject' in key and ('\n' in value or '\r' in value):
                raise ValueError('Email subjects must be a single line.')
            if key in ('notification_portal_enquiry_body','notification_website_enquiry_body') and '{details}' not in value:
                raise ValueError('Keep {details} in the enquiry message so your written reply is included.')
            try:
                for _, field, spec, conversion in Formatter().parse(value):
                    if field is not None and (field not in ['name', 'reference', 'details'] or spec or conversion):
                        raise ValueError('Use only {name}, {reference} and {details} placeholders.')
            except ValueError:
                raise ValueError('Use only {name}, {reference} and {details} placeholders, with matching braces.')

def define_notification_models(db):
    class BookingChange(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), nullable=False, index=True)
        changes_json = db.Column(db.Text, nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
        email_sent_at = db.Column(db.DateTime)
        acknowledged_at = db.Column(db.DateTime)
        @property
        def changes(self):
            return json.loads(self.changes_json)

    class ClientNotification(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        email = db.Column(db.String(255), nullable=False, index=True)
        kind = db.Column(db.String(20), nullable=False)
        reference = db.Column(db.String(100), nullable=False)
        details = db.Column(db.Text, nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
        email_sent = db.Column(db.Boolean, nullable=False, default=False)
    return BookingChange, ClientNotification

def ensure_notification_schema(db):
    with db.engine.begin() as connection:
        columns = inspect(connection).get_columns('booking_change')
        if not any(column['name'] == 'email_sent_at' for column in columns):
            connection.exec_driver_sql('ALTER TABLE booking_change ADD COLUMN email_sent_at TIMESTAMP')

def define_read_model(db):
    class NotificationRead(db.Model):
        client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), primary_key=True)
        last_notice_id = db.Column(db.Integer, nullable=False, default=0)
    return NotificationRead

def booking_snapshot(booking, schedule):
    from booking_rewards import reward_discount

    result = {'Status': booking.status, 'Travel charge': f'£{booking.travel_charge:.2f}',
        'Estimated event cost': f'£{booking.total_event_cost:.2f}',
        'Estimated total': f'£{booking.total_event_cost + booking.travel_charge:.2f}',
        'Payment preference': booking.payment_preference, 'Referral code': booking.promo_code or 'None'}
    discount = reward_discount(booking)
    if discount:
        result['30-minute referral reward'] = f'£{discount:.2f} off face painting'
    for field, label in [('client_type','Client type'), ('title','Title'), ('job_title','Job title'), ('business_name','Business name'),
                         ('first_name','First name'), ('last_name','Last name'), ('date_of_birth','Date of birth'),
                         ('is_over_18','Age 18 or over'), ('client_address','Client address'),
                         ('phone','Phone'), ('email','Email')]:
        value = getattr(booking, field)
        result[label] = value.isoformat() if hasattr(value, 'isoformat') else str(value) if value is not None else 'Not provided'
    if current_app.extensions.get('payment_fields'):
        result.update(current_app.extensions['payment_fields'](booking))
    try:
        saved = json.loads(booking.event_schedule or '{}')
    except (ValueError, TypeError):
        saved = {}
    intake = saved.get('intake_options', {}) if isinstance(saved, dict) else {}
    saved_rules = saved.get('pricing_rules', {}) if isinstance(saved, dict) else {}
    if isinstance(saved, dict) and isinstance(saved.get('on_behalf'), dict):
        result['Client agreement'] = 'Awaiting client review and signature' if saved['on_behalf'].get('pending') else 'Signed by client'
    result['Hourly rate'] = f'£{Decimal(str(saved_rules["hourly_rate"])):.2f}' if saved_rules.get('hourly_rate') is not None else 'Not recorded'
    package = intake.get('package')
    result['Package'] = package.get('name', 'None') if isinstance(package, dict) else str(package or 'None')
    result['Extras'] = ', '.join(extra.get('name', '') for extra in intake.get('extras', []) if isinstance(extra, dict)) or 'None'
    for index, event in enumerate(schedule(booking), 1):
        for field, label in [('date', 'Date'), ('start_time','Start time'), ('finish_time','Finish time'),
                             ('event_address','Address'), ('event_type','Event type'), ('theme','Theme'),
                             ('pitch_fee_required','Pitch fee required'), ('pitch_fee_amount','Pitch fee'),
                             ('expected_attendees','Expected attendees'), ('publicity_type','Public/private'),
                             ('location_type','Indoors/outdoors'), ('charge_type','Who pays'),
                             ('revenue_share_percent','Revenue share'), ('celebrates_christmas_easter','Holiday preference'),
                             ('additional_info','Additional information'), ('estimated_cost','Event estimate')]:
            value = event.get(field, getattr(booking, field, None))
            if field == 'estimated_cost' and value is None:
                value = booking.total_event_cost if index == 1 else 0
            if field in ('pitch_fee_amount', 'estimated_cost') and value not in (None, ''):
                value = f'{Decimal(str(value)):.2f}'
            if value is None:
                value = ''
            result[f'Event {index}: {label}'] = str(value)
    return result

def render_notification(config, name, kind, reference, details, link, preview=False, layout=None,media_items=None):
    variables = dict(name=name, reference=reference, details=details)
    subject = config[f'notification_{kind}_subject'].format(**variables)
    body = config[f'notification_{kind}_body'].format(**variables)
    if kind == 'booking':
        if details.startswith('You have a new message from CL Paints.'):
            subject = f'No-reply: New CL Paints message for booking {reference}'
            body = f'Hello {name},\n\n{details}'
        elif details.startswith('A booking has been added to your account.'):
            subject = config.get('notification_booking_added_subject', EMAIL_DEFAULTS['notification_booking_added_subject']).format(**variables)
            body = config.get('notification_booking_added_body', EMAIL_DEFAULTS['notification_booking_added_body']).format(**variables)
        if details.endswith(BOOKING_ACKNOWLEDGEMENT) and BOOKING_ACKNOWLEDGEMENT not in body:
            body += '\n\n' + BOOKING_ACKNOWLEDGEMENT
        body += '\n\nPlease log in to your client portal to review this update. Do not reply to this automatic email.'
    heading = config['notification_heading'].format(**variables)
    footer = config['notification_footer'].format(**variables)
    colour = config['notification_colour']
    border = f'border-top:5px solid {colour};border-radius:16px;' if config['notification_layout'] == 'card' else ''
    message = (f'<div style="font-family:Arial,sans-serif;max-width:600px;margin:auto;padding:24px;{border}">'
               f'<h1 style="font-size:24px;color:{colour}">{html.escape(heading)}</h1>'
               f'<p style="white-space:pre-line;line-height:1.6">{html.escape(body)}</p>'
               f'<p><a style="color:{colour}" href="{html.escape(link, quote=True)}">View your {"booking" if kind == "booking" else "rewards"}</a></p>'
               f'<p style="color:#667189">{html.escape(footer)}</p></div>')
    if has_app_context() and current_app.extensions.get('email_layout_render'):
        message, body = current_app.extensions['email_layout_render'](config,kind,heading,body,footer,link,preview,layout,variables,media_items)
    elif has_app_context() and current_app.extensions.get('email_media_decorate'):
        message, body = current_app.extensions['email_media_decorate'](kind,message,body,preview)
    return subject, body, footer, message

def register_notifications(app, db, models, Booking, Account, Owner, current_client, settings, send):
    Change, Notice = models
    def notify(email, name, kind, reference, details, link, essential=False, booking_change=None, tracked=None):
        config = settings()
        subject, body, footer, message = render_notification(config, name, kind, reference, details, link)
        notice = Notice(email=email, kind=kind, reference=reference, details=details)
        db.session.add(notice)
        if tracked:
            db.session.flush()
            booking, purpose = tracked
            return app.extensions['queue_booking_email'](booking, purpose, notice.id,
                booking_change.id if booking_change else None)
        db.session.commit()
        return deliver(notice, name, link, essential, booking_change)
    def deliver(notice, name, link, essential=False, booking_change=None):
        email, kind = notice.email, notice.kind
        config = settings()
        subject, body, footer, message = render_notification(config, name, kind, notice.reference, notice.details, link)
        account = Account.query.filter(db.func.lower(Account.email) == email.strip().casefold()).first()
        Preference = app.extensions.get('client_email_preference_model')
        preference = db.session.get(Preference, account.id) if Preference and account else None
        enabled = essential or preference is None or (preference.booking_updates if kind == 'booking' else preference.reward_updates)
        attachments = app.extensions['email_media_attachments'](kind) if app.extensions.get('email_media_attachments') else []
        args = [email, subject, body + '\n\n' + link + '\n\n' + footer, message]
        if attachments:
            args.append(attachments)
        try:
            notice.email_sent = send(*args) if enabled else False
        except Exception:
            app.logger.exception('Client notification email failed; portal notification is saved')
            notice.email_sent = False
        if notice.email_sent and booking_change is not None:
            booking_change.email_sent_at = datetime.utcnow()
        db.session.commit()
        return notice.email_sent if enabled else None
    app.extensions['client_notification_model'] = Notice
    app.extensions['client_notice_deliver'] = deliver
    def booking_updated(booking, before, schedule, *, request_acknowledgement=False):
        after = booking_snapshot(booking, schedule)
        changes = {key: {'before': before.get(key, 'Not set'), 'after': after.get(key, 'Removed')}
                   for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
        if not changes:
            return None
        booking_change = Change(booking_id=booking.id, changes_json=json.dumps(changes))
        db.session.add(booking_change)
        details = '\n'.join(f'{key}: {value["before"]} → {value["after"]}' for key, value in changes.items())
        if request_acknowledgement:
            details += '\n\n' + BOOKING_ACKNOWLEDGEMENT
            emit = app.extensions.get('emit_workflow_event')
            if emit:
                db.session.flush()
                emit('booking-alteration', booking_change.id, booking.id)
        tracked = {'Awaiting Payment': 'payment', 'Accepted': 'confirmed'}.get(booking.status) if 'Status' in changes else None
        return notify(booking.email, booking.first_name, 'booking', booking.public_reference, details,
                      url_for('client.booking_detail', booking_id=booking.id, _external=True),
                      essential=request_acknowledgement or 'Status' in changes or before.get('Status') == 'Under Review',
                      booking_change=booking_change, tracked=(booking, tracked) if tracked else None)
    def reward(email, name, reference, details):
        return notify(email, name, 'reward', reference, details, url_for('client.rewards', _external=True))
    def reward_code(code, details):
        owner = db.session.get(Owner, code)
        account = db.session.get(Account, owner.client_id) if owner else None
        if account:
            return reward(account.email, account.first_name, code, details)
    @app.context_processor
    def updates_context():
        account = current_client() if request.path.startswith('/client/') else None
        if not account:
            return {}
        result = {}
        if not getattr(g, 'private_booking', None):
            result['client_notifications'] = Notice.query.filter(db.func.lower(Notice.email) == account.email).order_by(Notice.id.desc()).limit(10).all()
            Read = app.extensions['notification_read_model']
            marker = db.session.get(Read, account.id)
            last_read = marker.last_notice_id if marker else 0
            result['client_unread_count'] = Notice.query.filter(db.func.lower(Notice.email) == account.email, Notice.id > last_read).count()
            result['client_last_notice_id'] = max((notice.id for notice in result['client_notifications']), default=0)
        if request.endpoint == 'client.booking_detail':
            changes = Change.query.filter_by(booking_id=request.view_args['booking_id'], acknowledged_at=None).order_by(Change.id.desc()).all()
            fields = {key for change in changes for key in change.changes}
            result.update(booking_changes=changes, changed_booking_fields=fields, booking_event_changed=any(key.startswith('Event ') for key in fields))
        return result
    @app.post('/client/notifications/read')
    def mark_notifications_read():
        account = current_client()
        if not account: abort(401)
        if not session.get('client_csrf') or not secrets.compare_digest(session['client_csrf'], request.form.get('csrf_token', '')):
            abort(400)
        requested = request.form.get('notice_id', type=int)
        notice = Notice.query.filter(db.func.lower(Notice.email) == account.email, Notice.id == requested).first()
        if not notice: abort(404)
        Read = app.extensions['notification_read_model']
        marker = db.session.get(Read, account.id)
        if not marker:
            marker = Read(client_id=account.id, last_notice_id=notice.id)
            db.session.add(marker)
        else: marker.last_notice_id = max(marker.last_notice_id, notice.id)
        db.session.commit()
        return redirect(url_for('client.dashboard') + '#recent-updates')
    @app.post('/client/bookings/<int:booking_id>/acknowledge-updates')
    def acknowledge(booking_id):
        account = current_client()
        booking = db.session.get(Booking, booking_id)
        if not account or not booking or booking.email.strip().casefold() != account.email:
            abort(404)
        if not session.get('client_csrf') or not secrets.compare_digest(session['client_csrf'], request.form.get('csrf_token', '')):
            abort(400)
        ids = request.form.getlist('change_id', type=int)
        Change.query.filter(Change.booking_id == booking_id, Change.id.in_(ids), Change.acknowledged_at.is_(None)).update({'acknowledged_at': datetime.utcnow()}, synchronize_session=False)
        db.session.commit()
        return redirect(url_for('client.booking_detail', booking_id=booking_id))
    app.extensions['client_booking_updated'] = booking_updated
    app.extensions['client_booking_message_notice'] = lambda booking: notify(
        booking.email, booking.first_name, 'booking', booking.public_reference,
        'You have a new message from CL Paints. Please log in to your client portal and open your booking conversation to read it. Do not reply to this automatic email.',
        url_for('client_booking_messages', booking_id=booking.id, _external=True), essential=True)
    app.extensions['client_booking_review_requested'] = lambda booking: notify(booking.email, booking.first_name, 'booking', booking.public_reference,
        'A booking has been added to your account. Please log in to your client account to review the booking. You can update the details before signing and agreeing to the booking. Your signature and agreement are required. This booking is Under Review and is not confirmed.',
        url_for('client.booking_detail', booking_id=booking.id, _external=True), essential=True, tracked=(booking, 'review'))
    app.extensions['client_reward_notice'] = reward
    app.extensions['client_reward_code_notice'] = reward_code
    return booking_updated, reward
