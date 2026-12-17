from datetime import date, datetime, time, timedelta
import unittest

import test_loyalty as fixtures
from waiver_eligibility import signed_waiver_status, uk_today, valid_signed_waiver


main = fixtures.main


class WaiverEligibilityTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LoyaltyTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.admin, self.waiver = self.fixture.admin, self.fixture.waiver

    def test_signed_waiver_stays_usable_through_its_expiry_day(self):
        today = uk_today()
        self.waiver.expiry_date = datetime.combine(today, time.min)
        self.waiver.status = 'Expired'
        main.db.session.commit()
        self.assertTrue(valid_signed_waiver(self.waiver, today))
        self.assertFalse(valid_signed_waiver(self.waiver, today + timedelta(days=1)))
        detail = self.admin.get(f'/admin/waivers/{self.waiver.id}')
        self.assertIn(b'Expiring Soon', detail.data)
        self.assertEqual(self.admin.get('/admin/participants').status_code, 200)
        main.db.session.refresh(self.waiver)
        self.assertEqual(self.waiver.status, 'Expired')
        result = self.admin.get('/admin/pos/waivers', query_string={'waiver_id': self.waiver.id}).get_json()
        self.assertIn('Expiring Soon', result['html'])
        self.assertIn('Link to sale', result['html'])

    def test_archive_and_delete_require_the_session_token(self):
        base = f'/admin/waivers/{self.waiver.id}'
        self.assertEqual(self.admin.post(base + '/archive').status_code, 400)
        self.assertEqual(self.admin.post(base + '/delete', headers={'X-CSRF-Token': 'wrong'}).status_code, 400)
        main.db.session.refresh(self.waiver)
        self.assertFalse(self.waiver.is_archived)
        self.assertEqual(self.admin.post(base + '/archive', headers={'X-CSRF-Token': 'admin-token'}).status_code, 200)
        main.db.session.refresh(self.waiver)
        self.assertEqual(self.waiver.archived_by, 'Portal administrator')
        self.assertEqual(signed_waiver_status(self.waiver, date.today()), 'Archived')
