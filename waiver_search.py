"""Search signed and imported waivers from the admin Participants page."""

from collections import defaultdict
from datetime import datetime, time
import re

from sqlalchemy import and_, func, literal, or_, select, union_all
from sqlalchemy.orm import selectinload

from record_ids import reference_record_id
from waiver_eligibility import signed_waiver_status


def search_query(value):
    return ' '.join(value.replace('\x00', '').split())[:150]


def search_date(query):
    for date_format in ('%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(query, date_format).date()
        except ValueError:
            continue
    return None


def reference_match(query):
    match = re.fullmatch(r'(\d{1,2}/\d{1,2}/\d{4})\s*-\s*([WL])\s*-\s*([0-9A-Z]{4,6})', query.upper())
    if not match:
        return None
    day = search_date(match[1])
    if day is None:
        return None
    kind = match[2]
    reference = f'{day:%d/%m/%Y} - {kind} - {match[3]}'
    record_id = reference_record_id(reference, kind)
    if record_id and record_id <= 2_147_483_647:
        return kind, record_id, reference
    return None


def name_match(tokens, *fields):
    return and_(*(or_(*(field.icontains(token, autoescape=True) for field in fields)) for token in tokens))


def legacy_matches(db, LegacyWaiver, query):
    tokens = query.split()
    values = LegacyWaiver.values
    matches = [
        LegacyWaiver.search_text.contains(query.casefold(), autoescape=True),
        LegacyWaiver.filename.icontains(query, autoescape=True),
        name_match(tokens, values['responsible_name'].as_string()),
        name_match(tokens, values['responsible_first_name'].as_string(), values['responsible_last_name'].as_string()),
    ]
    day = search_date(query)
    formats = (day.isoformat(), day.strftime('%d/%m/%Y'), f'{day.day}/{day.month}/{day.year}') if day else ()
    matches.extend(values[key].as_string().startswith(text, autoescape=True)
                   for key in ('event_date', 'signed_date', 'expiry_date') for text in formats)

    # Older exports can have separate columns for several participants.
    json_items = func.json_each_text if db.engine.dialect.name == 'postgresql' else func.json_each
    source = json_items(LegacyWaiver.source_data).table_valued('key', 'value')
    relevant = ('name', 'participant', 'email', 'event', 'reference', 'date', 'signed', 'waiver id', 'entry number')
    matches.append(select(1).select_from(source).where(
        or_(*(source.c.key.icontains(label, autoescape=True) for label in relevant)),
        or_(source.c.value.icontains(query, autoescape=True),
            *(source.c.value.startswith(text, autoescape=True) for text in formats)),
    ).exists())
    return or_(*matches)


def native_matches(db, Waiver, Participant, Account, Custodian, query):
    tokens = query.split()
    member_name = name_match(tokens, Participant.first_name, Participant.last_name)
    matches = [
        Waiver.waiver_reference.icontains(query, autoescape=True),
        Waiver.responsible_email.icontains(query, autoescape=True),
        Waiver.event_name.icontains(query, autoescape=True),
        name_match(tokens, Waiver.responsible_first_name, Waiver.responsible_last_name),
        Waiver.participants.any(member_name),
    ]
    if Account is not None and Custodian is not None:
        account_ids = select(Account.id).where(or_(
            Account.email.icontains(query, autoescape=True),
            name_match(tokens, Account.first_name, Account.last_name),
        ))
        current_member_waivers = select(Custodian.waiver_id).join(
            Participant, Participant.id == Custodian.participant_id).where(
            or_(member_name, Custodian.client_id.in_(account_ids)))
        matches.extend((Waiver.responsible_account_id.in_(account_ids), Waiver.id.in_(current_member_waivers)))

    day = search_date(query)
    if day:
        start, finish = datetime.combine(day, time.min), datetime.combine(day, time.max)
        matches.extend((Waiver.event_date == day, Waiver.signed_date.between(start, finish),
                        Waiver.expiry_date.between(start, finish)))
    match = reference_match(query)
    if match:
        kind, record_id, reference = match
        if kind == 'W':
            waiver = db.session.get(Waiver, record_id)
            if waiver and getattr(waiver, 'public_reference', None) == reference:
                matches.append(Waiver.id == waiver.id)
        else:
            member = db.session.get(Participant, record_id)
            if member and getattr(member, 'loyalty_reference', None) == reference:
                matches.append(Waiver.id == member.waiver_id)
                if Custodian is not None:
                    matches.append(Waiver.id.in_(select(Custodian.waiver_id).where(Custodian.participant_id == member.id)))
    return or_(*matches)


def find_waivers(db, Waiver, Participant, Account, Custodian, LegacyWaiver, query, today, *, page=None, per_page=25):
    native = select(literal('native').label('source'), Waiver.id.label('record_id'),
                    Waiver.signed_date.label('recorded_at')).where(
                        native_matches(db, Waiver, Participant, Account, Custodian, query))
    legacy = select(literal('legacy'), LegacyWaiver.id, LegacyWaiver.imported_at).where(
        legacy_matches(db, LegacyWaiver, query))
    candidates = union_all(native, legacy).subquery()
    pagination = db.session.query(candidates.c.source, candidates.c.record_id).order_by(
        candidates.c.recorded_at.desc(), candidates.c.source, candidates.c.record_id.desc()
    ).paginate(page=page, per_page=per_page, error_out=False)

    native_ids = [record_id for source, record_id in pagination.items if source == 'native']
    legacy_ids = [record_id for source, record_id in pagination.items if source == 'legacy']
    signed = {}
    transferred = defaultdict(list)
    if native_ids:
        waivers = Waiver.query.options(selectinload(Waiver.participants)).filter(Waiver.id.in_(native_ids))
        signed = {waiver.id: waiver for waiver in waivers}
        for waiver_id, person in db.session.query(Custodian.waiver_id, Participant).join(
                Participant, Participant.id == Custodian.participant_id).filter(
                Custodian.waiver_id.in_(native_ids), Participant.waiver_id != Custodian.waiver_id):
            transferred[waiver_id].append(person)
    imported = {}
    if legacy_ids:
        imported = {waiver.id: waiver for waiver in LegacyWaiver.query.filter(LegacyWaiver.id.in_(legacy_ids))}

    matches = []
    for source, record_id in pagination.items:
        if source == 'native' and record_id in signed:
            waiver = signed[record_id]
            matches.append(dict(waiver=waiver, legacy=None, status=signed_waiver_status(waiver, today),
                                participants=waiver.participants, transferred_participants=transferred[record_id]))
        elif source == 'legacy' and record_id in imported:
            matches.append(dict(waiver=None, legacy=imported[record_id], status='Legacy', participants=[]))
    return pagination, matches
