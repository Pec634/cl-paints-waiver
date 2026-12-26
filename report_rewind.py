"""Report date selection and reconstruction from existing booking audit records."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
from zoneinfo import ZoneInfo

UK = ZoneInfo('Europe/London')
UNKNOWN = 'Status not recorded'
FIELDS = ('Status', 'Estimated total')

def today():
    return datetime.now(UK).date()

def window(args, start, end):
    last = min(end, today())
    raw = args.get('as_of', '')
    selected = None
    if raw:
        try:
            selected = date.fromisoformat(raw)
        except ValueError:
            raise ValueError('Choose a valid report timeline date.') from None
        if not start <= selected <= last:
            raise ValueError('Choose a timeline date within the selected period and no later than today.')
    return selected, last

def parse_money(value):
    try:
        raw = Decimal(str(value).replace('£', '').replace(',', ''))
        return raw if raw.is_finite() and raw >= 0 else None
    except (InvalidOperation, ValueError, TypeError):
        return None

def audit_values(db, bookings, day):
    """Use timestamped before/after values. No guesses when history is missing or disagrees with current state."""
    if not bookings:
        return {}, {}
    ids = {b.id for b in bookings}
    records = defaultdict(list)
    # Read only the two specific fields; raw logs are never returned to the browser.
    for name in ('booking_change', 'booking_activity'):
        table = db.metadata.tables[name]
        raw = table.c.changes_json if name == 'booking_change' else table.c.details
        query = db.select(table.c.booking_id, table.c.created_at, table.c.id, raw)
        if name == 'booking_activity':
            query = query.where(table.c.role == 'report')
        # Existing histories can contain other private fields, but none are retained or exposed.
        for bid, timestamp, ident, payload in db.session.execute(query.where(table.c.booking_id.in_(ids))):
            if bid not in ids or not timestamp:
                continue
            try:
                changes = json.loads(payload)
                for key in FIELDS:
                    item = changes.get(key)
                    if isinstance(item, dict):
                        records[bid, key].append((timestamp, name, ident, item.get('before'), item.get('after')))
            except (ValueError, TypeError, AttributeError):
                continue
    upper = datetime.combine(day + timedelta(days=1), datetime.min.time(), UK).astimezone(timezone.utc).replace(tzinfo=None)
    def at(bid, key, current, normalize):
        changes = sorted(records.get((bid, key), []), key=lambda r: r[:3])
        if not changes or normalize(changes[-1][4]) != normalize(current):
            return None
        earlier = [r for r in changes if r[0] < upper]
        later = [r for r in changes if r[0] >= upper]
        if earlier:
            candidate = normalize(earlier[-1][4])
            if later and normalize(later[0][3]) not in (None, candidate):
                return None
            return candidate
        return normalize(later[0][3]) if later else None
    statuses, values = {}, {}
    for booking in bookings:
        statuses[booking.id] = at(booking.id, 'Status', booking.status,
            lambda v: v if isinstance(v, str) and v not in ('', 'Not set', 'Not recorded', 'Removed') else None) or UNKNOWN
        current = Decimal(booking.total_event_cost or 0) + Decimal(booking.travel_charge or 0)
        values[booking.id] = at(booking.id, 'Estimated total', current, parse_money)
    return statuses, values
