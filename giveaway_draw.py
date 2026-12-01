"""Persist one automatic giveaway result and portal notices in one transaction."""
from datetime import datetime, timedelta
from decimal import Decimal
import json
import math
import secrets
from flask import abort, jsonify, request, url_for, redirect, flash
from sqlalchemy.exc import IntegrityError


def define_model(db):
    class GiveawayDraw(db.Model):
        form_id = db.Column(db.Integer, db.ForeignKey('native_form.id'), primary_key=True)
        client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), nullable=False)
        account_number = db.Column(db.String(100), nullable=False)
        title = db.Column(db.String(150), nullable=False)
        drawn_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
        entrant_count = db.Column(db.Integer, nullable=False)
        @property
        def claim_deadline(self):
            return self.drawn_at + timedelta(days=14)
        @property
        def claimed_at(self):
            record = db.session.get(db._giveaway_round, (self.form_id, self.client_id))
            return record.claimed_at if record else None
        @property
        def can_redraw(self):
            return not self.claimed_at and datetime.utcnow() >= self.claim_deadline
        @property
        def days_remaining(self):
            return max(0, math.ceil((self.claim_deadline - datetime.utcnow()).total_seconds() / 86400))
    class GiveawayRound(db.Model):
        form_id = db.Column(db.Integer, db.ForeignKey('native_form.id'), primary_key=True)
        client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), primary_key=True)
        drawn_at = db.Column(db.DateTime, nullable=False)
        claimed_at = db.Column(db.DateTime)
    db._giveaway_round = GiveawayRound
    class GiveawayVoucher(db.Model):
        form_id = db.Column(db.Integer, db.ForeignKey('native_form.id'), primary_key=True)
        client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), nullable=False, index=True)
        code = db.Column(db.String(40), nullable=False, unique=True)
        booking_id = db.Column(db.Integer, unique=True)
    db._giveaway_voucher = GiveawayVoucher
    return GiveawayDraw


