import unittest
import test_social_waiver as social
import test_pos_waiver as till
import test_kiosk as kiosk

main=social.main

class WaiverMinimumAgeTest(unittest.TestCase):
    def setUp(self):
        self.fixture=social.SocialWaiverTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.event=main.Event(name='Age policy test',status='Open',event_date=main.uk_today())
        main.db.session.add(self.event)
        main.db.session.commit()
    def payload(self,age):
        data=self.fixture.data()
        data['participants'][0]['age']=age
        return data
    def test_public_social_and_account_reject_underage_and_fractional(self):
        account=self.fixture.fixture.signup(email='client@example.com')
        account_client=self.fixture.fixture.client
        account_client.get('/client/waivers/new')
        with account_client.session_transaction() as s:csrf=s['client_csrf']
        for client,path,headers in [(self.fixture.public,f'/api/waivers/event/{self.event.id}',{}),
                (self.fixture.public,social.SUBMIT,self.fixture.form()),
                (account_client,'/api/waivers/account',{'X-CSRF-Token':csrf})]:
            for age in (0,1,2,2.9,3.1,True,None,'2.5','x'):
                with self.subTest(path=path,age=age):
                    res=client.post(path,json=self.payload(age),headers=headers)
                    self.assertEqual(res.status_code,400,res.data)
                    if age in (0,1,2) and not isinstance(age,bool):
                        self.assertIn(b'UNDER 2' if age<2 else b'UNDER 3',res.data)
            self.assertEqual(main.Waiver.query.count(),0)
        self.fixture.send.assert_not_called()
        self.assertEqual(self.fixture.public.post(social.SUBMIT,json=self.payload(3),headers=self.fixture.form()).status_code,200)
        waiver=main.Waiver.query.one()
        self.assertEqual(waiver.terms_version,'2027-01-01')
        self.assertIn('children under 3 years',waiver.terms_snapshot)
    def test_form_and_historical_waiver_warnings(self):
        for path in (social.PUBLIC,f'/waiver/event/{self.event.id}'):
            markup=self.fixture.public.get(path).data
            self.assertIn(b'Face painting is for ages 3 and over',markup)
            self.assertIn(b'min="3" max="120"',markup)
            self.assertIn(b'data-age-warning',markup)
        data=self.payload(3)
        for name in ['Two','Three']:
            data['participants'].append(dict(data['participants'][0],first_name=name))
        self.assertEqual(self.fixture.public.post(social.SUBMIT,json=data,headers=self.fixture.form()).status_code,200)
        waiver=main.Waiver.query.one()
        for person, age in zip(waiver.participants,(1,2,3)):
            person.age=age
        main.db.session.commit()
        for path in (f'/admin/waivers/{waiver.id}',f'/admin/pos/waivers/{waiver.id}',
                '/admin/participants?q=Child+Adult','/admin/search?q=Child+Adult',
                f'/admin/pos/waivers?waiver_id={waiver.id}'):
            r=self.fixture.admin.get(path)
            self.assertEqual(r.status_code,200,r.data[:300])
            body=r.json['html'] if path.startswith('/admin/pos/waivers?') else r.get_data(as_text=True)
            self.assertIn('UNDER 2 at signing',body,path)
            self.assertIn('UNDER 3 at signing',body,path)
        html=self.fixture.admin.get(f'/admin/pos/waivers?waiver_id={waiver.id}').json['html']
        self.assertIn(f'<option value="{waiver.participants[0].id}" data-age-eligible="false"',html)
        self.assertIn(f'<option value="{waiver.participants[1].id}" data-age-eligible="false"',html)
        self.assertIn(f'<option value="{waiver.participants[2].id}"',html)
        self.assertEqual(self.fixture.public.get(f'/admin/waivers/{waiver.id}').status_code,302)

class TillMinimumAgeTest(unittest.TestCase):
    def setUp(self):
        self.fixture=till.PosWaiverTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
    def test_staff_form_and_api(self):
        _, headers=self.fixture.form()
        data=self.fixture.data()
        data['participants'][0]['age']=1
        self.assertEqual(self.fixture.admin.post(till.WAIVER_URL,json=data,headers=headers).status_code,400)
        data['participants'][0]['age']=2
        self.assertEqual(self.fixture.admin.post(till.WAIVER_URL,json=data,headers=headers).status_code,400)
        data['participants'][0]['age']=3
        self.assertEqual(self.fixture.admin.post(till.WAIVER_URL,json=data,headers=headers).status_code,200)

class KioskMinimumAgeTest(unittest.TestCase):
    def setUp(self):
        self.fixture=kiosk.KioskTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
    def test_legacy_underage_member_visible_but_not_confirmable(self):
        old=self.fixture.fixture.person
        old.age=1
        valid=self.fixture.fixture.other
        valid.age=3
        main.db.session.commit()
        item=main.db.session.get(main.KioskSession,self.fixture.kiosk_id)
        client=self.fixture.admin
        client.post('/kiosk/lookup-id',data={'csrf_token':item.csrf,'reference':self.fixture.fixture.waiver.public_reference})
        page=client.get('/kiosk/customer')
        self.assertIn(b'UNDER 2 at signing',page.data)
        self.assertIn(f'name="member_id" value="{old.id}" disabled'.encode(),page.data)
        self.assertEqual(client.post('/kiosk/confirm-members',data={'csrf_token':item.csrf,'member_id':old.id}).status_code,400)
        client.post('/kiosk/confirm-members',data={'csrf_token':item.csrf,'member_id':valid.id})
        self.assertIn(b'Waiver members confirmed',client.get('/kiosk/customer').data)
