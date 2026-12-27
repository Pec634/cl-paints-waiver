from datetime import datetime
import unittest
from unittest.mock import patch
from sqlalchemy import inspect, text
import test_social_waiver as fixtures
import test_kiosk as kiosk_fixtures

main=fixtures.main


class WaiverAllergyTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SocialWaiverTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.admin=self.fixture.admin
        self.public=self.fixture.public

    def data(self):
        return self.fixture.data(participants=[
            dict(first_name='Allergy', last_name='Example', age=8, gender='Gender Neutral', allergy_status='yes', allergy_details='Latex', allergy_consent=True),
            dict(first_name='No', last_name='Example', age=9, gender='Gender Neutral', allergy_status='no', allergy_consent=True),
            dict(first_name='Another', last_name='Example', age=10, gender='Female', allergy_status='yes', allergy_details='Fragrance', allergy_consent=True),
        ])

    def test_public_and_social_waivers_flag_only_in_authenticated_search(self):
        event=main.Event(name='Public example', status='Open', event_date=main.uk_today())
        main.db.session.add(event)
        main.db.session.commit()
        page=self.public.get(f'/waiver/event/{event.id}')
        self.assertIn(b'data-field="allergy_status"',page.data)
        self.assertEqual(self.public.post(f'/api/waivers/event/{event.id}',json=self.data()).status_code,200)
        self.assertEqual(self.public.post(fixtures.SUBMIT,json=self.data(),headers=self.fixture.form()).status_code,200)
        for waiver in main.Waiver.query.all():
            self.assertEqual([p.allergy_status for p in waiver.participants],['yes','no','yes'])
            self.assertEqual([p.allergy_details for p in waiver.participants],['Latex',None,'Fragrance'])
            self.assertEqual([p.allergy_consent_version for p in waiver.participants],['2026-12-24-v2','2026-12-24-v2','2026-12-24-v2'])
            for path in (f'/admin/pos/waivers/{waiver.id}',f'/admin/waivers/{waiver.id}'):
                result=self.admin.get(path)
                self.assertEqual(result.status_code,200)
                self.assertIn(b'Allergy declared',result.data)
                self.assertIn('no-store',result.headers['Cache-Control'])
                self.assertEqual(self.public.get(path).status_code,302)
        for path in ('/admin/participants?q=Allergy+Example','/admin/search?q=Allergy+Example','/admin/pos/waivers?q=Allergy+Example'):
            result=self.admin.get(path)
            self.assertEqual(result.status_code,200)
            payload=result.json['html'] if path.startswith('/admin/pos/') else result.get_data(as_text=True)
            self.assertIn('Allergy declared',payload)
            self.assertIn('Allergy Example',payload)
            self.assertIn('Latex',payload)
            if not path.startswith('/admin/search'):
                self.assertIn('No known allergies declared',payload)
                self.assertIn('Fragrance',payload)
        email=self.fixture.send.call_args.args[0]['text']
        self.assertNotIn('Allergy declared',email)
        self.assertNotIn('allergy_status',email)
        self.assertNotIn('Latex',email)

    def test_staff_ingredient_matching_is_conservative_and_private(self):
        data = self.data()
        data['participants'][0]['allergy_details'] = 'Lanolin, CI 15850, avocado and acacia gum'
        data['participants'][2]['allergy_details'] = 'Latex and unknown sensitivity'
        self.assertEqual(self.public.post(fixtures.SUBMIT, json=data, headers=self.fixture.form()).status_code, 200)
        waiver = main.Waiver.query.one()
        for path in (f'/admin/pos/waivers/{waiver.id}', f'/admin/waivers/{waiver.id}',
                     '/admin/participants?q=Allergy+Example', '/admin/search?q=Allergy+Example',
                     '/admin/pos/waivers?q=Allergy+Example'):
            result = self.admin.get(path)
            self.assertEqual(result.status_code, 200)
            body = result.json['html'] if path == '/admin/pos/waivers?q=Allergy+Example' else result.get_data(as_text=True)
            self.assertIn('Potential ingredient match', body)
            self.assertIn('PEG-75 lanolin', body)
            self.assertIn('Fusion Body Art', body)
            self.assertIn('Mehron Paradise AQ', body)
            self.assertIn('Avocado oil', body)
            self.assertIn('May be present depending on the colour', body)
            self.assertIn('CI 15850', body)
            self.assertIn('Allergy Example', body)
            if not path.startswith('/admin/search'):
                self.assertIn('No direct ingredient match identified; safety not confirmed', body)
                self.assertIn('cannot guarantee its products are latex-free', body)
            self.assertNotIn('safe to paint', body)
        self.assertEqual(self.public.get(f'/admin/pos/waivers/{waiver.id}').status_code, 302)
        self.assertNotIn('Lanolin', self.fixture.send.call_args.args[0]['text'])

    def test_customer_completion_returns_only_aggregate_warning(self):
        event = main.Event(name='Public example', status='Open', event_date=main.uk_today())
        main.db.session.add(event)
        main.db.session.commit()
        paths = [f'/api/waivers/event/{event.id}', fixtures.SUBMIT]
        for path in paths:
            for declared, details, expected in [('yes', 'Lanolin', 'match'), ('yes', 'Latex', 'review'), ('no', '', 'none')]:
                data = self.fixture.data(participants=[
                    dict(first_name='Customer', last_name='Sample', age=8, gender='Female',
                         allergy_status=declared, allergy_details=details, allergy_consent=True)])
                result = self.public.post(path, json=data, headers=self.fixture.form())
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json['allergy_review'], expected)
                self.assertIn('no-store', result.headers['Cache-Control'])
                self.assertNotIn('allergy_details', result.json)
                self.assertNotIn('Lanolin', result.get_data(as_text=True))
                self.assertNotIn('Latex', self.fixture.send.call_args.args[0]['text'])
        page = self.public.get('/waiver/social-media')
        self.assertIn(b'id="waiver-allergy-match" role="alert" tabindex="-1" hidden', page.data)
        self.assertIn(b'id="waiver-allergy-review" role="alert" tabindex="-1" hidden', page.data)

    def test_declined_missing_and_unconsented_answers(self):
        headers=self.fixture.form()
        data=self.data()
        data['participants'][0]['allergy_consent']=False
        self.assertEqual(self.public.post(fixtures.SUBMIT,json=data,headers=headers).status_code,400)
        data['participants'][0]['allergy_status']='details of private health'
        self.assertEqual(self.public.post(fixtures.SUBMIT,json=data,headers=headers).status_code,400)
        data=self.data()
        for value in ('', ' '*8, 'x'*251, 123):
            data['participants'][0]['allergy_details']=value
            self.assertEqual(self.public.post(fixtures.SUBMIT,json=data,headers=headers).status_code,400)
        self.assertEqual(main.Waiver.query.count(),0)
        # Neither an unanswered question nor private discussion can be submitted as a completed online declaration.
        missing=self.fixture.data()
        missing['participants'][0].pop('allergy_status')
        self.assertEqual(self.public.post(fixtures.SUBMIT,json=missing,headers=headers).status_code,400)
        missing['participants'][0]['allergy_status']='discuss'
        self.assertEqual(self.public.post(fixtures.SUBMIT,json=missing,headers=headers).status_code,400)
        self.assertEqual(self.public.post(fixtures.SUBMIT,json=self.fixture.data(),headers=headers).status_code,200)
        person=main.Participant.query.one()
        # A pre-change historical record is still unknown, not falsely recorded as no allergies.
        person.allergy_status=None
        person.allergy_consent_version=None
        main.db.session.commit()
        self.assertIsNone(person.allergy_status)
        self.assertIsNone(person.allergy_consent_version)
        self.assertIsNone(person.allergy_details)
        result=self.admin.get('/admin/pos/waivers?q=Child+Adult').json['html']
        self.assertIn('Allergy status not recorded',result)
        self.assertNotIn('No known allergies declared',result)

    def test_account_and_till_waivers_use_same_validation(self):
        client=self.fixture.fixture.client
        self.fixture.fixture.signup()
        page=client.get('/client/waivers/new')
        self.assertIn(b'data-field="allergy_status"',page.data)
        headers={'X-CSRF-Token':self.fixture.fixture.csrf(client)}
        result=client.post('/api/waivers/account',json=self.data(),headers=headers)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json['allergy_review'],'match')
        self.assertEqual(main.Waiver.query.one().participants[0].allergy_status,'yes')
        import re
        page=self.admin.get('/admin/pos/waivers/new?embedded=1')
        self.assertIn(b'data-field="allergy_status"',page.data)
        headers={header:re.search(rb'data-'+field+rb'="([^"]+)"',page.data).group(1).decode()
                 for field,header in ((b'csrf-token','X-CSRF-Token'),(b'pos-waiver-token','X-Waiver-Token'))}
        result=self.admin.post('/admin/pos/waivers/new',json=self.data(),headers=headers)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json['allergy_review'],'match')
        self.assertIn(b'id="posWaiverContinueAfterReview" hidden',page.data)
        self.assertEqual(main.Waiver.query.count(),2)
        self.assertEqual(main.Participant.query.filter_by(allergy_status='yes').count(),4)

    def test_owner_can_remove_allergy_answer_without_removing_waiver(self):
        self.assertEqual(self.public.post(fixtures.SUBMIT,json=self.data(),headers=self.fixture.form()).status_code,200)
        waiver=main.Waiver.query.one()
        person=waiver.participants[0]
        path=f'/admin/waivers/{waiver.id}/participant/{person.id}/clear-allergy'
        self.assertEqual(self.admin.post(path,data={'csrf_token':'wrong','confirmed':'yes'}).status_code,400)
        self.assertEqual(self.admin.post(path,data={'csrf_token':'admin-token'}).status_code,400)
        self.assertEqual(person.allergy_status,'yes')
        self.assertEqual(self.admin.post(path,data={'csrf_token':'admin-token','confirmed':'yes'}).status_code,302)
        self.assertIsNone(person.allergy_status)
        self.assertIsNone(person.allergy_consent_version)
        self.assertIsNone(person.allergy_details)
        self.assertEqual(main.Waiver.query.count(),1)
        self.assertEqual(main.Participant.query.count(),3)


