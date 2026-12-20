"""Owner-managed follow-ups for new, customer-initiated enquiries and requests."""
from datetime import timedelta
from string import Formatter
from threading import Event, Lock, Thread
import secrets

from flask import abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy.exc import SQLAlchemyError

from email_delivery_queue import now

TRIGGERS = {
    'website': 'Website enquiry still awaiting a reply',
    'portal': 'Client portal enquiry still awaiting a reply',
    'booking': 'Booking request still under review',
}
DELAYS = {0: 'As soon as possible', 60: '1 hour later', 240: '4 hours later',
          1440: '1 day later', 2880: '2 days later'}
DEFAULT_SUBJECT = 'An update on your CL Paints request'
DEFAULT_BODY = 'Hello {name},\n\nWe’re still reviewing your request ({reference}). We’ll be in touch as soon as we can.\n\nCL Paints'
SWITCHES = {
    'auto_pricing_enabled': 'Pricing enquiry replies',
    'auto_availability_enabled': 'Availability enquiry replies',
    'auto_other_enabled': 'General enquiry replies',
    'event_reminder_enabled': 'Confirmed event reminders',
    'wedding_followup_enabled': 'Wedding fair follow-ups',
    'admin_booking_email_enabled': 'New booking and booking message alerts to CL Paints',
}
KIND = 'custom_email_rule'


