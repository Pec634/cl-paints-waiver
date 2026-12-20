"""Pure policy shared by the live email workflow editor and delivery worker."""
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
from zoneinfo import ZoneInfo

UK = ZoneInfo('Europe/London')
UTC = timezone.utc
GROUPS = {
    'website': 'website', 'portal': 'portal', 'account-created': 'account',
    **dict.fromkeys(('booking','confirmed','date-proposed','date-accepted','date-declined',
        'cancelled','completed','deposit','invoice','booking-payment','booking-message','booking-alteration'), 'booking'),
    **dict.fromkeys(('sale','sale-refund'), 'sale'),
    **dict.fromkeys(('order','order-paid','order-shipped','order-collection'), 'order'),
    'waiver': 'waiver', 'form': 'form', 'giveaway-entry': 'giveaway-entry',
    'voucher': 'voucher', 'loyalty': 'loyalty', 'reward': 'reward',
}
CHECKS = {
    'website': {'awaiting'}, 'portal': {'awaiting'}, 'booking': {'review','unpaid','open'},
    'confirmed': {'confirmed','unpaid','open'}, 'deposit': {'unpaid','confirmed','open'},
    'completed': {'complete','open'}, 'sale': {'saleValid'}, 'booking-alteration': {'alterationPending','open'},
}
REQUIRED = {'website': {'awaiting'}, 'portal': {'awaiting'}, 'booking': {'review','open'},
            'confirmed': {'confirmed','open'}, 'deposit': {'unpaid','open'},
            'completed': {'complete','open'}, 'sale': {'saleValid'}, 'booking-alteration': {'alterationPending','open'}}
EXCLUSIVE = (frozenset(('sale','sale-refund')), frozenset(('date-accepted','date-declined')), frozenset(('order-shipped','order-collection')))
UNITS = {'minutes': 525600, 'hours': 8760, 'days': 365, 'weeks': 52, 'months': 12}
NODE_KEY = re.compile(r'(?:trigger-[a-z-]+|start|join|time|check|send|skip)\Z')


def validate_config(raw):
    """Reject unknown events and non-project data before saving or scheduling."""
    if not isinstance(raw, dict):
        raise ValueError('Invalid workflow settings.')
    triggers, logic, checks = raw.get('triggers'), raw.get('logic'), raw.get('checks', {})
    if (not isinstance(triggers, list) or not 1 <= len(triggers) <= len(GROUPS)
            or any(not isinstance(trigger,str) or trigger not in GROUPS for trigger in triggers)
            or len(set(triggers)) != len(triggers)):
        raise ValueError('Choose distinct workflow events.')
    if (len(triggers) == 1 and logic != 'when') or (len(triggers) > 1 and logic not in ('and', 'or')):
        raise ValueError('Use When for one event, or AND/OR for multiple events.')
    if logic == 'and' and (len({GROUPS[t] for t in triggers}) != 1
                           or any(pair.issubset(triggers) for pair in EXCLUSIVE)):
        raise ValueError('AND events must be able to happen on the same record.')
    if not isinstance(checks, dict) or set(checks).difference(triggers):
        raise ValueError('Checks must belong to a selected event.')
    clean = {}
    for trigger in triggers:
        values = checks.get(trigger, [])
        if (not isinstance(values, list) or any(not isinstance(value, str)
                or value not in CHECKS.get(trigger, {'recordCurrent'}) for value in values)):
            raise ValueError('A check does not apply to this event.')
        clean[trigger] = sorted(set(values) | REQUIRED.get(trigger, {'recordCurrent'}))
    amount, unit = raw.get('wait'), raw.get('unit')
    if not isinstance(unit, str) or unit not in UNITS or type(amount) is not int or not 0 <= amount <= UNITS[unit]:
        raise ValueError('Choose a delay of no more than one year.')
    layout = raw.get('layout', {})
    if not isinstance(layout, dict) or len(layout) > 32:
        raise ValueError('Invalid workflow layout.')
    for key, point in layout.items():
        if (not isinstance(key, str) or not NODE_KEY.fullmatch(key) or not isinstance(point, list)
                or len(point) != 2 or any(type(offset) is not int or abs(offset)>3000 for offset in point)):
            raise ValueError('Invalid workflow box position.')
    return dict(triggers=triggers, logic=logic, checks=clean, wait=amount, unit=unit, layout=layout)


def _local_utc(wall):
    # For repeated times choose the first occurrence; for non-existent times advance to first valid time.
    for minute in range(61):
        trial = wall + timedelta(minutes=minute)
        first = trial.replace(tzinfo=UK, fold=0).astimezone(UTC)
        if first.astimezone(UK).replace(tzinfo=None) == trial:
            return first
    raise ValueError('Invalid UK send time.')


def scheduled_at(instant, wait, unit):
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    if not wait or unit in ('minutes','hours'):
        elapsed = timedelta(hours=wait) if unit == 'hours' else timedelta(minutes=wait)
        return (instant.astimezone(UTC) + elapsed).replace(tzinfo=None)
    wall = instant.astimezone(UK).replace(tzinfo=None)
    if unit == 'months':
        year, month = divmod(wall.year * 12 + wall.month - 1 + wait, 12)
        month += 1
        wall = wall.replace(year=year, month=month, day=min(wall.day, monthrange(year,month)[1]))
    else:
        wall += timedelta(days=wait * (7 if unit == 'weeks' else 1))
    return _local_utc(wall).replace(tzinfo=None)


def match_run(config, record_key, trigger, source_id, at, active_since, occurrences):
    """Return a dedupe key and scheduled UTC time for a match, never for past activity."""
    if trigger not in config['triggers'] or at < active_since:
        return None
    if config['logic'] != 'and':
        return f'{record_key}/{trigger}/{source_id}', scheduled_at(at, config['wait'], config['unit'])
    by_event = {}
    for kind, instant in occurrences:
        if instant >= active_since:
            by_event[kind] = min(by_event.get(kind, instant), instant)
    if not set(config['triggers']).issubset(by_event):
        return None
    last = max(by_event[kind] for kind in config['triggers'])
    return record_key, scheduled_at(last, config['wait'], config['unit'])


def message_key(record_key, recipient, subject, body):
    # Do not persist contact details in a dedupe key. Duplicate means the same normalised message and recipient.
    values = [record_key, recipient.strip().casefold(), *(' '.join(s.split()).casefold() for s in (subject, body))]
    return sha256('\0'.join(values).encode()).hexdigest()
