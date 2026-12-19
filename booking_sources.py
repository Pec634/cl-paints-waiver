"""Optional attribution for new booking requests, separate from referral rewards."""

BOOKING_SOURCES = {
    'facebook': 'Facebook',
    'instagram': 'Instagram',
    'google': 'Google search or Maps',
    'mumbler': 'Doncaster Mumbler',
    'recommendation': 'Friend or family recommendation',
    'event': 'Saw CL Paints at an event',
    'venue': 'Venue recommendation',
    'returning': 'Booked before',
    'other': 'Other',
}


def booking_source(value):
    return value if isinstance(value, str) and value in BOOKING_SOURCES else ''


BOOKING_SOURCE_DETAIL_LIMIT = 120


def booking_source_detail(source, value):
    if source != 'other' or not isinstance(value, str):
        return ''
    return ' '.join(value.split())[:BOOKING_SOURCE_DETAIL_LIMIT].rstrip()
