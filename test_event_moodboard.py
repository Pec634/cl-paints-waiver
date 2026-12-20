import unittest
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import test_client_portal as portal_tests

main = portal_tests.main


class EventMoodboardTest(unittest.TestCase):
    def setUp(self):
        self.fixture = portal_tests.ClientPortalTest()
        self.fixture.setUp()
        self.client = self.fixture.client
        self.event = main.Event(name='Summer fair', status='Open')
        self.other = main.Event(name='Other fair', status='Open')
        main.db.session.add_all([self.event, self.other])
        main.db.session.flush()
        for title, event, active in [('Butterfly', self.event, True),
                                     ('Hidden design', self.event, False),
                                     ('Other design', self.other, True)]:
            image = main.MoodboardImage(title=title, image_url='https://example.com/design.png', active=active)
            main.db.session.add(image)
            main.db.session.flush()
            main.db.session.add(main.EventMoodboardImage(event_id=event.id, image_id=image.id))
        main.db.session.commit()

    def tearDown(self):
        self.fixture.tearDown()

    def test_public_gallery_is_event_specific_and_updates(self):
        path = f'/moodboard/event/{self.event.id}'
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Butterfly', page.data)
        self.assertNotIn(b'Hidden design', page.data)
        self.assertNotIn(b'Other design', page.data)
        main.EventMoodboardImage.query.filter_by(event_id=self.event.id).delete()
        main.db.session.commit()
        self.assertIn(b'not been added yet', self.client.get(path).data)
        self.event.status = 'Archived'
        main.db.session.commit()
        self.assertEqual(self.client.get(path).status_code, 410)
        self.assertEqual(self.client.get('/moodboard/event/99999').status_code, 404)

    def saved_designs(self, event):
        assignments = main.EventMoodboardImage.query.filter_by(event_id=event.id).order_by(
            main.EventMoodboardImage.sort_order, main.EventMoodboardImage.id,
        )
        return [assignment.image.title for assignment in assignments]

    def test_events_history_includes_archived_moodboards(self):
        self.event.status = 'Archived'
        main.db.session.commit()
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True

        events = self.client.get('/admin/events')
        self.assertEqual(events.status_code, 200)
        self.assertIn(b'Moodboard history', events.data)
        page = self.client.get(f'/admin/events?moodboard_history_id={self.event.id}')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Summer fair', page.data)
        self.assertIn(b'Butterfly', page.data)
        self.assertNotIn(b'Hidden design', page.data)
        self.assertEqual(self.client.get(f'/moodboard/event/{self.event.id}').status_code, 410)

    def test_copy_moodboard_requires_confirmation_to_replace_and_keeps_source_order(self):
        self.event.status = 'Archived'
        butterfly = main.MoodboardImage.query.filter_by(title='Butterfly').one()
        assignment = main.EventMoodboardImage.query.filter_by(event_id=self.event.id, image_id=butterfly.id).one()
        assignment.sort_order = 20
        zebra = main.MoodboardImage(title='Zebra', image_url='/zebra.png')
        main.db.session.add(zebra)
        main.db.session.flush()
        main.db.session.add(main.EventMoodboardImage(event_id=self.event.id, image_id=zebra.id, sort_order=10))
        main.db.session.commit()
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        self.client.get('/admin/events')
        data = {'csrf_token': self.fixture.csrf(), 'destination_event_id': self.other.id}
        path = f'/admin/events/{self.event.id}/moodboard/copy'

        needs_confirmation = self.client.post(path, data=data)
        self.assertEqual(needs_confirmation.location,
                         f'/admin/events?moodboard_history_id={self.event.id}#event-moodboard-history')
        self.assertEqual(self.saved_designs(self.other), ['Other design'])

        copied = self.client.post(path, data={**data, 'replace': 'yes'})
        destination = f'/admin/events?moodboard_history_id={self.other.id}#event-moodboard-history'
        self.assertEqual(copied.location, destination)
        self.assertEqual(self.saved_designs(self.other), ['Zebra', 'Butterfly'])
        self.assertEqual(self.saved_designs(self.event), ['Hidden design', 'Zebra', 'Butterfly'])
        self.assertEqual(self.client.post(path, data=data).location, destination)
        self.assertEqual(self.saved_designs(self.other), ['Zebra', 'Butterfly'])

        gallery = self.client.get(f'/moodboard/event/{self.other.id}')
        self.assertEqual(gallery.status_code, 200)
        self.assertLess(gallery.data.index(b'Zebra'), gallery.data.index(b'Butterfly'))
        self.assertNotIn(b'Hidden design', gallery.data)
        self.assertNotIn(b'Other design', gallery.data)
        import qrcode
        with patch('qrcode.make', wraps=qrcode.make) as make:
            qr = self.client.get(f'/admin/events/{self.other.id}/moodboard/qr')
            self.assertEqual(qr.mimetype, 'image/svg+xml')
            self.assertTrue(make.call_args.args[0].endswith(f'/moodboard/event/{self.other.id}'))

    def test_copy_moodboard_validates_permissions_and_target(self):
        target = main.Event(name='New fair', status='Closed')
        self.other.status = 'Archived'
        main.db.session.add(target)
        main.db.session.commit()
        path = f'/admin/events/{self.event.id}/moodboard/copy'
        self.assertEqual(self.client.post(path, data={'destination_event_id': target.id}).status_code, 302)
        self.assertEqual(self.saved_designs(target), [])
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        self.client.get('/admin/events')
        token = self.fixture.csrf()
        for destination, csrf, status in [
            (target.id, 'wrong-token', 400),
            (self.event.id, token, 400),
            (self.other.id, token, 404),
            (99999, token, 404),
        ]:
            with self.subTest(destination=destination, status=status):
                result = self.client.post(path, data={'csrf_token': csrf, 'destination_event_id': destination})
                self.assertEqual(result.status_code, status)
        self.assertEqual(self.saved_designs(target), [])
        self.assertEqual(self.saved_designs(self.other), ['Other design'])
        copied = self.client.post(path, data={'csrf_token': token, 'destination_event_id': target.id})
        self.assertEqual(copied.location,
                         f'/admin/events?moodboard_history_id={target.id}#event-moodboard-history')
        self.assertEqual(self.saved_designs(target), ['Butterfly'])

    def test_event_staff_need_moodboard_permission_to_view_history_and_copy(self):
        staff = main.pos_staff_models[0](username='event-editor', name='Event editor',
            role='cashier', password_hash='unused', permissions_json='["events"]')
        main.db.session.add(staff)
        main.db.session.commit()
        with self.client.session_transaction() as session:
            now = datetime.utcnow().timestamp()
            session.update(pos_staff_id=staff.id, pos_signed_in_at=now, pos_last_activity=now)

        events_path = f'/admin/events?moodboard_history_id={self.event.id}'
        copy_path = f'/admin/events/{self.event.id}/moodboard/copy'
        page = self.client.get(events_path)
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b'Moodboard history', page.data)
        data = {'csrf_token': self.fixture.csrf(), 'destination_event_id': self.other.id, 'replace': 'yes'}
        self.assertEqual(self.client.post(copy_path, data=data).status_code, 403)
        self.assertEqual(self.saved_designs(self.other), ['Other design'])

        staff.permissions_json = '["events", "moodboards"]'
        main.db.session.commit()
        page = self.client.get(events_path)
        self.assertIn(b'Moodboard history', page.data)
        self.assertIn(b'Copy moodboard', page.data)
        self.assertEqual(self.client.post(copy_path, data=data).status_code, 302)
        self.assertEqual(self.saved_designs(self.other), ['Butterfly'])

    def test_copying_a_moodboard_without_active_designs_preserves_destination(self):
        main.MoodboardImage.query.filter_by(title='Butterfly').one().active = False
        main.db.session.commit()
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        self.client.get('/admin/events')
        copied = self.client.post(f'/admin/events/{self.event.id}/moodboard/copy',
            data={'csrf_token': self.fixture.csrf(), 'destination_event_id': self.other.id, 'replace': 'yes'},
            follow_redirects=True)
        self.assertEqual(copied.status_code, 200)
        self.assertIn(b'This moodboard has no available designs to copy.', copied.data)
        self.assertEqual(self.saved_designs(self.other), ['Other design'])

    def test_admin_qr_preview_and_print(self):
        root = f'/admin/events/{self.event.id}/moodboard'
        for suffix in ('', '/qr', '/print'):
            self.assertEqual(self.client.get(root + suffix).status_code, 302)
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        self.assertIn(b'Preview event moodboard', self.client.get(root).data)
        qr = self.client.get(root + '/qr')
        self.assertEqual(qr.status_code, 200)
        self.assertEqual(qr.mimetype, 'image/svg+xml')
        self.assertIn(b'<svg', qr.data)
        page = self.client.get(root + '/print')
        self.assertEqual(page.status_code, 200)
        self.assertIn((root + '/qr').encode(), page.data)
        self.assertIn(b'<title>Printables | CL Paints</title>', page.data)
        self.assertIn(b'<h1>Printables</h1>', page.data)
        self.assertIn(b'data-sign-kind="moodboard"', page.data)
        self.assertNotIn(b'gain loyalty points', page.data)
        self.assertEqual(page.data.count(b'class="moodboard-sheet"'), 2)
        for code in ('waiver', 'account'):
            qr_url = f'/admin/events/{self.event.id}/{code}/qr'
            self.assertEqual(page.data.count(qr_url.encode()), 2)
            self.assertEqual(self.client.get(qr_url).mimetype, 'image/svg+xml')
        sign_page = self.client.get(root + '/print?layout=sign')
        self.assertIn(b'<h1>Printables</h1>', sign_page.data)
        self.assertIn(b'id="sign-qr"', sign_page.data)
        events = self.client.get(f'/admin/events?moodboard_event_id={self.event.id}')
        self.assertEqual(events.status_code, 200)
        self.assertIn((root + '/print').encode(), events.data)
        self.assertIn(f'/moodboard/event/{self.event.id}'.encode(), events.data)

    def test_workspace_opens_existing_printable_editors_with_their_options(self):
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        tool = 'event_printables'
        workspace = self.client.get('/admin/edit', query_string={'tool': tool})
        self.assertEqual(workspace.status_code, 200)
        self.assertIn(b'src="/admin/events/printables"', workspace.data)
        picker = self.client.get('/admin/events/printables', query_string={'event_id': self.event.id})
        for label in (b'Waiver sign', b'Combined QR sign', b'A4 moodboard sheets', b'Individual moodboard photos'):
            self.assertIn(label, picker.data)
        target = f'/admin/events/{self.event.id}/moodboard/print?layout=sign'
        editor = self.client.get(target)
        self.assertIn(b'data-editor-workspace-url="/admin/edit?tool=event_printables', editor.data)
        workspace = self.client.get('/admin/edit', query_string={'tool': tool, 'editor': target})
        self.assertEqual(workspace.status_code, 200)
        self.assertIn(f'src="{target}"'.encode(), workspace.data)
        for target in ('//example.com/admin/print', '/admin/settings', '/admin/events/../settings'):
            self.assertEqual(self.client.get('/admin/edit', query_string={'tool': tool, 'editor': target}).status_code, 404)

    def test_workspace_moodboard_picker_can_copy_saved_designs(self):
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
            session['client_csrf'] = 'editor-token'
        page = self.client.get('/admin/moodboard/events', query_string={
            'event_id': self.event.id, 'moodboard_history_id': self.event.id,
        })
        self.assertEqual(page.status_code, 200)
        self.assertIn(f'href="/admin/events/{self.event.id}/moodboard"'.encode(), page.data)
        self.assertIn(b'name="return_to" value="moodboard_editor"', page.data)
        response = self.client.post(f'/admin/events/{self.event.id}/moodboard/copy', data={
            'csrf_token': 'editor-token', 'destination_event_id': self.other.id,
            'return_to': 'moodboard_editor', 'replace': 'yes',
        })
        self.assertEqual(response.location, f'/admin/moodboard/events?moodboard_history_id={self.other.id}#event-moodboard-history')
        self.assertEqual(self.saved_designs(self.other), ['Butterfly'])

    def sign_context(self):
        path = f'/admin/events/{self.event.id}/moodboard/print?layout=sign'
        with patch.object(main, 'render_template', wraps=main.render_template) as render:
            self.assertEqual(self.client.get(path).status_code, 200)
        return render.call_args.kwargs

    def test_standalone_sign_offers_its_event_codes_and_loyalty_setup(self):
        event_codes = ['moodboard', 'waiver', 'account']
        public_links = ['cl-creates', 'website']
        with self.client.session_transaction() as state:
            state['admin_authenticated'] = True
        code_model = main.loyalty_models[0]
        main.db.session.add(code_model(event_id=self.other.id, token='other-loyalty-code'))
        main.db.session.commit()
        context = self.sign_context()
        self.assertEqual([item['key'] for item in context['qr_codes']], event_codes + public_links)
        prefix = f'/admin/events/{self.event.id}'
        self.assertEqual(context['loyalty_setup_url'], prefix + '/loyalty')

        main.db.session.add(code_model(event_id=self.event.id, token='current-loyalty-code'))
        main.db.session.commit()
        context = self.sign_context()
        self.assertEqual([item['key'] for item in context['qr_codes']], event_codes + ['loyalty'] + public_links)
        self.assertIsNone(context['loyalty_setup_url'])
        import qrcode
        with patch('qrcode.make', wraps=qrcode.make) as make:
            for item, target in zip(context['qr_codes'], (
                    f'/moodboard/event/{self.event.id}', f'/waiver/event/{self.event.id}',
                    '/client/login', '/client/loyalty/scan/current-loyalty-code',
                    'https://my.clpaints.com/cl-creates', 'https://my.clpaints.com/'), strict=True):
                with self.subTest(code=item['key']):
                    self.assertTrue(item['url'].startswith(prefix + '/'))
                    self.assertEqual(self.client.get(item['url']).mimetype, 'image/svg+xml')
                    self.assertTrue(make.call_args.args[0].endswith(target))

        private = self.fixture.booking('private-sign@example.com', status='Accepted', publicity_type='Private')
        self.event.booking_id = private.id
        self.event.booking_day_number = 1
        main.db.session.commit()
        context = self.sign_context()
        self.assertEqual([item['key'] for item in context['qr_codes']], event_codes + public_links)
        self.assertIsNone(context['loyalty_setup_url'])

    def test_standalone_sign_lists_only_qrs_staff_can_load(self):
        staff = main.pos_staff_models[0](username='sign-editor', name='Sign editor',
            role='cashier', password_hash='unused', permissions_json='["moodboards"]')
        code = main.loyalty_models[0](event_id=self.event.id, token='current-loyalty-code')
        main.db.session.add_all([staff, code])
        main.db.session.commit()
        with self.client.session_transaction() as state:
            now = datetime.utcnow().timestamp()
            state.update(pos_staff_id=staff.id, pos_signed_in_at=now, pos_last_activity=now)
        context = self.sign_context()
        self.assertEqual([item['key'] for item in context['qr_codes']], ['moodboard', 'account', 'cl-creates', 'website'])
        self.assertIsNone(context['loyalty_setup_url'])
        for item in context['qr_codes']:
            self.assertEqual(self.client.get(item['url']).mimetype, 'image/svg+xml')
        prefix = f'/admin/events/{self.event.id}'
        self.assertEqual(self.client.get(prefix + '/waiver/qr').status_code, 403)
        self.assertEqual(self.client.get(prefix + '/loyalty/qr').status_code, 403)

    def test_print_sheets_group_only_saved_active_event_designs(self):
        butterfly = main.MoodboardImage.query.filter_by(title='Butterfly').one()
        butterfly.design_type = 'large'
        butterfly.image_url = '/butterfly-print.png'
        small = main.MoodboardImage(title='Heart', image_url='/heart-print.png', design_type='small')
        main.db.session.add(small)
        main.db.session.flush()
        main.db.session.add(main.EventMoodboardImage(event_id=self.event.id, image_id=small.id))
        main.db.session.commit()
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        page = self.client.get(f'/admin/events/{self.event.id}/moodboard/print')
        self.assertEqual(page.status_code, 200)
        large_sheet, small_sheet = page.data.split(b'data-sheet="2"')
        self.assertIn(b'src="/butterfly-print.png" alt="Design L - 1"', large_sheet)
        self.assertIn(b'src="/heart-print.png" alt="Design S - 1"', small_sheet)
        self.assertNotIn(b'example.com/design.png', page.data)

    def test_upload_without_cloudinary_can_be_printed_and_deleted(self):
        buffer = BytesIO()
        Image.new('RGB', (16, 16), 'pink').save(buffer, format='PNG')
        content = buffer.getvalue()
        buffer.seek(0)
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        config = SimpleNamespace(cloud_name=None, api_key=None, api_secret=None)
        with patch.object(main.cloudinary, 'config', return_value=config), patch.object(main.cloudinary.uploader, 'upload') as upload:
            response = self.client.post('/admin/moodboard/upload', data={
                'images': [(buffer, 'Test-design.png'), (BytesIO(content), 'renamed-copy.png'), (BytesIO(b'invalid'), 'broken.png')],
                'design_type': 'small',
            }, follow_redirects=True)
        upload.assert_not_called()
        self.assertIn(b'1 image(s) could not be uploaded', response.data)
        self.assertIn(b'Uploaded 1 image(s)', response.data)
        self.assertIn(b'Skipped 1 duplicate image(s)', response.data)
        self.assertIn(b'aria-label="Preview Test design"', response.data)
        self.assertIsNone(main.MoodboardImage.query.filter_by(title='renamed copy').first())
        image = main.MoodboardImage.query.filter_by(title='Test design').one()
        image_id, image_url = image.id, image.image_url
        main.db.session.add(main.EventMoodboardImage(event_id=self.event.id, image_id=image_id))
        main.db.session.commit()
        printable = self.client.get(f'/admin/events/{self.event.id}/moodboard/print')
        self.assertIn(image_url.encode(), printable.data)
        served = main.app.test_client().get(image_url)
        self.assertEqual((served.mimetype, served.data), ('image/png', content))
        self.assertEqual(self.client.post(f'/admin/moodboard/{image_id}/delete').status_code, 302)
        self.assertIsNone(main.db.session.get(main.MoodboardImageFile, image_id))
        self.assertEqual(self.client.get(image_url).status_code, 404)

    def test_library_json_rename_moves_category_and_delete_removes_event_links(self):
        image = main.MoodboardImage.query.filter_by(title='Butterfly').one()
        image_id = image.id
        rename = f'/admin/moodboard/{image_id}/rename'
        delete = f'/admin/moodboard/{image_id}/delete'
        headers = {'Accept': 'application/json'}
        self.assertEqual(self.client.post(rename, headers=headers).status_code, 401)
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        self.client.get('/admin/moodboard')
        token = self.fixture.csrf()
        invalid = self.client.post(rename, headers=headers, data={
            'csrf_token': token, 'title': '  ', 'design_type': 'small',
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertFalse(invalid.json['success'])
        self.assertTrue(invalid.json['error'])
        self.assertEqual((image.title, image.design_type), ('Butterfly', 'large'))

        saved = self.client.post(rename, headers=headers, data={
            'csrf_token': token, 'title': ' Butterfly & flowers ', 'design_type': 'small',
        })
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.json['success'])
        self.assertEqual(saved.json['image'], {'id': image_id, 'title': 'Butterfly & flowers', 'design_type': 'small'})
        self.assertIn(b'Butterfly &amp; flowers', self.client.get(f'/moodboard/event/{self.event.id}').data)

        removed = self.client.post(delete, headers=headers, data={'csrf_token': token})
        self.assertEqual(removed.status_code, 200)
        self.assertTrue(removed.json['success'])
        self.assertEqual(removed.json['deleted_id'], image_id)
        self.assertIsNone(main.db.session.get(main.MoodboardImage, image_id))
        self.assertIsNone(main.EventMoodboardImage.query.filter_by(image_id=image_id).first())
        missing = self.client.post(delete, headers=headers, data={'csrf_token': token})
        self.assertEqual(missing.status_code, 404)
        self.assertFalse(missing.json['success'])

    def test_library_json_upload_returns_new_cards_and_partial_results(self):
        buffer = BytesIO()
        Image.new('RGB', (16, 16), 'pink').save(buffer, format='PNG')
        content = buffer.getvalue()
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        self.client.get('/admin/moodboard')
        token = self.fixture.csrf()
        config = SimpleNamespace(cloud_name=None, api_key=None, api_secret=None)
        headers = {'Accept': 'application/json'}
        with patch.object(main.cloudinary, 'config', return_value=config):
            response = self.client.post('/admin/moodboard/upload', headers=headers, data={
                'csrf_token': token,
                'images': [(BytesIO(content), 'Rose.png'), (BytesIO(content), 'Copy.png'), (BytesIO(b'invalid'), 'Broken.png')],
                'design_type': 'small',
            })
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json['success'])
            self.assertEqual({item['category'] for item in response.json['messages']}, {'success', 'info', 'error'})
            card, = response.json['cards']
            image = main.MoodboardImage.query.filter_by(title='Rose').one()
            self.assertEqual((card['id'], card['design_type']), (image.id, 'small'))
            self.assertIn('aria-label="Preview Rose"', card['html'])
            for name, expected_status in [('Copy.png', 200), ('Broken.png', 400)]:
                with self.subTest(name=name):
                    result = self.client.post('/admin/moodboard/upload', headers=headers, data={
                        'csrf_token': token,
                        'images': [(BytesIO(content if name == 'Copy.png' else b'invalid'), name)],
                    })
                    self.assertEqual(result.status_code, expected_status)
                    if expected_status == 200:
                        self.assertTrue(result.json['success'])
                        self.assertEqual(result.json['cards'], [])
                    else:
                        self.assertFalse(result.json['success'])
                        self.assertTrue(result.json['error'])

    def test_editable_prices_and_waiver_labels(self):
        path = '/admin/moodboard/prices'
        self.assertEqual(self.client.post(path).status_code, 302)
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        self.assertEqual(self.client.post(path).status_code, 400)
        self.client.get('/admin/moodboard')
        token = self.fixture.csrf()
        for invalid in ('NaN', 'Infinity', '-1', '3.555', '10000'):
            response = self.client.post(path, data={'csrf_token': token, 'small_price': invalid, 'large_price': '6'})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(main.get_moodboard_prices()['large'], '5.00')
        response = self.client.post(path, data={'csrf_token': token, 'small_price': '4', 'large_price': '6.50'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(main.get_moodboard_prices(), {'small': '4.00', 'large': '6.50'})
        gallery = self.client.get(f'/moodboard/event/{self.event.id}')
        self.assertIn(b'&pound;6.50', gallery.data)
        waiver = self.client.get(f'/waiver/event/{self.event.id}')
        self.assertIn(f'/moodboard/event/{self.event.id}'.encode(), waiver.data)
        self.assertNotIn(b'Full Face', waiver.data)
        self.assertNotIn(b'Half Face', waiver.data)
        self.assertNotIn(b'&pound;6.50', waiver.data)


if __name__ == '__main__':
    unittest.main()
