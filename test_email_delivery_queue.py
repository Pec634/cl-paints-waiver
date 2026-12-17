from datetime import timedelta
import unittest
from unittest.mock import patch

import test_client_portal as fixtures
from email_delivery_queue import now


main = fixtures.main


class EmailDeliveryQueueTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ClientPortalTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.queue = main.app.extensions['email_delivery_queue']

    def test_interrupted_delivery_reuses_provider_key_and_original_content(self):
        content = ['Original amount']

        def send(_):
            return main.send_portal_email({'from': 'sender@example.com', 'to': ['client@example.com'],
                                          'subject': 'Receipt', 'text': content[0]})

        with patch.dict(self.queue.handlers, {'pos_sale': send}), patch.object(main, 'RESEND_API_KEY', 'test-key'), \
                patch.object(main.resend.Emails, 'send', side_effect=[TimeoutError(), {'id': 'accepted-email'}]) as provider:
            with patch.object(main.app.logger, 'exception'):
                self.assertFalse(self.queue.send('pos_sale', 100))
            job = main.EmailDeliveryJob.query.one()
            job.status = 'sending'
            job.attempted_at = now() - timedelta(minutes=12)
            main.db.session.commit()
            content[0] = 'Current amount'
            self.assertEqual(self.queue.process(), 1)
            self.assertEqual(job.status, 'accepted')
            first, second = provider.call_args_list
            self.assertEqual(first, second)
            self.assertEqual(second.args[0]['text'], 'Original amount')
            self.assertEqual(self.queue.process(), 0)

    def test_old_unknown_delivery_requires_review_without_sending(self):
        job = self.queue.stage('pos_sale', 100, status='sending')
        job.first_attempt_at = job.attempted_at = now() - timedelta(days=2)
        main.db.session.commit()
        with patch.dict(self.queue.handlers, {'pos_sale': unittest.mock.Mock()}) as handlers:
            self.assertEqual(self.queue.process(), 0)
            self.assertEqual(job.status, 'review')
            handlers['pos_sale'].assert_not_called()

    def test_scheduled_delivery_reports_recovery_on_the_admin_screen(self):
        retryable = self.queue.stage('pos_sale', 100, status='sending')
        retryable.first_attempt_at = retryable.attempted_at = now() - timedelta(minutes=20)
        uncertain = self.queue.stage('pos_sale', 101, status='sending')
        uncertain.first_attempt_at = uncertain.attempted_at = now() - timedelta(days=2)
        main.db.session.commit()
        handler = unittest.mock.Mock(return_value=True)
        with patch.dict(self.queue.handlers, {'pos_sale': handler}):
            run = main.app.test_cli_runner().invoke(args=['process-email-deliveries'])
        self.assertEqual(run.exit_code, 0, run.output)
        handler.assert_called_once_with(100)
        admin = main.app.test_client()
        with admin.session_transaction() as state:
            state['admin_authenticated'] = True
        page = admin.get('/admin/communications/outgoing-emails')
        self.assertIn(b'Last scheduled delivery check', page.data)
        self.assertIn(b'Processed 1 queued emails', page.data)
        self.assertIn(b'Sale #101', page.data)
        self.assertIn(b'Check the outcome in Resend', page.data)
