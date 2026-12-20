from datetime import datetime, timedelta
import json
import re
import unittest
from unittest.mock import patch

from giveaway_removal import eligible_accounts
import test_loyalty as fixtures


main = fixtures.main
Form, Submission, _ = main.native_form_models


class PosGiveawayTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LoyaltyTest()
        self.fixture.setUp()
        self.admin = self.fixture.admin
        self.waiver = self.fixture.waiver

    def tearDown(self):
        self.fixture.tearDown()

    def giveaway(self, title="Till giveaway", **changes):
        values = dict(kind='giveaway', title=title, terms='The giveaway rules apply.', enabled=True,
                      fields_json=json.dumps([dict(label='I meet the eligibility rules', type='checkbox',
                                                   required=True)]))
        form = Form(**(values | changes))
        main.db.session.add(form)
        main.db.session.commit()
        return form

    def path(self, form=None, waiver=None):
        path = f'/admin/pos/giveaway?waiver_id={(waiver or self.waiver).id}'
        return f'{path}&form_id={form.id}' if form else path

    def field(self, page, name):
        field = re.search(rf'<input\b[^>]*\bname="{name}"[^>]*>', page)
        self.assertIsNotNone(field, f'Missing {name} input')
        value = re.search(r'\bvalue="([^"]+)"', field.group())
        self.assertIsNotNone(value, f'Missing value for {name}')
        return value.group(1)

    def entry_data(self, page):
        self.assertEqual(page.status_code, 200)
        markup = page.get_data(as_text=True)
        return dict(csrf_token=self.field(markup, 'csrf_token'),
                    entry_token=self.field(markup, 'entry_token'), agree='yes', custom_0='yes')

    def test_custom_name_questions_use_waiver_names_and_age_still_requires_confirmation(self):
        labels = [('Your first name', 'text'), ('Surname', 'text'), ('Full name', 'text'),
                  ('I confirm I am aged 18 or over', 'checkbox')]
        form = self.giveaway(fields_json=json.dumps([
            dict(label=label, type=kind, required=True) for label, kind in labels
        ]))
        self.waiver.responsible_first_name = 'Taylor'
        self.waiver.responsible_last_name = 'Adult'
        main.db.session.commit()
        page = self.admin.get(self.path(form))
        data = self.entry_data(page)
        for index, name in enumerate(('Taylor', 'Adult', 'Taylor Adult')):
            self.assertIn(f'type="hidden" name="custom_{index}" value="{name}"'.encode(), page.data)
        self.assertEqual(self.admin.post(self.path(form), data=data).status_code, 422)
        with patch.object(main, 'send_client_email', return_value=True):
            response = self.admin.post(self.path(form), data=dict(data, custom_0='Wrong', custom_3='yes'))
        self.assertEqual(response.status_code, 200)
        answers = json.loads(Submission.query.one().answers_json)
        self.assertEqual([answers[label] for label, _ in labels], ['Taylor', 'Adult', 'Taylor Adult', 'yes'])

    def test_till_search_reuses_responsible_adult_and_records_entry_without_sale(self):
        form = self.giveaway()
        self.waiver.responsible_first_name = 'Taylor'
        self.waiver.responsible_last_name = 'Adult'
        self.waiver.responsible_email = ' Taylor@EXAMPLE.COM '
        main.db.session.commit()

        results = self.admin.get('/admin/pos/waivers?q=Alex').get_json()['html']
        self.assertIn('Enter giveaway', results)
        self.assertIn(self.path(), results)
        page = self.admin.get(self.path(), follow_redirects=True)
        data = self.entry_data(page)
        self.assertIn(b'Taylor Adult', page.data)
        self.assertIn(b'taylor@example.com', page.data.lower())
        self.assertIn(form.terms.encode(), page.data)
        self.assertNotIn(b'name="guest_email"', page.data)
        self.assertNotIn(b'name="guest_first_name"', page.data)
        self.assertNotIn(b'name="guest_last_name"', page.data)

        with patch.object(main, 'send_client_email', return_value=True) as send:
            self.admin.post(self.path(form), data=dict(data, guest_email='forged@example.com',
                                                      guest_first_name='Alex', guest_last_name='Child'))
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], 'taylor@example.com')

        entry = Submission.query.filter_by(form_id=form.id).one()
        self.assertEqual((entry.name, entry.email), ('Taylor Adult', 'taylor@example.com'))
        account = main.db.session.get(main.ClientAccount, entry.client_id)
        self.assertEqual((account.first_name, account.last_name, account.email),
                         ('Taylor', 'Adult', 'taylor@example.com'))
        self.assertEqual((entry.title_snapshot, entry.terms_snapshot), (form.title, form.terms))
        self.assertEqual(entry.giveaway_key, f'{form.id}:{account.id}')
        answers = json.loads(entry.answers_json)
        self.assertEqual(answers['Entry method'], 'Point of sale')
        self.assertEqual(answers['Waiver reference'], self.waiver.public_reference)
        self.assertIn('I meet the eligibility rules', answers)
        self.assertIsNotNone(main.db.session.get(main.db._native_extra_models[2], entry.id))
        self.assertTrue(entry.email_sent)
        self.assertEqual(main.PosSale.query.count(), 0)

    def test_cashier_uses_the_selected_accounts_name_and_email_in_the_giveaway_modal(self):
        name_label = 'Enter your first and last name'
        age_label = 'I can confirm I am aged 18+'
        marketing_label = 'I would like to receive marketing update.'
        form = self.giveaway('VIP Giveaway', fields_json=json.dumps([
            dict(label=name_label, type='text', required=True, placeholder='Joe Bloggs'),
            dict(label=age_label, type='checkbox', required=True),
            dict(label=marketing_label, type='checkbox', required=False),
            dict(label='Name of person being painted', type='text', required=False),
        ]))
        linked = self.fixture.account
        linked.first_name, linked.last_name = 'Saved', 'Profile'
        other = main.ClientAccount(email='historical@example.com', first_name='Another', last_name='Account')
        main.db.session.add(other)
        self.waiver.responsible_account_id = linked.id
        self.waiver.responsible_email = other.email
        staff = main.pos_staff_models[0](username='giveaway-cashier', name='Giveaway cashier',
                                        password_hash='unused', role='cashier', permissions_json='["pos"]')
        main.db.session.add(staff)
        main.db.session.commit()

        path = self.path(form) + '&embedded=1'
        cashier = main.app.test_client()
        response = cashier.get(path)
        self.assertEqual(response.status_code, 302)
        self.assertIn(b'name="pin"', cashier.get(response.location).data)
        now = datetime.utcnow().timestamp()
        with cashier.session_transaction() as state:
            state.update(pos_staff_id=staff.id, pos_last_activity=now, pos_signed_in_at=now)
        page = cashier.get(path)
        data = self.entry_data(page)
        self.assertIn(b'pos-giveaway-embedded', page.data)
        self.assertIn(b'<dd>Saved Profile</dd>', page.data)
        self.assertIn(b'type="hidden" name="custom_0" value="Saved Profile"', page.data)
        self.assertNotIn(b'placeholder="Joe Bloggs"', page.data)
        self.assertRegex(page.text, r'type="text" name="custom_3" value=""')
        self.assertNotRegex(page.text, r'name="custom_[12]"[^>]*\bchecked\b')
        self.assertIn(linked.email.encode(), page.data)
        self.assertNotIn(other.email.encode(), page.data)
        with patch.object(main, 'send_client_email', return_value=True) as send:
            self.assertEqual(cashier.post(path, data=data).status_code, 422)
            response = cashier.post(path, data=dict(data, custom_0='Wrong name', custom_1='yes'))
            self.assertIn(b'Giveaway entry saved.', response.data)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], linked.email)
        entry = Submission.query.filter_by(form_id=form.id).one()
        self.assertEqual((entry.client_id, entry.email, entry.name),
                         (linked.id, linked.email, 'Saved Profile'))
        answers = json.loads(entry.answers_json)
        self.assertEqual(answers[name_label], 'Saved Profile')
        self.assertEqual(answers[age_label], 'yes')
        self.assertFalse(answers.get(marketing_label))
        self.assertEqual((linked.first_name, linked.last_name), ('Saved', 'Profile'))
        with cashier.session_transaction() as state:
            self.assertNotIn('client_id', state)

    def test_only_open_giveaways_are_offered(self):
        first = self.giveaway('First open giveaway')
        second = self.giveaway('Second open giveaway')
        self.giveaway('Closed giveaway', ends_at=datetime.utcnow() - timedelta(days=1))
        self.giveaway('Future giveaway', starts_at=datetime.utcnow() + timedelta(days=1))
        self.giveaway('Open photo consent', kind='photo')
        page = self.admin.get(self.path())
        self.assertEqual(page.status_code, 200)
        for title in (first.title, second.title):
            self.assertIn(title.encode(), page.data)
        for title in ('Closed giveaway', 'Future giveaway', 'Open photo consent'):
            self.assertNotIn(title.encode(), page.data)
        self.assertNotIn(b'name="entry_token"', page.data)
        self.entry_data(self.admin.get(self.path(first)))
        self.entry_data(self.admin.get(self.path(second)))

        first.enabled = second.enabled = False
        main.db.session.commit()
        results = self.admin.get('/admin/pos/waivers?q=Alex').get_json()['html']
        self.assertNotIn('Enter giveaway', results)

    def test_submission_requires_csrf_rules_and_custom_eligibility_answer(self):
        form = self.giveaway(fields_json=json.dumps([
            dict(label='I meet the eligibility rules', type='checkbox', required=True),
            dict(label='Email marketing updates', type='select', required=True, options=['No', 'Yes']),
        ]))
        path = self.path(form)
        self.waiver.responsible_email = 'new-adult@example.com'
        self.waiver.marketing_consent = True
        main.db.session.commit()
        data = self.entry_data(self.admin.get(path))
        with patch.object(main, 'send_client_email', return_value=True) as send:
            self.assertEqual(self.admin.post(path, data=dict(data, csrf_token='bad')).status_code, 400)
            self.assertEqual(self.admin.post(path, data=dict(data, agree='', custom_1='No')).status_code, 422)
            self.assertEqual(self.admin.post(path, data=dict(data, custom_0='', custom_1='No')).status_code, 422)
            self.assertEqual(self.admin.post(path, data=dict(data, entry_token='invalid', custom_1='No')).status_code, 422)
            self.assertEqual(self.admin.post(path, data=data).status_code, 422)
            send.assert_not_called()
        self.assertEqual(Submission.query.count(), 0)
        self.assertIsNone(main.ClientAccount.query.filter_by(email='new-adult@example.com').first())

    def test_repeat_entry_does_not_resend_or_reinstate_a_removed_entrant(self):
        form = self.giveaway()
        first_path = self.path(form)
        second = self.fixture.make_waiver(self.fixture.account.email.upper(), 'SECOND')
        second_path = self.path(form, second)
        with patch.object(main, 'send_client_email', return_value=True) as send:
            data = self.entry_data(self.admin.get(first_path))
            self.admin.post(first_path, data=data)
            entry = Submission.query.filter_by(form_id=form.id).one()
            self.assertEqual(entry.client_id, self.fixture.account.id)
            self.assertEqual(main.ClientAccount.query.count(), 1)
            duplicate = self.admin.get(second_path)
            if b'name="entry_token"' in duplicate.data:
                duplicate = self.admin.post(second_path, data=self.entry_data(duplicate), follow_redirects=True)
            self.assertIn(b'already', duplicate.data.lower())
            self.admin.post(f'/admin/native-forms/{form.id}/entrants/{entry.id}/remove',
                            data=dict(csrf_token='admin-token', confirm_remove='yes', reason='Entrant withdrew.'))
            self.admin.post(first_path, data=data, follow_redirects=True)
            send.assert_called_once()

        self.assertEqual(Submission.query.filter_by(form_id=form.id).count(), 1)
        self.assertEqual(json.loads(entry.answers_json)['Waiver reference'], self.waiver.public_reference)
        self.assertEqual(eligible_accounts(main.db, main.ClientAccount, Submission, form.id).count(), 0)

    def test_entry_review_is_bound_to_waiver_and_giveaway_and_cannot_outlive_closure(self):
        form = self.giveaway()
        another_form = self.giveaway('Another giveaway')
        another_waiver = self.fixture.make_waiver('other-adult@example.com', 'OTHER-WAIVER')
        path = self.path(form)
        data = self.entry_data(self.admin.get(path))
        with patch.object(main, 'send_client_email', return_value=True) as send:
            self.admin.post(self.path(form, another_waiver), data=data)
            self.admin.post(self.path(another_form), data=data)
            form.ends_at = datetime.utcnow() - timedelta(seconds=1)
            main.db.session.commit()
            self.admin.post(path, data=data)
            send.assert_not_called()
        self.assertEqual(Submission.query.count(), 0)


if __name__ == '__main__':
    unittest.main()
