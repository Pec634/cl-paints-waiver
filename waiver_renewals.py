"""Single-use, scoped renewal invitations. Historical signatures are never edited."""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode, quote
from flask import abort, jsonify, render_template, request, session, url_for
from email_validator import EmailNotValidError, validate_email
from sqlalchemy.exc import SQLAlchemyError

def utcnow():
    return datetime.utcnow()

def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()

def normal(value):
    return ' '.join(str(value or '').split()).casefold()

def email_address(value):
    try:
        return validate_email(str(value or ''), check_deliverability=False).normalized.casefold()
    except EmailNotValidError:
        return ''

def define_model(db, Custodian):
    class WaiverRenewal(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        token_hash = db.Column(db.String(64), unique=True, nullable=False)
        source_participant_id = db.Column(db.Integer, db.ForeignKey('participant.id', ondelete='SET NULL'), index=True)
        source_legacy_id = db.Column(db.Integer, db.ForeignKey('legacy_waiver.id', ondelete='SET NULL'), index=True)
        renewed_waiver_id = db.Column(db.Integer, db.ForeignKey('waiver.id', ondelete='SET NULL'), index=True)
        created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
        expires_at = db.Column(db.DateTime, nullable=False)
        used_at = db.Column(db.DateTime)
        revoked_at = db.Column(db.DateTime)
        source_participant = db.relationship('Participant', foreign_keys=[source_participant_id],
            backref=db.backref('renewal_records', lazy='selectin'))
        source_legacy = db.relationship('LegacyWaiver', foreign_keys=[source_legacy_id])
        renewed_waiver = db.relationship('Waiver', foreign_keys=[renewed_waiver_id],
            backref=db.backref('renewed_from', lazy='selectin'))

        @property
        def recipient(self):
            if self.source_participant and self.source_participant.waiver:
                owner=db.session.get(Custodian,self.source_participant_id)
                if owner and owner.waiver_id != self.source_participant.waiver_id:
                    return ''
                return email_address(self.source_participant.waiver.responsible_email)
            if self.source_legacy:
                return email_address(self.source_legacy.values.get('responsible_email'))
            return ''

        def accepts(self, adult, people):
            if not self.recipient or email_address(adult['responsible_email']) != self.recipient:
                return False
            if self.source_participant:
                if len(people) != 1:
                    return False
                p=people[0]
                old=self.source_participant
                return normal(p['first_name']) == normal(old.first_name) and normal(p['last_name']) == normal(old.last_name)
            return bool(self.source_legacy)
    return WaiverRenewal


def register(app, db, model, Participant, LegacyWaiver, Custodian, Balance, admin_required, save_waiver, business_settings):
    def private(response):
        response=app.make_response(response)
        response.headers['Cache-Control']='private, no-store'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['X-Robots-Tag']='noindex, nofollow'
        return response

    def source(kind, source_id):
        if kind == 'participant':
            p=db.get_or_404(Participant,source_id)
            return p, None
        if kind == 'legacy':
            if session.get('pos_staff_id'):
                access=app.extensions.get('pos_access')
                if not access or not access.allowed('admin_legacy_waivers'):
                    abort(403)
            return None, db.get_or_404(LegacyWaiver,source_id)
        abort(404)

    def unresolved(kind, source_id):
        p,l=source(kind,source_id)
        return dict(source_participant_id=p.id if p else None,source_legacy_id=l.id if l else None),p,l

    # Both waiver and till staff can prepare an invitation, but only if they
    # have access to the specific source. The recipient cannot be changed.
    @app.route('/admin/waivers/renew/<kind>/<int:source_id>',methods=['GET','POST'])
    @admin_required
    def waiver_renewal_invite(kind, source_id):
        if session.get('pos_staff_id'):
            access=app.extensions.get('pos_access')
            if not access or not (access.allowed('admin_waiver_detail') or access.allowed('pos_waiver_detail')):
                abort(403)
        keys,p,l=unresolved(kind,source_id)
        if request.method == 'POST':
            (Participant if p else LegacyWaiver).query.filter_by(id=source_id).with_for_update().one()
        entries=model.query.filter_by(**keys).order_by(model.id.desc()).all()
        # If already renewed, use newest signed record rather than reusing old.
        complete=next((r for r in entries if r.used_at and r.renewed_waiver),None)
        email=email_address(p.waiver.responsible_email if p else l.values.get('responsible_email'))
        if p:
            owner=db.session.get(Custodian,p.id)
            if owner and owner.waiver_id != p.waiver_id:
                email=''
        balance=db.session.get(Balance,p.id) if p else None
        name=f'{p.first_name} {p.last_name}' if p else 'Imported waiver'
        reference=p.waiver.waiver_reference if p else l.values.get('source_reference') or 'Imported record'
        csrf=session.setdefault('client_csrf',secrets.token_urlsafe(32))
        link=mailto=subject=body=None
        if request.method=='POST':
            if not hmac.compare_digest(csrf,request.form.get('csrf_token','')):
                abort(400)
            if not email or complete:
                abort(409)
            now=utcnow()
            raw=secrets.token_urlsafe(32)
            # An invitation may be reissued, invalidating all unused links.
            model.query.filter_by(**keys).filter(model.used_at.is_(None),model.revoked_at.is_(None)).update({'revoked_at':now},synchronize_session=False)
            db.session.add(model(**keys,token_hash=token_hash(raw),created_at=now,expires_at=now+timedelta(days=30)))
            try: db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                abort(500)
            link=business_settings()['public_app_url'].rstrip('/')+url_for('waiver_renewal_form',token=raw)
            subject='CL Paints – update your face painting waiver'
            body=('Hello,\n\nWe have updated our minimum age for face painting to 3 years. '
                  'Your previous waiver remains on file as a record of the consent given at the time. '
                  'Before your next visit, please complete a new waiver for any participant now aged 3 or over, '
                  'confirming their current age, allergy information and the updated terms.\n\n'
                  f'Your secure renewal link: {link}\n\n'
                  'This link can be used once and is valid for 30 days. If the participant is not yet 3, '
                  'please wait and request a new link when they are eligible. If your details have changed, '
                  'please contact us at info@clpaints.com.\n\nThank you,\nCL Paints')
            mailto='mailto:'+quote(email,safe='@')+'?'+urlencode({'subject':subject,'body':body},quote_via=quote)
        return private(render_template('waiver_renewal_invite.html', csrf=csrf, source_name=name, reference=reference,
            recipient=email, complete=complete, link=link, mailto=mailto, subject=subject, body=body, loyalty_points=balance.points if balance else 0,
            back_url=url_for('pos_waiver_detail' if session.get('pos_staff_id') and access.allowed('pos_waiver_detail') else 'admin_waiver_detail',waiver_id=p.waiver_id) if p else url_for('admin_legacy_waivers')))

    def active(token):
        if not isinstance(token,str) or len(token)!=43: abort(404)
        record=model.query.filter_by(token_hash=token_hash(token)).first()
        if not record or record.used_at or record.revoked_at or record.expires_at <= utcnow() or not record.recipient:
            abort(410)
        return record

    @app.get('/waiver/renew/<token>')
    def waiver_renewal_form(token):
        record=active(token)
        csrf=session.setdefault('renewal_waiver_csrf',secrets.token_urlsafe(32))
        # No historic participant or adult details are disclosed to a bearer.
        return private(render_template('waiver.html',social_waiver=True,social_waiver_name='Waiver renewal',
            renewal=True,renewal_single=bool(record.source_participant_id),renewal_token=token,
            responsible_account=None,client_csrf=csrf))

    @app.post('/api/waivers/renew/<token>')
    def waiver_renewal_submit(token):
        record=active(token)
        if record.source_participant_id:
            Participant.query.filter_by(id=record.source_participant_id).with_for_update().one_or_none()
        elif record.source_legacy_id:
            LegacyWaiver.query.filter_by(id=record.source_legacy_id).with_for_update().one_or_none()
        db.session.refresh(record)
        if record.used_at or record.revoked_at or record.expires_at <= utcnow() or not record.recipient:
            return private((jsonify(success=False,error='This renewal link is no longer available.'),410))
        csrf=session.get('renewal_waiver_csrf','')
        if not csrf or not hmac.compare_digest(csrf,request.headers.get('X-CSRF-Token','')):
            return private((jsonify(success=False,error='Please reopen your renewal link and try again.'),400))
        return private(save_waiver(request.get_json(silent=True),None,social_waiver=True,renewal=record))
