"""Read-only summaries of recorded or assigned checklists, with explicit scope."""
from flask import url_for


def _indices(values, size):
    if not isinstance(values, (list, tuple)):
        return set()
    return {int(value) for value in values if
            ((type(value) is int) or (isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 8))
            and 0 <= int(value) < size}


def party_progress(checklist):
    if not checklist or checklist.get('unpublished') or not checklist.get('items'):
        return None
    total = len(checklist['items'])
    completed = len(_indices(checklist.get('completed'), total))
    return dict(completed=completed, total=total, complete=completed == total)


def new_readiness():
    return dict(completed=None, outstanding=None, groups=[], attention=False)


def add_group(summary, label, *, completed=None, outstanding=None, message='', href=None, countable=True):
    summary['groups'].append(dict(label=label, completed=completed, outstanding=outstanding,
                                  message=message, href=href, countable=countable))
    if countable and completed is not None and outstanding is not None and completed + outstanding > 0:
        summary['completed'] = (summary['completed'] or 0) + completed
        summary['outstanding'] = (summary['outstanding'] or 0) + outstanding


def readiness(app, db, equipment_models, Booking, detail, *, allowed, include_links=False):
    """One event selection; booking-level evidence is never attributed to every day."""
    summary = new_readiness()
    if not detail or not detail.get('_event_key'):
        return summary
    key = detail['_event_key']
    booking_id = detail.get('_booking_id')
    booking = db.session.get(Booking, booking_id) if booking_id else None
    single_day = bool(detail.get('_single_day'))
    event_type = detail.get('_event_type') or ''
    if allowed('staff_check_rules'):
        getter = app.extensions.get('event_workspace_readiness')
        if getter:
            checks = getter({key}, include_checks=True).get(key, {}).get('checks', [])
            summary['attention'] = any(check.get('needs_attention') for check in checks)
            valid = [check for check in checks if check.get('checklist_complete') is not None]
            done = sum(check['checklist_complete'] is True for check in valid)
            pending = len(valid) - done
            unknown = len(checks) - len(valid)
            message = (f'{len(checks)} current staff checklist response(s).' if checks
                       else 'No current staff checklist runs are recorded for this event.')
            if unknown:
                message += f' {unknown} response(s) lack completion evidence and are not counted.'
            link = url_for('event_day_dashboard', date=detail['_day'], focus=key) if include_links and allowed('event_day_dashboard') else None
            add_group(summary, 'Staff checks', completed=done if valid else None,
                      outstanding=pending if valid else None, message=message, href=link)

    # Both the preparation pack and equipment evidence are stored per BOOKING,
    # not per day. For multi-day bookings, keep them visibly separate, never
    # inflate the selected event's aggregate with a booking-wide result.
    if booking and allowed('admin_booking_detail'):
        getter = app.extensions.get('booking_checklists')
        if getter:
            state = getter([booking_id]).get(booking_id)
            progress = party_progress(state)
            link = url_for('admin_booking_pack', booking_id=booking_id) if include_links and allowed('admin_booking_pack') else None
            suffix = '' if single_day else ' (booking-wide)'
            if progress:
                add_group(summary, 'Party checklist'+suffix, completed=int(progress['complete']),
                          outstanding=int(not progress['complete']), countable=single_day,
                          message=f"{progress['completed']} of {progress['total']} party checklist items completed.",
                          href=link)
            else:
                add_group(summary, 'Party checklist'+suffix,
                          message='No currently published checklist with items is recorded.', href=link,
                          countable=False)

    if booking and allowed('admin_equipment'):
        Category, _, Entry, BookingCheck = equipment_models
        category = Category.query.filter_by(name_key=' '.join(event_type.split()).casefold()).first()
        check = db.session.query(BookingCheck, Entry).join(Entry, Entry.id == BookingCheck.entry_id).filter(
            BookingCheck.booking_id == booking_id)
        # The booking event/date/type label is persisted with each equipment
        # save; an earlier booking-date/type cannot count against edited details.
        label = f'{booking.public_reference} · {booking.event_type} · {booking.event_date:%d %b %Y}'
        check = check.filter(BookingCheck.booking_label == label)
        if category:
            check = check.filter(BookingCheck.category_id == category.id, Entry.category_name == category.name)
        else:
            check = check.join(Category, db.and_(Category.id == BookingCheck.category_id, Category.name == Entry.category_name))
        saved = check.order_by(BookingCheck.entry_id.desc()).first()
        suffix = '' if single_day else ' (booking-wide)'
        if saved:
            booking_check, entry = saved
            link = url_for('admin_equipment', booking=booking_id, category=booking_check.category_id) if include_links else None
            add_group(summary, 'Equipment checklist'+suffix, countable=False,
                      message='Equipment checklist saved for this booking. This records the checklist, not an item-by-item packing confirmation.',
                      href=link)
        elif category:
            link = url_for('admin_equipment', booking=booking_id, category=category.id) if include_links else None
            add_group(summary, 'Equipment checklist'+suffix, countable=False,
                      message='Matching event equipment checklist has not been saved for this booking.', href=link)
        else:
            link = url_for('admin_equipment', booking=booking_id) if include_links else None
            add_group(summary, 'Equipment checklist'+suffix,
                      message='No matching event category or saved booking equipment checklist is recorded.',
                      href=link, countable=False)
    return summary
