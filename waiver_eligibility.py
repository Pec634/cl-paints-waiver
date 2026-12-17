"""UK calendar-day rules for signed waivers."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


UK_ZONE = ZoneInfo('Europe/London')
EXPIRING_SOON_DAYS = 30


def uk_today():
    return datetime.now(UK_ZONE).date()


def expiry_window(today):
    """Inclusive lower and exclusive upper bounds for waivers expiring soon."""
    return (datetime.combine(today, time.min),
            datetime.combine(today + timedelta(days=EXPIRING_SOON_DAYS + 1), time.min))


def signed_waiver_status(waiver, today=None):
    if waiver.is_archived:
        return 'Archived'
    if waiver.status == 'Superseded':
        return 'Superseded'
    today = today if today is not None else uk_today()
    expiry = waiver.expiry_date.date()
    if expiry < today:
        return 'Expired'
    if expiry <= today + timedelta(days=EXPIRING_SOON_DAYS):
        return 'Expiring Soon'
    return 'Valid'


def valid_signed_waiver(waiver, today=None):
    return bool(waiver and signed_waiver_status(waiver, today) in ('Valid', 'Expiring Soon'))
