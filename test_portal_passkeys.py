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

    def register(self, role='client'):
        self.session(role)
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

    def assertion(self, role='client', counter=1, uv=True, origin=ORIGIN):
        start = self.post(role,'signin','start')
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
            self.assertIn(b'data-passkey-action', self.client.get(path,base_url=ORIGIN).data)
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


if __name__ == '__main__':
    unittest.main()
