"""Draft and published event packs for a booking."""
from io import BytesIO
import secrets
from zipfile import ZipFile

from flask import abort, flash, redirect, render_template, request, send_file, session, url_for

from invoice_documents import read_document_upload


def define_model(db):
    class BookingPreparationPack(db.Model):
        booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), primary_key=True)
        published = db.Column(db.Boolean, primary_key=True)
        insurance_filename = db.Column(db.String(150), nullable=False)
        insurance = db.deferred(db.Column(db.LargeBinary, nullable=False))
        include_checklist = db.Column(db.Boolean, nullable=False)

    return BookingPreparationPack


def define_library_model(db):
    class BookingPackLibrary(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        insurance_filename = db.Column(db.String(150), nullable=False)
        insurance = db.deferred(db.Column(db.LargeBinary, nullable=False))
        include_checklist = db.Column(db.Boolean, nullable=False)

    return BookingPackLibrary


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

    def download(booking, pack):
        payment = app.extensions['payment_summary'](booking)
        events = app.extensions['booking_schedule'](booking)
        lines = ['CL Paints event pack', f'Booking: {booking.public_reference}', '']
        for event in events:
            lines.extend((f'{event["date"]} | {event["start_time"]}–{event["finish_time"]}', event['event_address'], ''))
        if payment['outstanding'] > 0:
            lines.append(f'Outstanding balance: £{payment["outstanding"]:.2f}')
            if payment['balance_due']:
                lines.append(f'Due: {payment["balance_due"]:%d %B %Y}')
        lines.extend(('', 'DBS verification', 'If your venue needs to verify DBS status, contact CL Paints before the event.'))

        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            archive.writestr('Booking and DBS information.txt', '\n'.join(lines) + '\n')
            archive.writestr('Insurance - ' + pack.insurance_filename, pack.insurance)
            if pack.include_checklist:
                archive.writestr('Party checklist.txt', '\n'.join((
                    'CL Paints party checklist', '',
                    '[ ] Check the venue address, face-painting start time and guest numbers.',
                    '[ ] Send us parking, unloading and venue-access instructions.',
                    '[ ] Agree the setup space with us. For outdoor events, plan a sheltered alternative.',
                    '[ ] Share the venue contact and let us know about access needs.',
                    '[ ] Ask parents or guardians to tell the painter about any relevant allergies or skin sensitivities.',
                    '[ ] Let us know if any timings or arrangements change.', '',
                )))
        output.seek(0)
        response = send_file(output, mimetype='application/zip', as_attachment=True, download_name='CL-Paints-event-pack.zip')
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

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
                upload = request.files.get('insurance')
                if (upload and upload.filename) or library is None:
                    insurance = read_insurance()
                    if insurance is None:
                        return redirect(url_for('admin_booking_pack_library'))
                    filename, _, content = insurance
                    library = db.session.merge(Library(id=1, insurance_filename=filename, insurance=content))
                library.include_checklist = request.form.get('include_checklist') == 'yes'
                db.session.commit()
                flash('Event pack library saved.', 'success')
                return redirect(url_for('admin_booking_pack_library', booking_id=request.form.get('booking_id', type=int)))
            if action == 'assign' and library is not None:
                booking = bookings.filter_by(id=request.form.get('booking_id', type=int)).with_for_update().first_or_404()
                if db.session.get(Pack, (booking.id, False)) and request.form.get('replace_draft') != 'yes':
                    flash('This booking already has a draft. Confirm replacement to use the shared library.', 'error')
                    return redirect(url_for('admin_booking_pack_library', booking_id=booking.id))
                db.session.merge(Pack(booking_id=booking.id, published=False, insurance_filename=library.insurance_filename,
                                      insurance=library.insurance, include_checklist=library.include_checklist))
                db.session.commit()
                flash('Library pack assigned as a draft. Preview it before publishing.', 'success')
                return redirect(url_for('admin_booking_pack', booking_id=booking.id))
            abort(400)
        return render_template('admin_booking_pack_library.html', library=library, csrf=token,
                               bookings=bookings.order_by(Booking.event_date, Booking.id).all(),
                               selected_booking=request.args.get('booking_id', type=int))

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
                                      insurance=content, include_checklist=request.form.get('include_checklist') == 'yes'))
                flash('Draft saved.', 'success')
            elif action == 'publish' and draft:
                db.session.merge(Pack(booking_id=booking_id, published=True, insurance_filename=draft.insurance_filename,
                                      insurance=draft.insurance, include_checklist=draft.include_checklist))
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
        return render_template('admin_booking_pack.html', booking=booking, draft=draft, published=published, csrf=csrf)

    @app.get('/client/bookings/<int:booking_id>/event-pack')
    def client_booking_pack(booking_id):
        account = current_client()
        if not account:
            abort(404)
        booking = Booking.query.filter(Booking.id == booking_id, db.func.lower(Booking.email) == account.email).first_or_404()
        pack = db.get_or_404(Pack, (booking_id, True))
        return download(booking, pack)

    app.extensions['has_published_booking_pack'] = lambda booking_id: db.session.get(Pack, (booking_id, True)) is not None
