"""Regression: the management header is shared, including the Android till."""
import unittest

import test_business_tools as fixtures


class SharedManagementHeaderTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BusinessToolsTest()
        self.fixture.setUp()
        self.admin = self.fixture.admin

    def tearDown(self):
        self.fixture.tearDown()

    def test_all_management_views_load_shared_compact_header(self):
        for route in ('/admin/dashboard', '/admin/bookings', '/admin/events',
                      '/admin/reports', '/admin/pos', '/admin/calendar',
                      '/admin/settings'):
            with self.subTest(route=route):
                response = self.admin.get(route, headers={
                    'User-Agent': 'Mozilla/5.0 (Linux; Android 14) CLPaintsPOSAndroid/0.3.2'
                })
                self.assertEqual(response.status_code, 200)
                self.assertIn(b'/static/admin-mobile.css?v=compact-1', response.data)
                self.assertIn(b'/static/admin-mobile.js', response.data)
                self.assertIn(b'id="admin-tool-navigation"', response.data)
                self.assertIn(b'id="admin-tool-search"', response.data)
                self.assertIn(b'/admin/pos', response.data)

    def test_public_waivers_do_not_inherit_management_header(self):
        response = fixtures.main.app.test_client().get('/waiver/social-media')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'/static/admin-mobile.css', response.data)


if __name__ == '__main__':
    unittest.main()
