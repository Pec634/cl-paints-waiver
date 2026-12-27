"""Private event-date staff reminders and authenticated checklist responses."""
from datetime import timedelta, timezone
from html import escape
from hashlib import sha256
import json
import re
from secrets import compare_digest, token_urlsafe
from urllib.parse import urlsplit

from flask import abort, flash, make_response, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError
from email_delivery_queue import now
from workflow_rule_policy import UNITS, scheduled_at

KIND = 'staff_event_check'
EMAIL = re.compile(r'[A-Za-z0-9.!#$%&\'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z')


def define_models(db):
    class StaffCheckRule(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        title = db.Column(db.String(100), nullable=False)
        subject = db.Column(db.String(160), nullable=False)
        message = db.Column(db.Text, nullable=False)
        tasks = db.Column(db.JSON, nullable=False)
        category_id = db.Column(db.Integer)  # Compatibility with early paused drafts.
        recipient_ids = db.Column(db.JSON)
        checklist_keys = db.Column(db.JSON)
        amount = db.Column(db.Integer, nullable=False)
        unit = db.Column(db.String(10), nullable=False)
        active_since = db.Column(db.DateTime)
        archived = db.Column(db.Boolean, default=False, nullable=False)
        revision = db.Column(db.Integer, default=1, nullable=False)

    class StaffCheckRun(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        rule_id = db.Column(db.Integer, db.ForeignKey('staff_check_rule.id'), nullable=False)
        revision = db.Column(db.Integer, nullable=False)
        assignment_id = db.Column(db.Integer, db.ForeignKey('staff_assignment.id'), nullable=False)
        starts_at = db.Column(db.DateTime, nullable=False)
        due_at = db.Column(db.DateTime, nullable=False)
        status = db.Column(db.String(16), default='Queued', nullable=False)
        category_name = db.Column(db.String(100))
        tasks = db.Column(db.JSON, nullable=False)
        response = db.Column(db.String(16))
        response_at = db.Column(db.DateTime)
        completed = db.Column(db.JSON)
        note = db.Column(db.String(1000))
        __table_args__ = (db.UniqueConstraint('rule_id','revision','assignment_id','starts_at',
                                              name='uq_staff_check_run_schedule'),)

    class StaffCheckClaim(db.Model):
        fingerprint = db.Column(db.String(64), primary_key=True)
        run_id = db.Column(db.Integer, db.ForeignKey('staff_check_run.id'), nullable=False)

    return StaffCheckRule, StaffCheckRun, StaffCheckClaim


def read_rule(values, Category, Staff):
    title = values.get('title', '').strip()
    subject = values.get('subject', '').strip()
    message = values.get('message', '').strip()
    tasks = list(dict.fromkeys(line.strip() for line in values.get('tasks', '').splitlines() if line.strip()))
    unit = values.get('unit')
    amount = values.get('amount', type=int)
    category = values.get('category', type=int)
    ids = list(dict.fromkeys(values.getlist('recipients', type=int)))
    mode = values.get('recipient_mode', 'all')
    keys = list(dict.fromkeys(values.getlist('checklists')))
    if not keys and category:
        keys = [f'equipment:{category}']
    if mode not in ('all', 'selected') or len(ids) > 100:
        raise ValueError('Choose a valid recipient list.')
    if mode == 'selected':
        eligible = Staff.query.filter(Staff.id.in_(ids), Staff.active.is_(True), Staff.alert_email.is_not(None)).count()
        if not ids or eligible != len(ids):
            raise ValueError('Select at least one active staff member with a saved email.')
    else:
        ids = None
    if len(keys) > 20 or any(key != 'party' and not re.fullmatch(r'equipment:[1-9][0-9]{0,9}', key) for key in keys):
        raise ValueError('Choose up to 20 existing checklists.')
    category_ids = [int(key.split(':')[1]) for key in keys if key.startswith('equipment:')]
    if Category.query.filter(Category.id.in_(category_ids)).count() != len(category_ids):
        raise ValueError('One of your equipment checklists is no longer available.')
    if not all([title, subject, message]) or len(title) > 100 or len(subject) > 160 or len(message) > 3000:
        raise ValueError('Enter a title, subject and message within the limits shown.')
    if any(ord(c) < 32 for c in title + subject):
        raise ValueError('Keep the title and subject on one line.')
    if unit not in UNITS or amount is None or not 1 <= amount <= UNITS[unit]:
        raise ValueError('Enter a positive lead time of no more than one year.')
    if len(tasks) > 50 or any(len(line) > 160 for line in tasks):
        raise ValueError('Use up to 50 checklist tasks, at most 160 characters each.')
    if not tasks and not keys:
        raise ValueError('Select an existing checklist or add your own checks.')
    return dict(title=title, subject=subject, message=message, tasks=tasks, category_id=None,
                recipient_ids=ids, checklist_keys=keys, unit=unit, amount=amount)


def register(app, db, models, staff_models, equipment_models, settings, send, admin_required):
    Rule, Run, Claim = models
    Staff, Assignment, _, _ = staff_models
    Category, Item, _, BookingCheck = equipment_models
    queue = app.extensions['email_delivery_queue']

    def csrf():
        return session.setdefault('staff_checks_csrf', token_urlsafe(32))

    def guard():
        if not compare_digest(csrf(), request.form.get('csrf_token', '')):
            abort(400)

    def private(response):
        response = make_response(response)
        response.headers.update({'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Robots-Tag':'noindex, nofollow'})
        return response

    def all_events():
        return app.extensions['staff_time_events']()

    def current(assignment, events):
        event = events.get(assignment.event_key) if assignment and assignment.enabled else None
        if not event or not event['can_clock'] or not event.get('starts'):
            return None
        if event['date'] != assignment.event_date or (event['venue'] or '') != assignment.venue:
            return None  # A moved or reassigned event must be confirmed by a manager.
        return event

    def start_of(event):
        return event['starts'].astimezone(timezone.utc).replace(tzinfo=None)

    def allowed_staff(rule, staff_id):
        return rule.recipient_ids is None or staff_id in rule.recipient_ids

    def source_keys(rule):
        return rule.checklist_keys if rule.checklist_keys is not None else (
            [f'equipment:{rule.category_id}'] if rule.category_id else [])

    def checklist(rule, booking_id=None, sample=False):
        tasks = []
        for key in source_keys(rule):
            if key == 'party':
                if sample:
                    names = ['Sample: confirm the event timings']
                else:
                    booking = app.extensions['booking_checklists']([booking_id]).get(booking_id) if booking_id else None
                    if not booking or booking['unpublished']:
                        return []
                    names = booking['items']
                title = 'Published party checklist'
            else:
                category_id = int(key.split(':')[1])
                category = db.session.get(Category, category_id)
                if not category:
                    return []
                title = category.name
                ids = category.needed_ids or []
                if booking_id:
                    saved = BookingCheck.query.filter_by(booking_id=booking_id, category_id=category_id).order_by(
                        BookingCheck.entry_id.desc()).first()
                    if saved:
                        ids = saved.needed_ids
                names = [item.name for item in Item.query.filter(Item.id.in_(ids)).order_by(Item.name)]
            if not names:
                return []
            tasks.extend(dict(text=name, group=title, source=key) for name in names)
        return tasks + [dict(text=task, group='Additional checks', source='extra') for task in rule.tasks]

    def groups(tasks):
        grouped = {}
        for index, task in enumerate(tasks):
            key = task.get('source', 'extra').replace(':', '-')
            if key not in grouped:
                grouped[key] = dict(key=key, title=task['group'], items=[])
            grouped[key]['items'].append((index, task['text']))
        return list(grouped.values())

    def booking_for(assignment):
        return int(assignment.event_key.split(':')[1]) if assignment.event_key.startswith('b:') else None

    def stage_due():
        timestamp = now()
        rules = Rule.query.filter(Rule.active_since.is_not(None), Rule.archived.is_(False)).all()
        if not rules:
            return
        events = all_events()
        assigned = db.session.query(Assignment).join(Staff, Staff.id == Assignment.staff_id).filter(
            Assignment.enabled.is_(True), Staff.active.is_(True), Staff.alert_email.is_not(None)).all()
        for rule in rules:
            for assignment in assigned:
                if not allowed_staff(rule, assignment.staff_id):
                    continue
                event = current(assignment, events)
                if not event:
                    continue
                starts = start_of(event)
                if starts <= timestamp:
                    continue
                due = scheduled_at(starts, -rule.amount, rule.unit)
                if due < rule.active_since or not due <= timestamp < due + timedelta(hours=24):
                    continue  # Never backfill on enable, or send stale notices after an outage.
                parts = dict(rule_id=rule.id, revision=rule.revision, assignment_id=assignment.id, starts_at=starts)
                if Run.query.filter_by(**parts).first():
                    continue
                tasks = checklist(rule, booking_for(assignment))
                if not tasks:
                    continue
                try:
                    with db.session.begin_nested():
                        run = Run(**parts, due_at=due, tasks=tasks)
                        db.session.add(run)
                        db.session.flush()
                        queue.stage(KIND, run.id)
                except IntegrityError:
                    continue

    def message(rule, run, staff, event, base):
        start = event['starts'].astimezone(event['zone']).strftime('%a %d %b %Y at %H:%M UK time')
        details = f"Hi {staff.name},\n\n{rule.message}\n\n{event['name']}\n{start}"
        if event['venue']:
            details += '\n' + event['venue']
        with app.test_request_context('/', base_url=base):
            url = url_for('staff_event_check', run_id=run.id, _external=True)
        explicit = [(f"Open {group['title']}", url+f"#checklist-{group['key']}")
                    for group in groups(run.tasks) if group['key'] != 'extra']
        actions = [('Open all checks' if explicit else 'Open checklist', url), *explicit,
                   ('Confirm checks', url+'?action=ready'), ('Report an issue', url+'?action=issue')]
        plain = details + '\n\n' + '\n'.join(f'{label}: {href}' for label, href in actions)
        html = '<p>'+escape(details).replace('\n','<br>')+'</p>' + ''.join(
            f'<p><a style="display:inline-block;background:#26314e;color:white;padding:10px 16px;border-radius:8px" href="{escape(href, quote=True)}">{label}</a></p>'
            for label, href in actions)
        return plain, html

    def deliver(run_id):
        run = db.session.get(Run, run_id)
        if not run:
            return None
        rule = Rule.query.filter_by(id=run.rule_id).with_for_update().one_or_none()
        assignment = db.session.get(Assignment, run.assignment_id)
        staff = db.session.get(Staff, assignment.staff_id) if assignment else None
        event = current(assignment, all_events())
        if not (rule and not rule.archived and rule.active_since and rule.revision == run.revision
                and staff and staff.active and staff.alert_email and allowed_staff(rule, staff.id)
                and event and start_of(event) == run.starts_at
                and checklist(rule,booking_for(assignment)) == run.tasks
                and now() < min(run.starts_at, run.due_at + timedelta(hours=24))):
            run.status = 'Skipped'
            return None
        base = settings()['public_app_url'].rstrip('/')
        if urlsplit(base).scheme != 'https' or not urlsplit(base).netloc:
            run.status = 'Bad portal link'
            return None
        normalized = [' '.join(value.split()).casefold() for value in (rule.subject, rule.message)]
        key = sha256(json.dumps([staff.id, assignment.event_key, run.starts_at.isoformat(),
            run.due_at.isoformat(), normalized, run.tasks], sort_keys=True).encode()).hexdigest()
        claim = db.session.get(Claim, key)
        if not claim:
            try:
                with db.session.begin_nested():
                    db.session.add(Claim(fingerprint=key, run_id=run.id))
            except IntegrityError:
                claim = db.session.get(Claim, key)
        if claim and claim.run_id != run.id:
            run.status = 'Duplicate'
            return None
        plain, html = message(rule, run, staff, event, base)
        accepted = bool(send(staff.alert_email, rule.subject, plain, html))
        run.status = 'Accepted' if accepted else 'Failed'
        return accepted

    queue.handlers[KIND] = deliver
    queue.references[KIND] = lambda target: f'Staff checklist #{target}'
    queue.recoveries.append(stage_due)
    app.extensions['staff_event_check_stage'] = stage_due

    @app.route('/admin/communications/staff-checks', methods=['GET', 'POST'])
    @admin_required
    def staff_check_rules():
        preview = None
        if request.method == 'POST':
            guard()
            action = request.form.get('action')
            rule_id = request.form.get('rule_id', type=int)
            rule = db.get_or_404(Rule, rule_id) if rule_id else None
            try:
                if action == 'email':
                    staff = db.get_or_404(Staff, request.form.get('staff_id', type=int))
                    address = request.form.get('email', '').strip().lower()
                    if address and (len(address) > 254 or not EMAIL.fullmatch(address)):
                        raise ValueError('Enter a valid staff email address.')
                    if address and Staff.query.filter(Staff.id != staff.id, Staff.alert_email == address).first():
                        raise ValueError('That address is already in use by another staff member.')
                    staff.alert_email = address or None
                    flash('Staff email saved. No email sent.', 'success')
                elif action == 'preview':
                    sample = read_rule(request.form, Category, Staff)
                    sample_rule = Rule(**sample)
                    tasks = checklist(sample_rule, sample=True)
                    if not tasks:
                        raise ValueError('A selected equipment checklist is empty or missing.')
                    starts = now() + timedelta(days=10)
                    recipients = Staff.query.filter(Staff.id.in_(sample_rule.recipient_ids)).order_by(Staff.name).all() if sample_rule.recipient_ids else []
                    preview = dict(rule=sample_rule, tasks=tasks, starts=starts, recipients=recipients,
                        due=scheduled_at(starts, -sample_rule.amount, sample_rule.unit))
                elif action == 'save':
                    values = read_rule(request.form, Category, Staff)
                    if rule:
                        if rule.archived:
                            abort(400)
                        for key, value in values.items():
                            setattr(rule, key, value)
                        rule.revision += 1
                        rule.active_since = None
                    else:
                        db.session.add(Rule(**values))
                    flash('Saved paused. No email sent.', 'success')
                elif rule and action in ('enable', 'pause', 'archive', 'restore'):
                    if action == 'enable':
                        if rule.archived or request.form.get('approve_live') != 'yes':
                            raise ValueError('Confirm that this rule may email assigned staff.')
                        if not checklist(rule, sample=True):
                            raise ValueError('This rule needs a valid checklist.')
                        if rule.recipient_ids is not None and not Staff.query.filter(Staff.id.in_(rule.recipient_ids),
                                Staff.active.is_(True), Staff.alert_email.is_not(None)).first():
                            raise ValueError('Select active staff with saved email addresses before enabling.')
                        if not rule.active_since:
                            rule.revision += 1
                            rule.active_since = now()
                    else:
                        rule.active_since = None
                        rule.archived = action == 'archive'
                    flash('Rule updated.', 'success')
                else:
                    abort(400)
                if action != 'preview':
                    db.session.commit()
                    return redirect(url_for('staff_check_rules'))
            except (ValueError, IntegrityError) as error:
                db.session.rollback()
                flash(str(error) if isinstance(error, ValueError) else 'This record was changed elsewhere. Please try again.', 'error')
        edit = db.session.get(Rule, request.args.get('edit', type=int)) if request.args.get('edit') else None
        history = db.session.query(Run, Rule, Staff, Assignment).join(Rule, Rule.id == Run.rule_id).join(
            Assignment, Assignment.id == Run.assignment_id).join(Staff, Staff.id == Assignment.staff_id).order_by(
                Run.id.desc()).limit(100).all()
        events = all_events()
        rota = [(staff, assignment, current(assignment, events)) for assignment, staff in
                db.session.query(Assignment, Staff).join(Staff, Staff.id == Assignment.staff_id).filter(
                    Assignment.enabled.is_(True), Staff.active.is_(True)).order_by(Assignment.event_date).all()
                if assignment.event_date >= app.extensions['staff_clock_local'](now()).date()]
        return private(render_template('admin_staff_event_checks.html', csrf=csrf(), edit=edit, preview=preview,
            rules=Rule.query.order_by(Rule.archived, Rule.id.desc()).all(), history=history,
            staff=Staff.query.filter_by(active=True).order_by(Staff.name).all(), categories=Category.query.order_by(Category.name).all(),
            rota=rota, source_keys=source_keys, local=app.extensions['staff_clock_local']))

    def checks_for_staff(staff_id):
        events = all_events()
        rows = db.session.query(Run, Rule, Assignment).join(Rule, Rule.id == Run.rule_id).join(
            Assignment, Assignment.id == Run.assignment_id).filter(
                Assignment.staff_id == staff_id, Assignment.enabled.is_(True),
                Run.status == 'Accepted', Run.revision == Rule.revision, Rule.archived.is_(False),
                Run.starts_at >= now() - timedelta(days=1)).order_by(Run.starts_at)
        return [(run, rule, event) for run, rule, assignment in rows
                if (event := current(assignment, events)) and start_of(event) == run.starts_at]

    app.extensions['clock_staff_checks'] = checks_for_staff

    def workspace_readiness(event_keys=None, through=None, include_checks=True):
        # Read only: never stage, enable, retry or send a reminder from a dashboard.
        events = all_events()
        assigned = db.session.query(Assignment, Staff).join(Staff, Staff.id == Assignment.staff_id).filter(
            Assignment.enabled.is_(True), Staff.active.is_(True))
        if event_keys is not None:
            if not event_keys:
                return {}
            assigned=assigned.filter(Assignment.event_key.in_(event_keys))
        if through is not None:
            assigned=assigned.filter(Assignment.event_date>=app.extensions['staff_clock_local'](now()).date(),
                                     Assignment.event_date<=through)
        assignments=assigned.order_by(Staff.name,Assignment.id).all()
        rows={}
        current_ids={}
        for assignment,staff in assignments:
            event=events.get(assignment.event_key)
            # An obsolete assignment must never be reported as current staff cover.
            if not event or not event['can_clock'] or event['date']!=assignment.event_date or (event['venue'] or '')!=assignment.venue:
                continue
            row=rows.setdefault(assignment.event_key,dict(staff=[],checks=[]))
            row['staff'].append(dict(name=staff.name,start=assignment.planned_start.strftime('%H:%M') if assignment.planned_start else None,
                                    finish=assignment.planned_finish.strftime('%H:%M') if assignment.planned_finish else None))
            if event.get('starts'):
                current_ids[assignment.id]=(assignment.event_key,staff.name,start_of(event),staff.id)
        if current_ids and include_checks:
            checks=db.session.query(Run,Rule).join(Rule,Rule.id==Run.rule_id).filter(
                Run.assignment_id.in_(current_ids),Run.revision==Rule.revision,Rule.archived.is_(False),
                Run.status.in_(('Accepted','Queued','Failed','Bad portal link'))).order_by(Run.due_at,Run.id)
            for run,rule in checks:
                key,name,starts,staff_id=current_ids[run.assignment_id]
                if run.starts_at!=starts or not allowed_staff(rule,staff_id):
                    continue
                label='Ready' if run.response=='Ready' else 'Issue reported' if run.response=='Issue' else (
                    'Delivery needs review' if run.status in ('Failed','Bad portal link') else 'Awaiting response' if run.status=='Accepted' else 'Queued')
                # Readiness completion must be supported by the actual response
                # and every task's recorded confirmation, not a label alone.
                expected = {str(index) for index in range(len(run.tasks or []))}
                recorded = run.completed if isinstance(run.completed, list) else []
                complete = (bool(run.response_at and expected and all(isinstance(value, str) for value in recorded) and set(recorded) == expected)
                            if run.response == 'Ready' else False)
                if run.response == 'Ready' and not complete:
                    complete = None  # Legacy/missing evidence is not reported as done.
                rows[key]['checks'].append(dict(name=name,rule=rule.title,status=label,due=run.due_at,starts=starts,
                                                checklist_complete=complete,
                                                event_date=events[key]['date'],needs_attention=(
                                                run.response=='Issue' or (not run.response and run.due_at<=now()
                                                and run.status in ('Accepted','Failed','Bad portal link')))))
        return rows

    app.extensions['event_workspace_readiness'] = workspace_readiness


    @app.route('/staff/event-checks/<int:run_id>', methods=['GET', 'POST'])
    def staff_event_check(run_id):
        staff = app.extensions['current_clock_staff'](optional=True)
        if not staff:
            return private((render_template('staff_event_check.html', sign_in=True), 403))
        run = db.get_or_404(Run, run_id)
        assignment = db.session.get(Assignment, run.assignment_id)
        if not assignment or assignment.staff_id != staff.id:
            abort(404)
        rule = db.session.get(Rule, run.rule_id)
        event = current(assignment, all_events())
        if not rule or rule.archived or rule.revision != run.revision or not event or start_of(event) != run.starts_at or run.status not in ('Queued','Accepted') or not allowed_staff(rule, staff.id) or (
                'party' in source_keys(rule) and not checklist(rule, booking_for(assignment))):
            abort(410, 'This checklist is no longer current.')
        if request.method == 'POST':
            guard()
            action = request.form.get('response')
            checked = set(request.form.getlist('done'))
            expected = {str(i) for i in range(len(run.tasks))}
            note = request.form.get('note', '').strip()
            if action not in ('Ready','Issue') or not checked <= expected or len(note) > 1000:
                abort(400, 'Check your response and try again.')
            if action == 'Ready' and checked != expected:
                abort(400, 'Check every item before confirming readiness.')
            if action == 'Issue' and not note:
                abort(400, 'Add a short note so your manager knows what needs attention.')
            if Run.query.filter_by(id=run.id, response=None).update(
                    dict(response=action, response_at=now(), completed=sorted(checked), note=note), synchronize_session=False) != 1:
                abort(409, 'You have already responded.')
            db.session.commit()
            return private(redirect(url_for('staff_event_check', run_id=run.id)))
        return private(render_template('staff_event_check.html', run=run, rule=rule, event=event,
            csrf=csrf(), groups=groups(run.tasks), issue=request.args.get('action') == 'issue',
            local=app.extensions['staff_clock_local']))
