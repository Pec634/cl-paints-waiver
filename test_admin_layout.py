from datetime import date, timedelta
from decimal import Decimal
import json
import unittest
import test_loyalty as fixtures

main = fixtures.main

class AdminLayoutTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LoyaltyTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.admin = self.fixture.admin
        self.account = self.fixture.account
        self.booking = self.fixture.fixture.booking(self.account.email, status='Accepted', event_date=date.today()+timedelta(days=1))

    def test_dashboard_has_disclosures_and_real_priority_tones(self):
        # Create overdue document and future due document. The stored date is not changed by view.
        main.db.session.add(main.BusinessSetting(key='document_review_dates', value=json.dumps([
            dict(id='a', title='Risk assessment', due=(date.today()-timedelta(days=1)).isoformat()),
            dict(id='b', title='Insurance', due=(date.today()+timedelta(days=2)).isoformat())])))
        main.db.session.commit()
        page = self.admin.get('/admin/dashboard')
        self.assertEqual(page.status_code,200)
        self.assertIn(b'dashboard-attention-panel',page.data)
        self.assertIn(b'dashboard-event-panel',page.data)
        self.assertEqual(page.data.count(b'class="dashboard-daily-fold"'),3)
        self.assertLess(page.data.index(b'Document review overdue'),page.data.index(b'Document review due'))
        self.assertIn(b'data-tone="warning"',page.data)
        self.assertIn(b'admin-layout.js',page.data)

    def test_navigation_has_single_primary_destination_and_document_editor(self):
        page=self.admin.get('/admin/dashboard')
        html=page.get_data(as_text=True)
        nav=html.split('aria-label="Admin navigation"',1)[1].split('</nav>',1)[0]
        self.assertEqual(nav.count('href="/admin/communications/outgoing-emails"'),1)
        self.assertNotIn('href="/admin/communications/history"',nav)
        self.assertNotIn('href="/admin/legacy-waivers"',nav)
        self.assertNotIn('dashboard-tools-row',html)
        self.assertNotIn('name="title" maxlength="120"',html)
        self.assertIn('data-section-tabs',html)
        editor=self.admin.get('/admin/safety/document-reviews')
        self.assertEqual(editor.status_code,200)
        self.assertIn(b'name="version"',editor.data)
        self.assertEqual(main.app.test_client().get('/admin/safety/document-reviews').status_code,302)
        settings=self.admin.get('/admin/settings?section=booking')
        self.assertIn(b'data-section-tabs',settings.data)
        self.assertNotIn(b'id="admin-booking-email"',settings.data)
        communications=self.admin.get('/admin/communications/configuration')
        self.assertEqual(communications.status_code,200)
        self.assertIn(b'id="admin-booking-email"',communications.data)
        self.assertIn(b'data-section-tabs',communications.data)

    def test_records_detail_and_edit_keep_original_permissions_and_forms(self):
        path=f'/admin/clients/{self.account.id}'
        page=self.admin.get(path)
        self.assertEqual(page.status_code,200)
        self.assertIn(b'class="panel client-profile-contact" id="client-contact"', page.data)
        for tab in ('bookings','payments','waivers','messages','rewards','notes','logins'):
            profile = self.admin.get(path, query_string={'tab':tab})
            self.assertEqual(profile.status_code,200)
            html = profile.get_data(as_text=True)
            self.assertLess(html.index('id="client-contact"'), html.index('id="client-profile-records"'))
            self.assertIn(f'<dd>{self.account.email}</dd>',html)
            self.assertNotIn('tab=logins#client-profile-records',html)
            tools = html.split('aria-label="Client tools">',1)[1].split('</nav>',1)[0]
            self.assertEqual(tools.count('<a href='),3)
            self.assertNotIn('Upload invoice',tools)
            self.assertIn('Client photographs and permissions',tools)
            self.assertIn('Till sale history',tools)
            self.assertIn('Client activity timeline',tools)
            self.assertNotIn('<script', html.split('<title>',1)[1].split('</title>',1)[0])
            if tab=='payments':
                self.assertIn('id="client-invoice-upload"',html)
            if tab=='bookings':
                self.assertEqual(html.count('data-client-booking-panel>'),3)
                for endpoint in ('activity','share','messages'):
                    self.assertIn(f'data-src="/admin/bookings/{self.booking.id}/{endpoint}"',html)
                self.assertNotIn('<iframe',html)
                self.assertIn('client-profile-booking-panels.js',html)
        self.assertEqual(main.app.test_client().get(path).status_code,302)
        page=self.admin.get(path+'/edit')
        self.assertIn(b'data-admin-sticky-save',page.data)
        self.assertIn(b'name="csrf_token"',page.data)
        self.assertEqual(main.app.test_client().get(path+'/edit').status_code,302)
        page=self.admin.get(f'/admin/bookings/{self.booking.id}')
        self.assertEqual(page.status_code,200)
        self.assertIn(b'Event details',page.data)
        self.assertIn(b'Client details',page.data)
        self.assertIn(b'Open client profile',page.data)
        self.assertIn(f'/admin/clients/{self.account.id}?tab=bookings'.encode(),page.data)
        self.assertIn(b'Invoices and receipts',page.data)
        self.assertIn(b'Booking finances &amp; payments',page.data)
        self.assertIn(b'name="action" value="update"',page.data)

    def test_income_tables_keep_true_records_and_original_links(self):
        main.db.session.add(main.IncomeReceipt(token='layout-example',source='other',kind='payment',paid_date=date.today(),
            amount=Decimal('18.50'),method='Cash',reference='SAMPLE-LAYOUT',description='Synthetic example',recorded_by='test'))
        main.db.session.commit()
        page=self.admin.get('/admin/income?tax_year=all')
        self.assertEqual(page.status_code,200)
        self.assertEqual(page.data.count(b'data-admin-responsive-table'),2)
        self.assertIn(b'SAMPLE-LAYOUT',page.data)
        self.assertIn(b'18.50',page.data)
        self.assertIn(b'name="tax_year"',page.data)

if __name__=='__main__': unittest.main()
