import unittest
import test_booking_messages as fixtures
import test_native_form_browser as browsers

main=fixtures.main

class AdminClientProfilesTest(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.BookingMessagesTest(); self.fixture.setUp()
        self.admin,self.client=self.fixture.admin,self.fixture.client
        self.account=self.fixture.fixture.account
        self.path=f'/admin/clients/{self.account.id}'
    def tearDown(self): self.fixture.tearDown()

    def test_edit_client_details_and_access_controls(self):
        path = self.path + '/edit'
        original_email = self.account.email
        data = dict(first_name='Updated', last_name='Client', phone='01234 567890',
                    address_property='12', address_street='High Street', address_city='London',
                    address_postcode='SW1A 1AA', address_country='United Kingdom',
                    email='replacement@example.com', csrf_token='admin-token')
        self.assertEqual(self.client.post(path, data=data).status_code, 302)
        self.assertEqual(self.account.first_name, 'Test')
        self.assertEqual(self.admin.post(path, data={**data, 'csrf_token': 'wrong'}).status_code, 400)
        page = self.admin.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertIn('no-store', page.headers['Cache-Control'])
        for field in ('address_property', 'address_street', 'address_city', 'address_postcode', 'address_country'):
            self.assertIn(f'name="{field}"'.encode(), page.data)
        self.assertNotIn(b'<textarea name="address"', page.data)
        self.assertEqual(self.admin.post(path, data=data).status_code, 302)
        main.db.session.refresh(self.account)
        self.assertEqual(self.account.first_name, 'Updated')
        self.assertEqual(self.account.phone, data['phone'])
        self.assertEqual(self.account.address, '12\nHigh Street\nLondon\nSW1A 1AA\nUnited Kingdom')
        Billing = main.app.extensions['client_billing_address_model']
        self.assertEqual(main.db.session.get(Billing, self.account.id).details['address_property'], '12')
        self.assertEqual(self.account.email, original_email)
        self.assertIn(self.fixture.booking.public_reference.encode(), self.admin.get(self.path).data)
        self.assertIn(b'Updated', self.admin.get('/admin/clients').data)
        response = self.admin.post(path, data={**data, 'first_name': '', 'phone': 'x' * 51})
        self.assertIn(b'role="alert"', response.data)
        main.db.session.refresh(self.account)
        self.assertEqual(self.account.first_name, 'Updated')
        self.assertEqual(self.account.phone, data['phone'])

    def test_edit_legacy_address_requires_complete_separate_fields(self):
        self.account.address = '12 High Street, London'
        main.db.session.commit()
        path = self.path + '/edit'
        self.assertIn(b'12 High Street, London', self.admin.get(path).data)
        response = self.admin.post(path, data=dict(first_name='Changed', last_name='Client',
            csrf_token='admin-token', address_property='12', address_street='High Street',
            address_city='London', address_postcode='', address_country='United Kingdom'))
        self.assertIn(b'role="alert"', response.data)
        self.assertIn(b'value="High Street"', response.data)
        main.db.session.refresh(self.account)
        self.assertEqual(self.account.first_name, 'Test')
        self.assertEqual(self.account.address, '12 High Street, London')

    def test_edit_structured_address_preserves_profile_fields(self):
        Billing = main.app.extensions['client_billing_address_model']
        main.db.session.add(Billing(client_id=self.account.id, details={
            'address_property': '1', 'address_street': 'Old Street', 'address_city': 'London',
            'address_postcode': 'N1 1AA', 'address_country': 'UK', 'client_type': 'business'}))
        main.db.session.commit()
        data = dict(first_name='Test', last_name='Client', phone='', csrf_token='admin-token',
                    address_property='2', address_street='New Street', address_city='London',
                    address_postcode='N1 2AA', address_country='UK')
        path = self.path + '/edit'
        self.assertIn(b'name="address_property"', self.admin.get(path).data)
        self.assertEqual(self.admin.post(path, data=data).status_code, 302)
        billing = main.db.session.get(Billing, self.account.id)
        self.assertEqual(billing.details['client_type'], 'business')
        self.assertEqual(billing.details['address_street'], 'New Street')
        self.assertEqual(self.account.address, '2\nNew Street\nLondon\nN1 2AA\nUK')

    def test_combined_timeline_and_order_attention(self):
        Order = main.creates_models[0]
        main.db.session.add_all([
            Order(first_name='Test', last_name='Client', email=self.account.email.upper(),
                  address='', fulfilment='collection', items_json='[]', total=12),
            Order(first_name='Private', last_name='Other', email='unrelated@example.com',
                  address='', fulfilment='collection', items_json='[]', total=99)])
        main.db.session.commit()
        data=self.fixture.data(self.client,self.fixture.client_path,'Timeline unread message')
        self.client.post(self.fixture.client_path,data=data)
        path=self.path+'/timeline'
        page=self.admin.get(path)
        self.assertEqual(page.status_code,200)
        self.assertIn(b'CL Creates order placed',page.data)
        self.assertIn(b'Timeline unread message',page.data)
        self.assertNotIn(b'99.00',page.data)
        self.assertIsNone(main.BookingMessage.query.one().read_at)
        self.assertIn('no-store',page.headers['Cache-Control'])
        self.assertEqual(self.client.get(path).status_code,302)
        dashboard=self.admin.get('/admin/dashboard')
        self.assertIn(b'Review order and send invoice',dashboard.data)

    @unittest.skipUnless(browsers.EDGE.is_file(), "Microsoft Edge is not installed")
    def test_admin_navigation_browser(self):
        browsers.NativeFormBrowserTest().browser(self.admin.get('/admin/clients').data, '''
            const star=document.querySelector('.admin-pin');
            assert(star,'tools have pin buttons');star.click();
            assert(star.getAttribute('aria-pressed')==='true','pin saves favourite');
            assert(document.querySelector('.admin-favourites a'),'favourite has a shortcut');
            star.click();assert(!document.querySelector('.admin-favourites a'),'unpin removes favourite');
            document.querySelector('[data-quick-actions]').click();
            const dialog=document.getElementById('admin-quick-actions');
            assert(dialog.open&&dialog.querySelectorAll('nav a').length===5,'quick actions open');
            dialog.querySelector('[data-close-actions]').click();assert(!dialog.open,'quick actions close');
            const menu=document.querySelector('.admin-menu-toggle');menu.click();
            assert(document.querySelector('aside').classList.contains('admin-menu-open'),'mobile menu opens');
            document.querySelector('aside').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
            assert(menu.getAttribute('aria-expanded')==='false','escape closes mobile menu');
            const form=document.querySelector('form[method="get"]');
            form.querySelector('[name="sort"]').value='newest';
            form.addEventListener('submit',event=>event.preventDefault());
            form.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));
            const saved=JSON.parse(localStorage.getItem('cl-admin-list:'+location.pathname));
            assert(saved.sort==='newest','client sorting is remembered');
            assert(!('q' in saved),'client search is not stored');
        ''',width=390)

    def test_profile_search_tabs_and_record_isolation(self):
        self.fixture.fixture.fixture.booking('unrelated@example.com',event_type='Unrelated secret event')
        self.fixture.booking.email=self.account.email.upper()
        main.db.session.commit()
        for tab in ('bookings','payments','waivers','messages','rewards','notes'):
            page=self.admin.get(self.path,query_string={'tab':tab})
            self.assertEqual(page.status_code,200, page.data[:500])
            self.assertIn('no-store',page.headers['Cache-Control'])
            self.assertNotIn(b'Unrelated secret event',page.data)
            self.assertNotIn(self.fixture.booking.date_of_birth.isoformat().encode(),page.data)
        self.assertIn(self.fixture.booking.public_reference.encode(),self.admin.get(self.path).data)
        self.assertIn(self.path.encode(),self.admin.get('/admin/search',query_string={'q':self.account.email}).data)
        self.assertIn(self.path.encode(),self.admin.get('/admin/clients').data)
        self.assertEqual(self.admin.get('/admin/clients/999999').status_code,404)
        self.assertEqual(self.admin.get(self.path+'?tab=unknown').status_code,400)

    def test_private_notes_require_admin_csrf_and_escape_content(self):
        self.assertEqual(main.app.test_client().get(self.path).status_code,302)
        self.assertEqual(self.client.get(self.path).status_code,302)
        self.assertEqual(self.admin.post(self.path,data={'note':'unauthorised'}).status_code,400)
        response=self.admin.post(self.path,data={'note':'<script>PRIVATE-NOTE</script>','csrf_token':'admin-token'})
        self.assertEqual(response.status_code,302)
        self.assertEqual(main.AdminClientNote.query.count(),1)
        page=self.admin.get(response.location)
        self.assertIn(b'&lt;script&gt;PRIVATE-NOTE&lt;/script&gt;',page.data)
        self.assertNotIn(b'<script>PRIVATE-NOTE</script>',page.data)
        self.assertNotIn(b'PRIVATE-NOTE',self.client.get('/client/').data)
        self.assertEqual(main.phone_push_models[1].query.count(),0)

    def test_account_number_search_and_paginated_client_cards(self):
        number=self.account.account_number
        self.assertRegex(number,r'^CL-A-\d{4,}$')
        page=self.admin.get('/admin/clients',query_string={'q':number.lower()})
        self.assertIn(number.encode(),page.data)
        self.assertIn(self.path.encode(),page.data)
        self.assertIn(number.encode(),self.admin.get('/admin/search',query_string={'q':number}).data)
        main.db.session.add_all([main.ClientAccount(email=f'list{i}@example.com',first_name='Paged',last_name=str(i)) for i in range(25)])
        main.db.session.commit()
        self.assertIn(b'Page 1 of 2',self.admin.get('/admin/clients').data)
        self.assertIn(number.encode(),self.admin.get(self.path).data)

    def test_profile_message_summary_keeps_unread_and_note_pagination(self):
        data=self.fixture.data(self.client,self.fixture.client_path,'Profile message')
        self.client.post(self.fixture.client_path,data=data)
        page=self.admin.get(self.path+'?tab=messages')
        self.assertIn(b'Profile message',page.data)
        self.assertIn(b'1 unread client message',page.data)
        self.assertIsNone(main.BookingMessage.query.one().read_at)

    def test_client_booking_history_filters(self):
        self.fixture.booking.email = self.account.email.upper()
        self.fixture.booking.status = 'Accepted'
        main.db.session.commit()
        for state in ('booked', 'confirmed'):
            self.assertIn(self.path.encode(), self.admin.get('/admin/clients', query_string={'status': state}).data)
        self.assertNotIn(self.path.encode(), self.admin.get('/admin/clients?status=unbooked').data)
        self.assertEqual(self.admin.get('/admin/clients?status=unknown').status_code, 400)
        main.db.session.add_all([main.AdminClientNote(client_id=self.account.id,body=f'Note {i}') for i in range(26)])
        main.db.session.commit()
        page=self.admin.get(self.path+'?tab=notes')
        self.assertIn(b'Page 1 of 2',page.data)
        self.assertNotIn(b'>Note 0<',page.data)
        self.assertIn(b'>Note 0<',self.admin.get(self.path+'?tab=notes&page=2').data)

    @unittest.skipUnless(browsers.EDGE.is_file(),'Microsoft Edge is not installed')
    def test_profile_navigation_at_phone_width(self):
        page=self.admin.get(self.path)
        browsers.NativeFormBrowserTest().browser(page.data, '''
            const nav=document.querySelector('nav[aria-label="Client profile sections"]');
            assert(nav.querySelectorAll('a').length===7,'All profile sections available');
            assert(nav.querySelector('a[href*="tab=logins"]'),'Login history section available');
            assert(nav.querySelector('[aria-current="page"]').textContent==='Bookings','Current section announced');
            assert(nav.getBoundingClientRect().right<=innerWidth+1,'Section navigation fits phone width');
            assert(document.querySelector('.admin aside a[aria-current="page"]').textContent==='Clients','Clients navigation active');
        ''',width=390)
