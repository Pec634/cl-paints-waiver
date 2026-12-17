"""Retryable delivery for client emails that need a booking action."""
from datetime import datetime
import secrets

from flask import abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError


LABELS = {
    'request': 'Booking request confirmation',
    'review': 'Booking review and agreement',
    'payment': 'Payment request',
    'confirmed': 'Booking confirmation',
    'date_change': 'Proposed date change',
}


def define_model(db):
    class BookingEmailDelivery(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), nullable=False, index=True)
        key = db.Column(db.String(90), nullable=False, unique=True)
        kind = db.Column(db.String(20), nullable=False)
        target_id = db.Column(db.Integer, nullable=False)
        change_id = db.Column(db.Integer)
        status = db.Column(db.String(12), nullable=False, default='pending', index=True)
        attempted_at = db.Column(db.DateTime)
    return BookingEmailDelivery


def register(app, db, Delivery, Booking, Notice, Change, Proposal, request_confirmation, send_email, admin_required):
    queue = app.extensions['email_delivery_queue']

    def applicable(row, booking):
        if booking is None:
            return False
        if row.kind == 'date_change':
            proposal = db.session.get(Proposal, row.target_id)
            return booking.status == 'Accepted' and proposal and proposal.booking_id == booking.id and proposal.display_status == 'Pending'
        status = {'request': 'Under Review', 'review': 'Under Review', 'payment': 'Awaiting Payment', 'confirmed': 'Accepted'}
        if booking.status != status[row.kind]:
            return False
        if row.kind in ('review', 'payment', 'confirmed'):
            notice = db.session.get(Notice, row.target_id)
            if not notice or notice.email.strip().casefold() != booking.email.strip().casefold():
                return False
        if row.kind == 'review':
            from booking_on_behalf import pending_agreement
            return pending_agreement(booking)
        if row.kind == 'payment':
            return app.extensions['payment_summary'](booking)['outstanding'] > 0
        return True

    def deliver(delivery_id):
        row = db.session.get(Delivery, delivery_id)
        if row is None:
            return None
        if row.status == 'sent':
            return True
        row.status = 'sending'
        row.attempted_at = datetime.utcnow()
        db.session.commit()
        booking = db.session.get(Booking, row.booking_id)
        if not applicable(row, booking):
            row.status = 'obsolete'
            db.session.commit()
            return None
        try:
            path = url_for('client.booking_detail', booking_id=booking.id)
            base = app.extensions['email_delivery_public_url']()
            link = base.rstrip('/') + path if base else url_for('client.booking_detail', booking_id=booking.id, _external=True)
            if row.kind == 'request':
                sent = request_confirmation(booking)
            elif row.kind == 'date_change':
                proposal = db.session.get(Proposal, row.target_id)
                sent = send_email(booking.email, f'CL Paints: proposed date change for {booking.public_reference}',
                    f'Hello {booking.first_name},\n\nPlease review the proposed date and time '
                    f'({proposal.starts_at:%d %b %Y at %H:%M} UK time). Your current booking stays in place '
                    f'until you accept an available proposal.\n\n{link}#date-proposals')
            else:
                notice = db.session.get(Notice, row.target_id)
                change = db.session.get(Change, row.change_id) if row.change_id else None
                if not notice or notice.email.strip().casefold() != booking.email.strip().casefold():
                    row.status = 'obsolete'
                    db.session.commit()
                    return None
                sent = app.extensions['client_notice_deliver'](notice, booking.first_name, link, True, change)
            row.status = 'sent' if sent else 'failed'
            db.session.commit()
            return bool(sent)
        except Exception:
            db.session.rollback()
            app.logger.exception('Booking email delivery failed')
            row.status = 'failed'
            db.session.commit()
            return False

    def enqueue(booking, kind, target_id=None, change_id=None):
        target_id = target_id or booking.id
        key = f'{kind}:{target_id}'
        row = Delivery.query.filter_by(key=key).first()
        if not row:
            row = Delivery(booking_id=booking.id, kind=kind, target_id=target_id, key=key, change_id=change_id)
            db.session.add(row)
            try:
                db.session.flush()
                queue.stage('booking', row.id)
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                row = Delivery.query.filter_by(key=key).one()
        return queue.send('booking', row.id) if row.status == 'pending' else row.status == 'sent'

    def recover_existing():
        jobs = db.select(queue.Job.target_id).where(queue.Job.kind == 'booking')
        for row in Delivery.query.filter(Delivery.status.in_(('pending', 'sending', 'failed')),
                                         Delivery.id.notin_(jobs)).order_by(Delivery.id).limit(100):
            status = 'review' if row.status == 'sending' else 'pending'
            queue.stage('booking', row.id, status=status)

    queue.handlers['booking'] = deliver
    def booking_reference(delivery_id):
        row = db.session.get(Delivery, delivery_id)
        booking = db.session.get(Booking, row.booking_id) if row else None
        return booking.public_reference if booking else ''

    queue.references['booking'] = booking_reference
    queue.recoveries.append(recover_existing)

    def failed():
        rows = db.session.query(Delivery, Booking).join(Booking, Delivery.booking_id == Booking.id).filter(
            Delivery.status.in_(('failed', 'sending'))).order_by(Delivery.attempted_at.desc(), Delivery.id.desc())
        return [(row, booking) for row, booking in rows if applicable(row, booking)]

    app.extensions['queue_booking_email'] = enqueue
    app.extensions['failed_booking_emails'] = failed

    @app.route('/admin/communications/booking-email-retries', methods=['GET', 'POST'])
    @admin_required
    def admin_booking_email_retries():
        token = session.setdefault('booking_email_retry_csrf', secrets.token_urlsafe(32))
        if request.method == 'POST':
            if not secrets.compare_digest(token, request.form.get('csrf_token', '')):
                abort(400)
            row = db.get_or_404(Delivery, request.form.get('delivery_id', type=int))
            job = queue.Job.query.filter_by(kind='booking', target_id=row.id).first()
            if job is None and row.status == 'sending':
                queue.stage('booking', row.id, status='review')
                db.session.commit()
                flash('Check the sending outcome in Resend before resending this email.', 'warning')
                return redirect(url_for('communications_outgoing'))
            result = queue.send('booking', row.id, retry=True)
            if result is None:
                flash('This email no longer matches the current booking.', 'error')
            else:
                flash('Booking email sent.' if result else 'Email delivery is still unconfirmed.', 'success' if result else 'error')
            return redirect(url_for('admin_booking_email_retries'))
        response = app.make_response(render_template('admin_booking_email_retries.html', rows=failed(), labels=LABELS, csrf=token))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