def register(app, db, Form, Submission, Account, admin_required, check, current_client):
    Draw = db._giveaway_draw
    Round = db._giveaway_round
    Voucher = db._giveaway_voucher

    def issue_voucher(draw):
        if not db.session.get(Voucher, draw.form_id):
            db.session.add(Voucher(form_id=draw.form_id, client_id=draw.client_id,
                                   code='VIP-WINNER-' + secrets.token_hex(6).upper()))

    def release_voucher(booking):
        if not Voucher.query.filter_by(booking_id=booking.id).update({Voucher.booking_id: None}):
            return
        schedule = json.loads(booking.event_schedule)
        for event in schedule['events']:
            discount = Decimal(event.pop('giveaway_discount', '0'))
            if discount:
                event['estimated_cost'] = str(Decimal(event['estimated_cost']) + discount)
                booking.total_event_cost += discount
        schedule.pop('giveaway_prize', None)
        booking.event_schedule = json.dumps(schedule)
        if booking.payment_preference == 'No payment required' and booking.total_event_cost:
            booking.payment_preference = 'Full payment'

    app.extensions['release_giveaway_voucher'] = release_voucher

    @app.context_processor
    def giveaway_vouchers():
        account = current_client() if request.endpoint == 'client.rewards' else None
        vouchers = Voucher.query.filter_by(client_id=account.id).all() if account else []
        return {'giveaway_vouchers': {voucher.form_id: voucher for voucher in vouchers}}

    @app.context_processor
    def giveaway_results():
        account = current_client() if request.endpoint == 'client.dashboard' else None
        return {'giveaway_results': Draw.query.order_by(Draw.drawn_at.desc()).limit(12).all(),
                'dashboard_giveaway_wins': Draw.query.filter_by(client_id=account.id).order_by(Draw.drawn_at.desc()).all() if account else []}

    @app.post('/admin/native-forms/<int:form_id>/draw')
    @admin_required
    def giveaway_draw(form_id):
        check()
        form = Form.query.filter_by(id=form_id).with_for_update().first_or_404()
        if form.kind != 'giveaway':
            abort(400)
        existing = Draw.query.filter_by(form_id=form_id).with_for_update().first()
        if existing and (not existing.can_redraw or request.form.get('draw_version') != existing.drawn_at.isoformat()):
            return jsonify(number=existing.account_number, saved=True)
        from giveaway_removal import eligible_accounts
        accounts = eligible_accounts(db, Account, Submission, form_id).order_by(Account.id).all()
        previous_ids = {item.client_id for item in db._giveaway_round.query.filter_by(form_id=form_id).all()}
        if existing:
            previous_ids.add(existing.client_id)
            if not db.session.get(db._giveaway_round, (form_id, existing.client_id)):
                db.session.add(db._giveaway_round(form_id=form_id, client_id=existing.client_id, drawn_at=existing.drawn_at))
        eligible = [account for account in accounts if account.id not in previous_ids]
        if not eligible:
            abort(400, 'No eligible clients have entered this giveaway.')
        winner = secrets.choice(eligible)
        draw = existing or Draw(form_id=form.id)
        draw.client_id = winner.id
        draw.account_number = winner.account_number
        draw.title = form.title
        draw.drawn_at = datetime.utcnow()
        draw.entrant_count = len(eligible)
        db.session.add(draw)
        db.session.add(db._giveaway_round(form_id=form.id, client_id=winner.id, drawn_at=draw.drawn_at))
        # Closing entries and saving notices happen atomically with the winner.
        form.enabled = False
        Notice = app.extensions['client_notification_model']
        notices = []
        for account in accounts:
            details = f'{form.title} has been drawn. Winning client account: {winner.account_number}. '
            details += (f'Congratulations! You have won. Contact CL Paints to claim within 14 days, by {draw.claim_deadline.strftime("%d/%m/%Y %H:%M")} UTC. If you do not respond by then, another winner may be drawn.' if account.id == winner.id
                        else 'Thank you for entering. Visit your Rewards page for the result and future giveaways.')
            notice = Notice(email=account.email, kind='reward', reference=f'Giveaway-{form.id}', details=details)
            db.session.add(notice)
            notices.append((account.first_name or 'there', notice))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            existing = db.session.get(Draw, form_id)
            if existing:
                return jsonify(number=existing.account_number, saved=True)
            raise
        for name, notice in notices:
            # Demo accounts are local fixtures and must never receive email.
            if notice.email.endswith('@example.invalid'):
                continue
            try:
                app.extensions['client_notice_deliver'](notice, name, url_for('client.rewards', _external=True))
            except Exception:
                db.session.rollback()
                app.logger.exception('Giveaway email failed; saved portal notice remains available')
        return jsonify(number=draw.account_number, saved=True)

    @app.post('/admin/native-forms/<int:form_id>/draw/claim')
    @admin_required
    def giveaway_claim(form_id):
        check()
        draw = Draw.query.filter_by(form_id=form_id).with_for_update().first_or_404()
        if request.form.get('draw_version') != draw.drawn_at.isoformat():
            abort(409, 'The winner has changed. Refresh before recording a claim.')
        if draw.can_redraw:
            abort(409, 'The 14-day claim deadline has passed.')
        record = db.session.get(db._giveaway_round, (form_id, draw.client_id))
        if not record:
            record = db._giveaway_round(form_id=form_id, client_id=draw.client_id, drawn_at=draw.drawn_at)
            db.session.add(record)
        if not record.claimed_at:
            record.claimed_at = datetime.utcnow()
        issue_voucher(draw)
        db.session.commit()
        flash('Prize claim recorded. Another winner cannot be drawn.', 'success')
        return redirect(url_for('native_form_entries', form_id=form_id))

    @app.post('/admin/native-forms/<int:form_id>/draw/claim/reset')
    @admin_required
    def giveaway_reset_claim(form_id):
        check()
        if request.form.get('confirm_reset') != 'yes':
            abort(400, 'Confirm that this giveaway claim was recorded in error.')

        draw = Draw.query.filter_by(form_id=form_id).with_for_update().first_or_404()
        if request.form.get('draw_version') != draw.drawn_at.isoformat():
            abort(409, 'The winner has changed. Refresh before correcting the claim.')

        claimed_at = draw.claimed_at
        if not claimed_at or request.form.get('claim_version') != claimed_at.isoformat():
            abort(409, 'The claim status has changed. Refresh before correcting the claim.')

        voucher = db.session.get(Voucher, form_id)
        if voucher and voucher.booking_id is not None:
            abort(409, 'The winner code is already attached to a booking.')
        if voucher:
            removed = Voucher.query.filter_by(form_id=form_id, booking_id=None).delete()
            if removed != 1:
                abort(409, 'The winner code has changed. Refresh before correcting the claim.')
        changed = Round.query.filter_by(form_id=form_id, client_id=draw.client_id, claimed_at=claimed_at).update(
            {Round.claimed_at: None})
        if changed != 1:
            abort(409, 'The claim status has changed. Refresh before correcting the claim.')
        db.session.commit()
        flash('Recorded claim cleared. The original claim deadline still applies.', 'success')
        return redirect(url_for('native_form_entries', form_id=form_id))

    @app.post('/client/giveaways/<int:form_id>/claim')
    def client_giveaway_claim(form_id):
        account = current_client()
        if not account:
            abort(401)
        check()
        draw = Draw.query.filter_by(form_id=form_id).with_for_update().first_or_404()
        if draw.client_id != account.id:
            abort(403)
        if draw.can_redraw:
            abort(409, 'The 14-day claim deadline has passed.')
        record = db.session.get(db._giveaway_round, (form_id, account.id))
        if not record:
            record = db._giveaway_round(form_id=form_id, client_id=account.id, drawn_at=draw.drawn_at)
            db.session.add(record)
        if not record.claimed_at:
            record.claimed_at = datetime.utcnow()
        issue_voucher(draw)
        db.session.commit()
        flash('Your prize is claimed. Your VIP winner code is in Giveaway results below.', 'success')
        return redirect(url_for('client.rewards'))