def define_models(db):
    class AutomatedEmailRule(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        title = db.Column(db.String(100), nullable=False)
        trigger = db.Column(db.String(16), nullable=False)
        delay = db.Column(db.Integer, nullable=False)
        subject = db.Column(db.String(180), nullable=False)
        body = db.Column(db.Text, nullable=False)
        enabled = db.Column(db.Boolean, nullable=False, default=False)
        archived = db.Column(db.Boolean, nullable=False, default=False)

    class AutomatedEmailItem(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        rule_id = db.Column(db.Integer, db.ForeignKey('automated_email_rule.id'), nullable=False)
        source_id = db.Column(db.Integer, nullable=False)
        trigger = db.Column(db.String(16), nullable=False)
        due_at = db.Column(db.DateTime, nullable=False, index=True)
        subject = db.Column(db.String(180), nullable=False)
        body = db.Column(db.Text, nullable=False)
        cancelled = db.Column(db.Boolean, nullable=False, default=False)
        __table_args__ = (db.UniqueConstraint('rule_id', 'trigger', 'source_id', name='uq_automated_email_source'),)

    return AutomatedEmailRule, AutomatedEmailItem


def rule_values(form):
    data = {key: form.get(key, '').strip() for key in ('title', 'trigger', 'subject', 'body')}
    data['delay'] = form.get('delay', type=int)
    if data['trigger'] not in TRIGGERS or data['delay'] not in DELAYS:
        raise ValueError('Choose an event and delay from the list.')
    for key, label, limit in (('title', 'Rule name', 100), ('subject', 'Subject', 180), ('body', 'Message', 3000)):
        value = data[key]
        if not value or len(value) > limit or (key != 'body' and len(value.splitlines()) > 1):
            raise ValueError(f'Enter a {label.lower()} of up to {limit} characters.')
        if any(ord(ch) < 32 and ch not in '\r\n\t' for ch in value):
            raise ValueError(f'Remove unsupported characters from {label.lower()}.')
    for value in (data['subject'], data['body']):
        for _, name, spec, conversion in Formatter().parse(value):
            if name is not None and (name not in ('name', 'reference') or spec or conversion):
                raise ValueError('Use only {name} and {reference} as placeholders.')
    return data


def register(app, db, models, Setting, Booking, Website, Portal, Account, Workflow, Wedding, settings, send, admin_required):
    Rule, Item = models
    queue = app.extensions['email_delivery_queue']

    def stage(trigger, source_id):
        # Called before committing the customer request. No delivery is attempted here.
        try:
            with db.session.begin_nested():
                rules = Rule.query.filter_by(trigger=trigger, enabled=True, archived=False).order_by(Rule.id).with_for_update().all()
                for rule in rules:
                    if not Item.query.filter_by(rule_id=rule.id, trigger=trigger, source_id=source_id).first():
                        db.session.add(Item(rule_id=rule.id, trigger=trigger, source_id=source_id,
                            due_at=now() + timedelta(minutes=rule.delay), subject=rule.subject, body=rule.body))
        except SQLAlchemyError:
            # A rule problem must not prevent a customer from making a request.
            app.logger.exception('Custom email rule could not be scheduled')

    def stage_due():
        existing = db.select(queue.Job.target_id).where(queue.Job.kind == KIND)
        due = Item.query.filter(Item.cancelled.is_(False), Item.due_at <= now(), Item.id.notin_(existing))
        for item in due.order_by(Item.due_at, Item.id).limit(100):
            queue.stage(KIND, item.id)

    def deliver(item_id):
        item = db.session.get(Item, item_id)
        if not item or item.cancelled or item.due_at > now():
            return None
        rule = db.session.get(Rule, item.rule_id)
        if not rule or not rule.enabled or rule.archived:
            return None
        if item.trigger == 'booking':
            booking = db.session.get(Booking, item.source_id)
            if not booking or booking.status != 'Under Review' or booking.event_date < now().date():
                return None
            name, email, reference = booking.first_name, booking.email, booking.public_reference
        elif item.trigger == 'website':
            enquiry = db.session.get(Website, item.source_id)
            if not enquiry or enquiry.status != 'new' or enquiry.booking_id:
                return None
            name, email, reference = enquiry.name, enquiry.email, f'Enquiry #{enquiry.id}'
        else:
            enquiry = db.session.get(Portal, item.source_id)
            workflow = Workflow.query.filter_by(enquiry_id=item.source_id).first()
            account = db.session.get(Account, enquiry.client_id) if enquiry else None
            if not account or (workflow and workflow.status != 'new'):
                return None
            name, email, reference = account.first_name, account.email, f'Enquiry #{enquiry.id}'
        values = dict(name=' '.join((name or 'there').split()), reference=reference)
        return bool(send(email, item.subject.format_map(values), item.body.format_map(values)))

    app.extensions['stage_custom_email_rules'] = stage
    queue.handlers[KIND] = deliver
    queue.references[KIND] = lambda target: f'Automated email #{target}'
    queue.recoveries.append(stage_due)

    @app.route('/admin/communications/automated-emails', methods=['GET', 'POST'])
    @admin_required
    def communications_automated_emails():
        csrf = session.setdefault('settings_csrf', secrets.token_urlsafe(32))
        form = dict(title='', trigger='website', delay=1440, subject=DEFAULT_SUBJECT, body=DEFAULT_BODY)
        chosen = request.args.get('edit', type=int)
        rule = Rule.query.filter_by(id=chosen, archived=False).first_or_404() if chosen else None
        if rule:
            form = {key: getattr(rule, key) for key in form}
        preview = None
        error = None
        if request.method == 'POST':
            if not secrets.compare_digest(csrf, request.form.get('csrf_token', '')):
                abort(400)
            action = request.form.get('action')
            try:
                if action == 'switches':
                    for key in SWITCHES:
                        on = request.form.get(key) == 'yes'
                        value = ('1' if on else '0') if key.startswith('auto_') else ('yes' if on else 'no')
                        db.session.merge(Setting(key=key, value=value))
                        if key == 'wedding_followup_enabled' and not on:
                            Wedding.query.filter_by(status='pending').update({'status': 'cancelled'}, synchronize_session=False)
                    flash('Existing email settings saved.', 'success')
                elif action in ('pause', 'resume', 'remove'):
                    target = Rule.query.filter_by(id=request.form.get('rule_id', type=int), archived=False).with_for_update().first_or_404()
                    target.enabled = action == 'resume'
                    target.archived = action == 'remove'
                    if not target.enabled:
                        # Keep past deliveries, but never revive cancelled work on resume.
                        completed = db.select(queue.Job.target_id).where(queue.Job.kind == KIND, queue.Job.status == 'accepted')
                        Item.query.filter(Item.rule_id == target.id, Item.id.notin_(completed)).update({'cancelled': True}, synchronize_session=False)
                    flash({'pause': 'Rule paused.', 'resume': 'Rule enabled for new requests.', 'remove': 'Rule removed; sending history is kept.'}[action], 'success')
                elif action in ('preview', 'save'):
                    form = {key: request.form.get(key, '') for key in form}
                    cleaned = rule_values(request.form)
                    if action == 'preview':
                        sample = dict(name='Sample customer', reference='Sample request #101')
                        preview = (cleaned['subject'].format_map(sample), cleaned['body'].format_map(sample))
                    else:
                        if not rule:
                            if Rule.query.filter_by(archived=False).count() >= 20:
                                raise ValueError('Remove an unused rule before adding another (maximum 20).')
                            db.session.add(Rule(**cleaned, enabled=False))
                        else:
                            for key, value in cleaned.items():
                                setattr(rule, key, value)
                        flash('Rule updated for future requests.' if rule else 'Rule saved paused. Enable it when you’re ready.', 'success')
                else:
                    abort(400)
                if action != 'preview':
                    db.session.commit()
                    return redirect(url_for('communications_automated_emails'))
            except (ValueError, SQLAlchemyError) as exc:
                db.session.rollback()
                error = str(exc) if isinstance(exc, ValueError) else 'Changes could not be saved. Please try again.'
        jobs = db.session.query(Item, Rule, queue.Job).join(Rule, Rule.id == Item.rule_id).outerjoin(
            queue.Job, db.and_(queue.Job.kind == KIND, queue.Job.target_id == Item.id)).order_by(Item.id.desc()).limit(20).all()
        cfg = settings()
        response = app.make_response((render_template('admin_automated_emails.html', csrf=csrf, form=form, editing=rule,
            rules=Rule.query.filter_by(archived=False).order_by(Rule.id.desc()).all(),
            triggers=TRIGGERS, delays=DELAYS, switches=SWITCHES, config=cfg, jobs=jobs,
            preview=preview, error=error), 400 if error else 200))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    def work():
        tick = Event()
        while not tick.wait(30):
            with app.app_context():
                try:
                    with app.test_request_context('/', base_url=settings()['public_app_url']):
                        stage_due()
                        queue.process(kind=KIND, recover=False)
                except Exception:
                    db.session.rollback()
                    app.logger.exception('Custom email rule delivery check failed')

    started, lock = False, Lock()

    @app.before_request
    def start_custom_email_rules_worker():
        nonlocal started
        if started or app.testing or ':memory:' in app.config['SQLALCHEMY_DATABASE_URI']:
            return
        with lock:
            if not started:
                Thread(target=work, name='custom-email-rules', daemon=True).start()
                started = True
