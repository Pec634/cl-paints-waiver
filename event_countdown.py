"""One UK event-start timestamp for event readiness, dashboard and till."""
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

UK = ZoneInfo('Europe/London')


def parse_start(value):
    if value:
        try:
            parsed = datetime.strptime(value, '%H:%M').time()
            if parsed.strftime('%H:%M') == value:
                return parsed
        except ValueError:
            pass
    return None


def event_start(day, start):
    try:
        day = date.fromisoformat(day) if isinstance(day, str) else day
        start = parse_start(start) if isinstance(start, str) else start
        if not isinstance(day, date) or not isinstance(start, time):
            return None
        wall = datetime.combine(day, start)
        instant = wall.replace(tzinfo=UK, fold=0).astimezone(timezone.utc)
        # A spring-forward clock time that never occurred cannot start an event.
        return instant if instant.astimezone(UK).replace(tzinfo=None) == wall else None
    except (TypeError, ValueError, OverflowError):
        return None


def timing_payload(day, start, finish, extra=0):
    starts = event_start(day, start)
    ends = event_start(day, finish)
    if not starts or (ends and ends <= starts):
        ends = None
    return dict(start=starts.isoformat() if starts else '', finish=ends.isoformat() if ends else '',
                extra=extra if ends else 0,
                local_finish=ends.astimezone(UK).strftime('%H:%M') if ends else '')


def till_timer_catalog(events, Booking, original_schedule, extensions, today):
    trading_days = {}
    private_rows = []
    for booking in Booking.query.filter_by(status='Accepted').order_by(Booking.id):
        days = original_schedule(booking)
        if not any(row.get('date') == today for row in days):
            continue
        paid = {}
        if extensions:
            def count(index, extension):
                if extension.sale.status == 'Paid':
                    paid[index] = paid.get(index, 0) + extension.minutes
            days = extensions.apply_schedule(booking, days, on_applied=count)
        for index, row in enumerate(days):
            if row.get('date') != today:
                continue
            timing = timing_payload(today, row.get('start_time'), row.get('finish_time'), paid.get(index, 0))
            trading_days[booking.id, index] = timing
            private_rows.append(dict(key=f'{booking.id}:{index}',
                label=f"{booking.public_reference} · {row.get('event_type') or 'Booking'} · {row.get('start_time', '')}",
                index=index, booking_id=booking.id, **timing))
    trading, linked = {}, set()
    for event in events:
        if event.event_date.isoformat() != today:
            continue
        if getattr(event, 'booking_id', None):
            key = (event.booking_id, (event.booking_day_number or 1)-1)
            if key in trading_days:
                trading[str(event.id)] = trading_days[key]
                linked.add(key)
        else:
            trading[str(event.id)] = timing_payload(event.event_date, getattr(event, 'start_time', None),
                                                       getattr(event, 'finish_time', None))
    return dict(trading=trading, bookings=[row for row in private_rows if (row['booking_id'], row['index']) not in linked])
