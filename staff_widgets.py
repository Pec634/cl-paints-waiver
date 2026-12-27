"""Minimal read-only schedule data for the optional Android staff widgets."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import jsonify, session

UK = ZoneInfo('Europe/London')


def _instant(value):
    if not value:
        return None
    try:
        when = datetime.fromisoformat(value)
        return when.astimezone(timezone.utc) if when.tzinfo is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def select_timing(catalog, linked, future, now):
    """Respect the till selection; otherwise never guess between concurrent events."""
    today = now.astimezone(UK).date().isoformat()
    trading = catalog.get('trading', {})
    if linked.get('day') == today and linked.get('id') in trading:
        picked = _timing(trading[linked['id']])
        return ('event', picked) if picked else ('no_time', None)
    # All of these times have already been made available to the current till
    # permission by the existing POS timing endpoint. Do not return their IDs.
    candidates = [timing for row in [*trading.values(), *catalog.get('bookings', [])]
                  if (timing := _timing(row))]
    active = [timing for timing in candidates if timing[0] <= now and
              (timing[1] is None or timing[1] > now)]
    if len(active) == 1:
        return 'event', active[0]
    if len(active) > 1:
        return 'choose', None
    upcoming = [timing for timing in candidates if timing[0] > now]
    if not upcoming:
        upcoming = [timing for row in future if (timing := _timing(row)) and timing[0] > now]
    upcoming.sort(key=lambda timing: timing[0])
    if upcoming:
        if len(upcoming) > 1 and upcoming[0][0] == upcoming[1][0]:
            return 'choose', None
        return 'event', upcoming[0]
    return 'none', None


def _timing(row):
    start = _instant(row.get('start'))
    finish = _instant(row.get('finish'))
    if not start:
        return None
    return start, finish if finish and finish > start else None


def register(app, admin_required, today_catalog, future_catalog):
    @app.get('/admin/pos/widget-summary')
    @admin_required
    def pos_widget_summary():
        now = datetime.now(timezone.utc)
        day = now.astimezone(UK).date()
        # The endpoint does not extend the existing session's idle timeout.
        if session.get('pos_staff_id'):
            expiry = min(session.get('pos_last_activity', 0) + 1800,
                         session.get('pos_signed_in_at', 0) + 28800)
        else:
            expiry = session.get('admin_last_activity', 0) + 1800
        if expiry <= now.timestamp():
            response = jsonify(error='Sign in to CL Paints POS again.')
            response.status_code = 401
        else:
            state, timing = select_timing(today_catalog(day), session.get('pos_till_event') or {},
                                         future_catalog(day), now)
            # One anonymous timer only: never send a customer, staff, booking or
            # venue name, participant, health record, reference, payment or QR.
            response = jsonify(
                state=state, server_ms=int(now.timestamp()*1000),
                valid_until_ms=int(min(expiry, (now + timedelta(minutes=30)).timestamp())*1000),
                start_ms=int(timing[0].timestamp()*1000) if timing else 0,
                finish_ms=int(timing[1].timestamp()*1000) if timing and timing[1] else 0)
        response.headers['Cache-Control'] = 'private, no-store'
        return response
