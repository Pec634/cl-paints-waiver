from datetime import datetime, time, timedelta, timezone
import json
import unittest
from urllib.parse import urlparse
from unittest.mock import patch

import test_loyalty as fixtures
from event_display import display_payload, public_prices
from event_countdown import UK, timing_payload
main = fixtures.main

class EventDisplayTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LoyaltyTest(); self.fixture.setUp()
        self.event, _ = self.fixture.event()
        self.event.start_time,self.event.finish_time=time(0),time(23,59)
        self.event.name='Wool Market test';self.event.event_address='PRIVATE ADDRESS TEST'
        main.db.session.add_all([main.PosProduct(name='Small Face Paint',price=3.5),main.PosProduct(name='Large Face Paint',price=5),main.PosProduct(name='Private till item',price=100)])
        main.db.session.commit()
        self.path=f'/admin/events/{self.event.id}/customer-display';self.control=self.path+'-controls';self.till=f'/admin/pos/customer-display/{self.event.id}/controls'
        self.admin=self.fixture.admin;self.anon=main.app.test_client();self.headers={'Accept':'application/json'}
        self.url=urlparse(self.admin.get(self.path).location).path
    def tearDown(self):self.fixture.tearDown()
    def getstate(self):return self.anon.get(self.url+'/status').json
    def post(self,path=None,**data):return self.admin.post(path or self.control,data=dict(csrf_token='admin-token',**data),headers=self.headers)
    def test_launch_and_privacy(self):
        self.assertEqual(self.anon.get(self.path).status_code,302)
        self.assertIn(self.path.encode(),self.admin.get('/admin/events').data)
        self.assertIn(self.control.encode(),self.admin.get('/admin/events').data)
        page=self.anon.get(self.url);self.assertEqual(page.status_code,200)
        self.assertIn(b'Wool Market test',page.data);self.assertNotIn(b'PRIVATE ADDRESS TEST',page.data);self.assertNotIn(b'Private till item',page.data);self.assertNotIn(b'/admin/pos',page.data)
        response=self.anon.get(self.url+'/status');self.assertEqual(response.headers['Cache-Control'],'private, no-store');self.assertEqual(response.headers['Referrer-Policy'],'no-referrer')
        self.assertEqual(response.json['prices'],[{'label':'Small face paint','price':'£3.50'},{'label':'Large face paint','price':'£5.00'}])
        self.assertEqual(self.anon.get('/event-display/fake-token/status').status_code,404)
        self.assertEqual(self.anon.get(self.url+'x/status').status_code,404)
        self.assertNotIn('mode',response.json)
        self.event.status='Archived';main.db.session.commit();self.assertEqual(self.anon.get(self.url+'/status').status_code,404)
    def test_age_policy_stays_visible_in_all_layouts_with_options_hidden(self):
        for layout in ('balanced','qr_focus','event_focus'):
            self.post(action='preferences',advanced_display='1',layout=layout,
                      starting_soon_minutes='15',closing_soon_minutes='15')
            page=self.anon.get(self.url)
            self.assertEqual(page.status_code,200)
            self.assertIn(b'id="display-age-policy"><strong>Face painting for ages 3 and over</strong>',page.data)
            self.assertIn(b'id="prices" aria-label="Face painting prices" hidden',page.data)

    def test_status_timing_and_overrides(self):
        day=self.event.event_date;timing=timing_payload(day,time(12),time(15))
        def state(h,m,**options):return display_payload(self.event,timing,[],datetime.combine(day,time(h,m),UK).astimezone(timezone.utc),options)['status']
        self.assertEqual(state(11,44),'Closed');self.assertEqual(state(11,45),'Starting Soon');self.assertEqual(state(11,59),'Starting Soon');self.assertEqual(state(12,0),'Open');self.assertEqual(state(14,44),'Open');self.assertEqual(state(14,45),'Closing Soon');self.assertEqual(state(15,0),'Closed')
        self.assertEqual(state(14,29,closing_soon_minutes=30),'Open')
        self.assertEqual(state(14,30,closing_soon_minutes=30),'Closing Soon')
        self.assertEqual(state(14,59,closing_soon_minutes=0),'Open')
        self.assertEqual(state(15,0,closing_soon_minutes=0),'Closed')
        self.assertEqual(state(12,1,mode='paused'),'Paused');self.assertEqual(state(12,1,mode='last_customers'),'Last Customers');self.assertEqual(state(15,1,mode='paused'),'Closed')
        self.assertEqual(state(11,29,starting_soon_minutes=30),'Closed')
        self.assertEqual(state(11,30,starting_soon_minutes=30),'Starting Soon')
        self.assertEqual(state(11,59,starting_soon_minutes=0),'Closed')
        self.event.status='Closed';self.assertEqual(state(11,50),'Starting Soon');self.assertEqual(state(12,0),'Closed')
        self.assertEqual(state(12,1,mode='last_customers'),'Closed')
        self.event.status='Archived';self.assertEqual(state(11,50),'Closed')
    def test_modes_and_preferences_persist_without_mutating_event_or_sales(self):
        self.assertEqual(self.admin.get(self.control).status_code,200)
        self.assertEqual(self.admin.post(self.control,data={'action':'mode','mode':'paused'}).status_code,400)
        self.assertEqual(self.post(action='mode',mode='invalid').status_code,400)
        self.assertEqual(self.post(action='mode',mode='paused').status_code,200)
        self.assertEqual(self.getstate()['status'],'Paused');self.assertEqual(self.event.status,'Open')
        self.assertEqual(self.post(action='mode',mode='last_customers').status_code,200);self.assertEqual(self.getstate()['status'],'Last Customers')
        self.assertEqual(self.post(action='preferences',show_waiver='1',show_social='1',announcement='Please ask our team').status_code,200)
        state=self.getstate();self.assertTrue(state['show_waiver']);self.assertFalse(state['show_designs']);self.assertFalse(state['show_prices']);self.assertEqual(state['prices'],[]);self.assertEqual(state['announcement'],'Please ask our team')
        self.assertEqual(self.post(action='preferences',announcement='x'*181).status_code,400)
        self.assertEqual(self.post(action='mode',mode='normal').status_code,200);self.assertEqual(self.getstate()['status'],'Open')
        self.assertEqual(self.event.status,'Open');self.assertEqual(main.PosSale.query.count(),0)
        self.post(action='mode',mode='paused');self.admin.post(f'/admin/events/{self.event.id}/status',data={'status':'Closed','cash_up':'later'});self.assertEqual(self.getstate()['status'],'Closed');self.assertEqual(main.db.session.get(main.EventDisplaySettings,self.event.id).mode,'normal')
    def test_closing_timing_can_be_changed_independently(self):
        self.assertIn(b'Automatic status timings',self.admin.get(self.control).data)
        self.assertEqual(self.getstate()['closing_soon_minutes'],15)
        self.post(action='mode',mode='paused')
        self.post(action='preferences',show_waiver='1',announcement='Test')
        res=self.post(action='timing',closing_soon_minutes='30')
        self.assertEqual(res.status_code,200)
        self.assertEqual(res.json['settings']['closing_soon_minutes'],30)
        self.assertEqual(self.getstate()['closing_soon_minutes'],30)
        self.assertEqual(res.json['settings']['mode'],'paused')
        self.assertEqual(res.json['settings']['announcement'],'Test')
        for invalid in ('-1','181','2.5','abc',''):
            self.assertEqual(self.post(action='timing',closing_soon_minutes=invalid).status_code,400)
        self.assertEqual(self.post(self.till,action='timing',closing_soon_minutes='0').status_code,200)
        self.assertEqual(self.getstate()['closing_soon_minutes'],0)
        result=self.post(self.till,action='preferences',starting_soon_minutes='30',closing_soon_minutes='20',show_waiver='1',show_prices='1',announcement='New message')
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json['settings']['closing_soon_minutes'],20)
        self.assertEqual(result.json['settings']['starting_soon_minutes'],30)
        self.assertEqual(self.getstate()['starting_soon_minutes'],30)
        for invalid in ('-1','181','2.5','abc',''):
            self.assertEqual(self.post(action='preferences',starting_soon_minutes=invalid).status_code,400)
        self.assertEqual(result.json['settings']['mode'],'paused')
        self.assertEqual(result.json['settings']['announcement'],'New message')
        pos=self.admin.get('/admin/pos').data
        self.assertIn(b'pos-display-quick',pos)
        self.assertIn(b'data-quick-mode="paused"',pos)
    def test_advanced_display_settings_are_independent_and_validated(self):
        default=self.getstate()
        self.assertEqual(default['layout'],'balanced')
        self.assertTrue(default['show_times']);self.assertTrue(default['show_countdown'])
        self.assertTrue(default['show_prices_outside_session']);self.assertTrue(default['show_designs_outside_session'])
        form=dict(action='preferences',advanced_display='1',layout='qr_focus',
                  starting_soon_minutes='25',closing_soon_minutes='30',show_waiver='1',
                  show_social='1',show_designs='1',show_designs_outside_session='1',
                  show_prices='1',show_countdown='1',message_starting='Get your waiver ready!',
                  message_paused='<b>Back soon</b>',announcement='Ask our team')
        result=self.post(self.till,**form)
        self.assertEqual(result.status_code,200)
        data=self.getstate()
        self.assertEqual(data['layout'],'qr_focus')
        self.assertFalse(data['show_times']);self.assertTrue(data['show_countdown'])
        self.assertFalse(data['show_prices_outside_session']);self.assertTrue(data['show_designs_outside_session'])
        self.assertEqual(data['status_messages'],{'Starting Soon':'Get your waiver ready!','Paused':'<b>Back soon</b>'})
        self.assertIn(b'data-layout="qr_focus"', self.anon.get(self.url).data)
        self.assertIn(b'Get your waiver ready!', self.admin.get(self.control).data)
        self.assertEqual(self.post(action='preferences',advanced_display='1',layout='invalid').status_code,400)
        self.assertEqual(self.post(action='preferences',advanced_display='1',layout='balanced',message_open='X'*121).status_code,400)
        self.assertEqual(self.post(action='preferences',show_prices='1',announcement='Old form').status_code,200)
        self.assertEqual(self.getstate()['layout'],'qr_focus')
        self.assertEqual(self.getstate()['status_messages']['Paused'],'<b>Back soon</b>')
        self.assertEqual(self.getstate()['starting_soon_minutes'],25)
        self.assertEqual(self.event.status,'Open')
    def test_designs_and_waiver_available_together(self):
        self.assertFalse(self.getstate()['has_designs'])
        self.assertIn(b'No active designs assigned',self.admin.get(self.control).data)
        image=main.MoodboardImage(title='Example design',image_url='https://example.com/design.png',active=True,design_type='small')
        main.db.session.add(image);main.db.session.flush()
        main.db.session.add(main.EventMoodboardImage(event_id=self.event.id,image_id=image.id));main.db.session.commit()
        self.assertTrue(self.getstate()['has_designs'])
        self.event.start_time,self.event.finish_time=time(12),time(15)
        self.event.status='Closed';main.db.session.commit()
        day=self.event.event_date;now=datetime.combine(day,time(11,50),UK).astimezone(timezone.utc)
        with patch('event_display.datetime',wraps=datetime) as clock:
            clock.now.return_value=now
            data=self.getstate()
            self.assertEqual(data['status'],'Starting Soon');self.assertTrue(data['event_waiver_available'])
            self.assertTrue(data['show_designs_outside_session']);self.assertTrue(data['has_designs'])
            page=self.anon.get(self.url).data
            self.assertRegex(page,rb'id="social-qr"\s+hidden>')
            self.assertRegex(page,rb'id="designs-qr"\s*>')
            self.assertRegex(page,rb'id="event-qr"\s*>')
            self.event.status='Open';main.db.session.commit()
            data=self.getstate();self.assertTrue(data['event_waiver_available'])
            page=self.anon.get(self.url).data
            self.assertRegex(page,rb'id="event-qr"\s*>')
            self.assertRegex(page,rb'id="designs-qr"\s*>')
            self.assertRegex(page,rb'id="social-qr"\s+hidden>')
        self.post(action='preferences',show_waiver='1',show_social='1')
        self.assertTrue(self.getstate()['has_designs']);self.assertFalse(self.getstate()['show_designs'])
    def test_staff_till_scope_and_no_private_event_control(self):
        Staff=main.pos_staff_models[0];staff=Staff(username='display-test',name='Display Test',password_hash='not-used',role='cashier',permissions_json=json.dumps(['pos']))
        main.db.session.add(staff);main.db.session.commit();client=main.app.test_client()
        with client.session_transaction() as s:s.update(pos_staff_id=staff.id,pos_last_activity=datetime.now(timezone.utc).timestamp(),pos_signed_in_at=datetime.now(timezone.utc).timestamp(),client_csrf='staff-csrf')
        self.assertEqual(client.get(self.control).status_code,403)
        self.assertEqual(client.get(self.till,headers=self.headers).status_code,200)
        self.assertIn(self.till.encode(),client.get('/admin/pos').data)
        self.assertEqual(client.post(self.till,data={'csrf_token':'staff-csrf','action':'mode','mode':'paused'},headers=self.headers).status_code,200)
        self.assertEqual(self.getstate()['status'],'Paused')
        self.event.event_date += timedelta(days=1);main.db.session.commit();self.assertEqual(client.get(self.till,headers=self.headers).status_code,404)
        self.event.event_date -= timedelta(days=1);self.event.status='Closed';main.db.session.commit();self.assertEqual(client.get(self.till,headers=self.headers).status_code,404)
    def test_effective_booking_times_and_privacy(self):
        day=self.event.event_date;booking=self.fixture.fixture.booking('person@example.test',event_date=day,publicity_type='Public',status='Accepted',start_time='13:00',finish_time='16:30');self.event.booking_id=booking.id;self.event.booking_day_number=1;main.db.session.commit()
        data=self.getstate();self.assertEqual((data['start_label'],data['finish_label']),('13:00','16:30'));self.assertNotIn('person@example.test',str(data))
        booking.publicity_type='Private';main.db.session.commit();self.assertEqual(self.admin.get(self.path).status_code,404);self.assertEqual(self.admin.get(self.till).status_code,404);self.assertEqual(self.anon.get(self.url+'/status').status_code,404)
    def test_settings_removed_when_event_deleted(self):
        self.post(action='preferences',show_prices='1',announcement='Test');self.assertIsNotNone(main.db.session.get(main.EventDisplaySettings,self.event.id));event_id=self.event.id
        self.assertEqual(self.admin.post(f'/admin/events/{event_id}/delete').status_code,302)
        self.assertIsNone(main.db.session.get(main.EventDisplaySettings,event_id))


