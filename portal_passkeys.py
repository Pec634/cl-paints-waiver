"""WebAuthn credentials for the three portal sign-in roles."""
from datetime import datetime, timedelta
from base64 import urlsafe_b64encode
from functools import wraps
import hashlib
import importlib.util
import json
import os
import re
import secrets
from urllib.parse import urlsplit

from flask import abort, flash, jsonify, redirect, render_template, request, session, url_for, g
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

DEFAULT_PASSKEY_ORIGIN = 'https://cl-paints-waiver.onrender.com'
ANDROID_PREVIEW_CERTIFICATE = '1C:A0:CC:FD:26:73:2F:46:2A:60:CC:07:64:3E:AB:A9:82:04:76:00:99:29:86:3F:89:C7:7E:8B:DC:58:1D:99'
ANDROID_PREVIEW_ORIGIN = 'android:apk-key-hash:' + urlsafe_b64encode(
    bytes.fromhex(ANDROID_PREVIEW_CERTIFICATE.replace(':', ''))
).decode('ascii').rstrip('=')
POS_ORIGIN = 'https://my.clpaints.com'
CLIENT_PACKAGES = ('com.clpaints.client', 'com.clpaints.client.preview')
POS_PACKAGES = ('com.clpaints.pos', 'com.clpaints.pos.preview')
APP_PACKAGES = CLIENT_PACKAGES + POS_PACKAGES

def app_scheme(package):
    return 'clpaintspos' if package in POS_PACKAGES else 'clpaintsportal'

SIGNIN_SCREENS = {
    'client': ('client.login',),
    'staff': ('admin_login', 'pos_staff_login'),
    'owner': ('admin_login', 'admin_owner_login', 'pos_staff_login'),
    'work': ('admin_login', 'pos_staff_login'),
}


def signed_in_screen(screen, role, destination):
    if screen not in SIGNIN_SCREENS[role]:
        return destination
    session['passkey_signed_in_screen'] = {'screen': screen, 'destination': destination}
    return url_for(screen)


def passkey_signin_confirmation():
    confirmation = session.get('passkey_signed_in_screen')
    if request.method == 'GET' and confirmation and confirmation['screen'] == request.endpoint:
        return session.pop('passkey_signed_in_screen')['destination']


def remember_passkey_return(area):
    if request.method != 'GET':
        return
    if request.accept_mimetypes and request.accept_mimetypes.best != 'text/html':
        return
    destination = request.full_path if request.query_string else request.path
    if (len(destination) <= 1200 and destination.startswith('/') and not destination.startswith('//')
            and '\\' not in destination and not any(character.isspace() for character in destination)):
        session[f'passkey_return_{area}'] = [destination, datetime.utcnow().timestamp()]


def passkey_return_destination(role):
    area = 'client' if role == 'client' else 'admin'
    saved = session.get(f'passkey_return_{area}')
    if saved and 0 <= datetime.utcnow().timestamp() - saved[1] < 600:
        return saved[0]
    return url_for({'client': 'client.dashboard', 'staff': 'staff_portal_home', 'owner': 'admin_dashboard'}[role])


def ensure_schema(db):
    if 'passkey_app_login' in inspect(db.engine).get_table_names():
        columns = {column['name'] for column in inspect(db.engine).get_columns('passkey_app_login')}
        with db.engine.begin() as connection:
            for name, definition in {'code_hash':'VARCHAR(64)','source':'VARCHAR(64)','package_name':'VARCHAR(100)'}.items():
                if name not in columns:
                    connection.exec_driver_sql(f'ALTER TABLE passkey_app_login ADD COLUMN {name} {definition}')

