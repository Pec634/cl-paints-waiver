from datetime import datetime
import re
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import test_client_portal as fixtures


main = fixtures.main
WAIVER_URL = '/admin/pos/waivers/new'


class PosWaiverTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ClientPortalTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.admin = main.app.test_client()
        with self.admin.session_transaction() as state:
            state.update(admin_authenticated=True, client_csrf='admin-token')
        email = patch.object(main, 'send_portal_email', return_value={})
        self.send = email.start()
        self.addCleanup(email.stop)

    def cashier(self, permissions='["pos"]'):
        staff = main.pos_staff_models[0](username='waiver-cashier', name='Waiver cashier',
            password_hash='unused', role='cashier', permissions_json=permissions)
        main.db.session.add(staff)
        main.db.session.commit()
        client = main.app.test_client()
        now = datetime.utcnow().timestamp()
        with client.session_transaction() as state:
            state.update(pos_staff_id=staff.id, pos_last_activity=now, pos_signed_in_at=now)
        return client

    def event(self, name, **values):
        event = main.Event(name=name, event_date=datetime.now(ZoneInfo('Europe/London')).date(),
                           status='Open', **values)
        main.db.session.add(event)
        main.db.session.commit()
        return event

    def select_event(self, event=None):
        response = self.admin.post('/admin/pos/till-event', data={
            'csrf_token': 'admin-token', 'pos_event_id': str(event.id) if event else '',
        })
        self.assertEqual(response.status_code, 200)

    def form(self, client=None):
        page = (client or self.admin).get(WAIVER_URL + '?embedded=1')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['Cache-Control'], 'no-store')
        markup = page.get_data(as_text=True)
        self.assertIn(f'data-submit-url="{WAIVER_URL}"', markup)
        headers = {'Accept': 'application/json'}
        for field, header in [('csrf-token', 'X-CSRF-Token'), ('pos-waiver-token', 'X-Waiver-Token')]:
            value = re.search(rf'data-{field}="([^"]+)"', markup)
            self.assertIsNotNone(value, f'Missing data-{field}')
            headers[header] = value.group(1)
        return page, headers

    def data(self, **updates):
        payload = dict(responsible_first_name='Taylor', responsible_last_name='Adult',
            responsible_email='taylor@example.com', signature_text='Taylor Adult',
            liability_acknowledged=True, responsible_authority=True, responsible_accuracy=True,
            participants=[dict(first_name='Morgan', last_name='Adult', age=8, gender='Gender Neutral', allergy_status='no',allergy_consent=True)])
        return payload | updates

    def test_daily_till_saves_the_signed_waiver_and_makes_it_available_to_exact_lookup(self):
        self.event('Today’s event')
        self.admin.get('/admin/pos')
        self.select_event()
        page, headers = self.form()
        self.assertIn(b'id="liability"', page.data)
        self.assertIn(b'id="waiverSignature"', page.data)
        response = self.admin.post(WAIVER_URL, json=self.data(), headers=headers)
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertTrue(result['success'])

        waiver = main.Waiver.query.one()
        self.assertEqual(result['waiver_id'], waiver.id)
        self.assertEqual(result['waiver_reference'], waiver.public_reference)
        self.assertEqual(result['legacy_waiver_reference'], waiver.waiver_reference)
        self.assertEqual((waiver.event_name, waiver.event_date), ('Till waiver', None))
        self.assertEqual((waiver.responsible_email, waiver.signature_text), ('taylor@example.com', 'Taylor Adult'))
        self.assertEqual((waiver.status, waiver.terms_version), ('Valid', main.TERMS_VERSION))
        self.assertTrue(waiver.terms_snapshot)
        self.assertTrue(waiver.liability_acknowledged and waiver.responsible_authority and waiver.responsible_accuracy)
        self.assertFalse(waiver.marketing_consent)
        self.assertIsNone(waiver.responsible_account_id)
        self.assertEqual(main.ClientAccount.query.count(), 0)
        self.assertEqual(main.PosSale.query.count(), 0)
        self.assertEqual(main.loyalty_models[2].query.count(), 0)
        self.assertEqual([(person.first_name, person.age) for person in waiver.participants], [('Morgan', 8)])
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[0]['to'], ['taylor@example.com'])
        self.assertIn(waiver.public_reference, self.send.call_args.args[0]['subject'])

        matches = self.admin.get('/admin/pos/waivers', query_string={'waiver_id': waiver.id}).get_json()
        self.assertEqual(matches['count'], 1)
        self.assertIn(f'data-waiver-id="{waiver.id}"', matches['html'])
        self.assertIn('Morgan Adult', matches['html'])
        missing = self.admin.get('/admin/pos/waivers', query_string={'waiver_id': waiver.id + 1}).get_json()
        self.assertEqual(missing['count'], 0)
        with self.admin.session_transaction() as state:
            self.assertNotIn('client_id', state)

    def test_pos_cashier_can_create_a_waiver_and_retry_without_saving_twice(self):
        cashier = self.cashier()
        _, headers = self.form(cashier)
        payload = self.data(marketing_consent=True)
        first = cashier.post(WAIVER_URL, json=payload, headers=headers)
        self.assertEqual(first.status_code, 200)
        retry = cashier.post(WAIVER_URL, json=payload, headers=headers)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.json['waiver_id'], first.json['waiver_id'])
        waiver = main.Waiver.query.one()
        self.assertTrue(waiver.marketing_consent)
        self.assertEqual(len(waiver.participants), 1)
        self.send.assert_called_once()

    def test_selected_till_event_controls_the_waiver_date_and_name(self):
        booking = self.fixture.booking('organiser@example.com')
        private = self.event('Private party', booking_id=booking.id)
        other = self.event('Unselected fair')
        self.select_event(private)
        page, headers = self.form()
        self.assertIn(b'Private party', page.data)
        self.assertNotIn(b'Unselected fair', page.data)

        response = self.admin.post(WAIVER_URL, json=self.data(event_id=other.id), headers=headers)
        self.assertEqual(response.status_code, 200)
        waiver = main.Waiver.query.one()
        self.assertEqual((waiver.event_name, waiver.event_date), (private.name, private.event_date))

    def test_changing_or_closing_the_event_invalidates_an_open_form(self):
        first = self.event('First event')
        second = self.event('Second event')
        self.select_event(first)
        _, first_headers = self.form()
        self.select_event(second)
        changed = self.admin.post(WAIVER_URL, json=self.data(), headers=first_headers)
        self.assertIn(changed.status_code, (400, 403, 409, 410))

        _, second_headers = self.form()
        second.status = 'Closed'
        main.db.session.commit()
        closed = self.admin.post(WAIVER_URL, json=self.data(), headers=second_headers)
        self.assertIn(closed.status_code, (400, 403, 409, 410))
        self.assertEqual(main.Waiver.query.count(), 0)
        self.send.assert_not_called()

    def test_signing_requires_pos_access_and_both_submission_tokens(self):
        _, headers = self.form()
        signed_out = main.app.test_client()
        self.assertEqual(signed_out.get(WAIVER_URL).status_code, 302)
        self.assertEqual(signed_out.post(WAIVER_URL, json=self.data(), headers=headers).status_code, 401)
        staff = self.cashier('["waivers"]')
        self.assertEqual(staff.get(WAIVER_URL).status_code, 403)
        self.assertEqual(staff.post(WAIVER_URL, json=self.data(), headers=headers).status_code, 403)
        for header in ('X-CSRF-Token', 'X-Waiver-Token'):
            with self.subTest(header=header):
                forged = headers | {header: 'forged'}
                response = self.admin.post(WAIVER_URL, json=self.data(), headers=forged)
                self.assertIn(response.status_code, (400, 403, 409))
        self.assertEqual(main.Waiver.query.count(), 0)
        self.send.assert_not_called()

    def test_waiver_signature_and_declarations_are_required(self):
        _, headers = self.form()
        for field, value in [('liability_acknowledged', False), ('responsible_authority', False),
                             ('responsible_accuracy', False), ('signature_text', '')]:
            with self.subTest(field=field):
                response = self.admin.post(WAIVER_URL, json=self.data(**{field: value}), headers=headers)
                self.assertIn(response.status_code, (400, 422))
                self.assertFalse(response.json['success'])
        self.assertEqual(main.Waiver.query.count(), 0)
        self.send.assert_not_called()


if __name__ == '__main__':
    unittest.main()
