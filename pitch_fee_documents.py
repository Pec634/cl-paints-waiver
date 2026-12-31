"""Private outgoing expense evidence. Never expose these files through the client portal."""
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import secrets
from flask import abort, flash, redirect, render_template, request, send_file, session, url_for
from sqlalchemy.exc import IntegrityError
from invoice_documents import read_document_upload
from staff_permissions import recorded_actor

KINDS = {'receipt': 'Receipt', 'invoice': 'Invoice'}


def define_model(db):
    class PitchFeeDocument(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        movement_id = db.Column(db.Integer, db.ForeignKey('cash_movement.id'), nullable=False, index=True)
        kind = db.Column(db.String(10), nullable=False)
        filename = db.Column(db.String(150), nullable=False)
        mime = db.Column(db.String(50), nullable=False)
        digest = db.Column(db.String(64), nullable=False)
        content = db.deferred(db.Column(db.LargeBinary, nullable=False))
        created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
        uploaded_by = db.Column(db.String(255), nullable=False)
        __table_args__ = (db.UniqueConstraint('movement_id', 'kind', 'digest'),)
    return PitchFeeDocument


def register(app, db, Document, Movement, Allocation, Event, admin_required):
    def movement_for(movement_id):
        movement = db.get_or_404(Movement, movement_id)
        if movement.kind not in ('pitch_fee', 'pitch_refund'):
            abort(404)
        return movement

    def read_uploads():
        uploads = []
        for kind in KINDS:
            files = [upload for upload in request.files.getlist(f'pitch_{kind}') if upload.filename]
            if len(files) > 5:
                raise ValueError('Choose up to five documents of each type.')
            for upload in files:
                try:
                    filename, mime, content = read_document_upload(upload, kind)
                except ValueError:
                    raise ValueError(f'Choose a PDF, JPG, PNG or WebP {kind} up to 10 MB.')
                uploads.append(dict(kind=kind, filename=filename, mime=mime, content=content,
                                    digest=sha256(content).hexdigest()))
        if sum(len(item['content']) for item in uploads) > 20_000_000:
            raise ValueError('Attach up to 20 MB per submission.')
        return uploads

    def save(movement, uploads):
        if not uploads:
            return 0
        db.session.flush()
        existing = set(db.session.query(Document.kind, Document.digest).filter_by(movement_id=movement.id))
        added = 0
        for item in uploads:
            key = (item['kind'], item['digest'])
            if key in existing:
                continue
            existing.add(key)
            db.session.add(Document(movement_id=movement.id, uploaded_by=recorded_actor('Portal administrator'), **item))
            added += 1
        return added

    def documents_for(movement_id):
        return Document.query.filter_by(movement_id=movement_id).order_by(Document.created_at, Document.id).all()

    def booking_back(movement):
        booking_id = request.args.get('booking_id', type=int)
        if not booking_id or not app.extensions['pos_access'].allowed('admin_booking_detail'):
            return None
        if Allocation.query.filter_by(movement_id=movement.id, booking_id=booking_id).first():
            return booking_id
        if movement.event_id:
            event = db.session.get(Event, movement.event_id)
            if event and event.booking_id == booking_id:
                return booking_id
        return None

    @app.context_processor
    def context():
        access = app.extensions.get('pos_access')
        if access and request.endpoint in ('admin_booking_detail', 'admin_cash_movements') and access.allowed('admin_pitch_fee_documents'):
            return dict(pitch_fee_documents=documents_for)
        return {}

    @app.route('/admin/cash-movements/<int:movement_id>/documents', methods=['GET', 'POST'])
    @admin_required
    def admin_pitch_fee_documents(movement_id):
        movement = movement_for(movement_id)
        booking_id = booking_back(movement)
        token = session.setdefault('pitch_document_csrf', secrets.token_urlsafe(32))
        if request.method == 'POST':
            if not secrets.compare_digest(token, request.form.get('csrf_token', '')):
                abort(400)
            try:
                Movement.query.filter_by(id=movement.id).with_for_update().one()
                uploads = read_uploads()
                if not uploads:
                    raise ValueError('Select a receipt or invoice to attach.')
                added = save(movement, uploads)
                db.session.commit()
                flash(f'{added} document(s) attached to payment.' if added else 'These documents are already attached.', 'success')
            except (ValueError, IntegrityError) as exc:
                db.session.rollback()
                flash(str(exc) if isinstance(exc, ValueError) else 'This document is already attached.', 'error')
            return redirect(url_for('admin_pitch_fee_documents', movement_id=movement_id, booking_id=booking_id))
        response = app.make_response(render_template('admin_pitch_fee_documents.html', movement=movement,
            documents=documents_for(movement_id), booking_id=booking_id, csrf=token))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/admin/cash-movements/documents/<int:document_id>/download')
    @admin_required
    def admin_pitch_fee_document_download(document_id):
        document = db.get_or_404(Document, document_id)
        movement_for(document.movement_id)
        response = send_file(BytesIO(document.content), mimetype=document.mime, download_name=document.filename,
                             as_attachment=True)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    app.extensions['pitch_fee_read_documents'] = read_uploads
    app.extensions['pitch_fee_save_documents'] = save
