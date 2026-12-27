"""Searchable records for every portal email sent through the provider."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json
import secrets
from flask import abort, has_request_context, render_template, request, session
from sqlalchemy import func, or_

KINDS = {'booking': 'Bookings & reminders', 'enquiry': 'Enquiries & replies',
         'reward': 'Rewards', 'waiver': 'Waivers', 'campaign': 'Campaigns',
         'security': 'Sign-in & security', 'other': 'Other emails'}
SECURITY_BODY = 'Security email content is hidden to protect verification codes and reset links.'
SECURITY_SUBJECTS = ('verification', 'password reset', 'reset your', 'sign-in code',
                     'confirm the change of your cl paints email', 'verify your new cl paints email',
                     'member transfer approval', 'your cl paints login email changed')


def filter_email_dates(records, timestamp, start, end):
    """Apply inclusive UK calendar dates to timestamps stored in UTC."""
    uk = ZoneInfo('Europe/London')
    try:
        begin = datetime.strptime(start, '%Y-%m-%d') if start else None
        finish = datetime.strptime(end, '%Y-%m-%d') if end else None
        if begin and finish and begin > finish:
            raise ValueError()
        if begin:
            lower = begin.replace(tzinfo=uk).astimezone(timezone.utc).replace(tzinfo=None)
            records = records.filter(timestamp >= lower)
        if finish:
            upper = (finish + timedelta(days=1)).replace(tzinfo=uk).astimezone(timezone.utc).replace(tzinfo=None)
            records = records.filter(timestamp < upper)
    except (ValueError, OverflowError):
        abort(400, 'Choose a valid date range.')
    return records


def define_model(db):
    class OutgoingEmail(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        recipient = db.Column(db.String(320), nullable=False, index=True)
        sender = db.Column(db.String(320), nullable=False)
        subject = db.Column(db.Text, nullable=False)
        body_text = db.Column(db.Text, nullable=False)
        body_html = db.Column(db.Text, nullable=False, default='')
        attachments = db.Column(db.Text, nullable=False, default='[]')
        kind = db.Column(db.String(20), nullable=False, index=True)
        trigger = db.Column(db.String(20), nullable=False, index=True)
        endpoint = db.Column(db.String(120), nullable=False, default='')
        status = db.Column(db.String(20), nullable=False, default='pending', index=True)
        provider_id = db.Column(db.String(255), nullable=False, default='')
        delivery_key = db.Column(db.String(32), index=True)
        failure = db.Column(db.String(100), nullable=False, default='')
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
        completed_at = db.Column(db.DateTime)
    return OutgoingEmail


def category(subject, endpoint):
    subject = subject.lower()
    if any(word in subject for word in SECURITY_SUBJECTS):
        return 'security'
    if 'marketing' in endpoint:
        return 'campaign'
    if 'enquir' in subject:
        return 'enquiry'
    if 'waiver' in subject:
        return 'waiver'
    if any(word in subject for word in ('reward', 'referral', 'loyalty')):
        return 'reward'
    if any(word in subject for word in ('booking', 'event reminder')) or 'booking' in endpoint:
        return 'booking'
    return 'other'


def redact_security_history(connection, table):
    security = or_(table.c.kind == 'security', *(func.lower(table.c.subject).contains(phrase)
                                                  for phrase in SECURITY_SUBJECTS))
    connection.execute(table.update().where(security).values(
        kind='security', body_text=SECURITY_BODY, body_html='', attachments='[]'))


def deliver(app, db, Model, payload, send, *, security=False, delivery_key=None):
    """Use separate transactions so recording mail never commits caller changes."""
    endpoint = request.endpoint or '' if has_request_context() else ''
    trigger = 'admin' if has_request_context() and session.get('admin_authenticated') and request.path.startswith('/admin') else 'automatic'
    kind = 'security' if security else category(payload.get('subject', ''), endpoint)
    redacted = kind == 'security'
    recipients = payload.get('to', [])
    if isinstance(recipients, str):
        recipients = [recipients]
    ids = []
    try:
        with db.engine.begin() as connection:
            if delivery_key and len(recipients) == 1:
                attempts = Model.__table__.select().where(Model.delivery_key == delivery_key,
                    Model.recipient == recipients[0])
                accepted = connection.execute(attempts.where(Model.status == 'accepted')).first()
                if accepted:
                    return {'id': accepted.provider_id}
                previous = connection.execute(attempts.order_by(Model.id).limit(1)).first()
                if previous and not redacted and previous.attachments == '[]' and not payload.get('attachments'):
                    payload = dict(payload, **{'from': previous.sender, 'subject': previous.subject, 'text': previous.body_text})
                    if previous.body_html:
                        payload['html'] = previous.body_html
                    else:
                        payload.pop('html', None)
            for recipient in recipients:
                result = connection.execute(Model.__table__.insert().values(
                    recipient=recipient, sender=payload.get('from', ''), subject=payload.get('subject', ''),
                    body_text=SECURITY_BODY if redacted else payload.get('text', ''),
                    body_html='' if redacted else payload.get('html', ''),
                    attachments='[]' if redacted else json.dumps([item.get('filename', 'Attachment') for item in payload.get('attachments', [])]),
                    kind=kind, trigger=trigger, endpoint=endpoint, status='pending',
                    delivery_key=delivery_key, created_at=datetime.utcnow()))
                ids.append(result.inserted_primary_key[0])
    except Exception:
        app.logger.exception('Outgoing email history could not be recorded')

    def finish(**values):
        if ids:
            try:
                with db.engine.begin() as connection:
                    connection.execute(Model.__table__.update().where(Model.id.in_(ids)).values(completed_at=datetime.utcnow(), **values))
            except Exception:
                app.logger.exception('Outgoing email sending status could not be recorded')
    try:
        result = send(payload)
    except Exception as exc:
        finish(status='failed', failure=type(exc).__name__)
        raise
    finish(status='accepted', provider_id=str(result.get('id', '')) if isinstance(result, dict) else '')
    return result


def register(app, db, Model, admin_required):
    @app.get('/admin/communications/outgoing-emails')
    @admin_required
    def communications_outgoing():
        term = request.args.get('q', '').strip()
        state = request.args.get('state', 'all')
        kind = request.args.get('kind', 'all')
        trigger = request.args.get('trigger', 'all')
        if len(term) > 200 or state not in ('all', 'accepted', 'failed', 'pending') or kind not in ('all', *KINDS) or trigger not in ('all', 'admin', 'automatic', 'historical'):
            abort(400)
        records = Model.query
        email_id = request.args.get('email_id',type=int)
        if 'email_id' in request.args:
            if not email_id or not 1 <= email_id <= 2147483647:
                abort(400)
            records = records.filter(Model.id == email_id)
        if term:
            match = '%' + term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            records = records.filter(or_(*[column.ilike(match, escape='\\') for column in
                (Model.recipient, Model.subject, Model.body_text, Model.sender, Model.provider_id)]))
        for field, value in ((Model.status, state), (Model.kind, kind), (Model.trigger, trigger)):
            if value != 'all':
                records = records.filter(field == value)
        start = request.args.get('from', '')
        end = request.args.get('to', '')
        records = filter_email_dates(records, Model.created_at, start, end)
        pagination = records.order_by(Model.created_at.desc(), Model.id.desc()).paginate(
            page=max(1, request.args.get('page', 1, type=int)), per_page=25, error_out=False)
        filters = dict(q=term, state=state, kind=kind, trigger=trigger, **{'from': start, 'to': end})
        queue = app.extensions.get('email_delivery_queue')
        from email_delivery_queue import LABELS, RETRY_ENDPOINTS, CLAIM_TIMEOUT, now
        job_page = queue.outstanding().order_by(queue.Job.attempted_at.desc().nulls_last(), queue.Job.id.desc()).paginate(
            page=max(1, request.args.get('delivery_page', 1, type=int)), per_page=25, error_out=False) if queue else None
        jobs = job_page.items if job_page else []
        job_references = {job.id: queue.references[job.kind](job.target_id) for job in jobs if job.kind in queue.references}
        response = app.make_response(render_template('admin_outgoing_emails.html', pagination=pagination,
            kinds=KINDS, filters=filters, client_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)),
            import_progress=session.get('outgoing_history_import', {}), email_jobs=jobs, job_page=job_page,
            job_labels=LABELS, job_references=job_references, retry_endpoints=RETRY_ENDPOINTS, retry_before=now() - CLAIM_TIMEOUT,
            delivery_last_run=app.extensions.get('email_delivery_last_run', lambda: None)()))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    from outgoing_email_import import register as register_import
    register_import(app, db, Model, admin_required)
