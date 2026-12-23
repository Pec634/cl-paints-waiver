"""Shared retry and provider idempotency for transactional emails."""
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

import click
from flask import abort, flash, redirect, request, session, url_for
from secrets import compare_digest
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError


provider_token = ContextVar('email_provider_token', default=None)
CLAIM_TIMEOUT = timedelta(minutes=10)
# Resend keeps keys for 24 hours. Allow time for the request to reach the provider.
SAFE_REPLAY_TIME = timedelta(hours=23)
LABELS = {'booking': 'Booking email', 'pos_sale': 'Till receipt',
          'pos_refund': 'Till refund receipt', 'creates_paid': 'CL Creates payment confirmation',
          'custom_email_rule': 'Custom automated email', 'workflow_email':'Workflow email', 'staff_event_check':'Staff checklist reminder'}
RETRY_ENDPOINTS = {'booking': 'admin_booking_email_retries', 'pos_sale': 'pos_retry_receipt',
                   'pos_refund': 'pos_refund_receipt_retry', 'creates_paid': 'creates_admin',
                   'custom_email_rule': 'communications_automated_emails', 'workflow_email':'workflow_email_page',
                   'staff_event_check':'staff_check_rules'}
LAST_RUN_SETTING = 'email_delivery_last_run'


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def define_model(db):
    class EmailDeliveryJob(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        kind = db.Column(db.String(24), nullable=False)
        target_id = db.Column(db.Integer, nullable=False)
        provider_token = db.Column(db.String(32), nullable=False, unique=True, default=lambda: uuid4().hex)
        status = db.Column(db.String(12), nullable=False, default='pending', index=True)
        first_attempt_at = db.Column(db.DateTime)
        attempted_at = db.Column(db.DateTime)
        attempts = db.Column(db.Integer, nullable=False, default=0)
        __table_args__ = (db.UniqueConstraint('kind', 'target_id', name='uq_email_job_target'),)
    return EmailDeliveryJob


class DeliveryQueue:
    def __init__(self, app, db, model):
        self.app, self.db, self.Job = app, db, model
        self.handlers = {}
        self.references = {}
        self.recoveries = []

    def stage(self, kind, target_id, *, status='pending'):
        job = self.Job.query.filter_by(kind=kind, target_id=target_id).first()
        if job:
            return job
        try:
            with self.db.session.begin_nested():
                job = self.Job(kind=kind, target_id=target_id, status=status)
                self.db.session.add(job)
        except IntegrityError:
            job = self.Job.query.filter_by(kind=kind, target_id=target_id).one()
        return job

    def send(self, kind, target_id, *, retry=False):
        job = self.stage(kind, target_id)
        self.db.session.commit()
        return self.run(job, retry=retry)

    def run(self, job, *, retry=False):
        instant = now()
        Job, db = self.Job, self.db
        handler = self.handlers.get(job.kind)
        if handler is None or job.status in ('review', 'obsolete'):
            return None
        if job.status == 'accepted':
            return True
        if job.first_attempt_at and job.first_attempt_at <= instant - SAFE_REPLAY_TIME:
            Job.query.filter(Job.id == job.id, Job.status.in_(('sending', 'failed')),
                Job.attempted_at < instant - CLAIM_TIMEOUT).update({'status': 'review'}, synchronize_session=False)
            db.session.commit()
            return None
        eligible = Job.status == 'pending'
        if retry:
            eligible = or_(eligible, Job.status == 'failed',
                           and_(Job.status == 'sending', Job.attempted_at < instant - CLAIM_TIMEOUT))
        job_id, target_id, token = job.id, job.target_id, job.provider_token
        changed = Job.query.filter(Job.id == job_id, eligible).update({
            'status': 'sending', 'first_attempt_at': db.func.coalesce(Job.first_attempt_at, instant),
            'attempted_at': instant, 'attempts': Job.attempts + 1}, synchronize_session=False)
        db.session.commit()
        if not changed:
            return None

        context = provider_token.set(token)
        try:
            result = handler(target_id)
        except Exception:
            db.session.rollback()
            self.app.logger.exception('Email delivery job %s could not complete', job_id)
            result = False
        finally:
            provider_token.reset(context)
        Job.query.filter_by(id=job_id, status='sending', attempted_at=instant).update({
            'status': 'obsolete' if result is None else 'accepted' if result else 'failed'}, synchronize_session=False)
        db.session.commit()
        return result

    def outstanding(self):
        return self.Job.query.filter(self.Job.status.in_(('pending', 'sending', 'failed', 'review')))

    def process(self, limit=100, *, kind=None, recover=True):
        if recover:
            for stage_pending in self.recoveries:
                stage_pending()
        self.db.session.commit()
        Job = self.Job
        cutoff = now() - CLAIM_TIMEOUT
        stale = Job.query.filter(Job.status.in_(('sending', 'failed')), Job.first_attempt_at <= now() - SAFE_REPLAY_TIME,
                                 Job.attempted_at < cutoff)
        if kind:
            stale = stale.filter(Job.kind == kind)
        stale.update({'status': 'review'}, synchronize_session=False)
        self.db.session.commit()
        jobs = self.db.select(Job.id).where(or_(Job.status == 'pending',
            and_(Job.status == 'sending', Job.attempted_at < cutoff),
            and_(Job.status == 'failed', Job.attempts < 3, Job.attempted_at < cutoff)))
        if kind:
            jobs = jobs.where(Job.kind == kind)
        job_ids = self.db.session.scalars(jobs.order_by(Job.id).limit(limit)).all()
        for job_id in job_ids:
            self.run(self.db.session.get(Job, job_id), retry=True)
        return len(job_ids)


def register(app, db, model, Setting, settings, admin_required):
    queue = DeliveryQueue(app, db, model)
    app.extensions['email_delivery_queue'] = queue
    app.extensions['email_delivery_public_url'] = lambda: settings().get('public_app_url', '')
    app.extensions['email_delivery_last_run'] = lambda: last_run(db, Setting)

    @app.cli.command('process-email-deliveries')
    def process_email_deliveries():
        """Resume pending and interrupted transactional email jobs."""
        status = {'at': now().isoformat(), 'count': 0, 'ok': False}
        try:
            with app.test_request_context('/', base_url=settings()['public_app_url']):
                count = queue.process()
            status.update(ok=True, count=count)
        finally:
            db.session.rollback()
            db.session.merge(Setting(key=LAST_RUN_SETTING, value=json.dumps(status)))
            db.session.commit()
        click.echo(f'Processed {count} email job(s).')

    @app.post('/admin/communications/outgoing-emails/<int:job_id>/retry')
    @admin_required
    def communications_email_retry(job_id):
        token = session.get('client_csrf', '')
        if not token or not compare_digest(token, request.form.get('csrf_token', '')):
            abort(400)
        job = db.get_or_404(model, job_id)
        if session.get('pos_staff_id') and not app.extensions['pos_access'].allowed(RETRY_ENDPOINTS[job.kind]):
            abort(403)
        if job.status in ('accepted', 'obsolete', 'review'):
            abort(409)
        result = queue.run(job, retry=True)
        flash('Email accepted for sending.' if result else 'Email delivery is still unconfirmed.',
              'success' if result else 'error')
        return redirect(url_for('communications_outgoing'))


def last_run(db, Setting):
    record = db.session.get(Setting, LAST_RUN_SETTING)
    return json.loads(record.value) if record else None
