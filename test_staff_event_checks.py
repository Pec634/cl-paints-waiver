import unittest
from datetime import date, datetime, time, timedelta
from unittest.mock import patch
import re

import test_business_tools as fixtures
from event_countdown import event_start

main = fixtures.main
Staff, Assignment, _, _ = main.staff_time_models
Rule, Run, Claim = main.staff_check_models


class StaffEventChecksTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BusinessToolsTest()
        self.fixture.setUp()
        self.admin = self.fixture.admin
        self.path = '/admin/communications/staff-checks'
        self.at = datetime(2026, 12, 23, 12)
        self.clock = patch('staff_event_checks.now', side_effect=lambda: self.at)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.sender = patch.object(main, 'send_client_email', return_value=True).start()
        self.addCleanup(patch.stopall)
        self.event = main.Event(name='Sample fair', event_date=date(2026,12,24), start_time=time(12),
                                event_address='Sample hall', status='Open')
        from staff_timesheets import digest
        self.staff = Staff(name='Sample staff', token_digest=digest('sample-staff-token'), alert_email='staff@example.test')
        self.other = Staff(name='Other staff', token_digest=digest('other-staff-token'), alert_email='other@example.test')
        main.db.session.add_all([self.event,self.staff,self.other])
        main.db.session.flush()
        self.assignment = Assignment(staff_id=self.staff.id, event_key=f'e:{self.event.id}',
                                     event_name=self.event.name, event_date=self.event.event_date, venue=self.event.event_address)
        main.db.session.add(self.assignment)
        main.db.session.commit()
        self.admin.get(self.path)
        self.queue = main.app.extensions['email_delivery_queue']

    def tearDown(self):
        self.fixture.tearDown()

    def csrf(self, client):
        with client.session_transaction() as session:
            return session['staff_checks_csrf']

    def form(self, action, **fields):
        return self.admin.post(self.path, data=dict(action=action, csrf_token=self.csrf(self.admin), **fields), follow_redirects=True)

    def save(self, action='save', **values):
        data = dict(title='Pre-event checks',subject='Ready for the fair?',message='Please check your kit.',
                    tasks='Charge tablet\nTest waiver link',amount='1',unit='days')
        data.update(values)
        return self.form(action, **data)

    def stage(self):
        main.app.extensions['staff_event_check_stage']()
        main.db.session.commit()

    def enable_fixture(self, rule):
        rule.active_since = self.at - timedelta(minutes=10)
        main.db.session.commit()

    def test_preview_and_default_pause_then_exact_timing(self):
        self.assertIn(b'Sample only', self.save('preview').data)
        self.assertEqual(Rule.query.count(), 0)
        self.assertIn(b'Saved paused', self.save().data)
        rule = Rule.query.one()
        self.stage()
        self.assertEqual(Run.query.count(), 0)
        self.assertIn(b'Confirm that this rule may email assigned staff', self.form('enable',rule_id=rule.id).data)
        self.assertIsNone(rule.active_since)
        self.at -= timedelta(minutes=2)
        self.form('enable',rule_id=rule.id, approve_live='yes')
        main.db.session.refresh(rule)
        self.assertEqual(rule.active_since,self.at)
        self.stage()
        self.assertEqual(Run.query.count(),0)
        self.at += timedelta(minutes=2)
        self.stage(); self.stage()
        run=Run.query.one()
        self.assertEqual(run.due_at,self.at)
        self.assertEqual(run.tasks[0]['text'],'Charge tablet')
        self.sender.assert_not_called()

    def process(self):
        self.queue.process(kind='staff_event_check',recover=False)

    def test_delivery_links_permission_and_explicit_response(self):
        self.save()
        self.enable_fixture(Rule.query.one())
        self.stage(); self.process()
        run=Run.query.one()
        self.assertEqual(run.status,'Accepted')
        to, subject, plain, html = self.sender.call_args.args
        self.assertEqual(to,'staff@example.test')
        self.assertIn('Open checklist',plain)
        self.assertIn('Report an issue',html)
        path = f'/staff/event-checks/{run.id}'
        self.assertEqual(main.app.test_client().get(path).status_code,403)
        other=main.app.test_client(); other.get('/staff/clock/other-staff-token')
        self.assertEqual(other.get(path).status_code,404)
        staff=main.app.test_client(); staff.get('/staff/clock/sample-staff-token')
        self.assertIn(path.encode(),staff.get('/staff/clock').data)
        self.assertIn(b'Charge tablet',staff.get(path+'?action=ready').data)
        main.db.session.refresh(run)
        self.assertIsNone(run.response)
        self.assertEqual(staff.post(path,data={'response':'Ready'}).status_code,400)
        csrf=self.csrf(staff)
        self.assertEqual(staff.post(path,data={'csrf_token':csrf,'response':'Ready','done':['0']}).status_code,400)
        self.assertEqual(staff.post(path,data={'csrf_token':csrf,'response':'Issue'}).status_code,400)
        self.assertIn(b'Issue recorded',staff.post(path,data={'csrf_token':csrf,'response':'Issue',
            'done':['0'],'note':'Reader won’t turn on'},follow_redirects=True).data)
        self.assertEqual(staff.post(path,data={'csrf_token':csrf,'response':'Ready','done':['0','1']}).status_code,409)
        self.assertIn('Reader won’t turn on'.encode(),self.admin.get(self.path).data)

    def test_identical_rules_do_not_send_twice(self):
        self.save()
        self.save(title='Duplicate internal rule')
        for rule in Rule.query.all():
            self.enable_fixture(rule)
        self.stage(); self.process()
        self.assertEqual({row.status for row in Run.query.all()},{'Accepted','Duplicate'})
        self.sender.assert_called_once()

    def test_moved_event_and_removed_staff_cancel_queued_email(self):
        self.save()
        self.enable_fixture(Rule.query.one())
        self.stage()
        self.event.start_time = time(13)
        main.db.session.commit()
        self.process()
        self.assertEqual(Run.query.one().status,'Skipped')
        self.event.start_time = time(12)
        self.assignment.enabled = False
        main.db.session.commit()
        self.stage(); self.process()
        self.sender.assert_not_called()

    def test_older_due_not_backfilled_and_pause_cancels_send(self):
        self.save()
        rule=Rule.query.one()
        rule.active_since=self.at+timedelta(minutes=1)
        main.db.session.commit()
        self.at+=timedelta(minutes=2)
        self.stage()
        self.assertEqual(Run.query.count(),0)
        self.enable_fixture(rule)
        self.stage()
        self.form('pause',rule_id=rule.id)
        self.process()
        self.assertEqual(Run.query.one().status,'Skipped')
        self.sender.assert_not_called()

    def test_selected_staff_each_get_one_email_and_distinct_checklist_links(self):
        Category, Item, _, _ = main.equipment_models
        equipment = Item(name='Brushes', name_key='brushes')
        system = Item(name='Till charger', name_key='till charger')
        main.db.session.add_all([equipment, system]); main.db.session.flush()
        packing = Category(name='Painting Kit', name_key='painting kit', needed_ids=[equipment.id])
        till = Category(name='Till Kit', name_key='till kit', needed_ids=[system.id])
        extra_staff = Staff(name='Not selected', token_digest='not-selected-test', alert_email='excluded@example.test')
        main.db.session.add_all([packing,till,extra_staff]); main.db.session.flush()
        for member in (self.other, extra_staff):
            main.db.session.add(Assignment(staff_id=member.id, event_key=self.assignment.event_key,
                event_name=self.assignment.event_name, event_date=self.assignment.event_date, venue=self.assignment.venue))
        main.db.session.commit()
        form=dict(recipient_mode='selected', recipients=[str(self.staff.id),str(self.other.id)],
                  checklists=[f'equipment:{packing.id}',f'equipment:{till.id}'], tasks='')
        self.assertIn(b'Saved paused',self.save(**form).data)
        self.enable_fixture(Rule.query.one())
        self.stage(); self.process()
        self.assertEqual(Run.query.count(),2)
        self.assertEqual({call.args[0] for call in self.sender.call_args_list},{'staff@example.test','other@example.test'})
        for call in self.sender.call_args_list:
            _,_,plain,html=call.args
            self.assertIn(f'#checklist-equipment-{packing.id}',plain)
            self.assertIn(f'#checklist-equipment-{till.id}',html)
            self.assertNotIn('excluded@example.test', plain)
        staff=main.app.test_client(); staff.get('/staff/clock/sample-staff-token')
        own=Run.query.filter_by(assignment_id=self.assignment.id).one()
        page=staff.get(f'/staff/event-checks/{own.id}')
        self.assertIn(f'id="checklist-equipment-{till.id}"'.encode(),page.data)
        self.assertIn(b'Till charger',page.data)

    def test_unassigned_selected_staff_does_not_receive_and_missing_party_skips(self):
        self.assertIn(b'Saved paused',self.save(recipient_mode='selected',recipients=[self.other.id]).data)
        self.enable_fixture(Rule.query.one())
        self.stage(); self.process()
        self.sender.assert_not_called()
        second=self.save(checklists=['party'],tasks='')
        self.assertIn(b'Saved paused',second.data)
        self.enable_fixture(Rule.query.order_by(Rule.id.desc()).first())
        self.stage(); self.process()
        self.sender.assert_not_called()
        self.assertEqual(Run.query.count(),0)

    def test_published_booking_checklist_only_exposes_task_text(self):
        booking = self.fixture.fixture.fixture.booking('synthetic@example.test', status='Accepted',
            event_date=self.event.event_date,start_time='12:00',finish_time='14:00',event_address='Sample venue')
        self.assignment.event_key=f'b:{booking.id}:0'
        self.assignment.venue=booking.event_address
        main.db.session.add(main.BookingPreparationPack(booking_id=booking.id, published=True, include_checklist=True,
            insurance_filename='private-insurance.pdf',insurance=b'SECRET',checklist='# Planning\nCheck arrival time\n> Private note'))
        main.db.session.commit()
        self.save(checklists=['party'],tasks='')
        self.enable_fixture(Rule.query.one())
        self.stage();self.process()
        self.sender.assert_called_once()
        self.assertIn('#checklist-party',self.sender.call_args.args[2])
        staff=main.app.test_client();staff.get('/staff/clock/sample-staff-token')
        page=staff.get(f'/staff/event-checks/{Run.query.one().id}')
        self.assertIn(b'Check arrival time',page.data)
        self.assertNotIn(b'Private note',page.data)
        self.assertNotIn(b'private-insurance',page.data)

    def test_manager_sets_shift_and_rejects_same_staff_overlap(self):
        manager_path = '/admin/staff-timesheets'
        self.admin.get(manager_path)
        with self.admin.session_transaction() as session:
            token = session['staff_time_csrf']
        payload = dict(csrf_token=token, action='assignment', staff_id=self.staff.id,
            event_key=self.assignment.event_key, planned_start='11:00', planned_finish='15:00')
        self.assertIn(b'Staff assignment saved', self.admin.post(manager_path,data=payload,follow_redirects=True).data)
        self.assertEqual(self.assignment.planned_start,time(11))
        other = main.Event(name='Conflicting sample event', event_date=self.event.event_date, status='Open', start_time=time(13))
        main.db.session.add(other)
        main.db.session.commit()
        payload.update(event_key=f'e:{other.id}', planned_start='12:00', planned_finish='16:00')
        self.assertIn(b'overlap another event', self.admin.post(manager_path,data=payload,follow_redirects=True).data)
        self.assertEqual(Assignment.query.count(),1)

    def test_event_start_and_till(self):
        from zoneinfo import ZoneInfo
        self.assertEqual(event_start('2027-06-02','14:00').isoformat(), '2027-06-02T13:00:00+00:00')
        self.assertIsNone(event_start('2027-03-28','01:30'))
        today=datetime.now(ZoneInfo('Europe/London')).date()
        self.event.event_date=today
        self.event.start_time=time(12)
        main.db.session.commit()
        page=self.admin.get('/admin/pos')
        self.assertEqual(page.status_code,200)
        self.assertRegex(page.get_data(as_text=True), f'<option value="{self.event.id}"[^>]*data-event-start="{re.escape(event_start(today,"12:00").isoformat())}"')
        self.assertIn(b'id="pos-event-countdown"', page.data)

    def test_dashboard_uses_exact_start_and_keeps_till_selection_unchanged(self):
        from datetime import date
        from zoneinfo import ZoneInfo
        booking=self.fixture.fixture.fixture.booking('synthetic@example.test', status='Accepted')
        day=datetime.now(ZoneInfo('Europe/London')).date()+timedelta(days=1)
        booking.event_date=day
        booking.start_time='15:37'
        main.db.session.commit()
        page=self.admin.get('/admin/dashboard')
        self.assertEqual(page.status_code,200)
        self.assertIn(f'data-event-countdown="{event_start(day,"15:37").isoformat()}"'.encode(),page.data)
