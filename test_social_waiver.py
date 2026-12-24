import re
import unittest
from datetime import timedelta
from unittest.mock import patch
from dateutil.relativedelta import relativedelta
import test_client_portal as fixtures

main = fixtures.main
PUBLIC = '/waiver/social-media'
SUBMIT = '/api/waivers/social-media'
QR = '/admin/events/social-media/waiver/qr'
LINK = 'https://my.clpaints.com' + PUBLIC


class SocialWaiverTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ClientPortalTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.public = main.app.test_client()
        self.admin = main.app.test_client()
        with self.admin.session_transaction() as state:
            state.update(admin_authenticated=True, client_csrf='admin-token')
        mail = patch.object(main, 'send_portal_email', return_value={})
        self.send = mail.start()
        self.addCleanup(mail.stop)

    def form(self, client=None):
        page = (client or self.public).get(PUBLIC)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Event: Social Media', page.data)
        self.assertIn(b'Always available', page.data)
        self.assertIn(b'id="liability"', page.data)
        self.assertIn(b'id="waiverSignature"', page.data)
        self.assertNotIn(b'Browse the event designs', page.data)
        self.assertNotIn(b'Leave a review on Trustpilot', page.data)
        self.assertIn(b'data-submit-url="/api/waivers/social-media"', page.data)
        self.assertIn('no-store', page.headers['Cache-Control'])
        return {'X-CSRF-Token': re.search(rb'data-csrf-token="([^"]+)"', page.data).group(1).decode()}

    def data(self, **updates):
        return dict(responsible_first_name='Test', responsible_last_name='Adult',
            responsible_email='test@example.com', signature_text='Test Adult',
            liability_acknowledged=True, responsible_authority=True, responsible_accuracy=True,
            participants=[dict(first_name='Child', last_name='Adult', age=8, gender='Gender Neutral', allergy_status='no',allergy_consent=True)]) | updates

    def test_guest_submission_is_reusable_across_events(self):
        event = main.Event(name='Archived fair', status='Archived', event_date=main.uk_today())
        main.db.session.add(event)
        main.db.session.commit()
        headers = self.form()
        # Public source is chosen by the route, not user-supplied event identifiers.
        result = self.public.post(SUBMIT, json=self.data(event_id=event.id, event_name='Forged'), headers=headers)
        self.assertEqual(result.status_code, 200)
        waiver = main.Waiver.query.one()
        self.assertEqual((waiver.event_name, waiver.event_id, waiver.event_date), ('Social Media', None, None))
        self.assertEqual(waiver.expiry_date, waiver.signed_date + relativedelta(months=12))
        self.assertTrue(waiver.liability_acknowledged and waiver.responsible_authority and waiver.responsible_accuracy)
        self.assertFalse(waiver.marketing_consent)
        self.assertTrue(waiver.terms_snapshot)
        self.assertEqual(main.Event.query.count(), 1)
        self.assertEqual(main.PosSale.query.count(), 0)
        self.assertEqual(main.loyalty_models[2].query.count(), 0)
        self.assertEqual(self.public.get(f'/waiver/event/{event.id}').status_code, 410)
        self.send.assert_called_once()
        self.assertIn('Event: Social Media', self.send.call_args.args[0]['text'])
        self.assertEqual(result.json['waiver_reference'], waiver.public_reference)
        page = self.admin.get('/admin/participants?folder=history&event_name=Social+Media')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Child Adult', page.data)
        # A different event and a later arrival are independent of the social consent source.
        event2 = main.Event(name='Later fair', status='Open', event_date=main.uk_today())
        main.db.session.add(event2)
        main.db.session.commit()
        self.admin.post('/admin/pos/till-event', data=dict(csrf_token='admin-token', pos_event_id=event2.id))
        waiver.signed_date -= timedelta(days=30)
        waiver.expiry_date -= timedelta(days=30)
        main.db.session.commit()
        for query in ('Child Adult', 'test@example.com', waiver.public_reference):
            lookup = self.admin.get('/admin/pos/waivers', query_string={'q': query}).json
            self.assertEqual(lookup['count'], 1)
            self.assertIn('Social Media', lookup['html'])
            self.assertIn('Link to sale', lookup['html'])
        waiver.expiry_date -= timedelta(days=365)
        main.db.session.commit()
        expired = self.admin.get('/admin/pos/waivers', query_string={'q': 'test@example.com'}).json
        self.assertIn('Expired', expired['html'])
        self.assertNotIn('Link to sale', expired['html'])

    def test_invalid_or_forged_consent_cannot_create_waiver(self):
        headers = self.form()
        self.assertEqual(self.public.post(SUBMIT, json=self.data()).status_code, 400)
        self.assertEqual(main.app.test_client().post(SUBMIT, json=self.data(), headers=headers).status_code, 400)
        invalid = [dict(liability_acknowledged=False), dict(responsible_authority=False),
            dict(responsible_accuracy=False), dict(signature_text=''),
            dict(responsible_email='bad@@example.com'),
            dict(participants=[dict(first_name='Child', last_name='Adult', age=1, gender='Female')])]
        for updates in invalid:
            with self.subTest(updates=updates):
                self.assertEqual(self.public.post(SUBMIT, json=self.data(**updates), headers=headers).status_code, 400)
        self.assertEqual(main.Waiver.query.count(), 0)
        self.send.assert_not_called()

    def test_admin_shares_canonical_printable_codes(self):
        import qrcode
        for path in ('/admin/events', '/admin/events/printables'):
            page = self.admin.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn(LINK.encode(), page.data)
            self.assertIn((QR + '.png').encode(), page.data)
        for path, mime in ((QR, 'image/svg+xml'), (QR + '.png', 'image/png')):
            with patch('qrcode.make', wraps=qrcode.make) as make:
                response = self.admin.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, mime)
                self.assertEqual(make.call_args.args[0], LINK)
            self.assertEqual(self.public.get(path).status_code, 302)

    def test_signed_in_client_keeps_verified_account_email(self):
        account = self.fixture.signup(email='client@example.com')
        headers = self.form(self.fixture.client)
        response = self.fixture.client.post(SUBMIT, json=self.data(), headers=headers)
        self.assertEqual(response.status_code, 200)
        waiver = main.Waiver.query.one()
        self.assertEqual(waiver.responsible_account_id, account.id)
        self.assertEqual(waiver.responsible_email, account.email)


if __name__ == '__main__':
    unittest.main()
