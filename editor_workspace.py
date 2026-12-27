"""Shared navigation for the portal's existing editing tools."""
from urllib.parse import parse_qs, unquote, urlsplit

from flask import abort, jsonify, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException


TOOLS = (
    ('Forms', (
        ('native_forms_admin', 'Form builder'),
        ('forms_offers', 'Forms & offers'),
        ('admin_booking_terms', 'Booking form terms'),
    )),
    ('Emails', (
        ('workflow_email_page', 'Workflow editor'),
        ('communications_automated_emails', 'Automatic email rules'),
        ('communications_templates', 'Email templates'),
        ('pos_receipt_template', 'Till receipt'),
        ('communications_configuration', 'Email configuration'),
        ('wedding_followup_settings', 'Wedding follow-up'),
        ('marketing_dashboard', 'Campaigns'),
    )),
    ('Printables', (
        ('event_printables', 'Event printables'),
        ('admin_qr_analytics', 'QR codes & signs'),
    )),
    ('Event packs', (
        ('admin_event_pack_workspace', 'Event packs'),
    )),
    ('Moodboards', (
        ('event_moodboard_editor', 'Event moodboards'),
        ('admin_moodboard', 'Design library & prices'),
    )),
)

RELATED_EDITORS = {
    'admin_booking_pack': 'admin_event_pack_workspace',
    'admin_booking_pack_library': 'admin_event_pack_workspace',
    'email_preview': 'communications_templates',
    'marketing_campaign': 'marketing_dashboard',
    'marketing_email_preview': 'marketing_dashboard',
    'native_form_entries': 'native_forms_admin',
    'native_form_submissions_select': 'native_forms_admin',
    'form_insights': 'native_forms_admin',
    'giveaway_import': 'native_forms_admin',
    'giveaway_remove_entrants': 'native_forms_admin',
    'admin_event_waiver_print': 'event_printables',
    'admin_event_moodboard_print': 'event_printables',
    'loyalty.printable': 'event_printables',
    'qr_print_sign': 'admin_qr_analytics',
    'admin_event_moodboard': 'event_moodboard_editor',
}


def can_open_event_printables(access):
    return any(access.allowed(endpoint) for endpoint in (
        'admin_event_waiver_print', 'admin_event_moodboard_print', 'loyalty.printable',
    ))


