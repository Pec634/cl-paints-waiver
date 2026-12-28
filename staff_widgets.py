"""Minimal read-only schedule data and authenticated event directions for staff widgets."""
from datetime import datetime, timedelta, timezone
import os
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from flask import jsonify, render_template, request, session

UK = ZoneInfo('Europe/London')
EVENT_KINDS = frozenset(('event', 'booking', 'public_event', 'public_booking', 'private_booking'))


def _instant(value):
    if not value:
        return None
    try:
        when = datetime.fromisoformat(value)
        return when.astimezone(timezone.utc) if when.tzinfo is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def select_candidate(catalog, linked, future, now):
    """Respect the till selection; keep the selected record internal to the server."""
    today = now.astimezone(UK).date().isoformat()
    trading = catalog.get('trading', {})
    if linked.get('day') == today and linked.get('id') in trading:
        row = trading[linked['id']]
        picked = _timing(row)
        return ('event', picked, row) if picked else ('no_time', None, row)
    candidates = [(timing, row) for row in [*trading.values(), *catalog.get('bookings', [])]
                  if (timing := _timing(row))]
    active = [(timing, row) for timing, row in candidates if timing[0] <= now and
              (timing[1] is None or timing[1] > now)]
    if len(active) == 1:
        return 'event', *active[0]
    if len(active) > 1:
        return 'choose', None, None
    upcoming = [(timing, row) for timing, row in candidates if timing[0] > now]
    if not upcoming:
        upcoming = [(timing, row) for row in future if (timing := _timing(row)) and timing[0] > now]
    upcoming.sort(key=lambda candidate: candidate[0][0])
    if upcoming:
        if len(upcoming) > 1 and upcoming[0][0][0] == upcoming[1][0][0]:
            return 'choose', None, None
        return 'event', *upcoming[0]
    return 'none', None, None


def select_timing(catalog, linked, future, now):
    state, timing, _ = select_candidate(catalog, linked, future, now)
    return state, timing


def _timing(row):
    start = _instant(row.get('start'))
    finish = _instant(row.get('finish'))
    if not start:
        return None
    return start, finish if finish and finish > start else None


def maps_directions(address, *, navigate=False):
    """Fixed Google Maps destination, no origin, names, IDs or other data."""
    if not isinstance(address, str):
        return None
    address = ' '.join(address.split())
    if not address or any(ord(char) < 32 or ord(char) == 127 for char in address):
        return None
    params = dict(api=1, destination=address)
    if navigate:
        params['dir_action'] = 'navigate'
    url = 'https://www.google.com/maps/dir/?' + urlencode(params)
    return url if len(url) <= 2048 else None


def embed_key():
    # Distinct, explicitly configured browser key only. Never reuse the
    # existing Places/autocomplete key or enable an API/billing here.
    key = os.environ.get('GOOGLE_MAPS_EMBED_KEY', '').strip()
    if ('CLPaintsPOSAndroid/' in request.user_agent.string
            or key == os.environ.get('GOOGLE_MAPS_API_KEY', '').strip()):
        return None
    return key if re.fullmatch(r'[A-Za-z0-9_-]{5,200}', key) else None


