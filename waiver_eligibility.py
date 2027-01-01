"""UK calendar-day rules for signed waivers."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


UK_ZONE = ZoneInfo('Europe/London')
EXPIRING_SOON_DAYS = 30
MIN_PAINT_AGE = 3


def paint_age_warning(age):
    """A stored age is the age at signing, never an inferred current age."""
    if isinstance(age, bool) or not isinstance(age, int) or not 0 <= age <= 120:
        return 'Age not verified — not eligible for face painting until a new, accurate waiver is signed.'
    if age < 2:
        return 'UNDER 2 at signing — do not face paint. Minimum age is 3.'
    if age < MIN_PAINT_AGE:
        return 'UNDER 3 at signing — do not face paint. Minimum age is 3.'
    return ''


def paint_age_eligible(person):
    return bool(person is not None and not getattr(person, 'paint_age_warning', paint_age_warning(getattr(person, 'age', None))))


def parse_waiver_age(value):
    # Reject fractional, Boolean and missing ages instead of truncating them.
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError('Enter a whole-number age.')
    if isinstance(value, str) and (not value.isascii() or not value.isdecimal()):
        raise ValueError('Enter a whole-number age.')
    age = int(value)
    if not 0 <= age <= 120:
        raise ValueError('Enter a whole-number age from 3 to 120.')
    if age < MIN_PAINT_AGE:
        raise ValueError('UNDER 2 — not eligible for face painting. Minimum age is 3.' if age < 2 else 'UNDER 3 — not eligible for face painting. Minimum age is 3.')
    return age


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
