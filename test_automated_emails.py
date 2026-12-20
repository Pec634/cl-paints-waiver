import json
import unittest
from datetime import timedelta
from unittest.mock import patch

import test_client_portal as fixtures
from email_delivery_queue import now

main = fixtures.main
Rule, Item = main.automated_email_models
PATH = '/admin/communications/automated-emails'


class AutomatedEmailsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ClientPortalTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.admin = main.app.test_client()
        with self.admin.session_transaction() as state:
            state['admin_authenticated'] = True
        self.assertEqual(self.admin.get(PATH).status_code, 200)
        with self.admin.session_transaction() as state:
            self.token = state['settings_csrf']
        self.queue = main.app.extensions['email_delivery_queue']

    def post(self, action, path=PATH, **fields):
        return self.admin.post(path, data={'csrf_token': self.token, 'action': action, **fields})

    def rule(self, **changes):
        data = dict(title='Follow-up', trigger='website', delay='60', subject='Update for {name}',
                    body='Hello {name}, about {reference}.')
        response = self.post('save', **(data | changes))
        self.assertEqual(response.status_code, 302, response.text[:180])
        return Rule.query.order_by(Rule.id.desc()).first()

    def website(self, token, status='new'):
        cls = main.website_enquiry_models[0]
        entry = cls(name='Sample Guest', email='guest@example.com', subject='Hi', message='Please contact me',
                    submission_token=token, status=status)
        main.db.session.add(entry)
        main.db.session.flush()
        main.app.extensions['stage_custom_email_rules']('website', entry.id)
        main.db.session.commit()
        return entry

    def due(self):
        for row in Item.query.all():
            row.due_at = now() - timedelta(minutes=1)
        main.db.session.commit()

    def test_configuration_shortcuts_preview_permissions_and_defaults(self):
        config = self.admin.get('/admin/communications/configuration')
        self.assertIn(PATH, config.text)
        self.assertIn('Staff-added bookings', config.text)
        self.assertIn('Sending history', config.text)
        with patch.object(main, 'send_client_email') as send:
            valid = dict(title='Booking note', trigger='booking', delay='0', subject='Hi {name}', body='Ref {reference}')
            self.assertIn('Hi Sample customer', self.post('preview', **valid).text)
            self.assertEqual(Rule.query.count(), 0)
            self.assertEqual(self.post('save', **(valid | {'subject':'Hi {name.__class__}'})).status_code, 400)
            self.assertEqual(self.post('save', **(valid | {'csrf_token':'wrong'})).status_code, 400)
            self.assertEqual(main.app.test_client().post(PATH, data=valid).status_code, 302)
            rule = self.rule()
            self.assertFalse(rule.enabled)
            self.website('existing')
            self.assertEqual(Item.query.count(), 0)
            send.assert_not_called()

    def test_delayed_delivery_no_duplicates_and_skips_handled_requests(self):
        rule = self.rule()
        old = self.website('before-enable')
        self.post('resume', rule_id=rule.id)
        good = self.website('eligible')
        self.website('resolved', 'resolved')
        main.app.extensions['stage_custom_email_rules']('website', good.id)
        main.db.session.commit()
        self.assertEqual(Item.query.count(), 2)
        self.assertIsNone(Item.query.filter_by(source_id=old.id).first())
        with patch.object(main, 'send_client_email', return_value=True) as send:
            self.assertEqual(self.queue.process(), 0)
            self.due()
            self.assertEqual(self.queue.process(), 2)
            self.assertEqual(self.queue.process(), 0)
            send.assert_called_once_with('guest@example.com','Update for Sample Guest', f'Hello Sample Guest, about Enquiry #{good.id}.')
        page = self.admin.get(PATH)
        self.assertIn('Accepted', page.text)
        self.assertIn('Skipped', page.text)

    def test_pause_resume_and_remove_do_not_clear_history_or_revive_jobs(self):
        rule = self.rule()
        self.post('resume', rule_id=rule.id)
        self.website('will-send')
        self.due()
        with patch.object(main, 'send_client_email', return_value=True) as send:
            self.queue.process()
            self.website('will-cancel')
            self.post('pause', rule_id=rule.id)
            self.post('resume', rule_id=rule.id)
            self.due()
            self.queue.process()
            self.post('pause', rule_id=rule.id)
            self.post('remove', rule_id=rule.id)
            self.website('after-removal')
            self.queue.process()
            send.assert_called_once()
        self.assertTrue(rule.archived)
        self.assertEqual(Item.query.count(), 2)
        self.assertEqual(Item.query.filter_by(cancelled=True).count(), 1)
        self.assertIn('Cancelled', self.admin.get(PATH).text)
        self.assertIn('Accepted', self.admin.get(PATH).text)

    def test_existing_switches_and_real_portal_enquiry_trigger(self):
        self.assertEqual(self.post('switches', auto_pricing_enabled='yes').status_code, 302)
        settings = main.get_business_settings()
        self.assertEqual(settings['auto_pricing_enabled'], '1')
        self.assertEqual(settings['auto_other_enabled'], '0')
        self.assertEqual(settings['wedding_followup_enabled'], 'no')
        self.assertEqual(settings['event_reminder_enabled'], 'no')
        self.assertEqual(main.app.extensions['send_due_reminders'](), [])
        rule = self.rule(trigger='portal', delay='0')
        self.post('resume', rule_id=rule.id)
        self.fixture.signup()
        with patch.object(main, 'send_client_email', return_value=True) as send:
            form = {'csrf_token': self.fixture.csrf(), 'subject':'A question', 'message':'Please advise'}
            self.assertEqual(self.fixture.client.post('/client/contact', data=form).status_code, 302)
            send.reset_mock()
            self.queue.process()
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], 'client@example.com')

    def test_booking_request_hooks_only_create_for_new_live_request(self):
        rule = self.rule(trigger='booking', delay='0')
        self.post('resume', rule_id=rule.id)
        self.fixture.signup()
        day = dict(date='2099-01-01', start_time='10:00', finish_time='12:00', event_address='Test venue',
            event_type='Birthday', theme='N/A', pitch_fee_required='no', publicity_type='Private',
            location_type='Indoors', charge_type='Client')
        data = dict(csrf_token=self.fixture.csrf(), request_type='booking', client_type='individual',
            first_name='Test', last_name='Client', phone='+447911123456', address_property='10',
            address_street='Abbey Road', address_city='London', address_postcode='NW10 7TR',
            address_country='United Kingdom', signature='Test Client', date_of_birth='1990-01-01', is_over_18='yes',
            single_date='yes', payment_preference='Full payment', liability_acknowledged='yes',
            terms_accepted='yes', event_schedule=json.dumps({'events': [day]}))
        with patch.object(main, 'send_booking_request_confirmation', return_value=True):
            self.assertEqual(self.fixture.client.post('/booking', data=data).status_code, 302)
        self.assertEqual(Item.query.one().source_id, main.Booking.query.one().id)
        booking = main.Booking.query.one()
        booking.status = 'Accepted'
        main.db.session.commit()
        with patch.object(main, 'send_client_email', return_value=True) as send:
            self.queue.process()
            send.assert_not_called()

    def test_live_website_form_queues_only_after_a_valid_submission(self):
        rule = self.rule(delay='0')
        self.post('resume', rule_id=rule.id)
        visitor = main.app.test_client()
        visitor.get('/contact')
        with visitor.session_transaction() as state:
            token = state['public_contact_csrf']
        form = dict(csrf_token=token, name='Website Test', email='visitor@example.com',
                    subject='A question', message='Could I find out more?')
        with patch.object(main, 'send_client_email', return_value=True) as send, \
                patch('website_enquiries.verify_captcha', side_effect=[False, True]):
            self.assertEqual(visitor.post('/contact/message', data=form).status_code, 400)
            self.assertEqual(Item.query.count(), 0)
            self.assertEqual(visitor.post('/contact/message', data=form).status_code, 302)
            self.assertEqual(Item.query.count(), 1)
            send.reset_mock()
            self.queue.process()
            send.assert_called_once_with('visitor@example.com', 'Update for Website Test', 'Hello Website Test, about Enquiry #1.')
