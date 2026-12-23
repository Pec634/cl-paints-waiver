"""Native giveaway, private consent uploads, and seasonal booking definitions."""
from datetime import datetime
from io import BytesIO
import json
import secrets
import hashlib
from zoneinfo import ZoneInfo
from email_validator import EmailNotValidError, validate_email
from flask import abort, flash, make_response, redirect, render_template, request, session, url_for, send_file, jsonify
from itsdangerous import Signer
from sqlalchemy.exc import IntegrityError
from native_form_fields import parse_fields, field_answers
from native_form_records import define_models as define_record_models, register as register_records, validate_settings, confirmation, read_form_files, upload_names, STATUSES
from native_form_features import signature_path, accessibility_issues


def define_models(db):
    define_record_models(db)
    from form_workflows import define_models as define_workflow_models
    define_workflow_models(db)
    class NativeFormImage(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        content=db.Column(db.LargeBinary,nullable=False)
        mime=db.Column(db.String(50),nullable=False)
    db._native_form_image=NativeFormImage
    class BookingDesignMedia(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        booking_id=db.Column(db.Integer,db.ForeignKey('booking.id'),nullable=False,index=True)
        content=db.Column(db.LargeBinary,nullable=False)
        mime=db.Column(db.String(50),nullable=False)
        filename=db.Column(db.String(150),nullable=False)
    db._native_booking_media=BookingDesignMedia
    class NativeForm(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        kind=db.Column(db.String(20),nullable=False)
        title=db.Column(db.String(150),nullable=False)
        description=db.Column(db.Text,nullable=False,default='')
        terms=db.Column(db.Text,nullable=False,default='')
        fields_json=db.Column(db.Text,nullable=False,default='[]')
        enabled=db.Column(db.Boolean,nullable=False,default=False)
        starts_at=db.Column(db.DateTime)
        ends_at=db.Column(db.DateTime)
    class NativeSubmission(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        form_id=db.Column(db.Integer,db.ForeignKey('native_form.id'),nullable=False,index=True)
        client_id=db.Column(db.Integer,db.ForeignKey('client_account.id'),nullable=False)
        token=db.Column(db.String(64),nullable=False,unique=True)
        giveaway_key=db.Column(db.String(100),unique=True)
        email=db.Column(db.String(255),nullable=False)
        name=db.Column(db.String(255),nullable=False)
        answers_json=db.Column(db.Text,nullable=False)
        terms_snapshot=db.Column(db.Text,nullable=False)
        title_snapshot=db.Column(db.String(150),nullable=False)
        created_at=db.Column(db.DateTime,nullable=False,default=datetime.utcnow)
        email_sent=db.Column(db.Boolean,nullable=False,default=False)
    class ConsentMedia(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        submission_id=db.Column(db.Integer,db.ForeignKey('native_submission.id'),nullable=False,index=True)
        content=db.Column(db.LargeBinary,nullable=False)
        mime=db.Column(db.String(50),nullable=False)
        filename=db.Column(db.String(150),nullable=False)
    from giveaway_draw import define_model
    db._giveaway_draw = define_model(db)
    from giveaway_import import define_model as define_import_model
    define_import_model(db)
    from giveaway_removal import define_model as define_removal_model
    define_removal_model(db)
    return NativeForm,NativeSubmission,ConsentMedia


def available(form, now=None):
    now=now or datetime.utcnow()
    return form and form.enabled and (not form.starts_at or form.starts_at<=now) and (not form.ends_at or now<form.ends_at)


def answers(form, submitted, uploads=None):
    return field_answers(form, submitted, uploads)


def photo_participants(form_values):
    try:
        people = json.loads(form_values.get('participants') or '[]')
    except ValueError:
        return []
    if not isinstance(people, list):
        return []
    return [
        dict(name=person['name'][:150] if isinstance(person.get('name'), str) else '',
             description=person['description'][:300] if isinstance(person.get('description'), str) else '',
             consent=person.get('consent') is True)
        for person in people[:20] if isinstance(person, dict)
    ]


def register(app,db,models,Account,Booking,current_client,admin_required,send_email,Waiver):
    Form,Submission,Media=models
    from native_form_presets import PRESETS
    if app.config.get('MAX_CONTENT_LENGTH') is None:app.config['MAX_CONTENT_LENGTH']=100_000_000
    app.extensions['native_form_models']=models
    app.extensions['native_booking_media']=db._native_booking_media
    @app.context_processor
    def native_context():
        forms = [form for form in Form.query.order_by(Form.id.desc()).all() if available(form)]
        context = dict(native_forms=forms,native_form_fields=lambda f: json.loads(f.fields_json),native_signature_path=signature_path,
            native_form_settings=lambda f: records['settings'](f),native_booking_details=lambda booking: records['booking_details'](booking))
        if request.endpoint in ('pos_home', 'pos_waiver_search'):
            context['pos_giveaway_available'] = any(pos_giveaway_open(form) and not workflows['full'](form) for form in forms)
        return context

    def csrf():return session.setdefault('client_csrf',secrets.token_urlsafe(32))
    def check():
        if not secrets.compare_digest(csrf(),request.form.get('csrf_token','')):abort(400)
    from giveaway_draw import register as register_giveaway_draw
    register_giveaway_draw(app, db, Form, Submission, Account, admin_required, check, current_client)
    from giveaway_import import register as register_giveaway_import
    register_giveaway_import(app, db, Form, Submission, Account, admin_required, check, csrf, send_email)
    from giveaway_removal import register as register_removal
    register_removal(app, db, Form, Submission, Account, admin_required, check, csrf)
    records=register_records(app,db,models,Account,Booking,current_client,admin_required,available,csrf,check)
    from form_workflows import register as register_workflows
    workflows=register_workflows(app,db,models,Booking,current_client,admin_required,available,records,csrf,check)
    def revision(form):return hashlib.sha256(json.dumps(records['snapshot'](form),sort_keys=True).encode()).hexdigest()

    def read_submission(form, prefilled=None):
        field_uploads = read_form_files(form, request.files)
        submitted = request.form.copy() if prefilled else request.form
        for index, value in (prefilled or {}).items():
            submitted[f'custom_{index}'] = value
        data = answers(form, submitted, upload_names(field_uploads))
        if request.form.get('agree') != 'yes':
            raise ValueError('Confirm that you accept the displayed rules or permissions.')
        return data, field_uploads

    def send_confirmation(form, item, first_name, *, guest_giveaway=False):
        reference = db.session.get(Account, item.client_id).account_number if guest_giveaway else f'F-{item.id}'
        messages = confirmation(records['settings'](form), first_name, form.title, reference)
        body = messages.get('email_body') or (
            f'Hello {first_name},\n\nWe received your submission for {form.title}. '
            f'{"Client number" if guest_giveaway else "Reference"}: {reference}.\n\n'
            'This is not a booking confirmation or notification of a giveaway win.\n\nCL Paints'
        )
        if guest_giveaway:
            if messages.get('email_body') and reference not in body:
                body += f'\n\nYour CL Paints client number is {reference}.'
            body += ('\n\nIf you want to use the client portal later, '
                     'sign in with the email address you entered and use the verification code sent to your inbox. '
                     'You keep the same client number.')
        item.email_sent = send_email(item.email, messages.get('email_subject') or f'CL Paints: {form.title} received',
            body)

    def pos_giveaway_open(form):
        return form.kind == 'giveaway' and available(form) and db.session.get(db._giveaway_draw, form.id) is None

    @app.route('/admin/pos/giveaway', methods=['GET', 'POST'])
    @app.extensions['pos_access'].required
    def pos_waiver_giveaway():
        submitting = request.method == 'POST'
        if submitting:
            if request.content_length and request.content_length > 32_000_000:
                abort(413)
            check()
        waiver = Waiver.query.filter_by(id=request.args.get('waiver_id', type=int), is_archived=False).filter(
            Waiver.status != 'Superseded').first_or_404()
        owner = db.session.get(Account, waiver.responsible_account_id) if waiver.responsible_account_id else None
        adult = dict(first_name=waiver.responsible_first_name.strip(), last_name=waiver.responsible_last_name.strip(),
                     email=(owner.email if owner else waiver.responsible_email).strip())
        if owner:
            first_name, last_name = (owner.first_name or '').strip(), (owner.last_name or '').strip()
            if first_name and last_name:
                adult.update(first_name=first_name, last_name=last_name)
        form = None
        giveaways = []
        signer = Signer(app.secret_key, salt='pos-waiver-giveaway')

        def name_answers(fields):
            full_name = f"{adult['first_name']} {adult['last_name']}"
            names = {
                'first name': adult['first_name'], 'given name': adult['first_name'],
                'last name': adult['last_name'], 'surname': adult['last_name'],
                'family name': adult['last_name'], 'name': full_name, 'full name': full_name,
                'first and last name': full_name, 'first & last name': full_name,
            }
            prefilled = {}
            for index, field in enumerate(fields):
                label = ' '.join(field['label'].casefold().replace('’', "'").split()).rstrip(' :*?.')
                label = label.removeprefix('please ').removeprefix('enter ')
                for prefix in ('your ', "entrant's ", 'entrant ', "responsible adult's ", 'responsible adult '):
                    if label.startswith(prefix):
                        label = label.removeprefix(prefix)
                        break
                if field['type'] == 'text' and label in names:
                    prefilled[index] = names[label]
            return prefilled

        def entry_token():
            details = json.dumps([csrf(), waiver.id, form.id, revision(form), adult], sort_keys=True)
            return signer.get_signature(details.encode())

        def page(error=None, result=None, entry_id=None, status=200):
            fields = json.loads(form.fields_json) if form else []
            return render_template('pos_waiver_giveaway.html', waiver=waiver, adult=adult, giveaways=giveaways, form=form,
                fields=fields, prefilled_native_fields=name_answers(fields), csrf=csrf(), entry_token=entry_token().decode() if form else '',
                embedded=request.args.get('embedded') == '1', error=error, result=result, entry_id=entry_id), status

        try:
            adult['email'] = validate_email(adult['email'], check_deliverability=False).normalized.casefold()
        except EmailNotValidError:
            return page('The responsible adult needs a valid email address to enter this giveaway.', status=422)
        if not adult['first_name'] or not adult['last_name']:
            return page('The waiver needs the responsible adult’s first and last name.', status=422)

        candidates = Form.query.filter_by(kind='giveaway', enabled=True).order_by(Form.id.desc()).all()
        giveaways = [choice for choice in candidates if pos_giveaway_open(choice) and not workflows['full'](choice)]
        form_id = request.args.get('form_id', type=int)
        if 'form_id' in request.args:
            form = Form.query.filter_by(id=form_id, kind='giveaway').first_or_404()
        else:
            if len(giveaways) != 1:
                if submitting:
                    abort(400)
                return page()
            form = giveaways[0]

        def lookup_owner():
            return owner or Account.query.filter(db.func.lower(db.func.trim(Account.email)) == adult['email']).first()

        def already_entered(account):
            return account is not None and Submission.query.filter_by(form_id=form.id, client_id=account.id).first() is not None

        if not pos_giveaway_open(form):
            form = None
            return page('This giveaway is no longer open for entries.', status=409)
        account = lookup_owner()
        if already_entered(account):
            return page(result='duplicate')
        if not submitting:
            if workflows['full'](form):
                form = None
                return page('This giveaway has reached its entry limit.', status=409)
            return page()

        submitted_token = request.form.get('entry_token', '').encode()
        if not submitted_token:
            abort(400)
        try:
            if not secrets.compare_digest(entry_token(), submitted_token):
                raise ValueError('The giveaway or waiver details changed. Review the details and confirm again.')
            data, field_uploads = read_submission(form, name_answers(json.loads(form.fields_json)))
            if not account:
                account = Account(**adult)
                db.session.add(account)
                db.session.flush()
            # Lock the same form row as the draw before rechecking entry eligibility.
            form = Form.query.filter_by(id=form.id).populate_existing().with_for_update().first_or_404()
            if already_entered(account):
                db.session.rollback()
                return page(result='duplicate')
            if not pos_giveaway_open(form) or workflows['full'](form):
                db.session.rollback()
                form = None
                return page('This giveaway is no longer accepting entries.', status=409)
            if not secrets.compare_digest(entry_token(), submitted_token):
                raise ValueError('The giveaway details changed. Review the rules and confirm again.')
            for label, value in (('Entry method', 'Point of sale'), ('Waiver reference', waiver.public_reference)):
                while label in data:
                    label = f'POS {label}'
                data[label] = value
            item = Submission(form_id=form.id, client_id=account.id, token=secrets.token_urlsafe(32),
                giveaway_key=f'{form.id}:{account.id}', email=adult['email'],
                name=f"{adult['first_name']} {adult['last_name']}", answers_json=json.dumps(data),
                terms_snapshot=form.terms, title_snapshot=form.title)
            db.session.add(item)
            db.session.flush()
            records['record_submission'](form, item, data, field_uploads)
            workflows['track'](form, completed=True, visitor_id=item.token)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if already_entered(lookup_owner()):
                return page(result='duplicate')
            return page('The entry could not be saved. Please try again.', status=409)
        except ValueError as error:
            db.session.rollback()
            return page(str(error), status=422)

        send_confirmation(form, item, adult['first_name'])
        db.session.commit()
        return page(result='entered', entry_id=item.id)

    def publish_checks(form):
        from form_publish_checks import checklist
        return checklist(form,records['settings'](form),lambda identity:db.session.get(db._native_form_image,identity) is not None)

    def publish_form(form):
        result = publish_checks(form)
        if not result['ready']:
            raise ValueError('Before publishing: ' + ' '.join(result['errors']))
        form.enabled = True

    @app.get('/admin/native-forms/<int:form_id>/checklist')
    @admin_required
    def native_form_checklist(form_id):
        response=jsonify(publish_checks(db.get_or_404(Form,form_id)));response.headers['Cache-Control']='no-store';return response

    @app.post('/admin/native-form-images')
    @admin_required
    def native_form_image_upload():
        check()
        upload=request.files.get('image')
        if not upload or not upload.filename:return jsonify(error='Choose a JPG, PNG or WebP image.'),400
        content=upload.stream.read(5_000_001)
        if not content or len(content)>5_000_000:return jsonify(error='Images must be no larger than 5 MB.'),400
        if content.startswith(b'\x89PNG\r\n\x1a\n'):mime='image/png'
        elif content.startswith(b'\xff\xd8\xff'):mime='image/jpeg'
        elif content[:4]==b'RIFF' and content[8:12]==b'WEBP':mime='image/webp'
        else:return jsonify(error='Use JPG, PNG or WebP images.'),400
        image=db._native_form_image(content=content,mime=mime)
        db.session.add(image);db.session.commit()
        return jsonify(url=url_for('native_form_image',image_id=image.id),mime=mime),201

    @app.get('/form-images/<int:image_id>')
    def native_form_image(image_id):
        image=db.get_or_404(db._native_form_image,image_id)
        source=url_for('native_form_image',image_id=image.id)
        from staff_permissions import admin_session
        admin=admin_session() and (session.get('pos_staff_id') or datetime.utcnow().timestamp()-session.get('admin_last_activity',0)<1800)
        if not admin:
            referenced=False
            for form in Form.query.filter_by(enabled=True).all():
                if not available(form):continue
                for field in json.loads(form.fields_json):
                    if field.get('src')==source or source in field.get('option_images',{}).values():referenced=True;break
                from form_workflows import catalog
                settings=records['settings'](form)
                if any(row.get('image')==source for key in ('packages','extras') for row in catalog(settings.get(key,''),key)):referenced=True
                if referenced:break
            if not referenced:abort(404)
        response=send_file(BytesIO(image.content),mimetype=image.mime)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        return response

    @app.route('/admin/native-forms',methods=['GET','POST'])
    @admin_required
    def native_forms_admin():
        submitted = None
        reopen_editor = request.args.get('reopen') == '1'
        if request.method=='POST':
            check()
            action = request.form.get('action')
            reopen_editor = reopen_editor or action == 'save_and_reopen'
            try:
                if action=='preset':
                    preset=PRESETS.get(request.form.get('preset'))
                    if not preset:raise ValueError('Choose a listed template.')
                    form=Form(kind=preset['kind'],title=preset['title'],description=preset['description'],terms=preset['terms'],fields_json=json.dumps(preset['fields']))
                    db.session.add(form)
                    if request.form.get('preset') == 'wedding_fair':
                        db.session.flush(); records['set_settings'](form, {'wedding_followup': '4h'})
                elif action=='duplicate':
                    source=db.get_or_404(Form,request.form.get('id',type=int))
                    form=Form(kind=source.kind,title=source.title[:143]+' (copy)',description=source.description,
                        terms=source.terms,fields_json=source.fields_json,enabled=False)
                    db.session.add(form)
                    db.session.flush();records['set_settings'](form,records['settings'](source))
                elif action == 'delete_draft':
                    if request.form.get('confirm_delete') != 'yes':
                        raise ValueError('Confirm that you want to delete this draft.')
                    form = Form.query.filter_by(id=request.form.get('id', type=int)).with_for_update().first_or_404()
                    if not delete_draft(form):
                        raise ValueError('Only unpublished drafts without publication or response history can be deleted.')
                    try:
                        db.session.commit()
                    except IntegrityError:
                        raise ValueError('This draft has linked records and cannot be deleted.') from None
                    flash('Draft form deleted.', 'success')
                    return redirect(url_for('native_forms_admin'))
                elif action in ('toggle', 'close', 'close_and_edit'):
                    form=Form.query.filter_by(id=request.form.get('id',type=int)).with_for_update().first_or_404()
                    if action == 'toggle' and not form.enabled:
                        publish_form(form)
                    elif form.enabled:
                        records['record_version'](form)
                        form.enabled = False
                else:
                    kind=request.form.get('kind');title=request.form.get('title','').strip()
                    terms=request.form.get('terms','').strip();description=request.form.get('description','').strip()
                    if kind not in ('giveaway','photo','booking','enquiry') or not title or len(title)>150 or len(description)>2000 or len(terms)>10000:
                        raise ValueError('Check the form type, title and text lengths.')
                    if kind in ('giveaway','photo','enquiry') and not terms:raise ValueError('Add the rules, permissions or contact information before creating this form.')
                    fields=parse_fields(request.form)
                    settings_data=validate_settings(request.form)
                    from form_workflows import catalog
                    for key in ('packages','extras'):
                        for row in catalog(settings_data.get(key,''),key):
                            source=row.get('image','')
                            if source.startswith('/form-images/') and not db.session.get(db._native_form_image,int(source.rsplit('/',1)[1])):
                                raise ValueError('A package image is missing. Upload it again before saving.')
                    for field in fields:
                        sources=[field.get('src','')]+list(field.get('option_images',{}).values())
                        for source in sources:
                            if source.startswith('/form-images/') and not db.session.get(db._native_form_image,int(source.rsplit('/',1)[1])):
                                raise ValueError('An uploaded image is missing. Upload it again before saving.')
                    def stamp(value):
                        if not value:return None
                        parsed=datetime.fromisoformat(value)
                        if parsed.tzinfo:raise ValueError('Use UK local times.')
                        return parsed.replace(tzinfo=ZoneInfo('Europe/London')).astimezone(ZoneInfo('UTC')).replace(tzinfo=None)
                    start=stamp(request.form.get('starts_at'));end=stamp(request.form.get('ends_at'))
                    if start and end and end<=start:raise ValueError('Closing time must follow opening time.')
                    form_id=request.form.get('id',type=int)
                    if action == 'save_and_reopen' and not form_id:
                        abort(400)
                    check_revision = form_id and (action in ('autosave', 'save_and_reopen') or reopen_editor)
                    if check_revision:
                        form=Form.query.filter_by(id=form_id).populate_existing().with_for_update().first_or_404()
                        if request.form.get('revision')!=revision(form):
                            error = 'This draft changed in another tab. Reload before continuing; your current edits have not been overwritten.'
                            if action == 'autosave':
                                return jsonify(error=error), 409
                            raise ValueError(error)
                    else:
                        form=db.get_or_404(Form,form_id) if form_id else Form(kind=kind)
                    if form.enabled or form.kind!=kind:raise ValueError('Unpublish before editing; form type cannot change.')
                    form.title=title;form.description=description;form.terms=terms;form.fields_json=json.dumps(fields);form.starts_at=start;form.ends_at=end
                    db.session.add(form)
                    if records['settings'](form).get('wedding_followup') == '4h': settings_data['wedding_followup'] = '4h'
                    db.session.flush();records['set_settings'](form,settings_data)
                    if action == 'save_and_reopen':
                        publish_form(form)
                records['record_version'](form)
                db.session.commit()
                if action=='autosave':return jsonify(id=form.id,revision=revision(form),saved_at=datetime.utcnow().isoformat()+'Z')
                if action == 'close':
                    flash('Form closed to new responses.', 'success')
                    if request.form.get('return_to') == 'offers':
                        return redirect(url_for('forms_offers', _anchor='giveaway-entries' if form.kind == 'giveaway' else 'customer-forms'))
                    return redirect(url_for('native_forms_admin', _anchor='your-forms'))
                if action == 'close_and_edit':
                    flash('Responses are paused. Save and reopen the form when you’re ready.', 'success')
                    return redirect(url_for('native_forms_admin', edit=form.id, reopen=1, _anchor='form-editor'))
                if action == 'save_and_reopen':
                    flash('Changes saved and published. The public link uses the updated form during its availability window.', 'success')
                    return redirect(url_for('native_forms_admin', _anchor='your-forms'))
                if action=='toggle':
                    message='Published. Responses are accepted during the availability window.' if form.enabled else 'Unpublished. Responses are paused; you can now edit the draft.'
                elif action=='duplicate':message='Created a draft copy. Set new opening and closing dates before publishing.'
                elif reopen_editor:message='Draft saved. Use Save & reopen when you’re ready to accept responses again.'
                else:message='Draft saved. Review it, then publish from Your forms when ready.'
                flash(message,'success')
                if not action and reopen_editor:
                    return redirect(url_for('native_forms_admin', edit=form.id, reopen=1, _anchor='form-editor'))
                if action in ('preset','duplicate') or not action:
                    return redirect(url_for('native_forms_admin',edit=form.id))
            except ValueError as error:
                db.session.rollback()
                if action=='autosave':
                    return jsonify(error=str(error)),400
                flash(str(error),'error')
                if not action or action == 'save_and_reopen':submitted=request.form
            if submitted is None:return redirect(url_for('native_forms_admin'))
        edit_id=submitted.get('id',type=int) if submitted is not None else request.args.get('edit',type=int)
        edit_form=db.get_or_404(Form,edit_id) if edit_id else None
        def local(value):return value.replace(tzinfo=ZoneInfo('UTC')).astimezone(ZoneInfo('Europe/London')).strftime('%Y-%m-%dT%H:%M') if value else ''
        builder_fields=submitted.get('fields_json','') if submitted is not None else (edit_form.fields_json if edit_form else '[]')
        forms = Form.query.order_by(Form.id.desc()).all()
        draft_ids = {form.id for form in forms if not form.enabled}
        builder_revision = revision(edit_form) if edit_form else ''
        if reopen_editor and submitted is not None:
            builder_revision = submitted.get('revision', '')
        return render_template('admin_native_forms.html',forms=forms,deletable_drafts=draft_ids - protected_forms(draft_ids),csrf=csrf(),edit_form=edit_form,submitted=submitted,available=available,now=datetime.utcnow(),builder_fields=builder_fields,
            form_settings=records['settings'](edit_form) if edit_form else {},versions=records['versions'](edit_form) if edit_form else [],builder_revision=builder_revision,reopen_editor=reopen_editor,
            edit_fields='\n'.join(f"{f['label']} | {f['type']} | {'required' if f['required'] else 'optional'}"+(' | '+', '.join(f['options']) if f.get('options') else '') for f in json.loads(edit_form.fields_json)) if edit_form else '',local=local)

    Settings, Version, *_ = db._native_extra_models
    draft_tables = (Settings.__table__, Version.__table__)
    linked_form_tables = [table for table in db.metadata.tables.values()
                          if table not in draft_tables and 'form_id' in table.c
                          and any(key.target_fullname == 'native_form.id' for key in table.c.form_id.foreign_keys)]

    def protected_forms(form_ids):
        if not form_ids:
            return set()
        versions = db.session.execute(db.select(Version.form_id, Version.snapshot_json).where(Version.form_id.in_(form_ids)))
        protected = {form_id for form_id, snapshot in versions if json.loads(snapshot).get('enabled')}
        for table in linked_form_tables:
            protected.update(db.session.scalars(db.select(table.c.form_id).where(table.c.form_id.in_(form_ids)).distinct()))
        return protected

    def delete_draft(form):
        if form.enabled or protected_forms({form.id}):
            return False
        for table in draft_tables:
            db.session.execute(table.delete().where(table.c.form_id == form.id))
        db.session.delete(form)
        return True

    def display_form(form, token, guest_giveaway, *, error=None):
        response = make_response(render_template(
            'native_form.html', form=form, fields=json.loads(form.fields_json),
            csrf=csrf(), submission_token=token, guest_giveaway=guest_giveaway,
            submission_error=error,
            participants=photo_participants(request.form) if error and form.kind == 'photo' else [],
        ))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/forms/<int:form_id>')
    def native_form_open(form_id):
        form=db.get_or_404(Form,form_id)
        if not available(form):
            if form.enabled and records['settings'](form).get('waitlist_enabled')=='yes':return redirect(url_for('form_waiting_list',form_id=form.id))
            abort(404)
        if workflows['full'](form):
            if records['settings'](form).get('waitlist_enabled')=='yes':return redirect(url_for('form_waiting_list',form_id=form.id))
            abort(404)
        if form.kind=='booking':return redirect(url_for('booking_request',seasonal=form.id))
        guest_giveaway = form.kind == 'giveaway' and not current_client() and not session.get('kiosk_id')
        if not current_client() and not session.get('kiosk_id') and not guest_giveaway:
            session['native_return_form']=form.id
            return redirect(url_for('client.login'))
        workflows['track'](form);db.session.commit()
        token = session.setdefault(f'native_form_{form.id}', secrets.token_urlsafe(32))
        return display_form(form, token, guest_giveaway)

    @app.post('/forms/<int:form_id>')
    def native_form_submit(form_id):
        form=db.get_or_404(Form,form_id);account=current_client()
        kiosk_guest = bool(session.get('kiosk_id'))
        guest_giveaway = form.kind == 'giveaway' and not account and not kiosk_guest
        if not account and not kiosk_guest and not guest_giveaway:abort(401)
        check()
        if not available(form) or form.kind=='booking':abort(404)
        token=session.get('native_form_'+str(form.id),'')
        if not token or not secrets.compare_digest(token,request.form.get('submission_token','')):abort(400)
        if request.content_length and request.content_length>32_000_000:abort(413)
        email = ''
        try:
            workflows['guard']()
            if guest_giveaway:
                from types import SimpleNamespace
                try:
                    email = validate_email(request.form.get('guest_email', '').strip(), check_deliverability=False).normalized.casefold()
                except EmailNotValidError:
                    raise ValueError('Enter a valid email address.')
                owner = Account.query.filter(db.func.lower(db.func.trim(Account.email)) == email).first()
                # The email is an entrant contact, not proof of account ownership.
                if not owner:
                    owner = Account(email=email, first_name='', last_name='')
                    db.session.add(owner); db.session.flush()
                account = SimpleNamespace(id=owner.id, email=email, first_name='there', last_name='')
            if kiosk_guest:
                from types import SimpleNamespace
                first = request.form.get('guest_first_name', '').strip()
                last = request.form.get('guest_last_name', '').strip()
                if not first or not last or max(len(first), len(last)) > 100:
                    raise ValueError('Enter your first and last name.')
                try: email = validate_email(request.form.get('guest_email', ''), check_deliverability=False).normalized.casefold()
                except EmailNotValidError: raise ValueError('Enter a valid email address.')
                owner = Account.query.filter_by(email=email).first()
                if not owner:
                    owner = Account(email=email, first_name=first, last_name=last)
                    db.session.add(owner); db.session.flush()
                account = SimpleNamespace(id=owner.id, email=email, first_name=first, last_name=last)
            Form.query.filter_by(id=form.id).with_for_update().first()
            if workflows['full'](form):raise ValueError('This form has reached its response limit. Contact CL Paints or join its waiting list.')
            data,field_uploads=read_submission(form)
            if guest_giveaway:
                data['Entry method'] = 'Guest email entry; no portal sign-in or email ownership verification.'
                existing = Submission.query.filter_by(form_id=form.id, client_id=account.id).first()
                if existing:
                    db.session.rollback()
                    session.pop('native_form_'+str(form.id), None)
                    session['guest_giveaway_received'] = form.id
                    return redirect(url_for('guest_giveaway_received', form_id=form.id))
            uploads=[]
            if form.kind=='photo':
                people=request.form.get('people','').strip()
                data['Relationship to participants']=people
                if any(field['label']=='Signature — type your full name' for field in json.loads(form.fields_json)) and not request.form.get('participants'):
                    raise ValueError('Add the participant names and their individual photography permissions.')
                if request.form.get('participants'):
                    try:participants=json.loads(request.form['participants'])
                    except ValueError:raise ValueError('Check the participant details.')
                    if not isinstance(participants,list) or not 1<=len(participants)<=20:raise ValueError('Add one to twenty participants.')
                    if any(not isinstance(p,dict) or not isinstance(p.get('name'),str) or not p['name'].strip() or len(p['name'])>150 or p.get('consent') is not True for p in participants):raise ValueError('Name every participant and confirm their photography permission.')
                    if len(participants)>1 and any(not isinstance(p.get('description'),str) or not p['description'].strip() or len(p['description'])>300 for p in participants):raise ValueError('Describe each person’s position, clothing or face paint so we can identify them in group photographs.')
                    data['Participants']=participants
                    people='; '.join(p['name'].strip() for p in participants)
                if not people or len(people)>2000 or request.form.get('authority')!='yes':raise ValueError('Name the people shown and confirm you have authority to submit their media and consent.')
                data.update(people=people,authority_confirmed=True)
                files=[f for f in request.files.getlist('media') if f.filename]
                if not 1<=len(files)<=3:raise ValueError('Choose one to three photos or videos.')
                for upload in files:
                    content=upload.stream.read(10_000_001)
                    if not content or len(content)>10_000_000:raise ValueError('Each file must be smaller than 10 MB.')
                    if content.startswith(b'\x89PNG\r\n\x1a\n'):mime,extension='image/png','png'
                    elif content.startswith(b'\xff\xd8\xff'):mime,extension='image/jpeg','jpg'
                    elif content[:4]==b'RIFF' and content[8:12]==b'WEBP':mime,extension='image/webp','webp'
                    elif content[4:8]==b'ftyp':mime,extension='video/mp4','mp4'
                    else:raise ValueError('Use JPG, PNG, WebP or MP4 media.')
                    uploads.append((content,mime,'upload-'+str(len(uploads)+1)+'.'+extension))
            wedding = form.kind == 'enquiry' and records['settings'](form).get('wedding_followup') == '4h'
            item = Submission.query.filter_by(form_id=form.id, email=account.email).order_by(Submission.id).first() if wedding else None
            if item:
                item.name=(account.first_name+' '+account.last_name).strip()
                item.answers_json=json.dumps(data); item.terms_snapshot=form.terms; item.title_snapshot=form.title
                # Replacing a wedding enquiry also replaces any custom uploads.
                db._native_extra_models[5].query.filter_by(submission_id=item.id).delete()
            else:
                key = f'wedding:{form.id}:{account.id}' if wedding else (f'{form.id}:{account.id}' if form.kind=='giveaway' else None)
                item=Submission(form_id=form.id,client_id=account.id,token=token,giveaway_key=key,
                    email=account.email,name='Guest entrant' if guest_giveaway else (account.first_name+' '+account.last_name).strip(),answers_json=json.dumps(data),terms_snapshot=form.terms,title_snapshot=form.title)
            db.session.add(item);db.session.flush()
            records['record_submission'](form,item,data,field_uploads)
            if wedding:
                app.extensions['wedding_followups']['enqueue'](item)
            for content,mime,filename in uploads:db.session.add(Media(submission_id=item.id,content=content,mime=mime,filename=filename))
            records['clear_draft'](form);workflows['track'](form,completed=True);db.session.commit()
            if form.kind != 'enquiry':
                send_confirmation(form, item, account.first_name, guest_giveaway=guest_giveaway)
            db.session.commit();session.pop('native_form_'+str(form.id),None)
            if guest_giveaway:
                session['guest_giveaway_received'] = form.id
                return redirect(url_for('guest_giveaway_received', form_id=form.id))
            flash('Submission received. Reference F-'+str(item.id)+'.','success')
            if kiosk_guest:
                session['kiosk_completed_form'] = form.id
                return redirect(url_for('kiosk_form_done'))
            return redirect(url_for('native_form_submission',submission_id=item.id))
        except IntegrityError:
            db.session.rollback()
            if guest_giveaway:
                existing = Submission.query.filter(Submission.form_id == form.id,
                    db.func.lower(Submission.email) == email).first()
                if existing:
                    session.pop('native_form_'+str(form.id), None)
                    session['guest_giveaway_received'] = form.id
                    return redirect(url_for('guest_giveaway_received', form_id=form.id))
                flash('We could not save your entry. Please try again.', 'error')
            else:
                flash('This entry has already been received. Giveaway entry is limited to one per account per giveaway.','error')
        except ValueError as error:
            db.session.rollback()
            return display_form(form, token, guest_giveaway, error=str(error))
        return redirect(url_for('native_form_open',form_id=form.id))

    @app.get('/client/form-submissions/<int:submission_id>')
    def native_form_submission(submission_id):
        account=current_client();item=db.get_or_404(Submission,submission_id)
        if not account or item.client_id!=account.id:abort(404)
        meta=records['submission_record'](item)
        snapshot=json.loads(meta.snapshot_json) if meta else {}
        return render_template('native_submission.html',item=item,answers=json.loads(item.answers_json),media=Media.query.filter_by(submission_id=item.id).all(),
            files=records['files'](item.id),snapshot=snapshot,confirmation_message=confirmation(snapshot.get('settings',{}),account.first_name,item.title_snapshot,'F-'+str(item.id)).get('confirmation_text',''))

    @app.get('/giveaways/<int:form_id>/entry-received')
    def guest_giveaway_received(form_id):
        form = Form.query.filter_by(id=form_id, kind='giveaway').first_or_404()
        if session.get('guest_giveaway_received') != form.id:
            abort(404)
        response = app.make_response(render_template('giveaway_guest_received.html', form=form))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/client/form-submissions')
    def native_my_submissions():
        account=current_client()
        if not account:return redirect(url_for('client.login'))
        return render_template('native_my_submissions.html',entries=Submission.query.filter_by(client_id=account.id).order_by(Submission.id.desc()).all())

    @app.get('/admin/native-forms/submissions')
    @admin_required
    def native_form_submissions_select():
        form_id = request.args.get('form_id', type=int)
        db.get_or_404(Form, form_id)
        return redirect(url_for('native_form_entries', form_id=form_id))

    @app.get('/admin/native-forms/<int:form_id>/submissions')
    @admin_required
    def native_form_entries(form_id):
        form=db.get_or_404(Form,form_id)
        rows=records['entries'](form);page=max(1,request.args.get('page',1,type=int))
        removals = {item.submission_id: item for item in db._giveaway_removal.query.join(
            Submission, Submission.id == db._giveaway_removal.submission_id).filter(Submission.form_id == form.id).all()} if form.kind == 'giveaway' else {}
        if request.args.get('removed') != 'yes':
            rows = [row for row in rows if row['type'] != 'submission' or row['id'] not in removals]
        draw_clients = {}
        for row in rows:
            if row['client_id'] and row['account_number']:
                draw_clients.setdefault(row['client_id'], dict(number=row['account_number']))
        if form.kind == 'giveaway':
            from giveaway_removal import eligible_accounts
            draw_clients = {account.id: dict(number=account.account_number) for account in eligible_accounts(db, Account, Submission, form.id).all()}
        saved_draw = db.session.get(db._giveaway_draw, form.id)
        winner_history = []
        winner_voucher = None
        if form.kind == 'giveaway' and saved_draw:
            winner_voucher = db.session.get(db._giveaway_voucher, form.id)
            Round = db._giveaway_round
            earlier_winners = db.session.query(Round, Account).outerjoin(Account, Account.id == Round.client_id).filter(
                Round.form_id == form.id, Round.client_id != saved_draw.client_id, Round.drawn_at <= saved_draw.drawn_at
            ).order_by(Round.drawn_at.desc(), Round.client_id.desc()).all()
            winner_history = [(saved_draw, db.session.get(Account, saved_draw.client_id)), *earlier_winners]
        response = app.make_response(render_template('admin_native_entries.html', form=form, saved_draw=saved_draw,
            winner_history=winner_history, winner_voucher=winner_voucher, removals=removals,
            all_forms=Form.query.order_by(Form.id.desc()).all(),
            draw_clients=list(draw_clients.values()), rows=rows[(page-1)*25:page*25], total=len(rows), page=page,
            statuses=STATUSES, csrf=csrf()))
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/form-media/<int:media_id>')
    def native_media(media_id):
        media=db.get_or_404(Media,media_id);item=db.session.get(Submission,media.submission_id);account=current_client()
        from staff_permissions import admin_session
        if not admin_session() and (not account or account.id!=item.client_id):abort(404)
        if session.get('admin_authenticated'):
            last=session.get('admin_last_activity',datetime.utcnow().timestamp())
            if datetime.utcnow().timestamp()-last>1800:abort(403)
        response=send_file(BytesIO(media.content),mimetype=media.mime,as_attachment=True,download_name=media.filename)
        response.headers['Cache-Control']='no-store';return response

    @app.get('/admin/booking-design-media/<int:media_id>')
    @admin_required
    def native_booking_media(media_id):
        media=db.get_or_404(db._native_booking_media,media_id)
        response=send_file(BytesIO(media.content),mimetype=media.mime,as_attachment=True,download_name=media.filename)
        response.headers['Cache-Control']='no-store'
        return response


def design_uploads(files):
    files=[file for file in files if file.filename]
    if len(files)>6:raise ValueError('Upload up to six design images.')
    uploads=[]
    for file in files:
        content=file.stream.read(15_000_001)
        if not content or len(content)>15_000_000:raise ValueError('Each design image must be no larger than 15 MB.')
        if content.startswith(b'\x89PNG\r\n\x1a\n'):mime,extension='image/png','png'
        elif content.startswith(b'\xff\xd8\xff'):mime,extension='image/jpeg','jpg'
        elif content[:4]==b'RIFF' and content[8:12]==b'WEBP':mime,extension='image/webp','webp'
        else:raise ValueError('Design ideas must be JPG, PNG or WebP images.')
        uploads.append(dict(content=content,mime=mime,filename=f'design-{len(uploads)+1}.{extension}'))
    return uploads
