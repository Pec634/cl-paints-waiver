from decimal import Decimal, InvalidOperation
from flask import request, session, render_template, redirect, url_for, flash
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy.exc import SQLAlchemyError
import secrets
import json
from login_reviews import DEFAULT_REVIEWS, read_reviews, validate_reviews

DEFAULTS = dict(business_name='CL Paints', contact_email='info@clpaints.com', phone='',
                legal_company_name='CL Paints Limited',
                registered_office='Suite 53C, Abbey Road, London, NW10 7TR',
                website='https://my.clpaints.com/', hourly_rate='45.00', extra_time_rate='', minimum_hours='2',
                max_event_dates='10', free_miles='10', mile_rate='1.00', travel_cap='50.00',
                recovery_email='')
from client_notifications import EMAIL_DEFAULTS, validate_email_settings
from enquiry_automation import DEFAULTS as AUTO_REPLY_DEFAULTS
DEFAULTS.update(AUTO_REPLY_DEFAULTS)
DEFAULTS.update(EMAIL_DEFAULTS)
DEFAULTS['login_reviews'] = json.dumps(DEFAULT_REVIEWS, ensure_ascii=False)
DEFAULTS.update(website_giveaway_announcement='', admin_booking_email_enabled='yes')
DEFAULTS.update(calendar_buffer_minutes='60', reminder_days='2', public_app_url='https://my.clpaints.com')
DEFAULTS.update(event_reminder_enabled='yes', wedding_followup_enabled='yes')
DEFAULTS.update(facebook_url='https://www.facebook.com/profile.php?id=61578784131483&locale=en_GB',
                instagram_url='https://www.instagram.com/cl.paints_/',
                trustpilot_url='https://uk.trustpilot.com/review/clpaints.com')


def read_settings(db, Setting, recovery_default=''):
    values = dict(DEFAULTS, recovery_email=recovery_default)
    values.update({row.key: row.value for row in Setting.query.filter(Setting.key.in_(DEFAULTS)).all()})
    # Existing deployments may still hold the previous public website address.
    if values['website'].rstrip('/') in ('https://www.clpaints.com', 'https://clpaints.com'):
        values['website'] = DEFAULTS['website']
    if values['public_app_url'].rstrip('/') in ('https://cl-paints-waiver.onrender.com', 'https://www.clpaints.com', 'https://clpaints.com'):
        values['public_app_url'] = 'https://my.clpaints.com'
    return values


