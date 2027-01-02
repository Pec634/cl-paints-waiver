"""Exercise real WebAuthn signatures rather than mocking verification."""
import base64
import hashlib
import json
import os
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from werkzeug.security import generate_password_hash
import test_client_portal as fixtures
from portal_passkeys import ANDROID_PREVIEW_ORIGIN

main = fixtures.main
ORIGIN = 'https://cl-paints-waiver.onrender.com'
HOST = 'cl-paints-waiver.onrender.com'


def encoded(value):
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


class PortalPasskeysTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ClientPortalTest(); self.fixture.setUp()
        self.environment = patch.dict(os.environ, PASSKEY_ORIGIN=ORIGIN)
        self.environment.start()
        self.client = main.app.test_client()
        self.account = main.ClientAccount(email='passkey@example.com', first_name='Test', last_name='Client')
        staff_model = main.pos_staff_models[0]
        self.staff = staff_model(username='passkey-staff', name='Passkey Staff', role='cashier', enabled=True, permissions_json=json.dumps(['bookings']),
            password_hash=generate_password_hash('test-password'), pin_hash=generate_password_hash('1234'), pin_digest='test-passkey-pin')
        main.db.session.add_all([self.account, self.staff]); main.db.session.commit()
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = b'clpaints-test-credential'
        self.session()

    def tearDown(self):
        self.environment.stop(); self.fixture.tearDown()

    def session(self, role=None, old=False):
        now = datetime.utcnow().timestamp() - (600 if old else 0)
        with self.client.session_transaction(base_url=ORIGIN) as state:
            state.clear(); state['passkey_csrf'] = 'test-token'
            if role == 'client': state.update(client_id=self.account.id, client_signed_in=datetime.now().timestamp()-(600 if old else 0))
            if role == 'staff': state.update(pos_staff_id=self.staff.id, pos_signed_in_at=now, pos_last_activity=now)
            if role == 'owner': state.update(admin_authenticated=True, admin_signed_in_at=now, admin_last_activity=now)

    def post(self, role, operation, phase, payload=None, origin=ORIGIN, csrf='test-token'):
        return self.client.post(f'/auth/passkeys/{role}/{operation}/{phase}', base_url=ORIGIN,
            headers={'Origin':origin, 'X-Passkey-CSRF':csrf}, json=payload or {})

    def register(self, role='client', app_return=False):
        self.session(role)
        if app_return:
            self.assertEqual(self.client.get(f'/account/passkeys/{role}?return_to_app=1&app_package=com.clpaints.client.preview',base_url=ORIGIN).status_code,200)
        start = self.post(role, 'enrol', 'start')
        self.assertEqual(start.status_code, 200, start.data)
        options = start.get_json()['options']
        self.assertEqual(options['authenticatorSelection']['userVerification'], 'required')
        self.assertEqual([parameter['alg'] for parameter in options['pubKeyCredParams']],[-7,-257])
        public = self.private_key.public_key().public_numbers()
        cose = cbor2.dumps({1:2, 3:-7, -1:1, -2:public.x.to_bytes(32,'big'), -3:public.y.to_bytes(32,'big')})
        authenticator = hashlib.sha256(HOST.encode()).digest()+b'\x45'+(0).to_bytes(4,'big')+bytes(16)
        authenticator += len(self.credential_id).to_bytes(2,'big')+self.credential_id+cose
        client = json.dumps(dict(type='webauthn.create', challenge=options['challenge'], origin=ORIGIN)).encode()
        credential = dict(id=encoded(self.credential_id), rawId=encoded(self.credential_id), type='public-key',
            response=dict(clientDataJSON=encoded(client), attestationObject=encoded(cbor2.dumps(dict(fmt='none', attStmt={}, authData=authenticator)))))
        result = self.post(role,'enrol','finish',dict(credential=credential,name='My test device'))
        self.assertEqual(result.status_code,200,result.data)
        return result

    def assertion(self, role='client', counter=1, uv=True, origin=ORIGIN, signin_role=None):
        start = self.post(signin_role or role,'signin','start')
        self.assertEqual(start.status_code,200,start.data)
        options=start.get_json()['options']
        client=json.dumps(dict(type='webauthn.get', challenge=options['challenge'], origin=origin)).encode()
        authenticator=hashlib.sha256(HOST.encode()).digest()+bytes([5 if uv else 1])+counter.to_bytes(4,'big')
        signature=self.private_key.sign(authenticator+hashlib.sha256(client).digest(),ec.ECDSA(hashes.SHA256()))
        identity=self.account.id if role=='client' else self.staff.id if role=='staff' else 1
        return dict(credential=dict(id=encoded(self.credential_id),rawId=encoded(self.credential_id),type='public-key',
            response=dict(clientDataJSON=encoded(client),authenticatorData=encoded(authenticator),signature=encoded(signature),userHandle=encoded(f'{role}:{identity}'.encode()))))

    def test_real_registration_login_and_removal_for_all_roles(self):
        for role in ('client','staff','owner'):
            with self.subTest(role=role):
                self.credential_id=f'test-{role}'.encode()
                self.register(role)
                self.session()
                with self.client.session_transaction(base_url=ORIGIN) as state:
                    state['admin_authenticated']=True  # Client login must clear an unrelated old role.
                result=self.post(role,'signin','finish',self.assertion(role))
                self.assertEqual(result.status_code,200,result.data)
                with self.client.session_transaction(base_url=ORIGIN) as state:
                    self.assertTrue(state.get({'client':'client_id','staff':'pos_staff_id','owner':'admin_authenticated'}[role]))
                    if role=='client': self.assertNotIn('admin_authenticated',state)
                key=main.PortalPasskey.query.filter_by(role=role).one()
                self.assertEqual(key.sign_count,1)
                self.assertEqual(self.client.post(f'/account/passkeys/{role}',base_url=ORIGIN,
                    data=dict(csrf_token='invalid',key=key.id)).status_code,400)
                self.session(role)
                result=self.client.post(f'/account/passkeys/{role}',base_url=ORIGIN,data=dict(csrf_token='test-token',key=key.id))
                self.assertEqual(result.status_code,302)
                self.assertIsNone(main.db.session.get(main.PortalPasskey,key.id))
        event=main.ClientLoginEvent.query.one()
        self.assertEqual(event.method,'passkey')

    def test_origin_csrf_freshness_and_hostname_are_enforced(self):
        self.session('client',old=True)
        self.assertEqual(self.post('client','enrol','start').status_code,403)
        self.session('client')
        self.assertEqual(self.post('client','enrol','start',origin='https://evil.example').status_code,403)
        self.assertEqual(self.post('client','enrol','start',csrf='wrong').status_code,400)
        self.assertEqual(self.client.post('/auth/passkeys/client/signin/start',base_url='https://evil.example').status_code,404)

    def test_signed_response_requires_user_verification_and_correct_origin(self):
        self.register()
        for values in (dict(uv=False),dict(origin='https://evil.example')):
            self.session()
            self.assertEqual(self.post('client','signin','finish',self.assertion(**values)).status_code,400)
        self.assertNotEqual(main.PortalPasskey.query.one().sign_count,1)

    def test_signed_response_accepts_only_the_associated_android_origin(self):
        self.register()
        self.session()
        other_origin = 'android:apk-key-hash:' + encoded(bytes(32))
        self.assertEqual(self.post('client', 'signin', 'finish', self.assertion(origin=other_origin)).status_code, 400)
        self.session()
        result = self.post('client', 'signin', 'finish', self.assertion(origin=ANDROID_PREVIEW_ORIGIN))
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.get_json()['next'], '/client/')

    def test_challenges_are_one_use_and_expire(self):
        self.register();self.session()
        assertion=self.assertion()
        self.assertEqual(self.post('client','signin','finish',assertion).status_code,200)
        self.assertEqual(self.post('client','signin','finish',assertion).status_code,400)
        self.session();assertion=self.assertion(counter=2)
        main.PasskeyChallenge.query.one().expires=datetime.utcnow()-timedelta(seconds=1);main.db.session.commit()
        self.assertEqual(self.post('client','signin','finish',assertion).status_code,400)

    def test_revoked_passkey_and_disabled_staff_cannot_sign_in(self):
        self.register('staff');self.session()
        assertion=self.assertion('staff')
        self.staff.enabled=False;main.db.session.commit()
        self.assertEqual(self.post('staff','signin','finish',assertion).status_code,400)
        self.staff.enabled=True;main.db.session.commit();self.session()
        assertion=self.assertion('staff')
        main.PortalPasskey.query.delete();main.db.session.commit()
        self.assertEqual(self.post('staff','signin','finish',assertion).status_code,400)

    def test_passkeys_are_only_on_client_and_admin_portals(self):
        for path in ('/client/login','/admin/login','/admin/owner-login'):
            page = self.client.get(path, base_url=ORIGIN).data
            self.assertLess(page.index(b'data-passkey-action'), page.index(b'data-passkey-alternative'))
            self.assertNotIn(b'data-passkey-auto', page)
        self.assertNotIn(b'data-passkey-action',self.client.get('/admin/pos/staff/login',base_url=ORIGIN).data)
        associations=self.client.get('/.well-known/assetlinks.json',base_url=ORIGIN).get_json()
        self.assertEqual([row['target']['package_name'] for row in associations],['com.clpaints.client.preview'])
        for agent in ('CLPaintsPOSAndroid/0.2 SumUpNative/1',):
            headers={'User-Agent':agent}
            self.assertNotIn(b'data-passkey-action',self.client.get('/client/login',base_url=ORIGIN,headers=headers).data)
            self.assertEqual(self.client.post('/auth/passkeys/client/signin/start',base_url=ORIGIN,headers=headers,json={}).status_code,404)
        self.assertIn(b'data-passkey-action',self.client.get('/client/login',base_url=ORIGIN,headers={'User-Agent':'CLPaintsAndroid/0.2'}).data)

    def test_owner_app_has_visible_setup_button_and_menu_link(self):
        self.session('owner')
        response=self.client.get('/admin/dashboard',base_url=ORIGIN,headers={'User-Agent':'CLPaintsAndroid/0.2'})
        self.assertEqual(response.status_code,200)
        self.assertIn(b'admin-biometric-setup',response.data)
        self.assertIn(b'Set up biometric sign-in',response.data)
        self.assertIn(b'Biometric sign-in / passkeys',response.data)
        self.assertEqual(self.client.get('/account/passkeys/owner',base_url=ORIGIN,headers={'User-Agent':'CLPaintsAndroid/0.2'}).status_code,200)
        self.register('owner')
        response = self.client.get('/admin/dashboard', base_url=ORIGIN)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'admin-biometric-setup', response.data)
        self.assertIn(b'Biometric sign-in / passkeys', response.data)
        self.assertIn(b'/account/passkeys/owner', response.data)

    def test_till_only_staff_cannot_enrol_or_use_existing_passkeys(self):
        self.register('staff')
        self.staff.permissions_json=json.dumps(['pos','pos_manager']);main.db.session.commit()
        self.session('staff')
        self.assertEqual(self.post('staff','enrol','start').status_code,403)
        self.session()
        self.assertEqual(self.post('staff','signin','finish',self.assertion('staff')).status_code,400)

    def test_tampered_signature_and_cross_role_credentials_are_rejected(self):
        self.register();self.session()
        assertion=self.assertion();assertion['credential']['response']['signature']=encoded(b'invalid signature')
        self.assertEqual(self.post('client','signin','finish',assertion).status_code,400)
        assertion=self.assertion('staff')
        self.assertEqual(self.post('staff','signin','finish',assertion).status_code,400)

    def test_successful_setup_automatically_returns_to_app_or_web_portal(self):
        for role in ('client','staff','owner'):
            self.credential_id=('setup-'+role).encode()
            result=self.register(role,app_return=True)
            destination=result.get_json()['next']
            self.assertIn('/auth/app/redirect?setup='+role,destination)
            fallback=self.client.get(destination,base_url=ORIGIN)
            self.assertEqual(fallback.status_code,200)
            self.assertIn(b'Passkey saved',fallback.data)
            self.assertIn(b'intent://setup?role=',fallback.data)
            self.assertIn(b'Return to CL Paints',fallback.data)
            with self.client.session_transaction(base_url=ORIGIN) as state: self.assertNotIn('passkey_setup_request',state)
        self.credential_id=b'ordinary-browser-setup'
        result=self.register('owner')
        self.assertEqual(result.get_json()['next'],'/admin/dashboard')

    def test_failed_setup_does_not_return_to_app_and_reauth_preserves_destination(self):
        self.session('owner')
        self.client.get('/account/passkeys/owner?return_to_app=1',base_url=ORIGIN)
        self.post('owner','enrol','start')
        result=self.post('owner','enrol','finish',{'credential':{}})
        self.assertEqual(result.status_code,400)
        self.assertNotIn('next',result.get_json())
        self.assertEqual(self.client.get('/auth/app/redirect?setup=owner&package=com.clpaints.client.preview',base_url=ORIGIN).status_code,400)
        self.register('owner');self.session()
        self.client.get('/account/passkeys/owner?return_to_app=1',base_url=ORIGIN)
        result=self.post('owner','signin','finish',self.assertion('owner'))
        self.assertIn('/account/passkeys/owner?return_to_app=1',result.get_json()['next'])
        self.assertEqual(self.client.get(result.get_json()['next'],base_url=ORIGIN).status_code,200)

    def begin_browser_login(self, role, credential_role=None, previous_screen=None, counter=1, signin_screen=None, scheme_callback=False):
        self.session()
        if previous_screen:
            self.assertEqual(self.client.get(previous_screen, base_url=ORIGIN).status_code, 302)
        response=self.client.post('/auth/app/begin',base_url=ORIGIN,json={'role':role, 'screen':signin_screen},headers={'Origin':ORIGIN,'X-Passkey-CSRF':'test-token'})
        self.assertEqual(response.status_code,200,response.data)
        next_url=response.get_json()['next']
        if scheme_callback:
            next_url += '&callback=scheme'
        browser=main.app.test_client()
        self.assertEqual(browser.get(next_url,base_url=ORIGIN).status_code,200)
        with browser.session_transaction(base_url=ORIGIN) as state: state['passkey_csrf']='test-token'
        app_client=self.client
        self.client=browser
        try:
            response=self.post(role,'signin','finish',self.assertion(credential_role or role, counter=counter, signin_role=role))
            self.assertEqual(response.status_code,200,response.data)
            if scheme_callback:
                callback = response.json['next']
                self.assertTrue(callback.startswith('/auth/app/return?ticket='))
                self.assertEqual(main.app.test_client().get(callback, base_url=ORIGIN).status_code, 400)
                handoff = browser.get(callback, base_url=ORIGIN)
                self.assertEqual(handoff.status_code, 303)
                self.assertTrue(handoff.location.startswith('clpaintsportal://passkey?ticket='))
            else:
                self.assertIn('/auth/app/redirect?',response.get_json()['next'])
                fallback = browser.get(response.json['next'], base_url=ORIGIN)
                self.assertIn(b'data-passkey-app-return="intent://passkey?', fallback.data)
                self.assertNotIn(b'<h1>Signed in</h1>', fallback.data)
                self.assertNotIn(b'>Return to CL Paints</a>', fallback.data)
                android = browser.get(response.json['next'], base_url=ORIGIN, headers={'User-Agent': 'Mozilla/5.0 (Linux; Android 16)'})
                self.assertEqual(android.status_code, 303)
                self.assertIn('package=com.clpaints.client.preview;end', android.location)
        finally: self.client=app_client
        with browser.session_transaction(base_url=ORIGIN) as state: code=state['app_auth_return_code']
        ticket=main.PortalPasskey.AppLogin.query.one()
        return browser,ticket,code

    def test_common_admin_signin_accepts_staff_and_owner_passkeys(self):
        self.assertIn(b'data-role="work"', self.client.get('/admin/login', base_url=ORIGIN).data)
        for role, destination in (('staff', '/admin/staff'), ('owner', '/admin/dashboard')):
            with self.subTest(role=role):
                self.credential_id = f'work-{role}'.encode()
                self.register(role)
                self.session()
                response = self.post('work', 'signin', 'finish', self.assertion(role, signin_role='work'))
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.json['next'], destination)
                with self.client.session_transaction(base_url=ORIGIN) as state:
                    self.assertEqual(state.get('pos_staff_id'), self.staff.id if role == 'staff' else None)
                    self.assertEqual(bool(state.get('admin_authenticated')), role == 'owner')

    def test_passkey_returns_to_signin_screen_for_all_roles(self):
        for role, endpoint, signin_path, destination in (
            ('client', 'client.login', '/client/login', '/client/bookings?tab=upcoming'),
            ('staff', 'admin_login', '/admin/login', '/admin/bookings?status=Accepted'),
            ('owner', 'admin_owner_login', '/admin/owner-login', '/admin/pos?history_event=unallocated'),
        ):
            with self.subTest(role=role):
                self.credential_id = f'resume-{role}'.encode()
                self.register(role)
                self.session()
                self.assertEqual(self.client.get(destination, base_url=ORIGIN).status_code, 302)
                signin_role = 'work' if role == 'staff' else role
                payload = self.assertion(role, signin_role=signin_role)
                payload['screen'] = endpoint
                result = self.post(signin_role, 'signin', 'finish', payload)
                self.assertEqual(result.json['next'], signin_path)
                confirmation = self.client.get(signin_path, base_url=ORIGIN)
                self.assertEqual(confirmation.status_code, 302)
                self.assertEqual(confirmation.location, destination)
                main.PortalPasskey.AppLogin.query.delete()
                main.db.session.commit()
                _, ticket, code = self.begin_browser_login(
                    signin_role, credential_role=role, previous_screen=destination, counter=2, signin_screen=endpoint,
                    scheme_callback=True,
                )
                complete = self.client.get(f'/auth/app/complete?ticket={ticket.id}&code={code}', base_url=ORIGIN)
                self.assertEqual(complete.location, signin_path)
                confirmation = self.client.get(signin_path, base_url=ORIGIN)
                self.assertEqual(confirmation.status_code, 302)
                self.assertEqual(confirmation.location, destination)

    def test_common_admin_signin_preserves_role_and_enrolment_boundaries(self):
        self.session('owner')
        self.assertEqual(self.post('work', 'enrol', 'start').status_code, 404)
        self.assertEqual(self.client.get('/account/passkeys/work', base_url=ORIGIN).status_code, 404)
        for role in ('client', 'staff'):
            with self.subTest(role=role):
                self.credential_id = f'excluded-work-{role}'.encode()
                self.register(role)
                if role == 'staff':
                    self.staff.permissions_json = json.dumps(['pos'])
                    main.db.session.commit()
                self.session()
                response = self.post('work', 'signin', 'finish', self.assertion(role, signin_role='work'))
                self.assertEqual(response.status_code, 400)
                with self.client.session_transaction(base_url=ORIGIN) as state:
                    self.assertNotIn('pos_staff_id', state)
                    self.assertNotIn('admin_authenticated', state)

    def test_common_admin_browser_handoff_commits_the_verified_role(self):
        for role, destination in (('staff', '/admin/staff'), ('owner', '/admin/dashboard')):
            with self.subTest(role=role):
                main.PortalPasskey.AppLogin.query.delete()
                main.db.session.commit()
                self.credential_id = f'work-app-{role}'.encode()
                self.register(role)
                _, ticket, code = self.begin_browser_login('work', credential_role=role)
                self.assertEqual(ticket.role, role)
                complete = f'/auth/app/complete?ticket={ticket.id}&code={code}'
                result = self.client.get(complete, base_url=ORIGIN)
                self.assertEqual(result.status_code, 302)
                self.assertEqual(result.location, destination)
                with self.client.session_transaction(base_url=ORIGIN) as state:
                    self.assertEqual(state.get('pos_staff_id'), self.staff.id if role == 'staff' else None)
                    self.assertEqual(bool(state.get('admin_authenticated')), role == 'owner')
                self.assertEqual(self.client.get(complete, base_url=ORIGIN).status_code, 400)

    def test_browser_handoff_is_bound_to_original_app_session_and_one_use(self):
        for role in ('client','staff','owner'):
            with self.subTest(role=role):
                main.PortalPasskey.AppLogin.query.delete();main.db.session.commit()
                self.credential_id=('browser-'+role).encode();self.register(role)
                browser,ticket,code=self.begin_browser_login(role)
                complete=f'/auth/app/complete?ticket={ticket.id}&code={code}'
                stranger=main.app.test_client()
                self.assertEqual(stranger.get(complete,base_url=ORIGIN).status_code,400)
                self.assertEqual(browser.get(complete,base_url=ORIGIN).status_code,400)
                self.assertEqual(self.client.get(f'/auth/app/complete?ticket={ticket.id}&code=wrong',base_url=ORIGIN).status_code,400)
                # An initiating client cannot obtain the callback code by polling.
                self.assertEqual(self.client.get(f'/auth/app/return?ticket={ticket.id}',base_url=ORIGIN).status_code,400)
                self.assertEqual(browser.get(f'/auth/app/return?ticket={ticket.id}',base_url=ORIGIN).status_code,200)
                result=self.client.get(complete,base_url=ORIGIN)
                self.assertEqual(result.status_code,302,result.data)
                with self.client.session_transaction(base_url=ORIGIN) as state:
                    self.assertTrue(state.get({'client':'client_id','staff':'pos_staff_id','owner':'admin_authenticated'}[role]))
                    self.assertNotIn('app_auth_verifier',state)
                self.assertEqual(self.client.get(complete,base_url=ORIGIN).status_code,400)

    def test_browser_handoff_expiry_csrf_and_disabled_staff(self):
        self.assertEqual(self.client.post('/auth/app/begin',base_url=ORIGIN,json={'role':'owner'}).status_code,400)
        self.register('staff');browser,ticket,code=self.begin_browser_login('staff')
        self.staff.enabled=False;main.db.session.commit()
        self.assertEqual(self.client.get(f'/auth/app/complete?ticket={ticket.id}&code={code}',base_url=ORIGIN).status_code,403)
        self.staff.enabled=True;ticket.expires=datetime.utcnow()-timedelta(seconds=1);main.db.session.commit()
        self.assertEqual(self.client.get(f'/auth/app/complete?ticket={ticket.id}&code={code}',base_url=ORIGIN).status_code,400)

    def test_browser_handoff_unapproved_ticket_and_till_cannot_sign_in(self):
        self.session()
        headers={'Origin':ORIGIN,'X-Passkey-CSRF':'test-token'}
        response=self.client.post('/auth/app/begin',base_url=ORIGIN,json={'role':'owner'},headers=headers)
        self.assertEqual(response.status_code,200)
        ticket=main.PortalPasskey.AppLogin.query.one()
        self.assertIsNone(ticket.principal_id)
        self.assertEqual(self.client.get(f'/auth/app/complete?ticket={ticket.id}&code=fake',base_url=ORIGIN).status_code,400)
        headers['User-Agent']='CLPaintsPOSAndroid/0.2'
        self.assertEqual(self.client.post('/auth/app/begin',base_url=ORIGIN,json={'role':'owner'},headers=headers).status_code,404)

    def test_pos_browser_handoff_reuses_existing_admin_passkeys_on_original_origin(self):
        pos_origin = 'https://my.clpaints.com'
        agent = 'Mozilla/5.0 (Linux; Android 16) CLPaintsPOSAndroid/0.3.2 SumUpNative/2 CLPaintsPOSPasskeys/1 com.clpaints.pos.preview'
        for role, destination in (('staff', '/admin/staff'), ('owner', '/admin/dashboard')):
            with self.subTest(role=role):
                self.credential_id = ('pos-'+role).encode()
                self.register(role)
                pos = main.app.test_client()
                page = pos.get('/admin/login', base_url=pos_origin, headers={'User-Agent':agent})
                self.assertIn(b'data-passkey-pos-browser', page.data)
                self.assertIn(b'data-passkey-action',pos.get('/admin/pos/staff/login',base_url=pos_origin,headers={'User-Agent':agent}).data)
                self.assertNotIn(b'data-passkey-action',pos.get('/client/login',base_url=pos_origin,headers={'User-Agent':agent}).data)
                with pos.session_transaction(base_url=pos_origin) as state: csrf = state['passkey_csrf']
                headers = {'User-Agent':agent, 'Origin':pos_origin, 'X-Passkey-CSRF':csrf}
                # A supported marker is not permission to open a client account or to change reader identity.
                self.assertEqual(pos.post('/auth/app/begin', base_url=pos_origin, headers=headers, json={'role':'client'}).status_code,400)
                self.assertEqual(pos.post('/auth/app/begin', base_url=pos_origin, headers={**headers,'Origin':'https://evil.example'}, json={'role':'work'}).status_code,400)
                self.assertEqual(pos.post('/auth/app/begin', base_url=pos_origin, headers=headers, json={'role':'work','package':'com.clpaints.client.preview'}).status_code,400)
                response = pos.post('/auth/app/begin',base_url=pos_origin,headers=headers,json={'role':'work'})
                self.assertEqual(response.status_code,200,response.data)
                next_url=response.json['next']
                self.assertTrue(next_url.startswith(ORIGIN+'/auth/app/browser?ticket='))
                browser=main.app.test_client()
                self.assertEqual(browser.get(next_url+'&callback=scheme').status_code,200)
                with browser.session_transaction(base_url=ORIGIN) as state: state['passkey_csrf']='test-token'
                original=self.client; self.client=browser
                try:
                    result=self.post('work','signin','finish',self.assertion(role, signin_role='work'))
                finally:
                    self.client=original
                self.assertEqual(result.status_code,200,result.data)
                handoff=browser.get(result.json['next'],base_url=ORIGIN)
                self.assertTrue(handoff.location.startswith('clpaintspos://passkey?'))
                complete='/auth/app/complete?'+handoff.location.split('?',1)[1]
                self.assertEqual(main.app.test_client().get(complete,base_url=pos_origin,headers={'User-Agent':agent}).status_code,400)
                self.assertEqual(pos.get(complete,base_url=pos_origin,headers={'User-Agent':agent.replace('.pos.preview','.pos')}).status_code,400)
                self.assertEqual(pos.get(complete,base_url=pos_origin,headers={'User-Agent':'CLPaintsPOSAndroid/0.3.1'}).status_code,404)
                result=pos.get(complete,base_url=pos_origin,headers={'User-Agent':agent})
                self.assertEqual(result.status_code,302,result.data)
                self.assertEqual(result.location,destination)
                with pos.session_transaction(base_url=pos_origin) as state:
                    self.assertEqual(state.get('pos_staff_id'),self.staff.id if role=='staff' else None)
                    self.assertEqual(bool(state.get('admin_authenticated')),role=='owner')
                    self.assertNotIn('app_auth_verifier',state)
                self.assertEqual(pos.get(complete,base_url=pos_origin,headers={'User-Agent':agent}).status_code,400)
                main.PortalPasskey.AppLogin.query.delete();main.db.session.commit()

    def test_pos_passkey_setup_links_keep_original_origin_and_role(self):
        pos_origin='https://my.clpaints.com'
        agent='CLPaintsPOSAndroid/0.3.2 SumUpNative/2 CLPaintsPOSPasskeys/1 com.clpaints.pos.preview'
        pos=main.app.test_client()
        now=datetime.utcnow().timestamp()
        with pos.session_transaction(base_url=pos_origin) as state:
            state.update(admin_authenticated=True,admin_signed_in_at=now,admin_last_activity=now)
        page=pos.get('/admin/dashboard',base_url=pos_origin,headers={'User-Agent':agent})
        self.assertIn((ORIGIN+'/account/passkeys/owner?return_to_app=1&amp;app_package=com.clpaints.pos.preview').encode(),page.data)
        self.assertEqual(pos.get('/account/passkeys/owner',base_url=pos_origin,headers={'User-Agent':agent}).status_code,404)
        self.session('owner')
        self.assertEqual(self.client.get('/account/passkeys/owner?return_to_app=1&app_package=com.clpaints.pos.preview',base_url=ORIGIN).status_code,200)
        self.assertEqual(self.client.get('/account/passkeys/client?return_to_app=1&app_package=com.clpaints.pos.preview',base_url=ORIGIN).status_code,400)
        # Native POS is never a WebAuthn ceremony origin, preserving the RP check.
        self.assertEqual(pos.post('/auth/passkeys/owner/signin/start',base_url=pos_origin,headers={'User-Agent':agent,'Origin':pos_origin},json={}).status_code,404)

    def test_pos_report_permissions_remain_server_enforced(self):
        origin='https://my.clpaints.com'
        headers={'User-Agent':'CLPaintsPOSAndroid/0.3.2 SumUpNative/2 CLPaintsPOSPasskeys/1 com.clpaints.pos.preview'}
        pos=main.app.test_client()
        now=datetime.utcnow().timestamp()
        with pos.session_transaction(base_url=origin) as state:
            state.update(pos_staff_id=self.staff.id,pos_signed_in_at=now,pos_last_activity=now)
        self.assertEqual(pos.get('/admin/reports',base_url=origin,headers=headers).status_code,403)
        self.staff.permissions_json=json.dumps(['bookings','reports','pos']);main.db.session.commit()
        self.assertEqual(pos.get('/admin/reports',base_url=origin,headers=headers).status_code,200)

    def test_browser_handoff_schema_upgrade_is_repeatable(self):
        from portal_passkeys import ensure_schema
        with main.db.engine.begin() as connection:
            connection.exec_driver_sql('ALTER TABLE passkey_app_login DROP COLUMN code_hash')
        ensure_schema(main.db);ensure_schema(main.db)
        main.db.session.add(main.PortalPasskey.AppLogin(id='migration-test',role='owner',verifier_hash='hash',code_hash='new-column',expires=datetime.utcnow()+timedelta(minutes=1)))
        main.db.session.commit()
        self.assertEqual(main.PortalPasskey.AppLogin.query.one().code_hash,'new-column')

    def test_browser_handoff_limits_pending_requests_and_does_not_cache_codes(self):
        source=hashlib.sha256(b'127.0.0.1').hexdigest()
        for number in range(30):
            main.db.session.add(main.PortalPasskey.AppLogin(id=f'pending-{number}',role='owner',verifier_hash='hash',source=source,expires=datetime.utcnow()+timedelta(minutes=1)))
        main.db.session.commit()
        response=self.client.post('/auth/app/begin',base_url=ORIGIN,json={'role':'owner'},headers={'Origin':ORIGIN,'X-Passkey-CSRF':'test-token'})
        self.assertEqual(response.status_code,429)
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.assertEqual(response.headers['Referrer-Policy'],'no-referrer')


if __name__ == '__main__':
    unittest.main()