class EventWaiverAutomationTest(unittest.TestCase):
    setUp=EventDisplayTest.setUp
    tearDown=EventDisplayTest.tearDown
    getstate=EventDisplayTest.getstate
    post=EventDisplayTest.post
    def test_event_waiver_automatic_and_manual_overrides(self):
        self.event.start_time,self.event.finish_time=time(12),time(15)
        self.event.status='Closed'
        main.db.session.commit()
        day=self.event.event_date
        path=f'/waiver/event/{self.event.id}'
        api=f'/api/waivers/event/{self.event.id}'
        payload=dict(action='preferences',show_waiver='1',show_social='1',waiver_mode='automatic',
                     starting_soon_minutes='15',closing_soon_minutes='15')
        def at(h,m):
            return datetime.combine(day,time(h,m),UK).astimezone(timezone.utc)
        with patch('event_display.datetime',wraps=datetime) as clock:
            clock.now.return_value=at(11,50)
            self.assertEqual(self.post(**payload).status_code,200)
            self.assertEqual(self.event.status,'Closed')
            state=self.anon.get(path+'/status').json
            self.assertEqual((state['status'],state['accepting']),('Starting Soon',True))
            self.assertIn(b'id="liability"',self.anon.get(path).data)
            self.assertEqual(self.anon.post(api,json={}).status_code,400)
            clock.now.return_value=at(12,0)
            state=self.anon.get(path+'/status').json
            self.assertEqual((state['status'],state['accepting']),('Open',True))
            self.assertIn(b'id="liability"',self.anon.get(path).data)
            self.assertEqual(self.anon.post(api,json={}).status_code,400) # validation, not closed
            sample=dict(responsible_first_name='Test',responsible_last_name='Adult',responsible_email='example@example.test',
                signature_text='Test Adult',liability_acknowledged=True,responsible_authority=True,responsible_accuracy=True,
                participants=[dict(first_name='Child',last_name='Adult',age=8,gender='Gender Neutral',allergy_status='no',allergy_consent=True)])
            with patch.object(main,'send_portal_email',return_value={}):
                accepted=self.anon.post(api,json=sample)
            self.assertEqual(accepted.status_code,200)
            self.assertEqual(main.Waiver.query.filter_by(event_id=self.event.id).count(),1)
            self.assertTrue(self.getstate()['event_waiver_available'])
            clock.now.return_value=at(14,45)
            self.assertEqual(self.anon.get(path+'/status').json['status'],'Closing Soon')
            clock.now.return_value=at(15,0)
            self.assertEqual(self.anon.get(path+'/status').json['status'],'Closed')
            self.assertEqual(self.anon.post(api,json={}).status_code,400)
            self.assertTrue(self.getstate()['event_waiver_available'])
            with patch.object(main,'send_portal_email',return_value={}):
                signed_after=self.anon.post(api,json=dict(sample,responsible_email='later@example.test'))
            self.assertEqual(signed_after.status_code,200)
            self.assertEqual(main.Waiver.query.filter_by(event_id=self.event.id).count(),2)
            self.assertEqual(self.post(**dict(payload,waiver_mode='open')).status_code,200)
            self.assertTrue(self.anon.get(path+'/status').json['accepting'])
            self.assertEqual(self.post(**dict(payload,waiver_mode='closed')).status_code,200)
            self.assertEqual(self.anon.get(path+'/status').json['status'],'Closed')
            self.assertTrue(self.anon.get(path+'/status').json['accepting'])
            self.assertIn(b'Always available',self.anon.get('/waiver/social-media').data)
            self.assertNotIn(b'waiver-live-state',self.anon.get('/waiver/social-media').data)
            self.assertEqual(self.event.status,'Closed')
            self.event.status='Archived';main.db.session.commit()
            self.assertEqual(self.anon.post(api,json={}).status_code,403)
            self.assertEqual(self.anon.get(path+'/status').status_code,410)

    def test_explicit_event_close_holds_waivers_closed(self):
        self.event.start_time,self.event.finish_time=time(12),time(15)
        main.db.session.commit()
        with patch('event_display.datetime',wraps=datetime) as clock:
            clock.now.return_value=datetime.combine(self.event.event_date,time(13),UK).astimezone(timezone.utc)
            self.assertEqual(self.post(action='preferences',waiver_mode='automatic').status_code,200)
            self.assertTrue(self.anon.get(f'/waiver/event/{self.event.id}/status').json['accepting'])
            self.admin.post(f'/admin/events/{self.event.id}/status',data={'status':'Closed','cash_up':'later'})
            self.assertTrue(self.anon.get(f'/waiver/event/{self.event.id}/status').json['accepting'])
            self.assertEqual(self.anon.get(f'/waiver/event/{self.event.id}/status').json['status'],'Closed')
            self.assertEqual(main.db.session.get(main.EventDisplaySettings,self.event.id).waiver_mode,'closed')

if __name__=='__main__':unittest.main()
