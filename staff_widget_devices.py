"""Opt-in anonymous widget credentials, never a portal session or ordinary API auth."""
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from flask import abort, g, jsonify, make_response, redirect, render_template, request, session, url_for
from itsdangerous import URLSafeTimedSerializer, BadSignature
from staff_permissions import permissions, required_area

DEVICE_AGE = timedelta(days=30)
SCOPES = frozenset(('pos','events','bookings','event_day','equipment'))
TOKEN_PATTERN = re.compile(r'^[A-Za-z0-9_-]{43}$')


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def define_model(db):
    class StaffWidgetDevice(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        token_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
        nonce_hash = db.Column(db.String(64), unique=True, nullable=False)
        staff_id = db.Column(db.Integer, index=True, nullable=True)
        epoch = db.Column(db.String(64), nullable=False)
        grants = db.Column(db.Text, nullable=False)
        created_at = db.Column(db.DateTime, nullable=False)
        expires_at = db.Column(db.DateTime, nullable=False)
        last_seen = db.Column(db.DateTime)
        linked_day=db.Column(db.String(10))
        linked_id=db.Column(db.String(20))
        revoked = db.Column(db.Boolean, nullable=False, default=False)

    return StaffWidgetDevice


def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()


def register(app, db, Device, access, admin_required, summary):
    def revoke_staff(staff_id):
        Device.query.filter_by(staff_id=staff_id,revoked=False).update({'revoked':True},synchronize_session=False)
    app.extensions['revoke_staff_widget_devices']=revoke_staff

    def no_store(value, status=None):
        response=make_response(value) if status is None else make_response(value,status)
        response.headers.update({'Cache-Control':'private, no-store','Referrer-Policy':'no-referrer',
                                 'X-Robots-Tag':'noindex, nofollow'})
        return response

    def epoch(staff=None):
        key=app.secret_key
        if isinstance(key,str): key=key.encode()
        raw=(f'staff:{staff.id}:{staff.username}:{staff.password_hash}:{staff.pin_hash}:{staff.pin_digest}'
             if staff else 'owner:'+str(os.environ.get('ADMIN_PASSWORD','')))
        return hmac.new(key,('widget-device-v1:'+raw).encode(),hashlib.sha256).hexdigest()

    def principal():
        if session.get('pos_staff_id'):
            staff=access.staff()
            if not staff or not staff.enabled:return None
            grants=permissions(staff)&SCOPES
            if 'pos' not in grants or not (grants&{'events','bookings','event_day'}):return None
            return staff.id,epoch(staff),grants
        if session.get('admin_authenticated'):
            return None,epoch(),SCOPES
        return None

    def invalidate(device):
        device.revoked=True;db.session.commit()
        return None

    def valid_device():
        header=request.headers.get('Authorization','')
        if not header.startswith('Bearer '):return None
        token=header[7:]
        if not TOKEN_PATTERN.fullmatch(token):return None
        device=Device.query.filter_by(token_hash=digest(token),revoked=False).first()
        if not device or device.expires_at<=utcnow():return None
        if device.staff_id is not None:
            staff=db.session.get(access.Staff,device.staff_id)
            if not staff or not staff.enabled or not hmac.compare_digest(device.epoch,epoch(staff)):
                return invalidate(device)
            current=permissions(staff)&SCOPES
        else:
            if not hmac.compare_digest(device.epoch,epoch()):return invalidate(device)
            current=SCOPES
        grants=set(json.loads(device.grants))
        if 'pos' not in current or not grants<=current:return invalidate(device)
        return device,grants

    def save_selection(device):
        linked=session.get('pos_till_event') or {}
        day,identity=linked.get('day'),str(linked.get('id',''))
        if isinstance(day,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',day) and identity.isdigit() and len(identity)<=10:
            device.linked_day,device.linked_id=day,identity
        else:device.linked_day=device.linked_id=None

    def serializer():
        return URLSafeTimedSerializer(app.secret_key,salt='cl-paints-widget-device-opt-in-v1')

    @app.get('/admin/pos/widget-device/prepare')
    @admin_required
    def pos_widget_device_prepare():
        p=principal()
        if p is None:return no_store(jsonify(error='Not authorised'),403)
        return no_store(jsonify(csrf=serializer().dumps({'id':p[0],'epoch':p[1],'nonce':secrets.token_urlsafe(24)})))

    @app.post('/admin/pos/widget-device/authorise')
    @admin_required
    def pos_widget_device_authorise():
        p=principal()
        if p is None or not request.is_json:return no_store(jsonify(error='Not authorised'),403)
        try:
            nonce=request.headers.get('X-Widget-CSRF','')
            if len(nonce)>512:raise ValueError()
            data=serializer().loads(nonce,max_age=300)
            if data['id']!=p[0] or not hmac.compare_digest(data['epoch'],p[1]):raise ValueError()
            nonce_hash=digest(data['nonce'])
        except (BadSignature,ValueError,KeyError,TypeError):return no_store(jsonify(error='Invalid authorisation'),403)
        if Device.query.filter_by(nonce_hash=nonce_hash).first():return no_store(jsonify(error='Already used'),409)
        previous=valid_device()
        if previous:
            # Explicit reauthorisation rotates the existing credential, even
            # after another person signed in on the device.
            previous[0].revoked=True
        now=utcnow()
        Device.query.filter(Device.expires_at<now-timedelta(days=90)).delete(synchronize_session=False)
        active=Device.query.filter_by(staff_id=p[0],revoked=False).filter(Device.expires_at>now).count()
        if active>=5:return no_store(jsonify(error='Revoke an existing device first'),409)
        token=secrets.token_urlsafe(32)
        device=Device(token_hash=digest(token),nonce_hash=nonce_hash,staff_id=p[0],epoch=p[1],
                      grants=json.dumps(sorted(p[2])),created_at=now,expires_at=now+DEVICE_AGE)
        save_selection(device)
        db.session.add(device)
        try:db.session.commit()
        except Exception:
            db.session.rollback()
            return no_store(jsonify(error='Could not authorise device'),409)
        return no_store(jsonify(token=token,expires_ms=int(device.expires_at.replace(tzinfo=timezone.utc).timestamp()*1000)))

    @app.get('/admin/pos/widget-device/identity')
    @admin_required
    def pos_widget_device_identity():
        found=valid_device()
        if not found:return no_store(jsonify(error='Device not authorised'),403)
        p=principal()
        device,_=found
        if p is None or device.staff_id!=p[0] or not hmac.compare_digest(device.epoch,p[1]):
            device.revoked=True;db.session.commit()
            return no_store(jsonify(error='Account changed'),409)
        save_selection(device);db.session.commit()
        return no_store(jsonify(ok=True))

    @app.get('/widget-device/summary')
    def pos_widget_device_summary():
        found=valid_device()
        if not found:return no_store(jsonify(error='Device not authorised'),401)
        device,grants=found
        # Scoped context only for the anonymous summary function. Never set
        # session admin/staff identity, and do not expose an auth cookie.
        g.widget_device_grants=grants
        g.widget_device_owner=device.staff_id is None
        now=datetime.now(timezone.utc)
        try:
            response=summary(now,device.expires_at.replace(tzinfo=timezone.utc).timestamp(),dict(day=device.linked_day,id=device.linked_id),device_mode=True)
        finally:
            g.pop('widget_device_grants',None);g.pop('widget_device_owner',None)
        device.last_seen=utcnow();db.session.commit()
        return no_store(response)

    @app.post('/widget-device/revoke')
    def pos_widget_device_revoke():
        found=valid_device()
        if found:
            found[0].revoked=True;db.session.commit()
        return no_store(jsonify(ok=True))

    @app.route('/admin/pos/widget-devices',methods=['GET','POST'])
    @admin_required
    def pos_widget_devices():
        p=principal()
        if p is None:abort(403)
        owner=p[0] is None
        csrf=session.setdefault('widget_device_csrf',secrets.token_urlsafe(32))
        query=Device.query if owner else Device.query.filter_by(staff_id=p[0])
        if request.method=='POST':
            if not hmac.compare_digest(csrf,request.form.get('csrf','')):abort(403)
            row=query.filter_by(id=request.form.get('device_id',type=int)).first_or_404()
            row.revoked=True;db.session.commit()
            return redirect(url_for('pos_widget_devices'))
        rows=query.filter(Device.expires_at>utcnow(),Device.revoked.is_(False)).order_by(Device.created_at.desc()).all()
        return no_store(render_template('staff_widget_devices.html',rows=rows,csrf=csrf,owner=owner))