class KioskAllergyTest(unittest.TestCase):
    def test_kiosk_new_waiver_uses_private_flags(self):
        fixture=kiosk_fixtures.KioskTest()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        item=main.db.session.get(main.KioskSession,fixture.kiosk_id)
        fixture.admin.post('/kiosk/new-waiver',data={'csrf_token':item.csrf})
        page=fixture.admin.get('/kiosk/customer')
        self.assertIn(b'data-field="allergy_status"',page.data)
        item=main.db.session.get(main.KioskSession,fixture.kiosk_id)
        payload=dict(responsible_first_name='Demo',responsible_last_name='Guardian',responsible_email='example@example.com',
            signature_text='Demo Guardian',liability_acknowledged=True,responsible_authority=True,responsible_accuracy=True,
            participants=[dict(first_name='Example',last_name='Participant',age=8,gender='Female',allergy_status='yes',allergy_details='Latex',allergy_consent=True)])
        with patch.object(main,'send_portal_email',return_value={}):
            result=fixture.admin.post('/kiosk/submit',json=payload,headers={'X-CSRF-Token':item.csrf})
        self.assertEqual(result.status_code,200)
        self.assertEqual(main.Participant.query.filter_by(allergy_status='yes').count(),1)
        page=fixture.admin.get('/kiosk/customer')
        self.assertNotIn(b'Allergy declared',page.data)
        self.assertIn(b'Allergy review required',page.data)
        self.assertNotIn(b'Latex',page.data)
        person=main.Participant.query.filter_by(allergy_status='yes').one()
        person.allergy_details='Lanolin'
        main.db.session.commit()
        page=fixture.admin.get('/kiosk/customer')
        self.assertIn(b'Potential allergy match', page.data)
        self.assertNotIn(b'Lanolin', page.data)
        self.assertIn('no-store',page.headers['Cache-Control'])
