"""Email-code authentication and client-scoped views of management records."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from functools import wraps
import hashlib
import hmac
import secrets
import os
import ipaddress
import re
from urllib.parse import urlsplit
from flask import Blueprint, render_template, request, session, redirect, url_for, flash, abort, g
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from email_validator import validate_email, EmailNotValidError
from portal_passkeys import passkey_signin_confirmation, remember_passkey_return


def register_client_portal(app, db, Account, Code, Owner, Enquiry, Booking, settings, send_email,
                           schedule_events, admin_required, *, send_security_email=None):
    send_security_email = send_security_email or send_email
    session_seconds = 8 * 3600
    remembered_seconds = 30 * 24 * 3600
    app.permanent_session_lifetime = timedelta(days=30)
    def client_session_seconds():
        return remembered_seconds if session.get('client_remember') is True else session_seconds
    portal = Blueprint('client', __name__, url_prefix='/client')
    LoginEvent = app.extensions['client_login_event_model']

    @app.template_filter('client_login_time')
    def client_login_time(value):
        return value.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo('Europe/London')).strftime('%d/%m/%Y %H:%M:%S %Z') if value else 'No recorded logins yet'
    def local_preview_enabled():
        if not app.debug or os.getenv('CLIENT_LOCAL_PREVIEW', '').lower() not in ('1','true') or os.getenv('RENDER'):
            return False
        try:
            return ipaddress.ip_address(request.remote_addr or '').is_loopback and urlsplit(request.host_url).hostname in ('localhost','127.0.0.1','::1')
        except ValueError:
            return False
    def digest(value):
        return hmac.new(str(app.secret_key).encode(), value.encode(), hashlib.sha256).hexdigest()
    def current_account():
        link_account = app.extensions.get('booking_link_account')
        if link_account:
            account = link_account()
            if account:
                return account
        account_id = session.get('client_id')
        issued = session.get('client_signed_in', 0)
        account = db.session.get(Account, account_id) if account_id else None
        if (not account or datetime.now().timestamp() - issued >= client_session_seconds()
                or (account.email_changed_at and account.email_changed_at.replace(tzinfo=timezone.utc).timestamp() > issued)):
            session.pop('client_id', None)
            session.pop('client_signed_in', None)
            session.pop('client_remember', None)
            return None
        return account
    def client_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            account = current_account()
            if account is None:
                remember_passkey_return('client')
                return redirect(url_for('client.login'))
            return view(account, *args, **kwargs)
        return wrapped
    def csrf():
        return session.setdefault('client_csrf', secrets.token_urlsafe(32))
    def check_csrf():
        if not hmac.compare_digest(request.form.get('csrf_token', ''), csrf()):
            abort(400, 'Reload the page and try again.')
    def owned_bookings(account):
        return Booking.query.filter(func.lower(Booking.email) == account.email).order_by(Booking.submitted_at.desc())
    def owned_rewards(account):
        from rewards import fetch_one, row_to_dict
        records = []
        for owner in Owner.query.filter_by(client_id=account.id).all():
            row = fetch_one('SELECT * FROM referrals WHERE code=:code', {'code': owner.code})
            if row:
                record = row_to_dict(row)
                record['used'] = Booking.query.filter_by(promo_code=owner.code).first() is not None
                records.append(record)
        return records
    @portal.context_processor
    def context():
        return dict(client_account=current_account(), client_csrf=csrf(),client_local_preview=local_preview_enabled())

    @portal.post('/local-preview')
    def local_preview():
        if not local_preview_enabled():abort(404)
        check_csrf()
        account=Account.query.filter_by(email='portal-preview@example.invalid').first()
        if account is None:
            account=Account(email='portal-preview@example.invalid',first_name='Preview',last_name='Client')
            db.session.add(account);db.session.commit()
        session['client_id']=account.id
        session['client_signed_in']=datetime.now().timestamp()
        session['client_remember']=False
        session.permanent=False
        flash('Local preview account: no email verification required.','success')
        return redirect(url_for('client.dashboard'))

    @app.context_processor
    def client_session_context():
        account = current_account() if not request.path.startswith('/admin') else None
        return dict(client_session_expires=(session.get('client_signed_in', 0) + client_session_seconds()) if account and not getattr(g, 'private_booking', None) else None)

    @app.context_processor
    def reward_link_context():
        if request.endpoint != 'rewards.dashboard':
            return {}
        accounts = Account.query.order_by(Account.email).all()
        by_id = {account.id: account for account in accounts}
        return dict(reward_clients=accounts, reward_owners={owner.code: by_id.get(owner.client_id)
                    for owner in Owner.query.all()}, client_csrf=csrf())

    def issue_code(email, first, last, signup):
        now = datetime.now()
        ip = digest(request.remote_addr or 'unknown')
        recent = Code.query.filter(Code.email == email, Code.created_at > now-timedelta(seconds=60)).first()
        email_count = Code.query.filter(Code.email == email, Code.created_at > now-timedelta(minutes=15)).count()
        ip_count = Code.query.filter(Code.ip_hash == ip, Code.created_at > now-timedelta(hours=1)).count()
        if recent or email_count >= 3 or ip_count >= (200 if session.get('kiosk_id') else 20):
            raise ValueError('Please wait before requesting another code. Check your inbox and spam folder.')
        account = Account.query.filter_by(email=email).first()
        # Keep the same response for unknown sign-in addresses.
        raw_code = f'{secrets.randbelow(1000000):06d}'
        challenge_id = secrets.token_hex(24)
        Code.query.filter_by(email=email, consumed=False).update({'consumed': True})
        challenge = Code(id=challenge_id, email=email, first_name=first if signup else '',
            last_name=last if signup else '', mode='signup' if signup else 'login',
            code_hash=digest(challenge_id + ':' + raw_code), ip_hash=ip,
            created_at=now, expires_at=now+timedelta(minutes=10), consumed=not (signup or account))
        db.session.add(challenge)
        db.session.commit()
        session['client_challenge'] = challenge_id
        if signup or account:
            if not send_security_email(email, 'Your CL Paints verification code',
                f'Your verification code is {raw_code}.\n\nIt expires in 10 minutes and can only be used once.\nIf you did not request this, ignore this email.'):
                challenge.consumed = True
                db.session.commit()
                raise ValueError('We could not send your code. Please try again later or contact us.')

    @portal.route('/login', methods=['GET', 'POST'])
    @portal.route('/signup', methods=['GET', 'POST'], endpoint='signup')
    def login():
        signup = request.path.endswith('/signup')
        if current_account():
            if destination := passkey_signin_confirmation():
                return redirect(destination)
            return redirect(url_for('client.dashboard'))
        error = 'Your sign-in has expired. Enter your email to sign in again.' if request.args.get('expired') == '1' else None
        if request.method == 'POST':
            check_csrf()
            try:
                email = validate_email(request.form.get('email', '').strip(), check_deliverability=False).normalized.casefold()
                first = request.form.get('first_name', '').strip()
                last = request.form.get('last_name', '').strip()
                if signup and (not first or not last or len(first) > 100 or len(last) > 100):
                    raise ValueError('Enter your first name and surname (up to 100 characters each).')
                issue_code(email, first, last, signup)
                session['client_pending_remember'] = request.form.get('stay_signed_in') == 'yes'
                return redirect(url_for('client.verify'))
            except (EmailNotValidError, ValueError) as problem:
                error = str(problem)
            except SQLAlchemyError:
                db.session.rollback()
                error = 'We could not request a code. Please try again.'
        return render_template('client/login.html', signup=signup, error=error)

    @portal.route('/verify', methods=['GET', 'POST'])
    def verify():
        challenge = db.session.get(Code, session.get('client_challenge', ''))
        if challenge is None:
            return redirect(url_for('client.login'))
        error = None
        if request.method == 'POST':
            check_csrf()
            raw = request.form.get('code', '').strip()
            now = datetime.now()
            try:
                if challenge.consumed or challenge.expires_at <= now or challenge.attempts >= 5:
                    raise ValueError('This code has expired or is unavailable. Request a new code.')
                # Reserve one attempt atomically, even across simultaneous requests.
                changed = Code.query.filter(Code.id == challenge.id, Code.consumed.is_(False),
                    Code.expires_at > now, Code.attempts < 5).update({'attempts': Code.attempts + 1}, synchronize_session=False)
                if not changed:
                    raise ValueError('This code is unavailable. Request a new code.')
                if not hmac.compare_digest(challenge.code_hash, digest(challenge.id + ':' + raw)):
                    db.session.commit()
                    raise ValueError('The verification code is incorrect.')
                consumed = Code.query.filter(Code.id == challenge.id, Code.consumed.is_(False)).update({'consumed': True}, synchronize_session=False)
                if not consumed:
                    raise ValueError('This code has already been used.')
                account = Account.query.filter_by(email=challenge.email).first()
                if account is None:
                    if challenge.mode != 'signup':
                        raise ValueError('Create an account before signing in.')
                    account = Account(email=challenge.email, first_name=challenge.first_name, last_name=challenge.last_name)
                    db.session.add(account)
                    db.session.flush()
                db.session.add(LoginEvent(client_id=account.id, signed_in_at=datetime.utcnow(),
                    method='signup' if challenge.mode == 'signup' else 'email_code',
                    remembered=session.get('client_pending_remember', False) is True))
                db.session.commit()
                session.pop('client_challenge', None)
                session['client_id'] = account.id
                session['client_signed_in'] = now.timestamp()
                session['client_remember'] = session.pop('client_pending_remember', False) is True
                session.permanent = session['client_remember']
                session['client_csrf'] = secrets.token_urlsafe(32)
                flash('You’re signed in. Welcome to your colourful corner of CL Paints!', 'client_login_success')
                photo_id = session.pop('client_pending_participant_photo', None)
                scan_token = session.pop('loyalty_scan_token', None)
                if scan_token:
                    return redirect(url_for('loyalty.scan', token=scan_token))
                native_form_id = session.pop('native_return_form', None)
                if native_form_id:
                    return redirect(url_for('native_form_open', form_id=native_form_id))
                if type(photo_id) is int and photo_id > 0:
                    return redirect(url_for('client_photos', participant_photo=photo_id))
                return redirect(url_for('client.account' if not account.phone or not account.address else 'client.dashboard'))
            except ValueError as problem:
                db.session.rollback()
                error = str(problem)
            except SQLAlchemyError:
                db.session.rollback()
                error = 'We could not complete verification. Please request a new code.'
        return render_template('client/verify.html', error=error, signup=challenge.mode == 'signup',
            resend_seconds=resend_wait(challenge.email))

    def resend_wait(email):
        now = datetime.now()
        recent = Code.query.filter_by(email=email).order_by(Code.created_at.desc()).all()
        deadlines = [recent[0].created_at + timedelta(seconds=60)] if recent else []
        email_window = [code for code in recent if code.created_at > now - timedelta(minutes=15)]
        if len(email_window) >= 3:
            deadlines.append(email_window[2].created_at + timedelta(minutes=15))
        ip = digest(request.remote_addr or 'unknown')
        ip_window = Code.query.filter(Code.ip_hash == ip, Code.created_at > now - timedelta(hours=1)).order_by(Code.created_at.desc()).all()
        ip_limit = 200 if session.get('kiosk_id') else 20
        if len(ip_window) >= ip_limit:
            deadlines.append(ip_window[ip_limit-1].created_at + timedelta(hours=1))
        import math
        return max(0, math.ceil((max(deadlines) - now).total_seconds())) if deadlines else 0

    @portal.post('/resend-code')
    def resend_code():
        check_csrf()
        if current_account():
            return redirect(url_for('client.dashboard'))
        challenge = db.session.get(Code, session.get('client_challenge', ''))
        if challenge is None:
            return redirect(url_for('client.login'))
        try:
            issue_code(challenge.email, challenge.first_name, challenge.last_name, challenge.mode == 'signup')
            flash('If your email is eligible, a new code has been sent. Use the latest email.', 'success')
        except ValueError as problem:
            flash(str(problem), 'error')
        except SQLAlchemyError:
            db.session.rollback()
            flash('We could not request a code. Please try again.', 'error')
        return redirect(url_for('client.verify'))

    @portal.post('/logout')
    def logout():
        check_csrf()
        for key in ['client_id', 'client_signed_in', 'client_challenge', 'client_csrf', 'client_remember',
                    'client_pending_remember', 'client_pending_participant_photo']:
            session.pop(key, None)
        return redirect(url_for('client.login'))

    @portal.get('/')
    @client_required
    def dashboard(account):
        bookings = owned_bookings(account).all()
        upcoming = []
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo('Europe/London')).date()
        for booking in bookings:
            if booking.status == 'Accepted':
                for event in schedule_events(booking):
                    try:
                        event_date = datetime.strptime(event.get('date', ''), '%Y-%m-%d').date()
                    except (ValueError, TypeError):
                        continue
                    if event_date >= today:
                        upcoming.append(dict(booking=booking, event=event, days_until=(event_date - today).days))
        upcoming.sort(key=lambda item: (item['event']['date'], item['event'].get('start_time', '')))
        return render_template('client/dashboard.html', bookings=bookings[:3], upcoming=upcoming[:3],
                               pending=sum(b.status == 'Under Review' for b in bookings),
                               awaiting_payment=sum(b.status == 'Awaiting Payment' for b in bookings), rewards=owned_rewards(account))

    @portal.get('/face-paint-studio')
    def studio():
        return redirect(url_for('website_studio'))

    @portal.get('/bookings')
    @client_required
    def bookings(account):
        return render_template('client/bookings.html', bookings=owned_bookings(account).all())

    @portal.get('/bookings/<int:booking_id>')
    @client_required
    def booking_detail(account, booking_id):
        booking = owned_bookings(account).filter(Booking.id == booking_id).first_or_404()
        return render_template('client/booking_detail.html', booking=booking, events=schedule_events(booking),
                               proof_ids=app.extensions['payment_proof_ids'](booking.id),
                               event_pack=app.extensions['published_booking_pack'](booking.id))

    @portal.get('/bookings/<int:booking_id>/payments/<int:entry_id>/receipt')
    @client_required
    def payment_receipt(account, booking_id, entry_id):
        booking = owned_bookings(account).filter(Booking.id == booking_id).first_or_404()
        return app.extensions['download_payment_proof'](booking.id, entry_id)

    @portal.get('/rewards')
    @client_required
    def rewards(account):
        return render_template('client/rewards.html', rewards=owned_rewards(account),
                               booking_reward_history=app.extensions['booking_reward_history'](account))

    @portal.route('/account', methods=['GET', 'POST'])
    @client_required
    def account(account):
        error = None
        if request.method == 'POST':
            check_csrf()
            ClientBillingAddress = app.extensions['client_billing_address_model']
            from client_addresses import LEGACY_PROFILE_FIELDS, read_address, format_address, profile_details
            values = {key: request.form.get(key, '').strip() for key in ['first_name', 'last_name', 'phone']}
            try:
                address_details = read_address(request.form)
                if 'client_type' in request.form:
                    address_details.update(profile_details(request.form))
            except ValueError as problem:
                error = str(problem)
            if not all(values.values()) or any(len(values[key]) > limit for key, limit in [('first_name', 100), ('last_name', 100), ('phone', 50)]):
                error = 'Complete your name, phone and address using the stated field limits.'
            if error is None:
                for key, value in values.items():
                    setattr(account, key, value)
                billing = db.session.get(ClientBillingAddress, account.id)
                if not billing:
                    billing = ClientBillingAddress(client_id=account.id)
                    db.session.add(billing)
                else:
                    for key in (*LEGACY_PROFILE_FIELDS, 'business_name'):
                        if key in billing.details:
                            address_details.setdefault(key, billing.details[key])
                billing.details = address_details
                account.address = format_address(address_details)
                db.session.commit()
                flash('Your account details are saved.', 'success')
                return redirect(url_for('client.dashboard'))
        ClientBillingAddress = app.extensions['client_billing_address_model']
        billing = db.session.get(ClientBillingAddress, account.id)
        form_data = request.form if request.method == 'POST' else (billing.details if billing else {})
        return render_template('client/account.html', error=error, form_data=form_data,
            legacy_address=account.address if not billing else '', google_maps_api_key=os.getenv('GOOGLE_MAPS_API_KEY', ''))

    @portal.route('/contact', methods=['GET', 'POST'])
    @client_required
    def contact(account):
        error = None
        if request.method == 'POST':
            check_csrf()
            subject = request.form.get('subject', '').strip()
            message = request.form.get('message', '').strip()
            if not subject or len(subject) > 150 or not message or len(message) > 3000:
                error = 'Enter a subject (up to 150 characters) and a message (up to 3,000 characters).'
            elif Enquiry.query.filter(Enquiry.client_id == account.id, Enquiry.created_at > datetime.now()-timedelta(minutes=1)).first():
                error = 'Please wait a minute before sending another message.'
            else:
                enquiry = Enquiry(client_id=account.id, subject=subject, message=message)
                db.session.add(enquiry)
                db.session.flush()
                stage_email = app.extensions.get('stage_custom_email_rules')
                if stage_email:
                    stage_email('portal', enquiry.id)
                db.session.commit()
                notification = (
                    f'New client enquiry #{enquiry.id}\n\n'
                    f'From: {account.first_name} {account.last_name}\n'
                    f'Email: {account.email}\nPhone: {account.phone or "Not provided"}\n'
                    f'Subject: {subject}\n\n{message}\n\n'
                    f'Review in the admin app: {url_for("admin_clients", _external=True)}#enquiry-{enquiry.id}\n'
                    f'Reply to the client at {account.email}.'
                )
                try:
                    notified = send_email(settings()['contact_email'], f'CL Paints: new enquiry #{enquiry.id}', notification)
                except Exception:
                    notified = False
                    app.logger.exception('Client enquiry notification failed')
                if not notified:
                    app.logger.warning('Enquiry %s saved, but its email notification could not be sent.', enquiry.id)
                app.extensions['send_enquiry_auto_reply']('portal', enquiry, account)
                flash('Your message has been saved for CL Paints to review.', 'success')
                return redirect(url_for('client.contact'))
        return render_template('client/contact.html', error=error)

    @app.route('/admin/clients', methods=['GET', 'POST'])
    @admin_required
    def admin_clients():
        from rewards import fetch_one
        if request.method == 'POST':
            check_csrf()
            account = db.session.get(Account, request.form.get('client_id', type=int))
            code = request.form.get('code', '').strip()
            if account is None or not fetch_one('SELECT code FROM referrals WHERE code=:code', {'code': code}):
                flash('Choose an existing client and referral code.', 'error')
            else:
                owner = db.session.get(Owner, code)
                if owner and owner.client_id != account.id:
                    flash('This code is already linked to another client.', 'error')
                else:
                    if owner is None:
                        db.session.add(Owner(code=code, client_id=account.id))
                        try:
                            db.session.commit()
                        except IntegrityError:
                            db.session.rollback()
                            flash('This code was linked by another request. Refresh and check its owner.', 'error')
                            return redirect(url_for('rewards.dashboard' if request.form.get('return_to') == 'rewards' else 'admin_clients'))
                        app.extensions['client_reward_code_notice'](code, f'Referral code {code} has been linked to your verified account. Open Rewards to see its details.')
                    flash('Referral code linked to the verified client account.', 'success')
            return redirect(url_for('rewards.dashboard' if request.form.get('return_to') == 'rewards' else 'admin_clients'))
        clients = Account.query.order_by(Account.first_name, Account.last_name).all()
        query = request.args.get('q','').strip()
        if len(query)>100: abort(400)
        account_query = Account.query
        account_filter = request.args.get('status', 'all')
        if account_filter not in ('all', 'booked', 'unbooked', 'confirmed'):
            abort(400)
        matching_bookings = Booking.query.filter(db.func.lower(db.func.trim(Booking.email)) == db.func.lower(db.func.trim(Account.email)))
        if account_filter == 'booked':
            account_query = account_query.filter(matching_bookings.exists())
        elif account_filter == 'unbooked':
            account_query = account_query.filter(~matching_bookings.exists())
        elif account_filter == 'confirmed':
            account_query = account_query.filter(matching_bookings.filter(Booking.status == 'Accepted').exists())
        if query:
            pattern='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
            expressions=[column.ilike(pattern,escape='\\') for column in
                         (Account.first_name+' '+Account.last_name,Account.email,Account.phone,Account.address)]
            match=re.fullmatch(r'(?:CL-A-)?(\d+)',query,re.I)
            if match and len(match[1])<=12: expressions.append(Account.id==int(match[1]))
            from sqlalchemy import or_
            account_query=account_query.filter(or_(*expressions))
        name_sort = request.args.get('sort', 'first_asc')
        sort_columns = {
            'first_asc': (Account.first_name, Account.last_name, False),
            'first_desc': (Account.first_name, Account.last_name, True),
            'surname_asc': (Account.last_name, Account.first_name, False),
            'surname_desc': (Account.last_name, Account.first_name, True),
        }
        if name_sort == 'newest':
            ordering = [Account.created_at.desc(), Account.id.desc()]
        else:
            if name_sort not in sort_columns:
                abort(400)
            primary, secondary, descending = sort_columns[name_sort]
            ordering = [db.func.lower(db.func.trim(column)) for column in (primary, secondary)]
            if descending:
                ordering = [column.desc() for column in ordering]
            ordering.append(Account.id)
        pagination=account_query.order_by(*ordering).paginate(page=max(1,request.args.get('page',1,type=int)),per_page=24,error_out=False)
        login_stats = {row.client_id: row for row in db.session.query(LoginEvent.client_id,
            db.func.count(LoginEvent.id).label('count'), db.func.max(LoginEvent.signed_in_at).label('latest')).filter(
                LoginEvent.client_id.in_([account.id for account in pagination.items])).group_by(LoginEvent.client_id).all()}
        response = app.make_response(render_template('admin_clients.html', clients=clients, client_rows=pagination.items,pagination=pagination,query=query,account_filter=account_filter,name_sort=name_sort,login_stats=login_stats,
                               enquiries=Enquiry.query.order_by(Enquiry.created_at.desc()).limit(5).all(),
                               accounts={a.id: a for a in clients}, owners=Owner.query.all(), client_csrf=csrf()))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    from studio_community import register as register_studio_community
    register_studio_community(app, portal, db, app.extensions['studio_community_models'], Account, client_required, check_csrf, admin_required)
    app.register_blueprint(portal)
    return current_account
