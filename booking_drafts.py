"""Private, resumable client booking forms and staff-only planning summaries."""
from datetime import datetime
import json
import re
import secrets
from zoneinfo import ZoneInfo

from flask import abort, flash, g, jsonify, make_response, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from booking_sources import booking_source, booking_source_detail


UK = ZoneInfo('Europe/London')
FIELDS = set('''
    request_type client_type business_name job_title title first_name last_name date_of_birth
    phone client_address address_property address_street
    address_city address_state address_postcode address_country address_country_code
    single_date booking_package booking_extras payment_preference promo_code giveaway_code booking_source booking_source_detail
'''.split())
EVENT_FIELDS = set('''
    date start_time finish_time event_address event_type theme pitch_fee_required pitch_fee_amount
    expected_attendees publicity_type location_type charge_type revenue_share_percent
    celebrates_christmas_easter additional_info
'''.split())


def define_model(db):
    class BookingDraft(db.Model):
        key = db.Column(db.String(32), primary_key=True)
        client_id = db.Column(db.Integer, db.ForeignKey('client_account.id', ondelete='CASCADE'), nullable=False, index=True)
        version = db.Column(db.Integer, nullable=False, default=1)
        state = db.Column(db.String(12), nullable=False, default='active', index=True)
        payload = db.Column(db.Text, nullable=False, default='{}')
        updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

        @property
        def values(self):
            return json.loads(self.payload)

        @property
        def days(self):
            return self.values.get('schedule', {}).get('events', [])

    return BookingDraft


def valid_key(key):
    return isinstance(key, str) and re.fullmatch(r'[A-Za-z0-9_-]{32}', key) is not None


def draft_content(payload):
    fields, schedule = payload.get('fields'), payload.get('schedule')
    if not isinstance(fields, dict) or not isinstance(schedule, dict):
        raise ValueError('The draft could not be read. Reload the booking form and try again.')
    days = schedule.get('events')
    if not isinstance(days, list) or len(days) > 10 or not all(isinstance(day, dict) for day in days):
        raise ValueError('A draft can contain up to ten event days.')
    saved = {key: value[:1000] for key, value in fields.items() if key in FIELDS and isinstance(value, str)}
    if 'booking_source' in saved:
        saved['booking_source'] = booking_source(saved['booking_source'])
    detail = booking_source_detail(saved.get('booking_source'), saved.pop('booking_source_detail', None))
    if detail:
        saved['booking_source_detail'] = detail
    extras = fields.get('booking_extras')
    if isinstance(extras, list):
        saved['booking_extras'] = [value[:200] for value in extras[:30] if isinstance(value, str)]
    events = [{key: value[:4000 if key == 'additional_info' else 1000] for key, value in day.items()
               if key in EVENT_FIELDS and isinstance(value, str)} for day in days]
    return dict(fields=saved, schedule=dict(events=events, same_details=schedule.get('same_details') is True))


