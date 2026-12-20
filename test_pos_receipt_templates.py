from datetime import datetime, timezone
from html import unescape
import json
import re
import unittest
from unittest.mock import patch

from pos_receipt_templates import SETTING
import test_loyalty as fixtures

main = fixtures.main
PATH = '/admin/communications/templates/till-receipt'


class PosReceiptTemplateTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LoyaltyTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.admin = self.fixture.admin

    def edit(self, **changes):
        page = self.admin.get(PATH)
        self.assertEqual(page.status_code, 200)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)[1]
        return self.admin.post(PATH, data=dict(dict(csrf_token=token, action='preview',
            subject='Your face painting receipt', heading='Thanks for stopping by',
            intro='Here is your receipt.\n<custom wording>', footer='See you next time.', accent='#123456'), **changes))

    def test_preview_does_not_send_or_save_then_saved_template_is_used_for_new_receipt(self):
        templates = self.admin.get('/admin/communications/templates')
        self.assertIn(PATH, templates.text)
        self.assertIn('Your receipt', self.admin.get(PATH).text)
        with patch.object(main, 'send_portal_email', return_value={'id': 'sample-accepted'}) as send:
            preview = self.edit()
            self.assertIn('Changes are not saved yet', preview.text)
            html = unescape(re.search(r'srcdoc="([^"]+)"', preview.text)[1])
            self.assertIn('Thanks for stopping by · Sale #101', html)
            self.assertIn('£7.50', html)
            self.assertIn('&lt;custom wording&gt;', html)
            self.assertIsNone(main.db.session.get(main.BusinessSetting, SETTING))
            self.assertEqual(self.edit(action='save').status_code, 302)
            self.assertIn('Your face painting receipt', self.admin.get(PATH).text)
            send.assert_not_called()
            self.assertEqual(main.PosSale.query.count(), 0)
            sale = self.admin.post('/admin/pos/sales', data=dict(csrf_token='admin-token', sale_token='r'*24,
                method='Cash', cash_tender='10', receipt_requested='1', receipt_email='receipt@example.com',
                items=json.dumps([dict(name='Face paint', quantity=1, price='7.50')]), amount='0.01'))
            self.assertEqual(sale.status_code, 302)
            send.assert_called_once()
        payload = send.call_args.args[0]
        paid = main.PosSale.query.one()
        self.assertEqual(payload['to'], ['receipt@example.com'])
        self.assertEqual(payload['subject'], f'Your face painting receipt — Sale #{paid.id}')
        for version in ('text', 'html'):
            self.assertIn('See you next time.', payload[version])
            self.assertIn('£7.50', payload[version])
            self.assertIn('£2.50', payload[version])
            self.assertIn(paid.reference, payload[version])
        self.assertIn('#123456', payload['html'])
        self.assertEqual(str(paid.amount), '7.50')

    def test_save_rejects_invalid_values_or_csrf(self):
        self.assertEqual(self.edit(action='save', csrf_token='bad').status_code, 400)
        for changes in ({'accent': 'red; color: white'}, {'subject': 'First line\nSecond line'}, {'heading': ''}):
            self.assertEqual(self.edit(action='save', **changes).status_code, 400)
        self.assertIsNone(main.db.session.get(main.BusinessSetting, SETTING))

    def test_requires_email_template_permission(self):
        anonymous = main.app.test_client()
        self.assertEqual(anonymous.get(PATH).status_code, 302)
        staff = main.pos_staff_models[0](username='receipt-till-user', name='Till staff', password_hash='unused',
                                       role='cashier', permissions_json='["pos"]')
        main.db.session.add(staff)
        main.db.session.commit()
        now = datetime.now(timezone.utc).timestamp()
        with anonymous.session_transaction() as state:
            state.update(pos_staff_id=staff.id, pos_last_activity=now, pos_signed_in_at=now)
        self.assertEqual(anonymous.get(PATH).status_code, 403)
        self.assertEqual(anonymous.post(PATH, data={'action':'save'}).status_code, 403)
        staff.permissions_json = '["email_templates"]'
        main.db.session.commit()
        self.assertEqual(anonymous.get(PATH).status_code, 200)
