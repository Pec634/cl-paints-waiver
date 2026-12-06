"""Draft and published event packs for a booking."""
from io import BytesIO
import json
import re
import secrets
from zipfile import ZipFile

from flask import abort, flash, redirect, render_template, request, send_file, session, url_for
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


def register(app, db, Pack, Library, Booking, admin_required, current_client):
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
        if not items and request.form.get('include_checklist') == 'yes':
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
            items = (pack.checklist or DEFAULT_CHECKLIST).splitlines()
            sheet = app.jinja_env.get_template('party_checklist_print.html')
            files.append(('Party checklist.html', sheet.render(design=checklist_design(pack.checklist_design), items=items)))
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
        if request.endpoint not in ('admin_bookings', 'admin_payments'):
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
        db.session.merge(Pack(booking_id=booking_id, published=True,
                              insurance_filename=source.insurance_filename if include_insurance else '',
                              insurance=source.insurance if include_insurance else b'',
                              checklist=source.checklist if source else None,
                              checklist_design=source.checklist_design if source else None,
                              include_checklist='checklist' in selections, include_dbs='dbs' in selections))

    app.extensions['publish_confirmation_pack'] = publish_confirmation_pack

    @app.route('/admin/bookings/event-pack-library', methods=['GET', 'POST'])
    @admin_required
    def admin_booking_pack_library():
        from payment_workflow import ACTIVE_PAYMENT_STATUSES

        token = csrf_token()
        library = db.session.get(Library, 1)
        bookings = Booking.query.filter(Booking.status.in_(ACTIVE_PAYMENT_STATUSES))
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'save_library':
                try:
                    checklist = read_checklist(library.checklist if library else None)
                    design = checklist_design(library.checklist_design if library else None, request.form)
                except ValueError as error:
                    flash(str(error), 'error')
                    return redirect(url_for('admin_booking_pack_library', booking_id=request.form.get('booking_id', type=int)))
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
                db.session.merge(Pack(booking_id=booking.id, published=False, insurance_filename=library.insurance_filename,
                                      insurance=library.insurance, include_checklist=library.include_checklist,
                                      checklist=library.checklist, checklist_design=library.checklist_design))
                db.session.commit()
                flash('Library pack assigned as a draft. Preview it before publishing.', 'success')
                return redirect(url_for('admin_booking_pack', booking_id=booking.id))
            abort(400)
        return render_template('admin_booking_pack_library.html', library=library, csrf=token,
                               bookings=bookings.order_by(Booking.event_date, Booking.id).all(),
                               selected_booking=request.args.get('booking_id', type=int),
                               checklist=library.checklist if library and library.checklist is not None else DEFAULT_CHECKLIST,
                               design=checklist_design(library.checklist_design if library else None))

    @app.route('/admin/bookings/<int:booking_id>/event-pack', methods=['GET', 'POST'])
    @admin_required
    def admin_booking_pack(booking_id):
        query = Booking.query.filter_by(id=booking_id)
        booking = (query.with_for_update() if request.method == 'POST' else query).first_or_404()
        draft = db.session.get(Pack, (booking_id, False))
        published = db.session.get(Pack, (booking_id, True))
        csrf = csrf_token()
        if request.method == 'POST':
            action = request.form.get('action')
            if action == 'save':
                try:
                    checklist = read_checklist(draft.checklist if draft else None)
                    design = checklist_design(draft.checklist_design if draft else None, request.form)
                except ValueError as error:
                    flash(str(error), 'error')
                    return redirect(url_for('admin_booking_pack', booking_id=booking_id))
                upload = request.files.get('insurance')
                if upload and upload.filename:
                    insurance = read_insurance()
                    if insurance is None:
                        return redirect(url_for('admin_booking_pack', booking_id=booking_id))
                    filename, _, content = insurance
                elif draft:
                    filename, content = draft.insurance_filename, draft.insurance
                else:
                    flash('Upload the insurance certificate to save this draft.', 'error')
                    return redirect(url_for('admin_booking_pack', booking_id=booking_id))
                db.session.merge(Pack(booking_id=booking_id, published=False, insurance_filename=filename,
                                      insurance=content, include_checklist=request.form.get('include_checklist') == 'yes',
                                      checklist=checklist, checklist_design=json.dumps(design)))
                flash('Draft saved.', 'success')
            elif action == 'publish' and draft:
                db.session.merge(Pack(booking_id=booking_id, published=True, insurance_filename=draft.insurance_filename,
                                      insurance=draft.insurance, include_checklist=draft.include_checklist,
                                      checklist=draft.checklist, checklist_design=draft.checklist_design))
                flash('Event pack published to the client portal.', 'success')
            elif action == 'unpublish' and published:
                db.session.delete(published)
                flash('Event pack removed from the client portal.', 'success')
            else:
                abort(400)
            db.session.commit()
            return redirect(url_for('admin_booking_pack', booking_id=booking_id))
        if request.args.get('preview') == 'draft' and draft:
            return download(booking, draft)
        if request.args.get('preview') == 'published' and published:
            return download(booking, published)
        details = booking_details(booking) if draft or published else None
        response = app.make_response(render_template('admin_booking_pack.html', booking=booking, draft=draft,
            published=published, csrf=csrf, checklist=draft.checklist if draft and draft.checklist is not None else DEFAULT_CHECKLIST,
            design=checklist_design(draft.checklist_design if draft else None),
            draft_files=pack_files(details, draft) if draft else [],
            published_files=pack_files(details, published) if published else []))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/client/bookings/<int:booking_id>/event-pack')
    def client_booking_pack(booking_id):
        account = current_client()
        if not account:
            abort(404)
        booking = Booking.query.filter(Booking.id == booking_id, db.func.lower(Booking.email) == account.email).first_or_404()
        pack = db.get_or_404(Pack, (booking_id, True))
        return download(booking, pack)

    app.extensions['has_published_booking_pack'] = lambda booking_id: db.session.get(Pack, (booking_id, True)) is not None