def define_models(db):
    class PortalPasskey(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        credential_id = db.Column(db.String(1400), nullable=False, unique=True)
        public_key = db.Column(db.LargeBinary, nullable=False)
        sign_count = db.Column(db.Integer, nullable=False)
        role = db.Column(db.String(10), nullable=False)
        principal_id = db.Column(db.Integer, nullable=False)
        name = db.Column(db.String(80), nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    class PasskeyChallenge(db.Model):
        id = db.Column(db.String(64), primary_key=True)
        challenge = db.Column(db.LargeBinary, nullable=False)
        expires = db.Column(db.DateTime, nullable=False, index=True)
        role = db.Column(db.String(10), nullable=False)
        principal_id = db.Column(db.Integer)
        source = db.Column(db.String(64), nullable=False, index=True)

    class PasskeyAppLogin(db.Model):
        id = db.Column(db.String(64), primary_key=True)
        verifier_hash = db.Column(db.String(64), nullable=False)
        role = db.Column(db.String(10), nullable=False)
        principal_id = db.Column(db.Integer)
        expires = db.Column(db.DateTime, nullable=False)
        consumed = db.Column(db.Boolean, nullable=False, default=False)
        code_hash = db.Column(db.String(64))
        source = db.Column(db.String(64), index=True)
        package_name = db.Column(db.String(100), default='com.clpaints.client.preview')

    PortalPasskey.AppLogin = PasskeyAppLogin

    return PortalPasskey, PasskeyChallenge


def register(app, db, Key, Challenge, Account, LoginEvent, Staff, current_client):
    from staff_permissions import permissions

    login_pages = {'client': 'client.login', 'staff': 'admin_login', 'owner': 'admin_owner_login'}
    work_roles = ('staff', 'owner')

    def native_app():
        return 'CLPaintsPOSAndroid/' in request.user_agent.string

    def configuration():
        try:
            parsed = urlsplit(os.getenv('PASSKEY_ORIGIN', DEFAULT_PASSKEY_ORIGIN).strip())
            port = parsed.port
        except ValueError:
            return None
        if parsed.scheme != 'https' or not parsed.hostname or parsed.path not in ('', '/') or parsed.username or parsed.password or parsed.query or parsed.fragment:
            return None
        host = parsed.hostname.lower()
        authority = f'[{host}]' if ':' in host else host
        if port not in (None, 443):
            authority = f'{authority}:{port}'
        return f'https://{authority}', host

    def pos_handoff(configured=None):
        # POS keeps its payments and signed WebView cookie on my.clpaints.com.
        # The browser ceremony stays on the original relying-party origin. UA
        # support is a compatibility gate only; the signed session, CSRF token,
        # verified WebAuthn assertion and one-use ticket authenticate the user.
        configured = configured or configuration()
        if not native_app() or not configured or configured[0] not in (DEFAULT_PASSKEY_ORIGIN, POS_ORIGIN):
            return None
        if request.host != urlsplit(POS_ORIGIN).netloc:
            return None
        match = re.search(r'(?:^|\s)CLPaintsPOSPasskeys/1 (com\.clpaints\.pos(?:\.preview)?)(?:\s|$)', request.user_agent.string)
        return match.group(1) if match else None

    def staff_for_passkey(identity):
        staff = db.session.get(Staff, identity)
        if staff and staff.enabled and permissions(staff) - {'pos', 'pos_manager'}:
            return staff
        return None

    def principal(role, fresh=False):
        if role == 'client':
            account = current_client()
            identity, signed = (account.id if account else None), session.get('client_signed_in', 0)
        elif role == 'staff':
            staff = staff_for_passkey(session.get('pos_staff_id') or 0)
            identity = staff.id if staff else None
            signed = session.get('pos_signed_in_at', 0)
            now = datetime.utcnow().timestamp()
            if now - session.get('pos_last_activity', 0) > 1800 or now - signed > 28800:
                return None
        elif role == 'owner':
            identity = 1 if session.get('admin_authenticated') and not session.get('pos_staff_id') else None
            signed = session.get('admin_signed_in_at', 0)
            if datetime.utcnow().timestamp() - session.get('admin_last_activity', 0) > 1800:
                return None
        else:
            return None
        clock = datetime.now() if role == 'client' else datetime.utcnow()
        return identity if not fresh or 0 <= clock.timestamp() - signed < 300 else None

    def csrf():
        return session.setdefault('passkey_csrf', secrets.token_urlsafe(32))

    login_endpoints = {'admin_owner_login','admin_verify','admin_login','pos_staff_login','client.verify'}

    @app.before_request
    def remember_passkey_setup():
        g.passkey_setup_request = session.get('passkey_setup_request')

    @app.after_request
    def resume_passkey_setup(response):
        pending = g.get('passkey_setup_request')
        if request.endpoint in login_endpoints and isinstance(pending,dict) and pending.get('expires',0) > datetime.utcnow().timestamp():
            role = pending.get('role')
            if role in login_pages:
                session['passkey_setup_request'] = pending
                if response.status_code == 302 and principal(role):
                    return redirect(url_for('portal_passkeys',role=role,return_to_app='1',app_package=pending['package']))
        return response

    @app.after_request
    def protect_app_auth_responses(response):
        if request.path.startswith('/auth/app/'):
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @app.post('/auth/app/begin')
    def passkey_app_begin():
        configured = configuration()
        pos_package = pos_handoff(configured)
        if not configured or (not pos_package and (native_app() or request.host != urlsplit(configured[0]).netloc)):
            abort(404)
        if request.headers.get('Origin') != (POS_ORIGIN if pos_package else configured[0]) or not secrets.compare_digest(
                session.get('passkey_csrf', '').encode(), request.headers.get('X-Passkey-CSRF', '').encode()) or not session.get('passkey_csrf'):
            abort(400)
        body = request.get_json(silent=True)
        if not isinstance(body, dict): abort(400)
        role = body.get('role')
        if not isinstance(role, str) or role not in login_pages and role != 'work':
            abort(400)
        if pos_package:
            if role not in (*work_roles, 'work') or body.get('package', pos_package) != pos_package:
                abort(400)
            package = pos_package
        else:
            package = body.get('package', 'com.clpaints.client.preview')
            if package not in CLIENT_PACKAGES: abort(400)
        now = datetime.utcnow()
        Key.AppLogin.query.filter(Key.AppLogin.expires <= now).delete(synchronize_session=False)
        previous = session.get('app_auth_ticket')
        if previous:
            Key.AppLogin.query.filter_by(id=previous).delete(synchronize_session=False)
        source = hashlib.sha256((request.remote_addr or 'unknown').encode()).hexdigest()
        if Key.AppLogin.query.filter_by(source=source,consumed=False).filter(Key.AppLogin.expires > now).count() >= 30:
            db.session.commit()
            return jsonify(error='Too many app sign-in requests. Try again in three minutes.'),429
        verifier = secrets.token_urlsafe(32)
        ticket = Key.AppLogin(id=secrets.token_urlsafe(32), verifier_hash=hashlib.sha256(verifier.encode()).hexdigest(),
                              role=role, source=source, package_name=package, expires=now+timedelta(minutes=3))
        db.session.add(ticket); db.session.commit()
        # The callback carries only the ticket ID. Redemption also requires this
        # original WebView's signed, HTTP-only session and private random verifier.
        screen = body.get('screen')
        session.update(app_auth_ticket=ticket.id, app_auth_verifier=verifier,
                       app_auth_screen=screen if screen in SIGNIN_SCREENS[role] else None)
        next_url = url_for('passkey_app_browser', ticket=ticket.id)
        return jsonify(next=configured[0] + next_url if pos_package else next_url)

    @app.get('/auth/app/browser')
    def passkey_app_browser():
        ticket = db.session.get(Key.AppLogin, request.args.get('ticket', ''))
        configured = configuration()
        if not configured or request.host != urlsplit(configured[0]).netloc or not ticket or ticket.consumed or ticket.expires <= datetime.utcnow():
            abort(400, 'This app sign-in request expired. Return to the app and try again.')
        if ticket.principal_id:
            return redirect(url_for('passkey_app_return', ticket=ticket.id, callback=request.args.get('callback')))
        session['app_auth_browser_ticket'] = ticket.id
        session['app_auth_scheme_callback'] = request.args.get('callback') == 'scheme'
        session.pop('passkey_setup_request',None)
        return render_template('passkey_app_login.html', role=ticket.role, complete=False)

    @app.get('/auth/app/redirect')
    def passkey_app_redirect():
        if request.args.get('setup'):
            role = request.args.get('setup')
            package = request.args.get('package')
            saved = session.get('passkey_setup_complete')
            if not isinstance(saved,dict) or saved.get('role') != role or saved.get('package') != package or saved.get('expires',0) <= datetime.utcnow().timestamp():
                abort(400)
            if package not in APP_PACKAGES or (package in POS_PACKAGES and role not in work_roles): abort(400)
            callback = 'intent://setup?role='+role+'#Intent;scheme='+app_scheme(package)+';package='+package+';end'
            return render_template('passkey_app_login.html',complete=True,setup=True,callback=callback)
        return passkey_app_return()

    @app.get('/auth/app/return')
    def passkey_app_return():
        ticket = db.session.get(Key.AppLogin, request.args.get('ticket', ''))
        code = session.get('app_auth_return_code', '')
        if not ticket or ticket.consumed or ticket.expires <= datetime.utcnow() or not ticket.principal_id or not ticket.code_hash or not code or not secrets.compare_digest(hashlib.sha256(code.encode()).hexdigest(), ticket.code_hash):
            abort(400, 'This app sign-in request expired. Return to the app and try again.')
        package = ticket.package_name or 'com.clpaints.client.preview'
        if package not in APP_PACKAGES or (package in POS_PACKAGES and ticket.role not in work_roles): abort(400)
        if request.args.get('callback') == 'scheme':
            return redirect(f'{app_scheme(package)}://passkey?ticket={ticket.id}&code={code}', code=303)
        # An explicit Android package prevents a different app claiming the same
        # custom scheme from receiving the fresh authorization code.
        callback = 'intent://passkey?ticket='+ticket.id+'&code='+code+'#Intent;scheme='+app_scheme(package)+';package='+package+';end'
        if re.search(r'\bAndroid\b', request.user_agent.string):
            return redirect(callback, code=303)
        return render_template('passkey_app_login.html', complete=True, callback=callback)

    @app.get('/auth/app/complete')
    def passkey_app_complete():
        identity = request.args.get('ticket', '')
        ticket = db.session.get(Key.AppLogin, identity)
        verifier = session.get('app_auth_verifier', '')
        code = request.args.get('code', '')
        configured = configuration()
        pos_package = pos_handoff(configured)
        if not configured or (not pos_package and (native_app() or request.host != urlsplit(configured[0]).netloc)): abort(404)
        if ticket and ((pos_package and ticket.package_name != pos_package) or
                       (not pos_package and ticket.package_name in POS_PACKAGES)): abort(400)
        if not ticket or ticket.consumed or ticket.expires <= datetime.utcnow() or not ticket.principal_id or not ticket.code_hash or not code or not secrets.compare_digest(hashlib.sha256(code.encode()).hexdigest(),ticket.code_hash) or session.get('app_auth_ticket') != identity or not verifier or not secrets.compare_digest(
                hashlib.sha256(verifier.encode()).hexdigest(), ticket.verifier_hash):
            abort(400, 'This sign-in cannot be completed in this app session. Please try again.')
        role = ticket.role
        if pos_package and role not in work_roles: abort(400)
        account = db.session.get(Account, ticket.principal_id) if role == 'client' else None
        staff = staff_for_passkey(ticket.principal_id) if role == 'staff' else None
        if not (account or staff or role == 'owner' and ticket.principal_id == 1):
            abort(403)
        claimed = Key.AppLogin.query.filter_by(id=identity, consumed=False, role=role, principal_id=ticket.principal_id).filter(Key.AppLogin.expires > datetime.utcnow()).update({'consumed':True}, synchronize_session=False)
        db.session.commit()
        if claimed != 1: abort(400)
        scan = session.get('loyalty_scan_token')
        form_id = session.get('native_return_form')
        photo_id = session.get('client_pending_participant_photo')
        destination = passkey_return_destination(role)
        screen = session.get('app_auth_screen')
        session.clear()
        if account:
            session.update(client_id=account.id,client_signed_in=datetime.now().timestamp(),client_remember=False,client_csrf=secrets.token_urlsafe(32))
            session.permanent=False
            if scan: destination = url_for('loyalty.scan',token=scan)
            elif form_id: destination = url_for('native_form_open',form_id=form_id)
            elif type(photo_id) is int and photo_id > 0: destination = url_for('client_photos',participant_photo=photo_id)
            return redirect(signed_in_screen(screen, role, destination))
        now = datetime.utcnow().timestamp()
        if role == 'staff':
            session.update(pos_staff_id=staff.id,pos_signed_in_at=now,pos_last_activity=now,client_csrf=secrets.token_urlsafe(32))
            return redirect(signed_in_screen(screen, role, destination))
        session.update(admin_authenticated=True,admin_signed_in_at=now,admin_last_activity=now)
        return redirect(signed_in_screen(screen, role, destination))

    def guard(view):
        @wraps(view)
        def protected(role, *args, **kwargs):
            configured = configuration()
            work_signin = role == 'work' and kwargs.get('operation') == 'signin'
            if native_app() or (role not in login_pages and not work_signin) or not configured or request.host != urlsplit(configured[0]).netloc:
                abort(404)
            if importlib.util.find_spec('webauthn') is None:
                abort(503, 'Passkey support needs the server dependencies installed. Use your usual sign-in for now.')
            return view(role, *args, **kwargs)
        return protected

    @app.context_processor
    def passkey_context():
        configured = configuration()
        pos_package = pos_handoff(configured) if request.path.startswith('/admin') else None
        enabled = bool(pos_package or not native_app() and configured and request.host == urlsplit(configured[0]).netloc)
        owner = principal('owner') if enabled and request.endpoint == 'admin_dashboard' else None
        owner_has_passkey = owner is not None and Key.query.filter_by(
            role='owner', principal_id=owner).with_entities(Key.id).first() is not None
        def management_url(role):
            if pos_package and role in work_roles:
                return configured[0] + url_for('portal_passkeys', role=role, return_to_app='1', app_package=pos_package)
            return url_for('portal_passkeys', role=role)
        return {'passkeys_enabled': enabled, 'staff_passkeys_allowed': bool(principal('staff')),
                'owner_has_passkey': owner_has_passkey, 'pos_passkey_browser': bool(pos_package),
                'passkey_management_url': management_url}

    @app.route('/account/passkeys/<role>', methods=['GET', 'POST'])
    @guard
    def portal_passkeys(role):
        if request.args.get('return_to_app') == '1':
            package = request.args.get('app_package','com.clpaints.client.preview')
            if package not in APP_PACKAGES or (package in POS_PACKAGES and role not in work_roles): abort(400)
            session['passkey_setup_request'] = dict(role=role,package=package,expires=datetime.utcnow().timestamp()+600)
        identity = principal(role)
        if not identity:
            return redirect(url_for(login_pages[role]))
        pending = session.get('passkey_setup_request')
        if isinstance(pending,dict) and pending.get('role') == role:
            pending = dict(pending,principal_id=identity)
            session['passkey_setup_request'] = pending
        keys = Key.query.filter_by(role=role, principal_id=identity)
        if request.method == 'POST':
            if not secrets.compare_digest(csrf().encode(), request.form.get('csrf_token', '').encode()):
                abort(400)
            if not principal(role, fresh=True):
                abort(403, 'Sign in again before removing a passkey.')
            key = keys.filter_by(id=request.form.get('key', type=int)).first_or_404()
            db.session.delete(key)
            db.session.commit()
            flash('Passkey removed.', 'success')
            return redirect(url_for('portal_passkeys', role=role))
        return render_template('passkeys.html', role=role, keys=keys.order_by(Key.id).all(), passkey_csrf=csrf(),
                               passkey_signin_url=url_for(login_pages[role]),
                               passkey_origin=configuration()[0], recent=bool(principal(role, fresh=True)))

    @app.get('/.well-known/assetlinks.json')
    def passkey_assetlinks():
        # The general portal app supports in-WebView authentication. POS uses
        # the secure browser ceremony instead, so no POS certificate is delegated.
        response = jsonify([dict(relation=['delegate_permission/common.get_login_creds','delegate_permission/common.handle_all_urls'], target=dict(
            namespace='android_app', package_name='com.clpaints.client.preview',
            sha256_cert_fingerprints=[ANDROID_PREVIEW_CERTIFICATE]))])
        response.headers['Cache-Control'] = 'public, max-age=60'
        return response

    @app.post('/auth/passkeys/<role>/<operation>/<phase>')
    @guard
    def portal_passkey_ceremony(role, operation, phase):
        from webauthn import (base64url_to_bytes, generate_authentication_options, generate_registration_options,
                              options_to_json, verify_authentication_response, verify_registration_response)
        from webauthn.helpers import bytes_to_base64url
        from webauthn.helpers.exceptions import WebAuthnException
        from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
                                             ResidentKeyRequirement, UserVerificationRequirement, COSEAlgorithmIdentifier)

        if operation not in ('signin', 'enrol') or phase not in ('start', 'finish'):
            abort(404)
        token = session.get('passkey_csrf', '')
        if not token or not secrets.compare_digest(token.encode(), request.headers.get('X-Passkey-CSRF', '').encode()):
            abort(400)
        origin, rp_id = configuration()
        if request.headers.get('Origin') != origin:
            abort(403)
        credential_origins = [origin]
        if origin == DEFAULT_PASSKEY_ORIGIN:
            credential_origins.append(ANDROID_PREVIEW_ORIGIN)
        if request.content_length and request.content_length > 64_000:
            abort(413)
        identity = principal(role, fresh=True) if operation == 'enrol' else None
        if operation == 'enrol' and not identity:
            return jsonify(error='Sign in again before adding a passkey.'), 403
        now = datetime.utcnow()
        verification = UserVerificationRequirement.REQUIRED
        challenge_key = f'passkey:{role}:{operation}'
        if phase == 'start':
            source = hashlib.sha256((request.remote_addr or 'unknown').encode()).hexdigest()
            if Challenge.query.filter(Challenge.source == source, Challenge.expires > now).count() >= 30:
                return jsonify(error='Too many passkey requests. Try again in two minutes.'), 429
            if identity:
                existing = Key.query.filter_by(role=role, principal_id=identity).all()
                if len(existing) >= 10:
                    return jsonify(error='Remove an old passkey before adding another.'), 409
                options = generate_registration_options(
                    rp_id=rp_id, rp_name='CL Paints', user_id=f'{role}:{identity}'.encode(),
                    user_name=f'CL Paints {role} {identity}',
                    supported_pub_key_algs=[COSEAlgorithmIdentifier.ECDSA_SHA_256, COSEAlgorithmIdentifier.RSASSA_PKCS1_v1_5_SHA_256],
                    exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(key.credential_id)) for key in existing],
                    authenticator_selection=AuthenticatorSelectionCriteria(
                        resident_key=ResidentKeyRequirement.REQUIRED, user_verification=verification))
            else:
                options = generate_authentication_options(rp_id=rp_id, user_verification=verification)
            Challenge.query.filter(Challenge.expires <= now).delete(synchronize_session=False)
            old = session.get(challenge_key)
            if old:
                Challenge.query.filter_by(id=old).delete(synchronize_session=False)
            row = Challenge(id=secrets.token_urlsafe(32), challenge=options.challenge,
                            expires=now + timedelta(minutes=2), role=role, principal_id=identity, source=source)
            db.session.add(row)
            db.session.commit()
            session[challenge_key] = row.id
            return jsonify(options=json.loads(options_to_json(options)))

        row = db.session.get(Challenge, session.pop(challenge_key, '') or '')
        if not row or row.expires <= now or row.role != role or row.principal_id != identity:
            return jsonify(error='Your request expired. Try again.'), 400
        challenge = row.challenge
        if Challenge.query.filter_by(id=row.id).delete(synchronize_session=False) != 1:
            db.session.rollback()
            return jsonify(error='Your request expired. Try again.'), 400
        db.session.commit()
        body = request.get_json(silent=True)
        try:
            credential = body['credential']
            if identity:
                result = verify_registration_response(credential=credential, expected_challenge=challenge,
                    expected_origin=credential_origins, expected_rp_id=rp_id, require_user_verification=True)
                name = str(body.get('name') or 'Passkey').strip()[:80] or 'Passkey'
                db.session.add(Key(role=role, principal_id=identity, credential_id=bytes_to_base64url(result.credential_id),
                    public_key=result.credential_public_key, sign_count=result.sign_count, name=name))
                db.session.commit()
                pending = session.pop('passkey_setup_request',None)
                if isinstance(pending,dict) and pending.get('role') == role and pending.get('principal_id') == identity and pending.get('expires',0) > datetime.utcnow().timestamp():
                    session['passkey_setup_complete'] = dict(role=role,package=pending['package'],expires=datetime.utcnow().timestamp()+180)
                    return jsonify(next=url_for('passkey_app_redirect',setup=role,package=pending['package']))
                return jsonify(next=url_for({'client':'client.dashboard','staff':'staff_portal_home','owner':'admin_dashboard'}[role]))
            eligible_roles = work_roles if role == 'work' else (role,)
            key = Key.query.filter(Key.role.in_(eligible_roles), Key.credential_id == credential['id']).with_for_update().first()
            if not key or credential['response'].get('userHandle') != bytes_to_base64url(f'{key.role}:{key.principal_id}'.encode()):
                raise ValueError()
            result = verify_authentication_response(credential=credential, expected_challenge=challenge,
                expected_origin=credential_origins, expected_rp_id=rp_id, credential_public_key=key.public_key,
                credential_current_sign_count=key.sign_count, require_user_verification=True)
            verified_role = key.role
            account = db.session.get(Account, key.principal_id) if verified_role == 'client' else None
            staff = staff_for_passkey(key.principal_id) if verified_role == 'staff' else None
            if not (account or staff or verified_role == 'owner' and key.principal_id == 1):
                raise ValueError()
            key.sign_count = result.new_sign_count
            if account:
                db.session.add(LoginEvent(client_id=account.id, method='passkey', remembered=False))
            db.session.commit()
        except (WebAuthnException, IntegrityError, KeyError, TypeError, ValueError, AttributeError):
            db.session.rollback()
            return jsonify(error='The passkey could not be verified. Try again or use your usual sign-in.'), 400

        app_ticket_id = session.pop('app_auth_browser_ticket', None)
        scheme_callback = session.pop('app_auth_scheme_callback', False)
        pending_setup = session.pop('passkey_setup_request',None)
        destination = passkey_return_destination(verified_role)
        if account:
            timestamp = datetime.now().timestamp()
            photo_id = session.pop('client_pending_participant_photo', None)
            scan = session.pop('loyalty_scan_token', None)
            form_id = session.pop('native_return_form', None)
            if scan:
                destination = url_for('loyalty.scan', token=scan)
            elif form_id:
                destination = url_for('native_form_open', form_id=form_id)
            elif type(photo_id) is int and photo_id > 0:
                destination = url_for('client_photos', participant_photo=photo_id)
            session.clear()
            session.update(client_id=account.id, client_signed_in=timestamp, client_remember=False,
                           client_csrf=secrets.token_urlsafe(32))
            session.pop('client_challenge', None)
            session.permanent = False
        else:
            timestamp = datetime.utcnow().timestamp()
            session.clear()
            if staff:
                session.update(pos_staff_id=staff.id, pos_last_activity=timestamp, pos_signed_in_at=timestamp)
            else:
                session.update(admin_authenticated=True, admin_last_activity=timestamp, admin_signed_in_at=timestamp)
        if app_ticket_id:
            ticket = db.session.get(Key.AppLogin, app_ticket_id)
            if ticket and not ticket.consumed and ticket.role == role and ticket.expires > datetime.utcnow():
                code = secrets.token_urlsafe(32)
                approved = Key.AppLogin.query.filter_by(id=ticket.id, role=role, consumed=False, principal_id=None).filter(Key.AppLogin.expires > datetime.utcnow()).update(
                    dict(role=verified_role, principal_id=key.principal_id, code_hash=hashlib.sha256(code.encode()).hexdigest()), synchronize_session=False)
                db.session.commit()
                if approved:
                    session['app_auth_return_code'] = code
                    # A server redirect lets Android Auth Tab handle the callback
                    # without relying on JavaScript to open a custom scheme.
                    destination = (url_for('passkey_app_return', ticket=ticket.id, callback='scheme') if scheme_callback
                                   else url_for('passkey_app_redirect', ticket=ticket.id, code=code))
        elif isinstance(pending_setup,dict) and pending_setup.get('role') == verified_role and pending_setup.get('expires',0) > datetime.utcnow().timestamp():
            session['passkey_setup_request'] = pending_setup
            destination = url_for('portal_passkeys',role=verified_role,return_to_app='1',app_package=pending_setup['package'])
        else:
            destination = signed_in_screen(body.get('screen'), verified_role, destination)
        return jsonify(next=destination)

    @app.context_processor
    def passkey_options():
        return {'passkey_csrf_token': csrf} if configuration() else {}
