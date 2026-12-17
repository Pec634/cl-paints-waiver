"""Shared scheduled entry point and last-run status for provider reconciliation."""
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe

import click
from sqlalchemy.exc import IntegrityError


TASKS = {
    'Bookings': 'booking_payment_reconciliation',
    'CL Creates': 'creates_payment_reconciliation',
    'Historic Moodboard': 'moodboard_payment_reconciliation',
    'Till': 'pos_verify_pending_cards',
}


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def define_model(db):
    class PaymentReconciliation(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        started_at = db.Column(db.DateTime)
        finished_at = db.Column(db.DateTime)
        lease_until = db.Column(db.DateTime)
        lease_token = db.Column(db.String(44))
        results = db.Column(db.JSON, nullable=False, default=dict)

    return PaymentReconciliation


def reconcile_checkouts(db, rows, verify, reference, on_failure=None):
    report = dict(checked=0, recorded=0, errors=[])
    for row in rows.all():
        identity, label = row.id, reference(row)
        report['checked'] += 1
        try:
            if verify(row):
                report['recorded'] += 1
        except ValueError:
            db.session.rollback()
            report['errors'].append(label)
            if on_failure:
                on_failure(identity)
    return report


def register(app, db, Run):
    app.extensions['payment_reconciliation_status'] = lambda: db.session.get(Run, 1)

    @app.cli.command('reconcile-payments')
    def reconcile_payments():
        """Check pending provider results for bookings, orders, and till sales."""
        if db.session.get(Run, 1) is None:
            db.session.add(Run(id=1))
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
        now = utc_now()
        lease = token_urlsafe(24)
        claimed = Run.query.filter(Run.id == 1, db.or_(Run.lease_until.is_(None), Run.lease_until < now)).update(
            dict(lease_token=lease, lease_until=now + timedelta(minutes=25), started_at=now), synchronize_session=False)
        db.session.commit()
        if not claimed:
            click.echo('Payment reconciliation is already running.')
            return

        results = {}
        for label, extension in TASKS.items():
            task = app.extensions.get(extension)
            try:
                report = task() if task else None
                if report is None:
                    results[label] = dict(configured=False)
                    click.echo(f'{label} is unavailable or SumUp is not configured.')
                    continue
                counts = {key: report[key] for key in ('checked', 'recorded')}
                results[label] = dict(configured=True, **counts, errors=report['errors'][:25], error_count=len(report['errors']))
                click.echo(f"{label} checked {counts['checked']}, recorded {counts['recorded']}, needs review {len(report['errors'])}.")
            except Exception:
                db.session.rollback()
                app.logger.exception('Payment reconciliation failed for %s', label)
                results[label] = dict(configured=True, failed=True)
        Run.query.filter_by(id=1, lease_token=lease).update(dict(results=results,
            finished_at=utc_now(), lease_token=None, lease_until=None), synchronize_session=False)
        db.session.commit()
        if any(result.get('failed') for result in results.values()):
            raise click.ClickException('A payment check failed. Open Finance Checks or review the application log.')