class BookingDrafts:
    def __init__(self, app, db, Draft, Account, current_client, admin_required):
        self.db, self.Draft, self.Account = db, Draft, Account
        app.jinja_env.globals['booking_draft_fields'] = sorted(FIELDS - {'booking_extras'})

        @app.after_request
        def private_draft_headers(response):
            endpoint = request.endpoint
            if endpoint in ('client.dashboard', 'client.bookings', 'client_save_booking_draft',
                            'client_discard_booking_draft', 'admin_calendar', 'admin_booking_drafts', 'admin_booking_draft'
                            ) or (endpoint == 'booking_request' and ('resume' in request.args or session.get('client_id'))):
                response.headers['Cache-Control'] = 'private, no-store'
                response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
            return response

        @app.context_processor
        def draft_client_context():
            if request.endpoint not in ('client.dashboard', 'client.bookings'):
                return {}
            account = current_client()
            return dict(client_booking_drafts=self.active(account.id).all()) if account else {}

        @app.post('/client/booking-drafts/save')
        def client_save_booking_draft():
            account = current_client()
            if not account or getattr(g, 'private_booking', None):
                return jsonify(error='Sign in to save a booking draft.'), 401
            if request.content_length and request.content_length > 150_000:
                return jsonify(error='This draft is too large to save.'), 413
            self.check_csrf(request.headers.get('X-CSRF-Token', ''))
            payload = request.get_json(silent=True)
            if (not isinstance(payload, dict) or not valid_key(payload.get('key'))
                    or type(payload.get('version')) is not int or not 0 <= payload['version'] < 2**31 - 1):
                return jsonify(error='Reload the booking form and try saving again.'), 400
            key, version = payload['key'], payload['version']
            try:
                values = json.dumps(draft_content(payload))
            except ValueError as exc:
                return jsonify(error=str(exc)), 400
            try:
                saved_at = datetime.utcnow()
                if version == 0:
                    db.session.add(Draft(key=key, client_id=account.id, payload=values, updated_at=saved_at))
                elif not self.update(account.id, key, version, dict(payload=values, updated_at=saved_at)):
                    raise ValueError('This draft changed or was submitted on another device. Open it again from My bookings.')
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                return jsonify(error='A newer version of this draft exists. Open it from My bookings.'), 409
            except ValueError as exc:
                db.session.rollback()
                return jsonify(error=str(exc)), 409
            except SQLAlchemyError:
                db.session.rollback()
                return jsonify(error='The draft could not be saved. Your form is still open; please retry.'), 503
            return jsonify(version=version + 1, resume_url=url_for('booking_request', resume=key),
                           saved_at=saved_at.replace(tzinfo=ZoneInfo('UTC')).astimezone(UK).strftime('%d %b %Y at %H:%M'))

        @app.post('/client/booking-drafts/<key>/discard')
        def client_discard_booking_draft(key):
            account = current_client()
            if not account or getattr(g, 'private_booking', None):
                return redirect(url_for('client.login'))
            self.check_csrf(request.form.get('csrf_token', ''))
            self.find(account.id, key)
            if not self.update(account.id, key, request.form.get('version', type=int),
                               dict(state='discarded', payload='{}', updated_at=datetime.utcnow())):
                flash('This draft changed. Refresh its details before discarding it.', 'error')
            else:
                flash('Booking draft discarded.', 'success')
            db.session.commit()
            return redirect(url_for('client.bookings'))

        @app.get('/admin/calendar/booking-drafts')
        @admin_required
        def admin_booking_drafts():
            summaries = self.summaries()
            return make_response(render_template('admin_booking_drafts.html', summaries=summaries),
                                 {'Cache-Control': 'private, no-store'})

        @app.get('/admin/calendar/booking-drafts/<key>')
        @admin_required
        def admin_booking_draft(key):
            row = self.active().filter_by(key=key).first_or_404()
            account = db.get_or_404(Account, row.client_id)
            return make_response(render_template('admin_booking_drafts.html', summaries=[(row, account)], single=True),
                                 {'Cache-Control': 'private, no-store'})

    def check_csrf(self, supplied):
        token = session.get('client_csrf')
        if not token or not secrets.compare_digest(token, supplied):
            abort(400)

    def active(self, client_id=None):
        query = self.Draft.query.filter_by(state='active')
        if client_id is not None:
            query = query.filter_by(client_id=client_id)
        return query.order_by(self.Draft.updated_at.desc(), self.Draft.key)

    def find(self, client_id, key):
        if not valid_key(key):
            abort(404)
        return self.active(client_id).filter_by(key=key).first_or_404()

    def update(self, client_id, key, version, values):
        if type(version) is not int or not 0 < version < 2**31 - 1:
            return 0
        return self.Draft.query.filter_by(client_id=client_id, key=key, version=version, state='active').update(
            dict(values, version=self.Draft.version + 1), synchronize_session=False)

    def consume(self, client_id, key, version):
        if not valid_key(key) or version is None or version < 0:
            raise ValueError('This booking draft is no longer current. Reopen it from My bookings.')
        if version == 0:
            if self.db.session.get(self.Draft, key):
                raise ValueError('This booking draft has changed. Reopen it from My bookings.')
            return
        if not self.update(client_id, key, version, dict(state='submitted', payload='{}', updated_at=datetime.utcnow())):
            raise ValueError('This booking draft was changed, discarded or submitted. Open My bookings to continue.')

    def summaries(self):
        return self.db.session.query(self.Draft, self.Account).join(
            self.Account, self.Draft.client_id == self.Account.id).filter(self.Draft.state == 'active').order_by(
            self.Draft.updated_at.desc(), self.Draft.key).all()

    def calendar_rows(self, today, window_start=None, window_end=None):
        rows = []
        for draft, account in self.summaries():
            for day in draft.days:
                try:
                    start = datetime.strptime(f"{day.get('date')}T{day.get('start_time')}", '%Y-%m-%dT%H:%M')
                    end = datetime.strptime(f"{day.get('date')}T{day.get('finish_time')}", '%Y-%m-%dT%H:%M')
                except ValueError:
                    continue
                if (end > start and start.date() >= today
                        and (window_start is None or end > window_start)
                        and (window_end is None or start < window_end)):
                    rows.append(dict(draft=draft.key, label=f'{account.first_name} {account.last_name}'.strip(),
                        start=start, end=end, booking=None, block_status='Draft booking', conflicts=[]))
        return rows
