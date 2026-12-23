"""Paid, same-day booking extensions handled through the existing POS sale."""
from datetime import datetime, timedelta, timezone
import json
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from flask import abort, make_response, redirect, render_template, url_for
from sqlalchemy import text
from sqlalchemy.orm import joinedload


UK = ZoneInfo('Europe/London')
MAX_SAME_DAY_MINUTES = 24 * 60 - 15
BILLED_TO_BOOKING = 'Added to booking'


def define_model(db, Sale):
    class BookingExtension(db.Model):
        sale_id = db.Column(db.Integer, db.ForeignKey('pos_sale.id'), primary_key=True)
        booking_day = db.Column(db.Date, nullable=False)
        original_finish = db.Column(db.DateTime, nullable=False)
        minutes = db.Column(db.Integer, nullable=False)
        confirmed_start = db.Column(db.DateTime)
        confirmed_finish = db.Column(db.DateTime)
        review_reason = db.Column(db.String(255))
        active_key = db.Column(db.String(60), unique=True)
        sale = db.relationship(Sale, backref=db.backref('booking_extension', uselist=False))
    return BookingExtension


class BookingExtensions:
    def __init__(self, app, db, Booking, Sale, settings, current_client):
        self.app, self.db, self.Booking, self.Sale = app, db, Booking, Sale
        self.Extension = Sale.Extension
        self.settings = settings
        app.jinja_env.globals['booking_extension_sales'] = lambda booking: self.completed(booking.id)
        app.jinja_env.globals['extension_booking'] = lambda sale: db.session.get(Booking, sale.booking_id)

        @app.get('/client/booking-extension-receipts/<int:sale_id>')
        def client_extension_receipt(sale_id):
            account = current_client()
            if not account:
                return redirect(url_for('client.login'))
            sale = db.session.get(Sale, sale_id)
            if not sale or not sale.booking_extension or sale.status != 'Paid':
                abort(404)
            booking = db.session.get(Booking, sale.booking_id)
            if not booking or booking.email.strip().casefold() != account.email.strip().casefold():
                abort(404)
            response = make_response(render_template('client/booking_extension_receipt.html',
                sale=sale, booking=booking, items=json.loads(sale.items_json), client_account=account))
            response.headers['Cache-Control'] = 'private, no-store'
            return response

    def completed(self, booking_id):
        return self.Extension.query.options(joinedload(self.Extension.sale)).join(self.Sale).filter(
            self.Sale.booking_id == booking_id, self.Sale.status.in_(('Paid', BILLED_TO_BOOKING))
        ).order_by(self.Sale.id).all()

    def private_day(self, booking, day):
        return (day.get('publicity_type') or booking.publicity_type) == 'Private'

    def finance_issues(self):
        issues = {}
        sales = self.Sale.query.join(self.Extension).options(joinedload(self.Sale.booking_extension)).filter(
            self.Sale.status == 'Paid', self.Extension.review_reason.is_not(None))
        for sale in sales:
            if sale.refunded_total < sale.amount:
                issues.setdefault(sale.booking_id, []).append(
                    f'Till sale #{sale.id}: {sale.booking_extension.review_reason}')
        return issues

    def apply_schedule(self, booking, events, on_applied=None):
        if not booking.id:
            return events
        for row in self.completed(booking.id):
            index = row.sale.event_index
            if not row.confirmed_finish or index is None or not 0 <= index < len(events):
                continue
            day = events[index]
            original = row.original_finish
            if day.get('date') == row.booking_day.isoformat() and str(day.get('finish_time', ''))[:5] == original.strftime('%H:%M'):
                events[index] = dict(day, finish_time=row.confirmed_finish.strftime('%H:%M'),
                                     extension_billed=row.sale.status == BILLED_TO_BOOKING)
                if on_applied:
                    on_applied(index, row)
        return events

    def today(self):
        return datetime.now(UK).date()

    def choices(self):
        today = self.today().isoformat()
        return [(booking, index, day) for booking in self.Booking.query.filter_by(status='Accepted').all()
                for index, day in enumerate(self.app.extensions['booking_schedule'](booking))
                if day.get('date') == today]

    def rate(self):
        settings = self.settings()
        configured = settings.get('extra_time_rate')
        return Decimal(configured) if configured else (Decimal(settings['hourly_rate']) / 4).quantize(
            Decimal('.01'), rounding=ROUND_HALF_UP)

    def finish_time(self, booking, index):
        events = self.app.extensions['booking_schedule'](booking)
        if booking.status != 'Accepted' or index is None or not 0 <= index < len(events):
            raise ValueError('Choose a confirmed booking day.')
        day = events[index]
        try:
            finish = datetime.fromisoformat(f"{day['date']}T{day['finish_time']}")
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError('This booking day needs a valid finish time.') from exc
        return finish

    def window(self, booking, index, original, minutes, now):
        if self.finish_time(booking, index) != original or original.date() != now.date():
            raise ValueError('The booking finish time changed or the event day has passed.')
        if now < original:
            raise ValueError('Stop at the agreed finish time before taking an extra-time payment.')
        start = now.replace(second=0, microsecond=0)
        if start < now:
            start += timedelta(minutes=1)
        end = start + timedelta(minutes=minutes)
        if end.date() != original.date():
            raise ValueError('This extension would finish after midnight.')
        buffer = timedelta(minutes=int(self.settings().get('calendar_buffer_minutes', '0')))
        for row in self.app.extensions['calendar_rows']():
            other = row['booking']
            if row.get('collection') or (other and other.status != 'Accepted'):
                continue
            if row.get('hold_email') == booking.email.strip().lower():
                continue
            if other and other.id == booking.id and row['day'] == index + 1:
                continue
            if row['occupied_start'] < end + buffer and start < row['occupied_end']:
                raise ValueError('The extension overlaps another booking or unavailable time.')
        return start, end

    def reserve(self, booking_id, index, minutes, quoted_amount, *, bill_later=False):
        if bill_later and self.db.engine.dialect.name == 'sqlite':
            self.Booking.query.filter_by(id=booking_id).update(
                {self.Booking.status: self.Booking.status}, synchronize_session=False)
        booking = self.Booking.query.filter_by(id=booking_id).with_for_update().first()
        if not booking or minutes is None or not 15 <= minutes <= MAX_SAME_DAY_MINUTES or minutes % 15:
            raise ValueError('Select a booking and an extension in 15-minute increments.')
        amount = self.rate() * (minutes // 15)
        if quoted_amount != f'{amount:.2f}':
            raise ValueError('The price changed. Review the amount and confirm again.')
        original = self.finish_time(booking, index)
        active_key = f'{booking.id}:{index}:{original.date().isoformat()}'
        existing = self.Extension.query.filter_by(active_key=active_key).first()
        if existing:
            expired = existing.sale.created_at <= datetime.utcnow() - timedelta(seconds=30)
            fully_refunded = existing.review_reason and existing.sale.refunded_total >= existing.sale.amount
            if (existing.sale.status == 'Ready' and expired) or fully_refunded:
                existing.active_key = None
                self.db.session.flush()
            else:
                return booking, None, existing.sale
        self.window(booking, index, original, minutes, datetime.now(UK).replace(tzinfo=None))
        return booking, amount, self.Extension(booking_day=original.date(), original_finish=original,
                                               minutes=minutes, active_key=active_key)

    def add_to_balance(self, booking, day_index, extension, amount):
        from payment_workflow import payments_allowed

        day = self.app.extensions['booking_schedule'](booking)[day_index]
        if not self.private_day(booking, day) or not payments_allowed(booking):
            raise ValueError('Only confirmed private bookings eligible for online payments can add extra time to the balance.')
        if self.app.extensions['booking_has_open_checkout'](booking.id):
            raise ValueError('An earlier SumUp checkout is open. Check its status and wait for it to close before changing the balance.')
        self.lock_calendar()
        now = datetime.now(UK).replace(tzinfo=None)
        extension.confirmed_start, extension.confirmed_finish = self.window(
            booking, day_index, extension.original_finish, extension.minutes, now)
        total = (booking.total_event_cost or Decimal('0')) + amount
        if total > Decimal('999999.99'):
            raise ValueError('The extra-time charge would exceed the maximum booking price.')
        booking.total_event_cost = total
        extension.active_key = None

    def lock_calendar(self):
        # Booking row locks cover one booking. Extensions can overlap across bookings.
        if self.db.engine.dialect.name == 'postgresql':
            self.db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': 73920541})

    def check_start(self, sale):
        row = sale.booking_extension
        booking = self.Booking.query.filter_by(id=sale.booking_id).with_for_update().one()
        self.window(booking, sale.event_index, row.original_finish, row.minutes, datetime.now(UK).replace(tzinfo=None))

    def settle(self, sale):
        row = sale.booking_extension
        if not row:
            return
        if sale.status != 'Paid':
            row.active_key = None
            return
        booking = self.Booking.query.filter_by(id=sale.booking_id).with_for_update().one()
        self.lock_calendar()
        paid_local = sale.paid_at.replace(tzinfo=timezone.utc).astimezone(UK).replace(tzinfo=None)
        now = datetime.now(UK).replace(tzinfo=None)
        try:
            if (now - paid_local) > timedelta(minutes=5):
                raise ValueError('Payment was verified too late to confirm the extension automatically.')
            row.confirmed_start, row.confirmed_finish = self.window(
                booking, sale.event_index, row.original_finish, row.minutes, max(paid_local, now))
            row.active_key = None
        except ValueError as exc:
            row.review_reason = str(exc)