def register(app, admin_required, Form, Workflow, EmailRule, Event, Campaign, Code, Design):
    def can_open(staff, endpoint):
        if endpoint == 'event_printables':
            return can_open_event_printables(staff)
        return staff.allowed(endpoint)

    def visible_groups():
        if 'cl_paints.editor_groups' in request.environ:
            return request.environ['cl_paints.editor_groups']
        staff = app.extensions['pos_access'] if session.get('pos_staff_id') else None
        groups = []
        for name, tools in TOOLS:
            tabs = []
            for endpoint, label in tools:
                if staff and not can_open(staff, endpoint):
                    continue
                tabs.append({
                    'endpoint': endpoint,
                    'label': label,
                    'url': url_for('editor_workspace', tool=endpoint),
                    'editor_url': url_for(endpoint),
                })
            if tabs:
                groups.append({'label': name, 'tabs': tabs})
        request.environ['cl_paints.editor_groups'] = groups
        return groups

    def editor_target(target, tab):
        if not target.startswith('/admin/') or '\\' in target or len(target) > 2048:
            abort(404)
        try:
            parts = urlsplit(target)
            path = unquote(parts.path)
            endpoint, _ = app.url_map.bind_to_environ(request.environ).match(path, method='GET')
        except (HTTPException, ValueError):
            abort(404)
        primary = RELATED_EDITORS.get(endpoint, endpoint)
        if endpoint == 'admin_settings' and parse_qs(parts.query).get('tab') == ['email']:
            primary = 'communications_templates'
        if primary != tab['endpoint']:
            abort(404)
        if session.get('pos_staff_id') and not can_open(app.extensions['pos_access'], endpoint):
            abort(404)
        return target

    def workspace_link(endpoint, **arguments):
        primary = RELATED_EDITORS.get(endpoint, endpoint)
        if session.get('pos_staff_id') and not can_open(app.extensions['pos_access'], endpoint):
            return None
        if any(tab['endpoint'] == primary for group in visible_groups() for tab in group['tabs']):
            return url_for('editor_workspace', tool=primary, editor=url_for(endpoint, **arguments))
        return None

    @app.context_processor
    def editor_navigation():
        if not (session.get('admin_authenticated') or session.get('pos_staff_id')):
            return {}
        current = request.args.get('tool') if request.endpoint == 'editor_workspace' else RELATED_EDITORS.get(request.endpoint, request.endpoint)
        if current == 'admin_settings' and request.args.get('tab') == 'email':
            current = 'communications_templates'
        groups = visible_groups()
        active = next((group for group in groups if any(tab['endpoint'] == current for tab in group['tabs'])), None)
        workspace_url = None
        if (active and request.endpoint != 'editor_workspace' and request.method == 'GET'
                and all(request.args.get(key) != '1' for key in ('embed', 'embedded', 'popup'))):
            tab = next(tab for tab in active['tabs'] if tab['endpoint'] == current)
            target = request.full_path.rstrip('?')
            workspace_url = tab['url'] if target == tab['editor_url'] else url_for('editor_workspace', tool=current, editor=target)
        return {'editor_groups': groups, 'editor_active_group': active, 'editor_active_tab': current,
                'editor_workspace_url': workspace_url, 'workspace_link': workspace_link}

    @app.get('/admin/edit/search')
    @admin_required
    def editor_workspace_search():
        query = request.args.get('q', '').strip()[:100]
        groups = visible_groups()
        if not groups:
            abort(403)
        if not query:
            return jsonify(results=[])
        pattern = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        tabs = {tab['endpoint']: tab for group in groups for tab in group['tabs']}
        results = []

        def add(tool, label, detail, endpoint=None, **arguments):
            source = url_for(endpoint or tool, **arguments)
            results.append(dict(tool=tool, label=label, detail=detail, source=source,
                                url=url_for('editor_workspace', tool=tool, editor=source)))

        for tab in tabs.values():
            if query.casefold() in tab['label'].casefold():
                results.append(dict(tool=tab['endpoint'], label=tab['label'], detail='Editor', source=tab['editor_url'], url=tab['url']))
        if 'native_forms_admin' in tabs:
            for form in Form.query.filter(Form.title.ilike(pattern, escape='\\')).order_by(Form.title, Form.id).limit(10):
                add('native_forms_admin', form.title, 'Published form' if form.enabled else 'Form draft', edit=form.id)
        for tool, model in (('workflow_email_page', Workflow), ('communications_automated_emails', EmailRule)):
            if tool in tabs:
                for rule in model.query.filter(model.archived.is_(False), model.title.ilike(pattern, escape='\\')).order_by(model.title, model.id).limit(10):
                    add(tool, rule.title, 'Active email rule' if rule.enabled else 'Paused email rule', edit=rule.id, _anchor='rule-editor')
        if 'marketing_dashboard' in tabs:
            for campaign in Campaign.query.filter(Campaign.subject.ilike(pattern, escape='\\')).order_by(Campaign.subject, Campaign.id).limit(10):
                add('marketing_dashboard', campaign.subject, 'Started campaign' if campaign.started_at else 'Campaign draft',
                    'marketing_campaign', campaign_id=campaign.id)
        if 'admin_qr_analytics' in tabs:
            for code in Code.query.filter(Code.name.ilike(pattern, escape='\\')).order_by(Code.name, Code.id).limit(10):
                add('admin_qr_analytics', code.name, 'Printable QR sign', 'qr_print_sign', code_id=code.id)
        if 'admin_moodboard' in tabs:
            for design in Design.query.filter(Design.active.is_(True), Design.title.ilike(pattern, escape='\\')).order_by(Design.title, Design.id).limit(10):
                add('admin_moodboard', design.title, 'Moodboard design', _anchor=f'moodboard-design-{design.id}')
        event_tools = {'event_printables': 'Event printables', 'event_moodboard_editor': 'Event moodboard'}
        if tabs.keys() & event_tools.keys():
            for event in Event.query.filter(Event.name.ilike(pattern, escape='\\')).order_by(Event.name, Event.id).limit(10):
                for tool, label in event_tools.items():
                    if tool in tabs:
                        add(tool, event.name, label, event_id=event.id, view='archived' if event.status == 'Archived' else None)
        response = jsonify(results=results)
        response.cache_control.no_store = True
        return response

    @app.get('/admin/edit')
    @admin_required
    def editor_workspace():
        groups = visible_groups()
        if not groups:
            abort(403)
        tool = request.args.get('tool')
        selected = next((tab for group in groups for tab in group['tabs'] if tab['endpoint'] == tool), None)
        if tool is not None and selected is None:
            abort(404)
        target = request.args.get('editor')
        if target is not None:
            if selected is None:
                abort(404)
            selected = {**selected, 'editor_url': editor_target(target, selected)}
        return render_template('admin_editor_workspace.html', editor_tool=selected)
