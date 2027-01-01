"""Private participant photographs and access to their signed photo permissions."""
from datetime import datetime
from io import BytesIO
import secrets
import warnings

from flask import abort, flash, jsonify, redirect, render_template, request, session, url_for, send_file
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import defer

PHOTO_UPLOAD_LIMIT_MB = 15
PHOTO_UPLOAD_LIMIT_BYTES = PHOTO_UPLOAD_LIMIT_MB * 1_000_000
PHOTO_DECODE_PIXEL_LIMIT = 25_000_000
PHOTO_JPEG_SOURCE_PIXEL_LIMIT = 64_000_000
PHOTO_STORAGE_SIZE = (1600, 1600)
PHOTO_INPUT_TYPES = 'image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif'
PHOTO_INPUT_FORMATS = 'JPG, PNG, WebP or HEIC/HEIF'


def define_model(db):
    class ParticipantPhoto(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        participant_id = db.Column(db.Integer, db.ForeignKey('participant.id'), nullable=False, index=True)
        client_id = db.Column(db.Integer, db.ForeignKey('client_account.id'), nullable=False, index=True)
        content = db.Column(db.LargeBinary, nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
        uploaded_by = db.Column(db.String(10), nullable=False)
    return ParticipantPhoto


def lock_photo_query(db, Photo, query):
    if db.engine.dialect.name == 'sqlite':
        # Serialize signing and deletion where SELECT FOR UPDATE is unavailable.
        query.update({Photo.uploaded_by: Photo.uploaded_by}, synchronize_session=False)
    return query.populate_existing().with_for_update()


def register(app, db, Photo, Participant, Account, Custodian, current_client, admin_required):
    register_heif_opener(thumbnails=False, depth_images=False, aux_images=False)
    app.jinja_env.globals['participant_photo_upload_limit_mb'] = PHOTO_UPLOAD_LIMIT_MB
    app.jinja_env.globals.update(participant_photo_input_types=PHOTO_INPUT_TYPES,
                                participant_photo_input_formats=PHOTO_INPUT_FORMATS)

    @app.context_processor
    def photo_context():
        if request.endpoint in ('admin_participants', 'admin_waiver_detail'):
            return dict(client_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)))
        return {}

    def account_for(person):
        custodian = db.session.get(Custodian, person.id)
        if custodian:
            return db.session.get(Account, custodian.client_id)
        if person.waiver.responsible_account_id is not None:
            return db.session.get(Account, person.waiver.responsible_account_id)
        return Account.query.filter(db.func.lower(db.func.trim(Account.email)) ==
                                    person.waiver.responsible_email.strip().casefold()).first()

    # The upload button should not invite a photo capture that cannot be linked privately.
    # Keep this advisory only; the POST always checks the latest owner again.
    app.jinja_env.globals['participant_photo_has_account'] = lambda person: account_for(person) is not None

    def client_person(participant_id):
        account = current_client()
        if not account:
            abort(401)
        person = db.get_or_404(Participant, participant_id)
        owner = account_for(person)
        if not owner or owner.id != account.id:
            abort(404)
        return person, owner

    def release_source(photo_id, account, *, lock=False):
        query = Photo.query.filter_by(id=photo_id)
        photo = (lock_photo_query(db, Photo, query) if lock else query).first_or_404()
        person, owner = client_person(photo.participant_id)
        if owner.id != account.id or photo.client_id != account.id:
            abort(404)
        return photo, person

    def release_current(photo_id, client_id):
        photo = db.session.get(Photo, photo_id, options=[defer(Photo.content)])
        if photo is None or photo.client_id != client_id:
            return False
        person = db.session.get(Participant, photo.participant_id)
        owner = account_for(person) if person else None
        return owner is not None and owner.id == client_id

    app.extensions['participant_photo_release_source'] = release_source
    app.extensions['participant_photo_release_current'] = release_current

    def private(response):
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    def gallery(person, owner, admin=False):
        endpoint = 'admin_participant_photos' if admin else 'client_participant_photos'
        target = url_for(endpoint, participant_id=person.id)
        error = None
        token = session.setdefault('client_csrf', secrets.token_urlsafe(32))
        json_upload = request.accept_mimetypes.best == 'application/json'

        def upload_error(message, status):
            if json_upload:
                return private(jsonify(error=message)), status
            abort(status, description=message)

        if request.method == 'POST':
            if request.content_length and request.content_length > PHOTO_UPLOAD_LIMIT_BYTES + 2_000_000:
                return upload_error(f'Choose a photograph up to {PHOTO_UPLOAD_LIMIT_MB} MB.', 413)
            supplied = request.form.get('csrf_token', '')
            if not token or not supplied.isascii() or not secrets.compare_digest(token, supplied):
                return upload_error('This upload form has expired. Refresh the participant page and try again.', 400)
            if not owner:
                return upload_error('Create a client account for the responsible adult using their waiver email before adding photographs.', 409)
            if request.form.get('action') == 'delete':
                query = Photo.query.filter_by(id=request.form.get('photo_id', type=int), participant_id=person.id)
                photo = lock_photo_query(db, Photo, query).first_or_404()
                if not admin and photo.client_id != owner.id:
                    abort(404)
                app.extensions['participant_photo_withdraw'](photo)
                db.session.delete(photo)
                db.session.commit()
                flash('Participant photograph deleted.', 'success')
                return redirect(target)
            if request.form.get('action') == 'send_library':
                if not admin:
                    abort(403)
                photo = Photo.query.filter_by(id=request.form.get('photo_id', type=int), participant_id=person.id).first_or_404()
                release = app.extensions['participant_photo_release'](photo)
                if not release:
                    flash('The responsible account must sign photo permission for this image before it can enter the library.', 'error')
                    return redirect(target)
                if not app.extensions['participant_photo_website_allowed'](release):
                    flash('Website use requires a separate permission from the responsible adult.', 'error')
                    return redirect(target)
                return redirect(url_for('admin_photo_library', q=release.email))
            if request.form.get('action') != 'upload':
                abort(400)
            try:
                upload = request.files.get('image')
                if not upload or not upload.filename:
                    raise ValueError('Choose a photograph or take one with your camera.')
                raw = upload.stream.read(PHOTO_UPLOAD_LIMIT_BYTES + 1)
                if not raw or len(raw) > PHOTO_UPLOAD_LIMIT_BYTES:
                    raise ValueError(f'Choose a photograph up to {PHOTO_UPLOAD_LIMIT_MB} MB.')
                with warnings.catch_warnings():
                    warnings.simplefilter('error', Image.DecompressionBombWarning)
                    with Image.open(BytesIO(raw)) as source:
                        if source.format not in ('JPEG', 'MPO', 'PNG', 'WEBP', 'HEIF'):
                            raise ValueError(f'Choose a {PHOTO_INPUT_FORMATS} photograph.')
                        pixels = source.width * source.height
                        if pixels > PHOTO_DECODE_PIXEL_LIMIT:
                            # JPEG's reduced-resolution decoder avoids allocating a
                            # 48/50 MP full-size frame on the web worker. Other
                            # formats still require a bounded decode; the browser
                            # resizes large readable originals before upload.
                            if source.format not in ('JPEG', 'MPO') or pixels > PHOTO_JPEG_SOURCE_PIXEL_LIMIT:
                                raise ValueError('This photo is too large to decode safely. Use Add image to resize it automatically, or choose a smaller JPG photograph.')
                            source.draft('RGB', PHOTO_STORAGE_SIZE)
                            if source.width * source.height > PHOTO_DECODE_PIXEL_LIMIT:
                                raise ValueError('This photo could not be reduced safely. Choose a smaller JPG photograph.')
                        image = ImageOps.exif_transpose(source)
                        image.thumbnail(PHOTO_STORAGE_SIZE)
                        # Copy pixels into a fresh image so camera/location metadata is removed.
                        clean = Image.new('RGB', image.size, 'white')
                        if image.mode in ('RGBA', 'LA') or 'transparency' in image.info:
                            rgba = image.convert('RGBA')
                            clean.paste(rgba, mask=rgba.getchannel('A'))
                        else:
                            clean.paste(image.convert('RGB'))
                        output = BytesIO()
                        clean.save(output, 'JPEG', quality=88, optimize=True)
                photo = Photo(participant_id=person.id, client_id=owner.id, content=output.getvalue(),
                              uploaded_by='admin' if admin else 'client')
                db.session.add(photo)
                db.session.commit()
                destination = target if admin else url_for('client_photos', participant_photo=photo.id)
                flash('Photograph saved to the private participant profile.', 'success')
                if json_upload:
                    return private(jsonify(redirect_url=destination))
                return redirect(destination)
            except (ValueError, UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as problem:
                db.session.rollback()
                error = str(problem) if isinstance(problem, ValueError) else f'This photograph could not be read. Choose a {PHOTO_INPUT_FORMATS} image.'
                if json_upload:
                    return upload_error(error, 400)
            except SQLAlchemyError as problem:
                db.session.rollback()
                reference = secrets.token_hex(4).upper()
                # SQLAlchemy exception text can include bound image bytes or private
                # record identifiers. Log a support reference and error class only.
                app.logger.error('Private participant photo upload failed [%s] (%s)',
                                 reference, type(problem).__name__)
                return upload_error(f'The photo could not be saved. Please try again or report reference {reference}.', 500)
        query = Photo.query.options(defer(Photo.content)).filter_by(participant_id=person.id)
        if not admin:
            query = query.filter_by(client_id=owner.id)
        pagination = query.order_by(Photo.created_at.desc(), Photo.id.desc()).paginate(per_page=24, error_out=False)
        releases = {photo.id: app.extensions['participant_photo_release'](photo) for photo in pagination.items}
        response = app.make_response(render_template('participant_photos.html', person=person, photo_account=owner,
            pagination=pagination, is_admin=admin, client_account=None if admin else owner,
            client_csrf=token, error=error, gallery_endpoint=endpoint, photo_releases=releases))
        if error:
            response.status_code = 400
        return private(response)

    @app.route('/admin/participants/<int:participant_id>/photos', methods=['GET', 'POST'])
    @admin_required
    def admin_participant_photos(participant_id):
        person = db.get_or_404(Participant, participant_id)
        return gallery(person, account_for(person), admin=True)

    @app.route('/client/members/<int:participant_id>/photos', methods=['GET', 'POST'])
    def client_participant_photos(participant_id):
        if not current_client():
            return redirect(url_for('client.login'))
        person, owner = client_person(participant_id)
        return gallery(person, owner)

    @app.get('/participant-photos/<int:photo_id>/image')
    def participant_photo_image(photo_id):
        photo = db.get_or_404(Photo, photo_id)
        def response():
            return private(send_file(BytesIO(photo.content), mimetype='image/jpeg', conditional=False,
                                     download_name='participant-photo.jpg', max_age=0))
        from staff_permissions import admin_session
        if admin_session():
            return admin_required(response)()
        else:
            _, owner = client_person(photo.participant_id)
            if photo.client_id != owner.id:
                abort(404)
        return response()