def register(app, admin_required, today_catalog, future_catalog, detail_lookup, checklist_lookup):
    def selection(now):
        day = now.astimezone(UK).date()
        return select_candidate(today_catalog(day), session.get('pos_till_event') or {}, future_catalog(day), now)

    def build_summary(now,expiry,linked,device_mode=False):
        if expiry <= now.timestamp():
            response = jsonify(error='Sign in to CL Paints POS again.')
            response.status_code = 401
        else:
            day=now.astimezone(UK).date()
            current=today_catalog(day)
            future=list(future_catalog(day))
            if device_mode:
                # Device grants must authorise the underlying event type, not
                # merely membership in the POS till.
                current={'trading':{k:v for k,v in current['trading'].items() if detail_lookup(v,include_address=False)},
                         'bookings':[v for v in current['bookings'] if detail_lookup(v,include_address=False)]}
                future=[v for v in future if detail_lookup(v,include_address=False)]
            state,timing,row=select_candidate(current,linked,future,now)
            detail = detail_lookup(row, include_address=False) if row else None
            kind = detail.get('kind') if detail else ('booking' if row and row.get('_record_kind') == 'booking' else 'event')
            checklists = checklist_lookup(detail, include_links=False) if detail else {}
            # Only anonymous dates, no titles or record IDs, for next-three widget.
            catalog=today_catalog(now.astimezone(UK).date())
            upcoming=[]; seen=set()
            for candidate in [*catalog['trading'].values(),*catalog['bookings'],*future_catalog(now.astimezone(UK).date())]:
                candidate_timing=_timing(candidate)
                if not candidate_timing or candidate_timing[0]<=now:continue
                candidate_detail=detail_lookup(candidate,include_address=False)
                if not candidate_detail or candidate_detail.get('_event_key') in seen:continue
                seen.add(candidate_detail.get('_event_key'))
                upcoming.append(int(candidate_timing[0].timestamp()*1000))
            # Fixed category and permission flag only. The launcher must never
            # receive an address, customer/event name or even the record ID.
            response = jsonify(
                state=state, server_ms=int(now.timestamp()*1000),
                valid_until_ms=int(min(expiry, (now + timedelta(minutes=30)).timestamp())*1000),
                start_ms=int(timing[0].timestamp()*1000) if timing else 0,
                finish_ms=int(timing[1].timestamp()*1000) if timing and timing[1] else 0,
                event_kind=kind if kind in EVENT_KINDS else 'event',
                details_available=bool(detail),
                checklists_completed=checklists.get('completed'),
                checklists_outstanding=checklists.get('outstanding'),
                checklist_attention=bool(checklists.get('attention')), upcoming_starts=sorted(upcoming)[:3])
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    app.extensions['staff_widget_build_summary']=build_summary

    @app.get('/admin/pos/widget-summary')
    @admin_required
    def pos_widget_summary():
        now=datetime.now(timezone.utc)
        if session.get('pos_staff_id'):
            expiry=min(session.get('pos_last_activity',0)+1800,session.get('pos_signed_in_at',0)+28800)
        else:
            expiry=session.get('admin_last_activity',0)+1800
        return build_summary(now,expiry,session.get('pos_till_event') or {})

    @app.get('/admin/pos/widget-event-details')
    @admin_required
    def pos_widget_event_details():
        # Resolve again at opening rather than trusting stale launcher data.
        # The user sees the current title, date and destination before choosing
        # whether to open Maps; there is no automatic external navigation.
        state, timing, row = selection(datetime.now(timezone.utc))
        detail = detail_lookup(row, include_address=True) if row else None
        directions = maps_directions(detail.get('address')) if detail else None
        navigate = maps_directions(detail.get('address'), navigate=True) if directions else None
        maps_key = embed_key() if directions else None
        checklists = checklist_lookup(detail, include_links=True) if detail else {}
        response = app.make_response(render_template('staff_widget_event_details.html',
            detail=detail, state=state, permission_denied=bool(row and not detail),
            starts=timing[0].astimezone(UK) if timing else None,
            finishes=timing[1].astimezone(UK) if timing and timing[1] else None,
            directions=directions, navigate=navigate, maps_embed_key=maps_key,
            checklists=checklists))
        response.status_code = 403 if row and not detail else 200
        response.headers.update({'Cache-Control': 'private, no-store', 'Referrer-Policy': 'no-referrer',
                                 'X-Robots-Tag': 'noindex, nofollow',
                                 'Permissions-Policy': 'geolocation=(self)',
                                 'Content-Security-Policy': "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; frame-src " + ("https://www.google.com" if maps_key else "'none'")})
        return response
