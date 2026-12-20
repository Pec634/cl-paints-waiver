import unittest
from datetime import datetime,timedelta
from unittest.mock import patch

import test_client_portal as fixtures
from client_notifications import booking_snapshot
from email_delivery_queue import now
from workflow_email_service import KIND

main=fixtures.main
Rule,Signal,Run,Claim=main.workflow_email_models
DATA='/admin/communications/workflow-data'
PAGE='/admin/communications/workflow-editor'


class LiveWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.ClientPortalTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.admin=main.app.test_client()
        self.anon=main.app.test_client()
        with self.admin.session_transaction() as state:
            state['admin_authenticated']=True
        self.csrf=self.admin.get(DATA).json['csrf']
        self.worker=main.app.extensions['email_delivery_queue']

    def cmd(self,action,**fields):
        response=self.admin.post(DATA,json={'action':action,**fields},headers={'X-Workflow-CSRF':self.csrf,'Accept':'application/json'})
        self.assertEqual(response.status_code,200,response.text[:450])
        return response.json

    def rule(self,triggers=('website',),logic='when',**extra):
        rules=self.cmd('save',**(dict(title='Customer update',subject='Hello {name}',body='Ref {reference}',
            triggers=list(triggers),logic=logic,wait=0,unit='days',layout={'time':[24,0]})|extra))['rules']
        return rules[0]

    def event(self,token='abc'):
        new=main.website_enquiry_models[0](name='Sample Guest',email='guest@example.com',subject='An enquiry',
            message='Sample only',submission_token=token,status='new')
        main.db.session.add(new)
        main.db.session.commit()
        return new

    def test_admin_page_and_paused_rules_do_not_stage_work_or_change_existing_mail(self):
        self.assertEqual(self.anon.get(DATA,headers={'Accept':'application/json'}).status_code,401)
        self.assertIn('Workflow diagram',self.admin.get(PAGE).text)
        self.assertIn('workflow-email.js',self.admin.get(PAGE).text)
        self.assertEqual(self.admin.post(DATA,json={'action':'save'}).status_code,400)
        with patch.object(main,'send_client_email') as send:
            rule=self.rule()
            self.assertFalse(rule['enabled'])
            self.assertEqual(rule['layout']['time'],[24,0])
            self.event()
            self.worker.process(kind=KIND)
            self.assertEqual(Signal.query.count(),0)
            self.assertEqual(Run.query.count(),0)
            send.assert_not_called()

    def test_send_only_once_across_matching_rules_and_keep_history(self):
        a=self.rule();b=self.rule(title='Another email')
        self.cmd('enable',id=a['id']);self.cmd('enable',id=b['id'])
        self.event()
        with patch.object(main,'send_client_email',return_value=True) as send:
            self.worker.process(kind=KIND)
            self.worker.process(kind=KIND)
            send.assert_called_once()
        self.assertEqual(Claim.query.count(),1)
        self.assertCountEqual([row.status for row in Run.query.all()],['accepted','skipped'])
        self.assertTrue(any('Matching message' in row['reason'] for row in self.admin.get(DATA).json['history']))

    def test_booking_alteration_workflow_reminds_client_only_while_review_is_pending(self):
        rule=self.rule(triggers=('booking-alteration',))
        self.cmd('enable',id=rule['id'])
        booking=self.fixture.booking('guest@example.com', status='Accepted')
        update=main.app.extensions['client_booking_updated']
        with main.app.test_request_context():
            def change(theme, requires_review):
                before=booking_snapshot(booking, main.booking_schedule_events)
                booking.theme=theme
                update(booking,before,main.booking_schedule_events,request_acknowledgement=requires_review)

            change('Routine update',False)
            self.assertEqual(Signal.query.count(),0)
            change('First alteration',True)
            first=main.notification_models[0].query.order_by(main.notification_models[0].id.desc()).first()
            first.acknowledged_at=now()
            main.db.session.commit()
            change('Second alteration',True)
        with patch.object(main,'send_client_email',return_value=True) as send:
            self.worker.process(kind=KIND)
        send.assert_called_once()
        args=send.call_args.args
        self.assertEqual(args[0],'guest@example.com')
        self.assertIn(f'/client/bookings/{booking.id}#booking-updates',args[2])
        self.assertCountEqual([run.status for run in Run.query.all()],['skipped','accepted'])

    def test_pause_cancels_pending_and_no_backfill_on_enable(self):
        self.event('before')
        rule=self.rule(wait=3);self.cmd('enable',id=rule['id'])
        self.event('after')
        self.worker.process(kind=KIND)
        self.assertEqual(Run.query.count(),1)
        self.cmd('pause',id=rule['id'])
        self.cmd('enable',id=rule['id'])
        with patch.object(main,'send_client_email') as send:
            self.worker.process(kind=KIND)
            send.assert_not_called()
        self.assertEqual(Run.query.one().status,'cancelled')

    def test_and_deposit_paid_before_send_is_skipped(self):
        row=self.fixture.booking('guest@example.com',total_event_cost=100,payment_preference='50% deposit')
        rule=self.rule(('confirmed','deposit'),'and')
        self.cmd('enable',id=rule['id'])
        row.status='Awaiting Payment'
        main.db.session.commit()
        self.worker.process(kind=KIND)
        self.assertEqual(Run.query.count(),0)
        row.status='Accepted'
        entry=main.tool_models[1](booking_id=row.id,token='sample-payment',amount=70,kind='payment',
            method='Cash',note='',paid_date=datetime.now().date())
        main.db.session.add(entry)
        main.db.session.commit()
        with patch.object(main,'send_client_email') as send:
            self.worker.process(kind=KIND);send.assert_not_called()
        self.assertEqual(Run.query.one().status,'skipped')

    def test_paid_sale_captures_only_the_explicit_till_email(self):
        rule=self.rule(('sale',));self.cmd('enable',id=rule['id'])
        with patch.object(main,'send_client_email',return_value=True) as send:
            for i,email in enumerate((None,'buyer@example.com')):
                main.db.session.add(main.PosSale(reference=f'sale-{i}',items_json='[]',amount=10,method='Cash',
                    status='Paid',receipt_email=email,paid_at=now()))
                main.db.session.commit()
            self.worker.process(kind=KIND)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0],'buyer@example.com')
        self.assertCountEqual([row.status for row in Run.query.all()],['accepted','skipped'])

    def test_delete_and_restore_always_leaves_the_rule_paused(self):
        rule=self.rule()
        self.cmd('enable',id=rule['id'])
        self.assertEqual(self.cmd('delete',id=rule['id'])['rules'],[])
        restored=self.cmd('restore',id=rule['id'])['rules'][0]
        self.assertFalse(restored['enabled'])

    def test_rollback_drops_event(self):
        rule=self.rule();self.cmd('enable',id=rule['id'])
        cls=main.website_enquiry_models[0]
        main.db.session.add(cls(name='Sample',email='guest@example.com',subject='Demo',message='Demo',submission_token='abort',status='new'))
        main.db.session.flush()
        self.assertEqual(Signal.query.count(),1)
        main.db.session.rollback()
        self.assertEqual(Signal.query.count(),0)

    def test_existing_email_switches_are_not_changed_by_workflow_install(self):
        sample=main.BusinessSetting(key='event_reminder_enabled',value='yes')
        main.db.session.merge(sample);main.db.session.commit()
        rule=self.rule();self.cmd('enable',id=rule['id']);self.cmd('pause',id=rule['id'])
        self.assertEqual(main.db.session.get(main.BusinessSetting,'event_reminder_enabled').value,'yes')
