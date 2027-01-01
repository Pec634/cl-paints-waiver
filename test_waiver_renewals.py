import re
import unittest
import json
from datetime import datetime
from werkzeug.security import generate_password_hash
from datetime import timedelta
from test_social_waiver import SocialWaiverTest, main, SUBMIT
from waiver_renewals import utcnow

class RenewalTest(unittest.TestCase):
    def setUp(self):
        self.fixture=SocialWaiverTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.public=self.fixture.public
        self.admin=self.fixture.admin
        self.data=self.fixture.data()
        self.data['participants'].append(dict(self.data['participants'][0],first_name='Sibling'))
        self.assertEqual(self.public.post(SUBMIT,json=self.data,headers=self.fixture.form()).status_code,200)
        self.original=main.Waiver.query.one()
        self.person=self.original.participants[0]
        self.person.age=2
        main.db.session.commit()
        self.fixture.send.reset_mock()
        self.path=f'/admin/waivers/renew/participant/{self.person.id}'
        self.payload=self.fixture.data()
        self.payload['participants'][0]['age']=3
    def invite(self,path=None):
        r=self.admin.post(path or self.path,data={'csrf_token':'admin-token'})
        self.assertEqual(r.status_code,200,r.data[:500])
        token=re.search(rb'/waiver/renew/([A-Za-z0-9_-]{43})',r.data).group(1).decode()
        self.fixture.send.assert_not_called()
        return token
    def form(self,token):
        r=self.public.get('/waiver/renew/'+token)
        self.assertEqual(r.status_code,200)
        self.assertIn(b'Renew your face painting waiver',r.data)
        self.assertNotIn(b'test@example.com',r.data)
        self.assertNotIn(b'Child Adult',r.data)
        self.assertIn('no-store',r.headers['Cache-Control'])
        self.assertIn('no-referrer',r.headers['Referrer-Policy'])
        return {'X-CSRF-Token':re.search(rb'data-csrf-token="([^"]+)"',r.data).group(1).decode()}
    def submit(self,token,data,headers):
        return self.public.post('/api/waivers/renew/'+token,json=data,headers=headers)
    def test_renewal_preserves_original_and_links_new_consent(self):
        r=self.admin.get(self.path)
        self.assertEqual(r.status_code,200)
        self.assertIn(b'Generate renewal link',r.data)
        self.assertEqual(main.WaiverRenewal.query.count(),0)
        self.assertEqual(self.public.get(self.path).status_code,302)
        self.assertEqual(self.admin.post(self.path,data={'csrf_token':'wrong'}).status_code,400)
        old_terms=self.original.terms_snapshot
        token=self.invite()
        headers=self.form(token)
        self.assertEqual(self.submit(token,self.payload,{}).status_code,400)
        self.assertEqual(self.submit(token,self.payload|{'responsible_email':'else@example.com'},headers).status_code,400)
        bad=self.fixture.data()
        bad['participants'][0]['first_name']='Different'
        self.assertEqual(self.submit(token,bad,headers).status_code,400)
        bad=self.fixture.data()
        bad['participants'][0]['age']=2
        self.assertEqual(self.submit(token,bad,headers).status_code,400)
        bad=self.fixture.data()
        bad['participants']*=2
        self.assertEqual(self.submit(token,bad,headers).status_code,400)
        self.assertEqual(main.Waiver.query.count(),1)
        self.assertEqual(self.submit(token,self.payload,headers).status_code,200)
        r=main.WaiverRenewal.query.one()
        self.assertEqual(r.source_participant_id,self.person.id)
        self.assertEqual(r.renewed_waiver.participants[0].age,3)
        self.assertEqual(self.original.terms_snapshot,old_terms)
        self.assertEqual(self.person.age,2)
        self.assertEqual(self.original.participants[1].age,8)
        self.assertEqual(len(self.original.participants),2)
        self.assertEqual(self.public.get('/waiver/renew/'+token).status_code,410)
        self.assertEqual(self.submit(token,self.payload,headers).status_code,410)
        self.assertEqual(self.admin.post(self.path,data={'csrf_token':'admin-token'}).status_code,409)
        self.assertIn(b'Renewal completed',self.admin.get(self.path).data)
        self.assertEqual(self.admin.post(f'/admin/waivers/{self.original.id}/delete',headers={'X-CSRF-Token':'admin-token'}).status_code,409)
        self.fixture.send.assert_called_once()
    def test_reissue_and_expiry(self):
        first=self.invite()
        second=self.invite()
        self.assertNotEqual(first,second)
        self.assertEqual(self.public.get('/waiver/renew/'+first).status_code,410)
        r=main.WaiverRenewal.query.filter_by(revoked_at=None).one()
        r.expires_at=utcnow()-timedelta(seconds=1)
        main.db.session.commit()
        self.assertEqual(self.public.get('/waiver/renew/'+second).status_code,410)
    def test_pos_and_search_offer_renewal(self):
        for path in (f'/admin/waivers/{self.original.id}',f'/admin/pos/waivers/{self.original.id}','/admin/participants?q=Child+Adult'):
            r=self.admin.get(path)
            self.assertEqual(r.status_code,200)
            self.assertIn(b'Renew waiver',r.data)
        self.assertIn('Renew waiver',self.admin.get('/admin/pos/waivers',query_string={'q':'Child Adult'}).json['html'])
    def test_legacy_renewal_and_staff_access(self):
        Batch=main.record_import_models[0]
        batch=Batch(id='synthetic-renewal',owner='admin',kind='waivers',filename='example.csv',payload='{}',expires_at=utcnow()+timedelta(days=1))
        main.db.session.add(batch)
        main.db.session.flush()
        legacy=main.LegacyWaiver(import_key='synthetic-legacy',batch_id=batch.id,filename='example.csv',row_number=2,
            values={'source_reference':'LEGACY-EXAMPLE','responsible_email':'test@example.com'},source_data={},search_text='legacy-example')
        main.db.session.add(legacy)
        main.db.session.commit()
        path=f'/admin/waivers/renew/legacy/{legacy.id}'
        access=main.app.extensions['pos_access']
        digest=generate_password_hash('2468')
        staff=access.Staff(username='renewal-staff',name='Renewal staff',role='cashier',enabled=True,password_hash=digest,pin_hash=digest,pin_digest=access.pin_digest('2468'),permissions_json='["pos"]')
        main.db.session.add(staff);main.db.session.commit()
        client=main.app.test_client()
        with client.session_transaction() as state:
            state.update(pos_staff_id=staff.id,pos_last_activity=datetime.utcnow().timestamp(),pos_signed_in_at=datetime.utcnow().timestamp(),client_csrf='staff-token')
        self.assertEqual(client.get(self.path).status_code,200)
        self.assertEqual(client.get(path).status_code,403)
        staff.permissions_json='["waivers"]';main.db.session.commit()
        self.assertEqual(client.get(self.path).status_code,200)
        self.assertEqual(client.get(path).status_code,200)
        staff.permissions_json='["bookings"]';main.db.session.commit()
        self.assertEqual(client.get(self.path).status_code,403)
        token=self.invite(path)
        headers=self.form(token)
        self.assertEqual(self.submit(token,self.payload,headers).status_code,200)
        record=main.WaiverRenewal.query.one()
        self.assertEqual(record.source_legacy_id,legacy.id)
        self.assertIsNone(record.source_participant_id)
        self.assertEqual(legacy.values,{'source_reference':'LEGACY-EXAMPLE','responsible_email':'test@example.com'})
