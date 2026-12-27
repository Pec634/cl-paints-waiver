"""Permission-scoped staff module views; never serialize private information to launcher."""
from datetime import datetime, timezone
from flask import abort, redirect, render_template, url_for, make_response, session
from staff_widgets import UK, select_candidate, _timing, maps_directions

MODULES = frozenset(('readiness','rota','performance','upcoming','travel','alerts'))


def upcoming_rows(today, future, lookup, now):
    candidates = [*today.get('trading', {}).values(), *today.get('bookings', []), *future]
    rows, seen = [], set()
    for row in candidates:
        timing = _timing(row)
        if not timing or timing[0] <= now:
            continue
        detail = lookup(row, include_address=True)
        if not detail or not detail.get('_event_key') or detail['_event_key'] in seen:
            continue
        seen.add(detail['_event_key'])
        rows.append(dict(kind=detail['kind'], title=detail.get('title','Event'), address=detail.get('address',''),
                         starts=timing[0].astimezone(UK), finishes=timing[1].astimezone(UK) if timing[1] else None,
                         directions=maps_directions(detail.get('address'),navigate=True)))
    return sorted(rows,key=lambda row:row['starts'])[:3]


def register(app, admin_required, today_catalog, future_catalog, detail_lookup, checklist_lookup, allowed, access, db, Event):
    @app.get('/admin/pos/widget-workspace/<module>')
    @admin_required
    def pos_widget_workspace(module):
        if module not in MODULES:
            abort(404)
        now=datetime.now(timezone.utc); day=now.astimezone(UK).date()
        today=today_catalog(day); future=list(future_catalog(day))
        state,timing,event=select_candidate(today,session.get('pos_till_event') or {},future,now)
        detail=detail_lookup(event,include_address=False) if event else None
        checks=checklist_lookup(detail,include_links=True) if detail and module=='alerts' else {}
        data={}
        if module=='readiness':
            # Existing authenticated event details include evidence, authorized
            # checklist links and explicit navigation (never background location).
            return redirect(url_for('pos_widget_event_details'))
        if module=='travel':
            route_detail=detail_lookup(event,include_address=True) if event else None
            if route_detail:
                data['venue']=route_detail
                data['starts']=timing[0].astimezone(UK) if timing else None
                data['directions']=maps_directions(route_detail.get('address'),navigate=True)
        elif module=='rota':
            # POS PIN and the personal clocking identity are different accounts;
            # don't infer or match identities by name or expose other staff shifts.
            clock=app.extensions.get('current_clock_staff')
            if clock and clock(optional=True):
                data['clock_link']=url_for('staff_clock')
            data['message']='Open your existing personal staff clocking link to view your own assigned shifts and clock in. This POS sign-in does not identify your personal clocking account.' if not data.get('clock_link') else 'Open the separately authenticated personal clocking workspace and confirm it is your own account.'
            if allowed('connecteam_rota'):
                data['rota_link']=url_for('connecteam_rota')
        elif module=='upcoming':
            data['rows']=upcoming_rows(today,future,detail_lookup,now)
        elif module=='performance':
            if not access.manager() or not allowed('admin_reports'):
                abort(403)
            # The till ledger is scoped to a specific trading event, never an
            # assumed booking or the company-wide day total.
            if event and event.get('_record_kind')=='trading':
                selected=db.session.get(Event,event.get('_record_id'))
                if selected and detail and selected.event_date==day:
                    get_summary=app.extensions.get('pos_quick_event_summary')
                    if get_summary:
                        data['performance']=get_summary(selected)
            data['summary_link']=url_for('pos_event_summary')
        elif module=='alerts':
            data['checks']=checks
            if allowed('admin_notification_centre'):
                data['notification_link']=url_for('admin_notification_centre')
        response=make_response(render_template('staff_widget_module.html',module=module,data=data,now=now.astimezone(UK)))
        response.headers.update({'Cache-Control':'private, no-store','Referrer-Policy':'no-referrer','X-Robots-Tag':'noindex, nofollow',
                                 'Content-Security-Policy':"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"})
        return response
