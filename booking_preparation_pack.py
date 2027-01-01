"""Draft and published event packs for a booking."""
from io import BytesIO
from hashlib import sha256
from collections import defaultdict, deque
from datetime import datetime, timezone
import json
import re
import secrets
from zipfile import ZipFile

from flask import abort, flash, jsonify, redirect, render_template, request, send_file, session, url_for
from sqlalchemy import inspect

from invoice_documents import read_document_upload

DEFAULT_CHECKLIST = '\n'.join((
    'Check the venue address, face-painting start time and guest numbers.',
    'Send us parking, unloading and venue-access instructions.',
    'Agree the setup space with us. For outdoor events, plan a sheltered alternative.',
    'Share the venue contact and let us know about access needs.',
    'Ask parents or guardians to tell the painter about any relevant allergies or skin sensitivities.',
    'Let us know if any timings or arrangements change.',
))
DEFAULT_DESIGN = dict(title='Party checklist', subtitle='Get ready for your CL Paints event', footer='CL Paints',
                      accent='#8c2855', layout='banner', font='sans', columns='one', paper='a4')
DESIGN_CHOICES = dict(layout=('banner', 'frame', 'minimal'), font=('sans', 'serif'),
                      columns=('one', 'two'), paper=('a4', 'a5'))


def checklist_design(saved=None, submitted=None):
    design = dict(DEFAULT_DESIGN)
    if saved:
        values = json.loads(saved)
        design.update({key: values[key] for key in design if key in values})
    if submitted is not None:
        design.update({key: submitted.get('design_' + key, value).strip() for key, value in design.items()})
    if (not design['title'] or len(design['title']) > 80 or len(design['subtitle']) > 160
            or len(design['footer']) > 100 or not re.fullmatch(r'#[0-9a-fA-F]{6}', design['accent'])
            or any(design[key] not in options for key, options in DESIGN_CHOICES.items())):
        raise ValueError('Check the checklist title, text lengths and design options.')
    return design


def checklist_rows(text):
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            kind = {'# ': 'heading', '> ': 'note'}.get(line[:2], 'task')
            rows.append((kind, line if kind == 'task' else line[2:].strip()))
    return rows


def checklist_tasks(text):
    return [label for kind, label in checklist_rows(text) if kind == 'task']


def pack_tasks(pack):
    if pack is None:
        return []
    labels = checklist_tasks(pack.checklist or DEFAULT_CHECKLIST)
    saved = getattr(pack, 'checklist_task_ids', None)
    if saved:
        ids = json.loads(saved)
        if len(ids) == len(labels) and len(set(ids)) == len(ids):
            return list(zip(ids, labels))
    occurrences = defaultdict(int)
    tasks = []
    for label in labels:
        occurrences[label] += 1
        identity = sha256(f'{occurrences[label]}:{label}'.encode()).hexdigest()[:32]
        tasks.append((identity, label))
    return tasks


def match_task_ids(labels, existing, submitted=()):
    known = dict(existing)
    hints = submitted if len(submitted) == len(labels) else [None] * len(labels)
    ids, used = [], set()
    for hint in hints:
        identity = hint if isinstance(hint, str) and hint in known and hint not in used else None
        ids.append(identity)
        if identity:
            used.add(identity)
    matches = defaultdict(deque)
    for identity, label in existing:
        if identity not in used:
            matches[label].append(identity)
    return [identity or (matches[label].popleft() if hint != '' and matches[label] else secrets.token_hex(16))
            for identity, label, hint in zip(ids, labels, hints)]


def define_model(db):
    class BookingPreparationPack(db.Model):
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), primary_key=True)
        published = db.Column(db.Boolean, primary_key=True)
        insurance_filename = db.Column(db.String(150), nullable=False)
        insurance = db.deferred(db.Column(db.LargeBinary, nullable=False))
        include_checklist = db.Column(db.Boolean, nullable=False)
        include_dbs = db.Column(db.Boolean, nullable=False, server_default=db.true())
        checklist = db.Column(db.Text)
        checklist_design = db.Column(db.Text)
        checklist_progress = db.Column(db.Text)
        checklist_task_ids = db.Column(db.Text)
        unpublished = db.Column(db.Boolean, nullable=False, server_default=db.false())

    return BookingPreparationPack


