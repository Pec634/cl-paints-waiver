"""Event-day workspace with one card per scheduled occurrence."""
from collections import Counter
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlencode
import secrets
from flask import abort, render_template, request, session
from connecteam_rota import api
from business_tools import booking_dates_filter


def register(app, db, Event, Booking, Waiver, Setting, loyalty_models, schedule, admin_required):
    Code, _, Visit, _, _ = loyalty_models

    @app.get('/admin/event-day')
    @admin_required
    def event_day_dashboard():
        today = datetime.now(ZoneInfo('Europe/London')).date()
        try:
            selected = date.fromisoformat(request.args.get('date', today.isoformat()))
        except ValueError:
            abort(400)
        access = app.extensions.get('pos_access')

        def allowed(endpoint):
            return not session.get('pos_staff_id') or bool(access and access.allowed(endpoint))

        rows = []
        day_bookings = {}
        for booking in Booking.query.filter_by(status='Accepted').filter(booking_dates_filter(db, Booking, selected, selected)):
            for index, event in enumerate(schedule(booking)):
                if event.get('date') == selected.isoformat():
                    day_bookings[(booking.id, index + 1)] = dict(booking=booking, details=event, event_index=index,
                                                                 event_key=f'b:{booking.id}:{index}')
        can_view_equipment = allowed('admin_equipment')
        equipment_checks = app.extensions['latest_booking_equipment_checks'](
            {row['booking'].id for row in day_bookings.values()}) if can_view_equipment else {}
        events = Event.query.filter_by(event_date=selected).order_by(Event.name, Event.id).all()
        progress = app.extensions.get('event_progress')
        event_name_counts = Counter(event.name for event in events)
        for event in events:
            if event.booking_id and (event.booking_id, event.booking_day_number) not in day_bookings:
                continue
            public = app.extensions['kiosk_public_event'](event)
            row = day_bookings.pop((event.booking_id, event.booking_day_number),
                                   dict(booking=None, details={}, event_key=f'e:{event.id}'))
            row.update(event=event, public=public, open=public and event.status in ('Open', 'Closing Soon'),
                       code=None, points=0, free=0, waivers=None, progress=progress(event) if progress else None)
            if public and allowed('loyalty.event_admin'):
                corrections = app.extensions['loyalty_correction_model']
                totals = dict(db.session.query(Visit.status, db.func.count(Visit.id)).outerjoin(
                    corrections, corrections.visit_id == Visit.id).filter(
                    Visit.event_id == event.id, corrections.visit_id.is_(None)).group_by(Visit.status).all())
                row.update(code=db.session.get(Code, event.id), points=totals.get('point', 0), free=totals.get('free', 0))
            if public and allowed('admin_participants'):
                match = Waiver.event_id == event.id
                if event_name_counts[event.name] == 1:
                    match = db.or_(match, db.and_(Waiver.event_id.is_(None), Waiver.event_name == event.name,
                                                 Waiver.event_date == selected))
                row['waivers'] = Waiver.query.filter(match).count()
            rows.append(row)
        for row in day_bookings.values():
            row.update(event=None, public=row['details'].get('publicity_type') == 'Public',
                       open=False, code=None, points=0, free=0, waivers=None)
            rows.append(row)
        rows.sort(key=lambda row: (row['details'].get('start_time', '99:99'),
                                  row['event'].name if row['event'] else row['booking'].first_name))
        event_filter=request.args.get('kind','all')
        query=request.args.get('q','').strip()
        focus=request.args.get('focus','').strip()
        if event_filter not in ('all','public','private') or len(query)>150 or len(focus)>64:
            abort(400)
        day_count=len(rows)
        if event_filter!='all':
            rows=[row for row in rows if row['public']==(event_filter=='public')]
        if focus:
            rows=[row for row in rows if row['event_key']==focus]
        if query:
            needle=query.casefold()
            def matches(row):
                event=row['event']; booking=row['booking']
                fields=[event.name if event else '', event.event_address if event else '', row['details'].get('event_address',''),
                        row['details'].get('event_type',''), booking.public_reference if booking else '',
                        f'{booking.first_name} {booking.last_name}' if booking else '']
                return needle in ' '.join(str(value or '') for value in fields).casefold()
            rows=[row for row in rows if matches(row)]

        readiness=app.extensions.get('event_workspace_readiness')
        can_staff=allowed('admin_staff_timesheets')
        can_checks=allowed('staff_check_rules')
        staff_data=readiness({row['event_key'] for row in rows},include_checks=can_checks) if readiness and (can_staff or can_checks) else {}
        payment_service=app.extensions.get('booking_payment_summaries')
        booking_rows={row['booking'].id:row['booking'] for row in rows if row['booking']}
        payments=payment_service(list(booking_rows.values())) if payment_service and booking_rows and allowed('admin_payments') else {}
        preparation=app.extensions.get('booking_checklists')
        prep=preparation(list(booking_rows)) if preparation and booking_rows and allowed('admin_booking_detail') else {}
        timing_service=app.extensions.get('event_till_timers')
        timing=timing_service(events,selected.isoformat()) if timing_service else {'trading':{},'bookings':[]}
        unlinked={item['key']:item for item in timing.get('bookings',[])}
        quick=app.extensions.get('pos_quick_event_summary')
        can_finance=bool(quick and access and access.manager() and allowed('pos_quick_event_summary'))
        for row in rows:
            booking=row['booking'];event=row['event']; key=row['event_key']
            row['staff']=staff_data.get(key,{}).get('staff',[]) if can_staff else None
            row['checks']=staff_data.get(key,{}).get('checks',[]) if can_checks else None
            row['payment']=payments.get(booking.id) if booking else None
            row['prep']=prep.get(booking.id) if booking else None
            row['timing']=timing.get('trading',{}).get(str(event.id),{}) if event else unlinked.get(key.removeprefix('b:'),{})
            row['finance']=quick(event) if can_finance and event else None
        previous=(selected-timedelta(days=1)).isoformat() if selected>date.min else None
        following=(selected+timedelta(days=1)).isoformat() if selected<date.max else None
        shifts = []; rota_error = None
        rota_loaded = allowed('connecteam_rota') and request.args.get('rota') == '1'
        if rota_loaded:
            setting = db.session.get(Setting, 'connecteam_scheduler_id')
            if not setting or not setting.value.isdigit():
                rota_error = 'Choose your schedule in Staff rota first.'
            else:
                start = datetime.combine(selected, time.min, ZoneInfo('Europe/London'))
                query = urlencode(dict(startTime=int(start.timestamp()), endTime=int((start + timedelta(days=1)).timestamp()), limit=100))
                try:
                    shifts = api(f'/scheduler/v1/schedulers/{int(setting.value)}/shifts?{query}').get('shifts', [])
                    for shift in shifts:
                        shift['start'] = datetime.fromtimestamp(shift['startTime'], ZoneInfo('Europe/London')).strftime('%H:%M')
                        shift['finish'] = datetime.fromtimestamp(shift['endTime'], ZoneInfo('Europe/London')).strftime('%H:%M')
                except (ValueError, TypeError, KeyError, OverflowError):
                    rota_error = 'Staff rota could not be loaded. Open Staff rota to check the connection.'
        return render_template('admin_event_day.html', selected=selected, today=today, rows=rows,
                               shifts=shifts, rota_error=rota_error, rota_loaded=rota_loaded,
                               allowed=allowed, equipment_checks=equipment_checks, event_filter=event_filter,
                               q=query,focus=focus,day_count=day_count,previous=previous,following=following,
                               progress_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)))
