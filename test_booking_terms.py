import json
import unittest
from unittest.mock import patch
import test_booking_on_behalf as fixtures

main = fixtures.main


class BookingTermsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.OnBehalfTest()
        self.fixture.setUp()
        self.admin = self.fixture.admin
        self.public = main.app.test_client()
        self.path = '/admin/booking-terms'
        self.admin.get(self.path)
        with self.admin.session_transaction() as session:
            self.csrf = session['booking_terms_csrf']

    def tearDown(self):
        self.fixture.tearDown()

    def publish(self, text, **extra):
        data = dict(csrf_token=self.csrf, action='publish', terms=text,
                    version=main.app.jinja_env.globals['booking_terms_version']())
        data.update(extra)
        return self.admin.post(self.path, data=data)

    def test_admin_only_csrf_and_input_validation(self):
        self.assertEqual(self.public.get(self.path).status_code, 302)
        self.assertEqual(self.fixture.client.get(self.path).status_code, 302)
        self.assertEqual(self.publish('New terms', csrf_token='bad').status_code, 400)
        self.assertIn(b'between 1 and 50,000', self.publish(' ').data)
        self.assertIn(b'between 1 and 50,000', self.publish('x'*50001).data)
        self.assertIn(b'Booking terms &amp; conditions', self.admin.get('/admin/dashboard').data)

    def test_preview_then_publish_updates_live_form_and_escapes_html(self):
        self.assertIn(b'1. Booking eligibility', self.public.get('/booking').data)
        text = '# Updated booking terms\n\nNew wording with <script>alert(1)</script>.'
        preview = self.admin.post(self.path, data=dict(csrf_token=self.csrf, action='preview', terms=text))
        self.assertIn(b'&lt;script&gt;', preview.data)
        self.assertNotIn(b'New wording with', self.public.get('/booking').data)
        self.assertEqual(self.publish(text).status_code, 302)
        page = self.public.get('/booking').data
        self.assertIn(b'<h3>Updated booking terms</h3>', page)
        self.assertIn(b'&lt;script&gt;alert(1)&lt;/script&gt;', page)
        self.assertNotIn(b'<script>alert(1)</script>', page)
        self.assertIn(b'Allergy &amp; Patch Test Notice', page)

    def test_new_bookings_keep_terms_snapshot_and_stale_forms_are_rejected(self):
        self.publish('# First version\n\nOriginal booking wording.')
        version = main.app.jinja_env.globals['booking_terms_version']()
        form = self.fixture.form()
        form.update(signature='Test Client', terms_accepted='yes', liability_acknowledged='yes',
                    is_over_18='yes', booking_terms_version=version)
        with patch.object(main, 'send_booking_request_confirmation', return_value=True):
            response = self.public.post('/booking', data=form)
        self.assertEqual(response.status_code, 302)
        booking = main.Booking.query.order_by(main.Booking.id.desc()).first()
        snapshot = json.loads(booking.event_schedule)['booking_legal']
        self.assertEqual(booking.terms_version, version)
        self.assertIn('Original booking wording.', snapshot['html'])
        self.publish('# Second version\n\nNew booking wording.')
        self.assertEqual(json.loads(booking.event_schedule)['booking_legal'], snapshot)
        admin_page = self.admin.get(f'/admin/bookings/{booking.id}')
        self.assertEqual(admin_page.status_code, 200)
        agreement = admin_page.get_data(as_text=True).split('id="accepted-booking-terms">',1)[1].split('</details>',1)[0]
        self.assertIn('Original booking wording.', agreement)
        self.assertIn(version, agreement)
        self.assertIn('Accepted on', agreement)
        self.assertNotIn('New booking wording.', agreement)
        count = main.Booking.query.count()
        response = self.public.post('/booking', data=form)
        self.assertIn(b'booking terms changed', response.data)
        self.assertEqual(main.Booking.query.count(), count)

    def test_saved_terms_display_rejects_missing_unconfirmed_and_unsafe_snapshots(self):
        from booking_terms import accepted_booking_terms
        from types import SimpleNamespace
        from datetime import datetime
        booking = SimpleNamespace(liability_acknowledged=True, signature='Example signature',
            terms_accepted_at=datetime(2026,12,4), terms_version='bt-original', event_schedule='{}')
        self.assertEqual(accepted_booking_terms(booking)['status'], 'unavailable')
        booking.event_schedule = json.dumps({'booking_legal':{'version':'bt-other','html':'<p>Wrong version</p>'}})
        self.assertEqual(accepted_booking_terms(booking)['status'], 'unavailable')
        booking.event_schedule = json.dumps({'booking_legal':{'version':'bt-original','html':'<p onclick="alert(1)">Original &amp; exact &lt;script&gt;</p>'}})
        display = accepted_booking_terms(booking)
        self.assertEqual(display['status'], 'available')
        self.assertIn('Original &amp; exact &lt;script&gt;', str(display['html']))
        self.assertNotIn('onclick', str(display['html']))
        booking.event_schedule = json.dumps({'booking_legal':{'version':'bt-original','html':'<script>alert(1)</script><p>Other</p>'}})
        self.assertEqual(accepted_booking_terms(booking)['status'], 'unavailable')
        from hashlib import sha256
        prior = '<p>Earlier signed terms.</p>'
        booking.event_schedule = json.dumps({'on_behalf': {'pending': False, 'terms_snapshot': prior,
            'terms_hash': sha256(prior.encode()).hexdigest()}})
        self.assertIn('Earlier signed terms.', str(accepted_booking_terms(booking)['html']))
        booking.liability_acknowledged = False
        self.assertEqual(accepted_booking_terms(booking)['status'], 'unconfirmed')

    def test_pending_client_agreement_uses_published_terms_and_rechecks_hash(self):
        booking = self.fixture.create()
        old = self.fixture.agreement(booking)
        self.publish('# Current terms\n\nPlease review the updated wording.')
        self.assertIn(b'Please review the updated wording.', self.fixture.client.get(f'/client/bookings/{booking.id}').data)
        path = f'/client/bookings/{booking.id}/agree'
        self.fixture.client.post(path, data=old)
        self.assertTrue(fixtures.pending_agreement(booking))
        with patch.object(main, 'send_client_email', return_value=True):
            self.fixture.client.post(path, data=self.fixture.agreement(booking))
        self.assertFalse(fixtures.pending_agreement(booking))
        self.assertIn('Please review the updated wording.', json.loads(booking.event_schedule)['booking_legal']['html'])

    def test_stale_editor_cannot_overwrite_new_publication(self):
        old = main.app.jinja_env.globals['booking_terms_version']()
        self.publish('New published terms.')
        response = self.publish('Outdated terms.', version=old)
        self.assertIn(b'updated in another window', response.data)
        self.assertIn(b'New published terms.', self.public.get('/booking').data)

    def test_rescheduling_addition_preserves_custom_terms_and_saved_agreements(self):
        original = '# Existing custom terms\n\nKeep this wording exactly.'
        main.db.session.merge(main.BusinessSetting(key='booking_terms', value=json.dumps(dict(text=original, updated_at=None))))
        main.db.session.commit()
        page = self.public.get('/booking').data
        self.assertIn(b'Keep this wording exactly.', page)
        self.assertIn('£15 administration fee'.encode(), page)
        self.assertIn(b'14 calendar days', page)
        self.assertIn(b'19.8 Confirmation of amendments', page)
        self.assertEqual(json.loads(main.db.session.get(main.BusinessSetting, 'booking_terms').value)['text'], original)
        self.assertEqual(page.count(b'19. Booking amendments and rescheduling'), 1)

    def test_rescheduling_follows_duration_with_updated_references(self):
        page = self.public.get('/booking').data
        self.assertLess(page.index(b'3. Booking duration'), page.index(b'4. Booking amendments and rescheduling'))
        self.assertLess(page.index(b'4. Booking amendments and rescheduling'), page.index(b'5. Additional time and extensions'))
        self.assertIn(b'4.8 Confirmation of amendments', page)
        self.assertIn(b'9. Cancellation by the client', page)
        self.assertIn(b'cancelled in accordance with Section 9.', page)
        self.assertIn(b'7.5 Additional time purchased', page)
        self.assertIn(b'in accordance with Section 5.', page)
        self.assertEqual(page.count(b'Booking amendments and rescheduling</h3>'), 1)
        from booking_terms import arrange_rescheduling_terms
        text = '# 1. Booking eligibility\n\n1.1 Existing.\n\n# 2. Booking information\n\n# 3. Booking duration\n\n# 4. Additional time\n\n4.1 Existing.\n\n# 19. Booking amendments and rescheduling\n\n19.1 Changes.'
        arranged = arrange_rescheduling_terms(text)
        self.assertEqual(arrange_rescheduling_terms(arranged), arranged)
        self.assertIn('# 4. Booking amendments and rescheduling\n\n4.1 Changes.', arranged)

    def test_late_cancellation_covers_all_payments_with_loss_limit(self):
        from booking_terms import PREVIOUS_CANCELLATION_CLAUSE
        for saved_text in (None, '# 8. Cancellation by the client\n\n8.3 ' + PREVIOUS_CANCELLATION_CLAUSE):
            if saved_text is not None:
                main.db.session.merge(main.BusinessSetting(key='booking_terms', value=json.dumps(dict(text=saved_text, updated_at=None))))
                main.db.session.commit()
            page = self.public.get('/booking').data
            self.assertIn(b'including the deposit and any balance payments', page)
            self.assertIn(b'all payments received may be retained', page)
            self.assertIn(b'Any amount received above those losses will be refunded.', page)
            self.assertNotIn(PREVIOUS_CANCELLATION_CLAUSE.encode(), page)