def define_library_model(db):
    class BookingPackLibrary(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        insurance_filename = db.Column(db.String(150), nullable=False)
        insurance = db.deferred(db.Column(db.LargeBinary, nullable=False))
        include_checklist = db.Column(db.Boolean, nullable=False)
        checklist = db.Column(db.Text)
        checklist_design = db.Column(db.Text)

    return BookingPackLibrary


def define_revision_model(db):
    class BookingPackRevision(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id', ondelete='CASCADE'), index=True)
        kind = db.Column(db.String(20), nullable=False)
        saved_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
        insurance_filename = db.Column(db.String(150), nullable=False)
        insurance = db.deferred(db.Column(db.LargeBinary, nullable=False))
        include_checklist = db.Column(db.Boolean, nullable=False)
        include_dbs = db.Column(db.Boolean, nullable=False)
        checklist = db.Column(db.Text)
        checklist_design = db.Column(db.Text)
        checklist_task_ids = db.Column(db.Text)
    return BookingPackRevision


def ensure_schema(db, *models):
    with db.engine.begin() as connection:
        schema = inspect(connection)
        for model in models:
            table = model.__tablename__
            columns = {column['name'] for column in schema.get_columns(table)}
            if 'checklist' not in columns:
                connection.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN checklist TEXT')
            if 'checklist_design' not in columns:
                connection.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN checklist_design TEXT')
            if 'include_dbs' in model.__table__.c and 'include_dbs' not in columns:
                connection.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN include_dbs BOOLEAN NOT NULL DEFAULT TRUE')
            if 'checklist_progress' in model.__table__.c and 'checklist_progress' not in columns:
                connection.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN checklist_progress TEXT')
            if 'checklist_task_ids' in model.__table__.c and 'checklist_task_ids' not in columns:
                connection.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN checklist_task_ids TEXT')
            if 'unpublished' in model.__table__.c and 'unpublished' not in columns:
                connection.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN unpublished BOOLEAN NOT NULL DEFAULT FALSE')


def register(app, db, Pack, Library, Revision, Booking, admin_required, current_client):
    app.jinja_env.globals['party_checklist_rows'] = checklist_rows

    def pack_contents(pack):
        return dict(insurance_filename=pack.insurance_filename, insurance=pack.insurance,
                    include_checklist=pack.include_checklist, include_dbs=getattr(pack, 'include_dbs', True),
                    checklist=pack.checklist, checklist_design=pack.checklist_design,
                    checklist_task_ids=getattr(pack, 'checklist_task_ids', None))

    def snapshot(pack, booking_id, kind):
        if pack is None:
            return
        contents = pack_contents(pack)
        previous = Revision.query.filter_by(booking_id=booking_id, kind=kind).order_by(Revision.id.desc()).first()
        if previous and pack_contents(previous) == contents:
            return
        db.session.add(Revision(booking_id=booking_id, kind=kind, **contents))

    def history(booking_id):
        return Revision.query.filter_by(booking_id=booking_id).order_by(Revision.id.desc()).limit(100).all()

    def restore_draft(booking_id, revision, draft):
        snapshot(draft, booking_id, 'Draft')
        db.session.merge(Pack(booking_id=booking_id, published=False, **pack_contents(revision)))

    def checklist_state(pack):
        if not pack or not pack.include_checklist:
            return None
        text = pack.checklist or DEFAULT_CHECKLIST
        tasks = pack_tasks(pack)
        items = [label for _, label in tasks]
        revision = sha256(json.dumps(tasks).encode()).hexdigest()
        saved = json.loads(pack.checklist_progress) if pack.checklist_progress else {}
        done = saved.get('done', {})
        completed = [index for index, (identity, label) in enumerate(tasks) if done.get(identity) == label]
        if 'done' not in saved and saved.get('revision') == sha256('\n'.join(items).encode()).hexdigest():
            completed = [index for index in saved.get('completed', []) if type(index) is int and 0 <= index < len(tasks)]
        return dict(items=items, rows=checklist_rows(text), tasks=tasks, revision=revision, completed=completed,
                    unpublished=pack.unpublished)

    def booking_checklists(booking_ids):
        packs = Pack.query.filter(Pack.booking_id.in_(booking_ids), Pack.published.is_(True),
                                  Pack.include_checklist.is_(True))
        return {pack.booking_id: checklist_state(pack) for pack in packs}

    app.extensions['booking_checklists'] = booking_checklists

    def tasks_for_publish(pack, previous):
        tasks = pack_tasks(pack)
        if previous and not pack.checklist_task_ids:
            labels = [label for _, label in tasks]
            tasks = list(zip(match_task_ids(labels, previous), labels))
        return tasks

    def publish_pack(pack):
        query = Pack.query.filter_by(booking_id=pack.booking_id, published=True)
        if db.engine.dialect.name == 'sqlite':
            query.update({Pack.checklist_progress: Pack.checklist_progress}, synchronize_session=False)
        previous = query.populate_existing().with_for_update().first()
        snapshot(previous, pack.booking_id, 'Published')
        before = checklist_state(previous)
        after = tasks_for_publish(pack, before['tasks'] if before else [])
        pack.checklist_task_ids = json.dumps([identity for identity, _ in after])
        done = dict(before['tasks'][index] for index in before['completed']) if before else {}
        pack.checklist_progress = json.dumps(dict(done={identity: label for identity, label in after
            if pack.include_checklist and done.get(identity) == label}))
        pack.unpublished = False
        db.session.merge(pack)

    def review_pack(draft, published):
        before = dict(pack_tasks(published)) if published and published.include_checklist else {}
        after = dict(tasks_for_publish(draft, list(before.items()))) if draft.include_checklist else {}
        shared = before.keys() & after.keys()
        return dict(added=[label for identity, label in after.items() if identity not in before],
                    removed=[label for identity, label in before.items() if identity not in after],
                    edited=[(before[identity], label) for identity, label in after.items()
                            if identity in before and before[identity] != label],
                    reordered=[identity for identity in before if identity in shared] !=
                              [identity for identity in after if identity in shared],
                    document_changes=[label for label, changed in (
                        ('Insurance document', published is None or
                         (draft.insurance_filename, draft.insurance) != (published.insurance_filename, published.insurance)),
                        ('DBS verification instructions', published is None or draft.include_dbs != published.include_dbs),
                        ('Party checklist', published is None or draft.include_checklist != published.include_checklist),
                    ) if changed],
                    layout_changed=bool(published and draft.include_checklist and published.include_checklist and
                        ([row for row in checklist_rows(draft.checklist or DEFAULT_CHECKLIST) if row[0] != 'task'] !=
                         [row for row in checklist_rows(published.checklist or DEFAULT_CHECKLIST) if row[0] != 'task']
                         or checklist_design(draft.checklist_design) != checklist_design(published.checklist_design))))

    def publish_token(draft, published):
        def version(pack):
            return [pack.insurance_filename, sha256(pack.insurance).hexdigest(), pack.include_checklist,
                    pack.include_dbs, pack.checklist, pack.checklist_design, pack.checklist_task_ids,
                    pack.unpublished] if pack else None
        return sha256(json.dumps([draft.booking_id, version(draft), version(published)]).encode()).hexdigest()

    def csrf_token():
        token = session.setdefault('client_csrf', secrets.token_urlsafe(32))
        if request.method == 'POST' and not secrets.compare_digest(token, request.form.get('csrf_token', '')):
            abort(400)
        return token

    def read_insurance():
        try:
            return read_document_upload(request.files.get('insurance'), 'insurance')
        except ValueError:
            flash('Choose a PDF, JPG, PNG or WebP insurance document up to 10 MB.', 'error')
            return None

    def read_checklist(existing):
        text = request.form.get('checklist', existing or DEFAULT_CHECKLIST)
        if len(text) > 4000:
            raise ValueError('Keep the checklist to 4,000 characters or fewer.')
        items = [item.strip() for item in text.splitlines() if item.strip()]
        if not checklist_tasks('\n'.join(items)) and request.form.get('include_checklist') == 'yes':
            raise ValueError('Enter at least one item to include the party checklist.')
        return '\n'.join(items)

    def booking_details(booking):
        payment = app.extensions['payment_summary'](booking)
        events = app.extensions['booking_schedule'](booking)
        lines = ['CL Paints event pack', f'Booking: {booking.public_reference}', '']
        for event in events:
            lines.extend((f'{event["date"]} | {event["start_time"]}–{event["finish_time"]}', event['event_address'], ''))
        if payment['outstanding'] > 0:
            lines.append(f'Outstanding balance: £{payment["outstanding"]:.2f}')
            if payment['balance_due']:
                lines.append(f'Due: {payment["balance_due"]:%d %B %Y}')
        return '\n'.join(lines) + '\n'

    def pack_files(details, pack):
        files = [('Booking details.txt', details)]
        if pack.include_dbs:
            files.append(('DBS verification.txt', 'If your venue needs to verify DBS status, contact CL Paints before the event.\n'))
        if pack.insurance_filename:
            files.append(('Insurance - ' + pack.insurance_filename, None))
        if pack.include_checklist:
            rows = checklist_rows(pack.checklist or DEFAULT_CHECKLIST)
            sheet = app.jinja_env.get_template('party_checklist_print.html')
            files.append(('Party checklist.html', sheet.render(design=checklist_design(pack.checklist_design), rows=rows)))
        return files

    def download(booking, pack):
        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            for filename, content in pack_files(booking_details(booking), pack):
                archive.writestr(filename, pack.insurance if content is None else content)
        output.seek(0)
        response = send_file(output, mimetype='application/zip', as_attachment=True, download_name='CL-Paints-event-pack.zip')
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.context_processor
    def confirmation_pack_options():
        if request.endpoint not in ('admin_booking_detail', 'admin_payments'):
            return {}
        filenames = db.select(Pack.booking_id, Pack.insurance_filename).where(Pack.published.is_(False))
        if request.endpoint == 'admin_payments':
            filenames = filenames.where(Pack.booking_id == request.view_args['booking_id'])
        library = db.session.get(Library, 1)
        return dict(event_pack_draft_insurance=dict(db.session.execute(filenames).all()),
                    event_pack_library_insurance=library.insurance_filename if library else '',
                    event_pack_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)))

    def publish_confirmation_pack(booking_id, selections):
        if not selections:
            return
        if not selections <= {'insurance', 'checklist', 'dbs'}:
            raise ValueError('Choose only the documents listed for the event pack.')
        draft = db.session.get(Pack, (booking_id, False))
        source = draft or db.session.get(Library, 1)
        include_insurance = 'insurance' in selections
        if include_insurance and (source is None or not source.insurance_filename):
            raise ValueError('The insurance document is unavailable. Review the event pack before confirming.')
        publish_pack(Pack(booking_id=booking_id, published=True,
                              insurance_filename=source.insurance_filename if include_insurance else '',
                              insurance=source.insurance if include_insurance else b'',
                              checklist=source.checklist if source else None,
                              checklist_design=source.checklist_design if source else None,
                              checklist_task_ids=getattr(source, 'checklist_task_ids', None),
                              include_checklist='checklist' in selections, include_dbs='dbs' in selections))

    app.extensions['publish_confirmation_pack'] = publish_confirmation_pack

    @app.get('/admin/bookings/event-packs')
    @admin_required
    def admin_event_pack_workspace():
        from payment_workflow import ACTIVE_PAYMENT_STATUSES

        states = defaultdict(dict)
        for booking_id, published, unpublished in db.session.execute(
                db.select(Pack.booking_id, Pack.published, Pack.unpublished)):
            states[booking_id][published] = unpublished
        bookings = Booking.query.filter(db.or_(
            Booking.status.in_(ACTIVE_PAYMENT_STATUSES), Booking.id.in_(db.select(Pack.booking_id))
        )).order_by(Booking.event_date.desc(), Booking.id.desc()).all()
        search = request.args.get('q', '').strip().casefold()
        status = request.args.get('status', 'all')
        def category(booking):
            state = states.get(booking.id, {})
            if False in state:
                return 'draft'
            return ('hidden' if state[True] else 'published') if True in state else 'new'
        counts = {key: sum(category(b) == key for b in bookings) for key in ('draft', 'published', 'hidden', 'new')}
        bookings = [b for b in bookings if (status == 'all' or category(b) == status) and
                    (not search or search in f'{b.public_reference} {b.first_name} {b.last_name} {b.event_date}'.casefold())]
        return render_template('admin_event_pack_workspace.html', bookings=bookings, pack_states=states,
                               counts=counts, search=search, status=status)

    @app.route('/admin/bookings/event-pack-library', methods=['GET', 'POST'])
    @admin_required
    def admin_booking_pack_library():
        from payment_workflow import ACTIVE_PAYMENT_STATUSES

        token = csrf_token()
        library = db.session.get(Library, 1)
        bookings = Booking.query.filter(Booking.status.in_(ACTIVE_PAYMENT_STATUSES))
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'restore_library':
                revision = Revision.query.filter_by(id=request.form.get('revision_id', type=int), booking_id=None, kind='Library').first_or_404()
                snapshot(library, None, 'Library')
                contents = pack_contents(revision)
                contents.pop('include_dbs')
                contents.pop('checklist_task_ids')
                db.session.merge(Library(id=1, **contents))
                db.session.commit()
                flash('Library version restored. Existing bookings have not changed.', 'success')
                return redirect(url_for('admin_booking_pack_library'))
            if action == 'save_library':
                try:
                    checklist = read_checklist(library.checklist if library else None)
                    design = checklist_design(library.checklist_design if library else None, request.form)
                except ValueError as error:
                    flash(str(error), 'error')
                    return redirect(url_for('admin_booking_pack_library', booking_id=request.form.get('booking_id', type=int)))
                snapshot(library, None, 'Library')
                upload = request.files.get('insurance')
                if (upload and upload.filename) or library is None:
                    insurance = read_insurance()
                    if insurance is None:
                        return redirect(url_for('admin_booking_pack_library'))
                    filename, _, content = insurance
                    library = db.session.merge(Library(id=1, insurance_filename=filename, insurance=content))
                library.include_checklist = request.form.get('include_checklist') == 'yes'
                library.checklist = checklist
                library.checklist_design = json.dumps(design)
                db.session.commit()
                flash('Event pack library saved.', 'success')
                return redirect(url_for('admin_booking_pack_library', booking_id=request.form.get('booking_id', type=int)))
            if action == 'assign' and library is not None:
                booking = bookings.filter_by(id=request.form.get('booking_id', type=int)).with_for_update().first_or_404()
                if db.session.get(Pack, (booking.id, False)) and request.form.get('replace_draft') != 'yes':
                    flash('This booking already has a draft. Confirm replacement to use the shared library.', 'error')
                    return redirect(url_for('admin_booking_pack_library', booking_id=booking.id))
                snapshot(db.session.get(Pack, (booking.id, False)), booking.id, 'Draft')
                db.session.merge(Pack(booking_id=booking.id, published=False, insurance_filename=library.insurance_filename,
                                      insurance=library.insurance, include_checklist=library.include_checklist,
                                      checklist=library.checklist, checklist_design=library.checklist_design,
                                      checklist_task_ids=json.dumps(match_task_ids(checklist_tasks(library.checklist or DEFAULT_CHECKLIST),
                                          pack_tasks(db.session.get(Pack, (booking.id, True)))))))
                db.session.commit()
                flash('Library pack assigned as a draft. Preview it before publishing.', 'success')
                return redirect(url_for('admin_booking_pack', booking_id=booking.id))
            abort(400)
        return render_template('admin_booking_pack_library.html', library=library, csrf=token,
                               bookings=bookings.order_by(Booking.event_date, Booking.id).all(),
                               selected_booking=request.args.get('booking_id', type=int), revisions=history(None),
                               checklist=library.checklist if library and library.checklist is not None else DEFAULT_CHECKLIST,
                               design=checklist_design(library.checklist_design if library else None))

    @app.route('/admin/bookings/<int:booking_id>/event-pack', methods=['GET', 'POST'])
    @admin_required
    def admin_booking_pack(booking_id):
        query = Booking.query.filter_by(id=booking_id)
        booking = (query.with_for_update() if request.method == 'POST' else query).first_or_404()
        draft = db.session.get(Pack, (booking_id, False))
        published = db.session.get(Pack, (booking_id, True))
        source = draft or published
        candidate = draft or (published if published and published.unpublished else None)
        csrf = csrf_token()
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'restore_revision':
                revision = Revision.query.filter_by(id=request.form.get('revision_id', type=int), booking_id=booking_id).first_or_404()
                restore_draft(booking_id, revision, draft)
                flash('Previous version copied into the draft. The client pack has not changed.', 'success')
            elif action == 'restore_default':
                snapshot(draft, booking_id, 'Draft')
                contents = pack_contents(source) if source else dict(insurance_filename='', insurance=b'', include_dbs=True)
                contents.update(include_checklist=True, checklist=DEFAULT_CHECKLIST,
                    checklist_design=json.dumps(DEFAULT_DESIGN),
                    checklist_task_ids=json.dumps(match_task_ids(checklist_tasks(DEFAULT_CHECKLIST), pack_tasks(source))))
                db.session.merge(Pack(booking_id=booking_id, published=False, **contents))
                flash('Original checklist restored to draft. Other documents were kept.', 'success')
            elif action == 'restore_published' and published:
                restore_draft(booking_id, published, draft)
                flash('Published version copied into the draft. The client pack has not changed.', 'success')
            elif action == 'reuse_pack':
                try:
                    source_id, version = request.form.get('reuse_source', '').split(':')
                    source_id = int(source_id)
                    if version not in ('draft', 'published') or source_id == booking_id:
                        raise ValueError()
                except ValueError:
                    abort(400)
                other = db.session.get(Pack, (source_id, version == 'published'))
                if not other:
                    abort(404)
                snapshot(draft, booking_id, 'Draft')
                contents = pack_contents(other)
                contents['checklist_task_ids'] = json.dumps(match_task_ids(
                    checklist_tasks(other.checklist or DEFAULT_CHECKLIST), pack_tasks(source)))
                db.session.merge(Pack(booking_id=booking_id, published=False, **contents))
                flash('Pack copied into this booking’s draft. Check the contents before publishing.', 'success')
            elif action == 'copy_library':
                library = db.session.get(Library, 1)
                selections = set(request.form.getlist('library_parts'))
                if not library or not selections or not selections <= {'insurance', 'checklist'}:
                    flash('Choose at least one available library item.', 'error')
                    return redirect(url_for('admin_booking_pack', booking_id=booking_id))
                snapshot(draft, booking_id, 'Draft')
                insurance_source = library if 'insurance' in selections else source
                checklist_source = library if 'checklist' in selections else source
                checklist = checklist_source.checklist if checklist_source else None
                ids = match_task_ids(checklist_tasks(checklist or DEFAULT_CHECKLIST), pack_tasks(source))
                db.session.merge(Pack(booking_id=booking_id, published=False,
                    insurance_filename=insurance_source.insurance_filename if insurance_source else '',
                    insurance=insurance_source.insurance if insurance_source else b'',
                    include_checklist='checklist' in selections or bool(source and source.include_checklist),
                    include_dbs=source.include_dbs if source else True,
                    checklist=checklist, checklist_design=checklist_source.checklist_design if checklist_source else None,
                    checklist_task_ids=json.dumps(ids)))
                flash('Selected library items copied into the draft.', 'success')
            elif action in ('save', 'save_review'):
                try:
                    checklist = read_checklist(source.checklist if source else None)
                    design = checklist_design(source.checklist_design if source else None, request.form)
                    hints = json.loads(request.form.get('checklist_task_ids') or '[]')
                    if not isinstance(hints, list):
                        raise ValueError('Reload the checklist editor before saving.')
                    ids = match_task_ids(checklist_tasks(checklist), pack_tasks(draft or published), hints)
                except ValueError as error:
                    flash(str(error), 'error')
                    return redirect(url_for('admin_booking_pack', booking_id=booking_id))
                upload = request.files.get('insurance')
                if upload and upload.filename:
                    insurance = read_insurance()
                    if insurance is None:
                        return redirect(url_for('admin_booking_pack', booking_id=booking_id))
                    filename, _, content = insurance
                elif request.form.get('remove_insurance') == 'yes':
                    filename, content = '', b''
                elif source:
                    filename, content = source.insurance_filename, source.insurance
                else:
                    filename, content = '', b''
                snapshot(draft, booking_id, 'Draft')
                db.session.merge(Pack(booking_id=booking_id, published=False, insurance_filename=filename,
                                      insurance=content, include_checklist=request.form.get('include_checklist') == 'yes',
                                      include_dbs=request.form.get('include_dbs') == 'yes' if 'document_options' in request.form
                                      else (source.include_dbs if source else True),
                                      checklist=checklist, checklist_design=json.dumps(design), checklist_task_ids=json.dumps(ids)))
                flash('Draft saved.', 'success')
            elif action == 'publish' and candidate:
                if request.form.get('publish_token') != publish_token(candidate, published):
                    flash('Review the latest draft before publishing.', 'error')
                    return redirect(url_for('admin_booking_pack', booking_id=booking_id, review='yes') + '#publish-review')
                publish_pack(Pack(booking_id=booking_id, published=True, insurance_filename=candidate.insurance_filename,
                                  insurance=candidate.insurance, include_checklist=candidate.include_checklist, include_dbs=candidate.include_dbs,
                                  checklist=candidate.checklist, checklist_design=candidate.checklist_design,
                                  checklist_task_ids=candidate.checklist_task_ids))
                flash('Event pack published to the client portal.', 'success')
            elif action == 'unpublish' and published:
                published.unpublished = True
                flash('Event pack hidden from the client portal. Checklist progress was kept.', 'success')
            else:
                abort(400)
            db.session.commit()
            if action == 'save_review':
                return redirect(url_for('admin_booking_pack', booking_id=booking_id, review='yes', _anchor='publish-review'))
            return redirect(url_for('admin_booking_pack', booking_id=booking_id))
        if request.args.get('preview') == 'revision':
            revision = Revision.query.filter_by(id=request.args.get('revision_id', type=int), booking_id=booking_id).first_or_404()
            return download(booking, revision)
        if request.args.get('preview') == 'draft' and draft:
            return download(booking, draft)
        if request.args.get('preview') == 'published' and published:
            return download(booking, published)
        details = booking_details(booking) if draft or published else None
        reviewing = candidate and request.args.get('review') == 'yes'
        reusable = [(other.public_reference, bid, published_flag) for other, bid, published_flag in db.session.execute(db.select(Booking, Pack.booking_id, Pack.published)
            .join(Pack, Pack.booking_id == Booking.id).where(Pack.booking_id != booking_id)
            .order_by(Booking.event_date.desc(), Pack.published.desc()).limit(100)).all()]
        response = app.make_response(render_template('admin_booking_pack.html', booking=booking, draft=draft,
            reusable=reusable,
            published=published, source=source, library=db.session.get(Library, 1), csrf=csrf, revisions=history(booking_id),
            default_checklist=DEFAULT_CHECKLIST,
            checklist=source.checklist if source and source.checklist is not None else DEFAULT_CHECKLIST,
            task_ids=[identity for identity, _ in pack_tasks(source)],
            pack_review=review_pack(candidate, published) if reviewing else None,
            publish_token=publish_token(candidate, published) if reviewing else None,
            checklist_progress=checklist_state(published),
            design=checklist_design(source.checklist_design if source else None),
            review_files=pack_files(details, candidate) if reviewing else [],
            draft_files=pack_files(details, draft) if draft else [],
            published_files=pack_files(details, published) if published else []))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    def owned_published_pack(booking_id):
        account = current_client()
        if not account:
            abort(404)
        booking = Booking.query.filter(Booking.id == booking_id, db.func.lower(Booking.email) == account.email).first_or_404()
        pack = available_pack(booking_id)
        if not pack:
            abort(404)
        return booking, pack

    def available_pack(booking_id):
        pack = db.session.get(Pack, (booking_id, True))
        return pack if pack and not pack.unpublished else None

    @app.get('/client/bookings/<int:booking_id>/event-pack')
    def client_booking_pack(booking_id):
        booking, pack = owned_published_pack(booking_id)
        return download(booking, pack)

    @app.route('/client/bookings/<int:booking_id>/party-checklist', methods=['GET', 'POST'])
    def client_party_checklist(booking_id):
        booking, pack = owned_published_pack(booking_id)
        if request.method == 'POST':
            token = session.get('client_csrf', '')
            if not token or not secrets.compare_digest(token.encode(), request.headers.get('X-CSRF-Token', '').encode()):
                abort(400)
            query = Pack.query.filter_by(booking_id=booking.id, published=True, unpublished=False)
            if db.engine.dialect.name == 'sqlite':
                query.update({Pack.checklist_progress: Pack.checklist_progress}, synchronize_session=False)
            pack = query.populate_existing().with_for_update().first_or_404()
        progress = checklist_state(pack)
        if progress is None:
            abort(404)
        if request.method == 'POST':
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                abort(400)
            if payload.get('revision') != progress['revision']:
                return jsonify(error='The checklist has changed. Reload the page before updating it.'), 409
            index, checked = payload.get('item'), payload.get('checked')
            if type(index) is not int or not 0 <= index < len(progress['items']) or type(checked) is not bool:
                abort(400)
            completed = set(progress['completed'])
            if checked:
                completed.add(index)
            else:
                completed.discard(index)
            pack.checklist_progress = json.dumps(dict(done=dict(progress['tasks'][index] for index in sorted(completed))))
            db.session.commit()
            response = jsonify(completed=sorted(completed))
        else:
            response = app.make_response(render_template('party_checklist_print.html', booking=booking, interactive=True,
                csrf=csrf_token(), revision=progress['revision'], completed=progress['completed'],
                design=checklist_design(pack.checklist_design), items=progress['items'], rows=progress['rows']))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    app.extensions['published_booking_pack'] = available_pack