def register_settings(app, db, Setting, Credential, Reset, admin_required, fallback_password, recovery_default):
    def get_settings():
        return read_settings(db, Setting, recovery_default)

    @app.route('/admin/settings/qr-code', methods=['GET', 'POST'])
    @admin_required
    def settings_qr_code():
        from io import BytesIO
        from urllib.parse import urlsplit
        from flask import send_file
        import qrcode
        if request.method == 'POST' and (not session.get('settings_csrf') or not secrets.compare_digest(
                request.form.get('csrf_token', ''), session['settings_csrf'])):
            return 'Your session expired. Reload Settings and try again.', 400
        value = (request.form if request.method == 'POST' else request.args).get('url', '').strip()
        Code, _ = app.extensions['qr_models']
        tracked = None
        if request.method == 'GET' and request.args.get('code'):
            tracked = Code.query.filter_by(token=request.args['code']).first_or_404()
            value = tracked.destination
        try:
            parsed = urlsplit(value)
            if (not value or len(value.encode('utf-8')) > 2000
                    or parsed.scheme not in ('https', 'http') or not parsed.hostname
                    or parsed.username or parsed.password):
                raise ValueError()
            parsed.port
        except ValueError:
            return 'Enter a valid HTTP or HTTPS link of up to 2,000 bytes, without login details.', 400
        output = BytesIO()
        upload = request.files.get('image')
        logo = None
        if upload and upload.filename:
            from PIL import Image, ImageOps, UnidentifiedImageError
            import warnings
            raw = upload.stream.read(5 * 1024 * 1024 + 1)
            if len(raw) > 5 * 1024 * 1024:
                return 'Choose an image smaller than 5 MB.', 400
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter('error', Image.DecompressionBombWarning)
                    with Image.open(BytesIO(raw)) as source:
                        if source.format not in ('PNG', 'JPEG', 'WEBP') or source.width * source.height > 16000000:
                            return 'Choose a PNG, JPEG or WebP image up to 16 megapixels.', 400
                        logo = ImageOps.exif_transpose(source).convert('RGBA')
            except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning):
                return 'This image could not be read. Choose a PNG, JPEG or WebP image.', 400
        if request.method == 'POST' and request.form.get('track') == '1':
            name = request.form.get('name', '').strip()
            if not name or len(name) > 120:
                return 'Enter a QR code name of up to 120 characters.', 400
            tracked = Code.query.filter_by(name=name, destination=value).order_by(Code.id.asc()).first()
            if tracked is None:
                tracked = Code(name=name, destination=value, token=secrets.token_urlsafe(18))
                db.session.add(tracked)
            campaign = request.form.get('campaign', '').strip()
            if len(campaign) > 120:
                return 'Keep campaign labels under 121 characters.', 400
        encoded_value = value
        if tracked is not None:
            public_base = get_settings()['public_app_url'].rstrip('/')
            if not public_base:
                return 'Set your public app URL before creating tracked QR codes.', 400
            encoded_value = public_base + url_for('qr_redirect', token=tracked.token)
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H if logo else qrcode.constants.ERROR_CORRECT_M,
                           box_size=10, border=4)
        qr.add_data(encoded_value)
        try:
            qr.make(fit=True)
        except qrcode.exceptions.DataOverflowError:
            db.session.rollback()
            return 'This link is too long for a QR code with these options. Use a shorter link or enable tracking.', 400
        image = qr.make_image(fill_color='black', back_color='white').convert('RGB')
        if logo is not None:
            # Keep the overlay small and give transparent logos a white backing.
            size = int((image.width - 80) * 0.18)
            logo.thumbnail((size, size), Image.Resampling.LANCZOS)
            backing = Image.new('RGB', (size + 12, size + 12), 'white')
            backing.paste(logo, ((backing.width - logo.width) // 2, (backing.height - logo.height) // 2), logo)
            image.paste(backing, ((image.width - backing.width) // 2, (image.height - backing.height) // 2))
        image.save(output, format='PNG')
        if tracked is not None and request.method == 'POST':
            try:
                if request.form.get('track') == '1':
                    db.session.flush()
                    Meta = app.extensions['qr_metadata_model']
                    meta = db.session.get(Meta, tracked.id)
                    if meta is None:
                        meta = Meta(code_id=tracked.id)
                        db.session.add(meta)
                    meta.campaign = campaign
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                return 'The tracked QR code could not be saved. Please try again.', 503
        output.seek(0)
        response = send_file(output, mimetype='image/png', download_name='cl-paints-qr-code.png',
                             as_attachment=request.args.get('download') == '1')
        response.headers['Cache-Control'] = 'no-store'
        return response
    @app.context_processor
    def settings_context():
        settings = get_settings()
        return {'business_settings': settings, 'login_reviews': read_reviews(settings['login_reviews'])}

    @app.route('/admin/settings', methods=['GET', 'POST'])
    @admin_required
    def admin_settings():
        token = session.setdefault('settings_csrf', secrets.token_urlsafe(32))
        email_sections = {'notifications', 'email_bookings', 'email_booking_added', 'email_rewards', 'email_portal_enquiry', 'email_website_enquiry', 'email_design'}
        active_tab = 'email' if request.endpoint == 'communications_templates' or request.args.get('tab') == 'email' or request.form.get('section') in email_sections else 'general'
        if request.method == 'POST':
            if not secrets.compare_digest(request.form.get('csrf_token', ''), token):
                return 'Your session expired. Reload Settings and try again.', 400
            try:
                section = request.form.get('section')
                values = {}
                if section == 'business':
                    for key in ['business_name', 'contact_email', 'phone', 'website']:
                        values[key] = request.form.get(key, '').strip()
                        if len(values[key]) > 255:
                            raise ValueError('Keep business details under 256 characters.')
                    if not values['business_name']:
                        raise ValueError('Enter a business name.')
                    from email_validator import validate_email
                    values['contact_email'] = validate_email(values['contact_email'], check_deliverability=False).normalized
                    if values['website'] and not values['website'].startswith(('https://', 'http://')):
                        raise ValueError('The website must begin with https:// or http://.')
                elif section == 'admin_booking_email':
                    values['admin_booking_email_enabled'] = 'yes' if request.form.get('enabled') == 'yes' else 'no'
                elif section == 'enquiry_automation':
                    from enquiry_automation import validate_settings
                    values = validate_settings(request.form)
                elif section == 'website_giveaway':
                    announcement = request.form.get('website_giveaway_announcement', '').strip()
                    if len(announcement) > 2000:
                        raise ValueError('Keep giveaway announcements under 2001 characters.')
                    values['website_giveaway_announcement'] = announcement
                elif section == 'login_reviews':
                    values['login_reviews'] = validate_reviews(request.form)
                elif section == 'social':
                    from urllib.parse import urlsplit
                    for key, domain in [('facebook_url','facebook.com'),('instagram_url','instagram.com'),('trustpilot_url','trustpilot.com')]:
                        value = request.form.get(key, '').strip()
                        parsed = urlsplit(value)
                        host = (parsed.hostname or '').lower()
                        if value and (len(value) > 1000 or parsed.scheme != 'https' or parsed.username or parsed.password
                                      or parsed.port not in (None,443) or not (host == domain or host.endswith('.'+domain))):
                            raise ValueError(f'Use an HTTPS link on {domain}, or leave it blank to hide it.')
                        values[key] = value
                elif section in email_sections:
                    groups = {
                        'email_booking_added': ['notification_booking_added_subject', 'notification_booking_added_body'],
                        'email_bookings': ['notification_booking_subject', 'notification_booking_body'],
                        'email_rewards': ['notification_reward_subject', 'notification_reward_body'],
                        'email_portal_enquiry': ['notification_portal_enquiry_subject', 'notification_portal_enquiry_body'],
                        'email_website_enquiry': ['notification_website_enquiry_subject', 'notification_website_enquiry_body'],
                        'email_design': ['notification_heading', 'notification_footer', 'notification_colour', 'notification_layout'],
                    }
                    keys = groups.get(section, EMAIL_DEFAULTS)
                    values = {key: request.form.get(key, '').strip() for key in keys}
                    validate_email_settings(values)
                elif section == 'operations':
                    for key, maximum in [('calendar_buffer_minutes', 240), ('reminder_days', 14)]:
                        raw = request.form.get(key, '')
                        if not raw.isdigit() or not 0 <= int(raw) <= maximum:
                            raise ValueError(f'Enter a whole number from 0 to {maximum} for {key.replace("_", " ")}.')
                        values[key] = raw
                    public_url = request.form.get('public_app_url','').strip().rstrip('/')
                    from urllib.parse import urlsplit
                    parsed = urlsplit(public_url)
                    if public_url and (parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path):
                        raise ValueError('Public app URL must be an HTTPS address with no path, credentials or query.')
                    values['public_app_url'] = public_url
                elif section in {'booking', 'travel'}:
                    if section == 'booking' and 'extra_time_rate' in request.form:
                        extra_rate = request.form['extra_time_rate'].strip()
                        if extra_rate:
                            rate = Decimal(extra_rate)
                            if not rate.is_finite() or not Decimal('1.00') <= rate <= Decimal('2500.00') or rate != rate.quantize(Decimal('.01')):
                                raise ValueError('Enter an extra-time rate from £1.00 to £2,500.00 per 15 minutes, or leave it blank.')
                        values['extra_time_rate'] = extra_rate
                    limits = {'hourly_rate': ('0.01', '10000'), 'minimum_hours': ('0.5', '24'),
                              'max_event_dates': ('1', '10')} if section == 'booking' else {
                                  'free_miles': ('0', '10000'), 'mile_rate': ('0', '1000'), 'travel_cap': ('0', '10000')}
                    for key, (minimum, maximum) in limits.items():
                        number = Decimal(request.form.get(key, ''))
                        if not number.is_finite() or not Decimal(minimum) <= number <= Decimal(maximum):
                            raise ValueError(f'Enter {key.replace("_", " ")} between {minimum} and {maximum}.')
                        if key == 'max_event_dates' and number != number.to_integral_value():
                            raise ValueError('Maximum event dates must be a whole number.')
                        if number != number.quantize(Decimal('0.01')):
                            raise ValueError('Use no more than two decimal places.')
                        values[key] = str(number)
                elif section == 'account':
                    credential = Credential.query.order_by(Credential.id.asc()).first()
                    current = request.form.get('current_password', '')
                    valid = check_password_hash(credential.password_hash, current) if credential else bool(fallback_password) and secrets.compare_digest(current, fallback_password)
                    if not valid:
                        raise ValueError('Your current password is incorrect.')
                    recovery = request.form.get('recovery_email', '').strip()
                    if recovery:
                        from email_validator import validate_email
                        recovery = validate_email(recovery, check_deliverability=False).normalized
                    values['recovery_email'] = recovery
                    password = request.form.get('new_password', '')
                    if password:
                        if len(password) < 12 or len(password) > 128:
                            raise ValueError('Use a new password between 12 and 128 characters.')
                        if password != request.form.get('confirm_password', ''):
                            raise ValueError('The new passwords do not match.')
                        if credential is None:
                            credential = Credential(password_hash=generate_password_hash(password))
                            db.session.add(credential)
                        else:
                            credential.password_hash = generate_password_hash(password)
                    # Existing reset links must not survive account changes.
                    Reset.query.delete()
                else:
                    raise ValueError('Choose a valid settings section.')
                for key, value in values.items():
                    row = db.session.get(Setting, key)
                    if row is None:
                        db.session.add(Setting(key=key, value=value))
                    else:
                        row.value = value
                db.session.commit()
                flash('Settings saved.', 'success')
                return redirect(url_for('communications_configuration') if request.form.get('return_to') == 'communications' else url_for('communications_templates') if active_tab == 'email' else url_for('admin_settings', section={'login_reviews':'login-reviews'}.get(section, section)))
            except (ValueError, InvalidOperation) as error:
                db.session.rollback()
                flash(str(error) if not isinstance(error, InvalidOperation) else 'Enter valid numbers for all fields.', 'error')
            except SQLAlchemyError:
                db.session.rollback()
                flash('Settings could not be saved. Please try again.', 'error')
        return render_template('admin_settings.html', settings=get_settings(), csrf_token=token, active_tab=active_tab)
    return get_settings
