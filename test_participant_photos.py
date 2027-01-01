"""Private participant images and signed permissions for individual uses."""
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
import re
import unittest
from unittest.mock import patch
from PIL import Image
import test_loyalty as fixtures
import test_native_form_browser as browsers

main = fixtures.main


class ParticipantPhotosTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LoyaltyTest()
        self.fixture.setUp()
        self.admin, self.client = self.fixture.admin, self.fixture.client
        self.person, self.account = self.fixture.person, self.fixture.account
        self.path = f'/client/members/{self.person.id}/photos'
        self.admin_path = f'/admin/participants/{self.person.id}/photos'

    def tearDown(self):
        self.fixture.tearDown()

    def upload(self, client=None, path=None, headers=None, **extra):
        client = client or self.client
        image = BytesIO()
        exif = Image.Exif()
        exif[270] = 'PRIVATE CAMERA METADATA'
        Image.new('RGB', (90, 60), 'purple').save(image, 'JPEG', exif=exif)
        image.seek(0)
        with client.session_transaction() as session:
            token = session['client_csrf']
        data = dict(csrf_token=token, action='upload', image=(image, 'camera.jpg'))
        data.update(extra)
        return client.post(path or self.path, data=data, headers=headers)

    def test_waiver_upload_reports_errors_and_opens_the_saved_photo_gallery(self):
        headers = {'Accept': 'application/json'}
        invalid = self.upload(self.admin, self.admin_path, headers=headers,
                              image=(BytesIO(b'invalid image'), 'invalid.jpg'))
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('could not be read', invalid.json['error'])
        self.assertEqual(main.ParticipantPhoto.query.count(), 0)

        saved = self.upload(self.admin, self.admin_path, headers=headers)
        self.assertEqual(saved.status_code, 200)
        gallery = self.admin.get(saved.json['redirect_url'])
        photo = main.ParticipantPhoto.query.one()
        self.assertIn(b'Photograph saved', gallery.data)
        self.assertIn(f'/participant-photos/{photo.id}/image'.encode(), gallery.data)

        self.person.waiver.responsible_email = 'unlinked-photo@example.com'
        main.db.session.commit()
        unlinked = self.upload(self.admin, self.admin_path, headers=headers)
        self.assertEqual(unlinked.status_code, 409)
        self.assertIn('using their waiver email', unlinked.json['error'])
        self.assertEqual(main.ParticipantPhoto.query.count(), 1)

    def test_iphone_heic_is_saved_as_private_jpeg(self):
        image = BytesIO()
        exif = Image.Exif()
        exif[270] = 'PRIVATE CAMERA METADATA'
        Image.new('RGB', (90, 60), 'purple').save(image, format='HEIF', exif=exif)
        image.seek(0)
        response = self.upload(self.admin, self.admin_path, headers={'Accept':'application/json'},
                               image=(image, 'IMG_0001.HEIC', 'application/octet-stream'))
        self.assertEqual(response.status_code, 200, response.data)
        photo = main.ParticipantPhoto.query.one()
        self.assertEqual(photo.client_id, self.account.id)
        with Image.open(BytesIO(photo.content)) as saved:
            self.assertEqual(saved.format, 'JPEG')
            self.assertNotIn(270, saved.getexif())
        self.assertEqual(self.client.get(f'/participant-photos/{photo.id}/image').status_code, 200)
        self.assertEqual(main.app.test_client().get(f'/participant-photos/{photo.id}/image').status_code, 401)

    def test_unlinked_participant_search_does_not_offer_an_upload_that_cannot_save(self):
        self.person.waiver.responsible_email = 'unlinked-photo@example.com'
        main.db.session.commit()
        for path in (f'/admin/participants?q={self.person.waiver.waiver_reference}',
                     f'/admin/participants?q={self.person.waiver.waiver_reference}&fragment=records',
                     f'/admin/waivers/{self.person.waiver_id}'):
            response = self.admin.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'Add image unavailable', response.data)
            self.assertIn(b'View photos', response.data)
            self.assertNotIn(b'data-photo-open', response.data)
        denied = self.upload(self.admin, self.admin_path, headers={'Accept':'application/json'})
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(main.ParticipantPhoto.query.count(), 0)

    def test_staff_permissions_and_expired_form_are_clear(self):
        staff = main.pos_staff_models[0](username='photo-staff', name='Photo staff',
            password_hash='unused', role='cashier', permissions_json='["clients"]')
        main.db.session.add(staff)
        main.db.session.commit()
        operator = main.app.test_client()
        with operator.session_transaction() as state:
            state.update(pos_staff_id=staff.id, pos_last_activity=datetime.utcnow().timestamp(),
                         pos_signed_in_at=datetime.utcnow().timestamp(), client_csrf='staff-token')
        profile = operator.get(f'/admin/clients/{self.account.id}?tab=rewards')
        self.assertEqual(profile.status_code, 200)
        self.assertNotIn(b'data-photo-open', profile.data)
        self.assertEqual(self.upload(operator, self.admin_path, headers={'Accept':'application/json'}).status_code, 403)
        staff.permissions_json = '["clients","waivers"]'
        main.db.session.commit()
        profile = operator.get(f'/admin/clients/{self.account.id}?tab=rewards')
        self.assertIn(b'data-photo-open', profile.data)
        for bad in ('wrong', 'é'):
            denied = self.upload(operator, self.admin_path, headers={'Accept':'application/json'}, csrf_token=bad)
            self.assertEqual(denied.status_code, 400)
            self.assertIn('form has expired', denied.json['error'])
        valid = self.upload(operator, self.admin_path, headers={'Accept':'application/json'})
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(main.ParticipantPhoto.query.count(), 1)
        photo = main.ParticipantPhoto.query.one()
        self.assertEqual((photo.participant_id, photo.client_id, photo.uploaded_by),
                         (self.person.id, self.account.id, 'admin'))
        self.assertEqual(main.native_form_models[1].query.count(), 0)
        self.assertEqual(main.photo_library_models[0].query.count(), 0)

    def test_selected_file_submitted_from_rendered_staff_search_form(self):
        search = self.admin.get(f'/admin/participants?q={self.person.waiver.waiver_reference}&fragment=records')
        self.assertEqual(search.status_code, 200)
        upload_forms = re.findall(rb'<form[^>]*data-photo-form[^>]*>.*?</form>', search.data, re.DOTALL)
        self.assertEqual(len(upload_forms), 2)
        form = next(form for form in upload_forms if self.admin_path.encode() in form)
        action = re.search(rb'action="([^"]+)"', form)[1].decode()
        token = re.search(rb'name="csrf_token" value="([^"]+)"', form)[1].decode()
        self.assertIn(b'name="action" value="upload"', form)
        self.assertIn(b'type="file" name="image"', form)
        image = BytesIO()
        Image.new('RGBA', (120, 80), (120, 50, 210, 180)).save(image, 'PNG')
        image.seek(0)
        selected = self.admin.post(action, data=dict(csrf_token=token, action='upload',
            image=(image, 'selected-image.png')), headers={'Accept':'application/json'})
        self.assertEqual(selected.status_code, 200, selected.data)
        photo = main.ParticipantPhoto.query.one()
        self.assertEqual(photo.participant_id, self.person.id)
        self.assertEqual(photo.client_id, self.account.id)
        self.assertIn(f'/participant-photos/{photo.id}/image'.encode(), self.admin.get(selected.json['redirect_url']).data)
        self.assertEqual(self.client.get(f'/participant-photos/{photo.id}/image').status_code, 200)
        self.assertEqual(main.native_form_models[1].query.count(), 0)

    def test_upgrade_repairs_missing_photo_table_and_preserves_existing_images(self):
        from database_migrations import MIGRATIONS
        from sqlalchemy import inspect
        # Simulate a deployed database that had completed create_all revisions
        # before ParticipantPhoto was added. No real data or external service.
        with main.db.engine.begin() as connection:
            connection.execute(MIGRATIONS.delete().where(MIGRATIONS.c.revision == '0015_participant_photos'))
            main.ParticipantPhoto.__table__.drop(connection)
        self.assertFalse(inspect(main.db.engine).has_table('participant_photo'))
        headers = {'Accept': 'application/json'}
        with patch.object(main.app.logger, 'error') as log:
            rejected = self.upload(self.admin, self.admin_path, headers=headers)
        self.assertEqual(rejected.status_code, 500)
        reference = re.search(r'reference ([A-F0-9]{8})', rejected.json['error']).group(1)
        self.assertEqual(log.call_args.args, ('Private participant photo upload failed [%s] (%s)', reference, 'OperationalError'))
        runner = main.app.test_cli_runner()
        pending = runner.invoke(args=['db-check'])
        self.assertNotEqual(pending.exit_code, 0)
        self.assertIn('0015_participant_photos', pending.output)
        upgrade = runner.invoke(args=['db-upgrade'])
        self.assertEqual(upgrade.exit_code, 0, upgrade.output)
        self.assertIn('0015_participant_photos', upgrade.output)
        self.assertTrue(inspect(main.db.engine).has_table('participant_photo'))

        # Exactly the same valid selected image can now be saved and viewed.
        saved = self.upload(self.admin, self.admin_path, headers=headers)
        self.assertEqual(saved.status_code, 200, saved.data)
        photo = main.ParticipantPhoto.query.one()
        image_path = f'/participant-photos/{photo.id}/image'
        self.assertIn(image_path.encode(), self.admin.get(saved.json['redirect_url']).data)
        self.assertEqual(self.client.get(image_path).status_code, 200)
        original = (photo.id, photo.client_id, photo.participant_id, sha256(photo.content).hexdigest())
        # An installation that already has the table and real rows must be left
        # untouched by applying the new check-first revision.
        with main.db.engine.begin() as connection:
            connection.execute(MIGRATIONS.delete().where(MIGRATIONS.c.revision == '0015_participant_photos'))
        repeat = runner.invoke(args=['db-upgrade'])
        self.assertEqual(repeat.exit_code, 0, repeat.output)
        self.assertIn('0015_participant_photos', repeat.output)
        self.assertEqual(runner.invoke(args=['db-check']).exit_code, 0)
        main.db.session.expire_all()
        photo = main.ParticipantPhoto.query.one()
        self.assertEqual((photo.id, photo.client_id, photo.participant_id, sha256(photo.content).hexdigest()), original)
        self.assertEqual(main.native_form_models[1].query.count(), 0)
        self.assertEqual(main.photo_library_models[0].query.count(), 0)

    def test_upload_links_participant_and_account_strips_metadata_and_stays_private(self):
        response = self.upload()
        self.assertEqual(response.status_code, 302)
        photo = main.ParticipantPhoto.query.one()
        self.assertEqual(response.location, f'/client/photos?participant_photo={photo.id}')
        self.assertEqual((photo.participant_id, photo.client_id, photo.uploaded_by),
                         (self.person.id, self.account.id, 'client'))
        with Image.open(BytesIO(photo.content)) as image:
            self.assertEqual(image.format, 'JPEG')
            self.assertFalse(image.getexif())
        self.assertNotIn(b'PRIVATE CAMERA METADATA', photo.content)
        path = f'/participant-photos/{photo.id}/image'
        for client in (self.client, self.admin):
            response = client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, 'image/jpeg')
            self.assertIn('no-store', response.headers['Cache-Control'])
            self.assertNotIn('ETag', response.headers)
        self.assertIn('no-store', self.client.get(self.path).headers['Cache-Control'])
        self.assertIn(b'YOUR CLIENT PORTAL', self.client.get(self.path).data)
        self.assertEqual(main.app.test_client().get(path).status_code, 401)
        self.assertEqual(main.native_form_models[1].query.count(), 0)
        self.assertEqual(main.photo_library_models[0].query.count(), 0)

    def test_admin_upload_and_entry_points(self):
        image = BytesIO()
        Image.new('RGB', (90, 60), 'purple').save(image, 'JPEG')
        image.write(b'\0' * (15_000_000 - image.tell()))
        image.seek(0)
        response = self.upload(self.admin, self.admin_path, image=(image, 'camera.jpg'),
                               terms_version='2', authority='yes',
                               social='yes', website='yes', publications='yes')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, self.admin_path)
        self.assertEqual(main.ParticipantPhoto.query.one().uploaded_by, 'admin')
        self.assertEqual(main.native_form_models[1].query.count(), 0)
        for path in (f'/admin/participants?q={self.person.waiver.waiver_reference}', f'/admin/waivers/{self.person.waiver_id}',
                     f'/admin/clients/{self.account.id}?tab=rewards'):
            page = self.admin.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'data-photo-open', page.data)
            self.assertIn(b'data-photo-limit-mb="15"', page.data)
            self.assertIn(self.admin_path.encode(), page.data)
        for path in ('/client/account', '/client/waivers'):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn(self.path.encode(), page.data)
            self.assertIn(b'capture="environment"', page.data)
        self.assertEqual(self.client.get(self.admin_path).status_code, 302)

    def test_other_accounts_and_transfers_cannot_access_old_photos(self):
        self.upload()
        photo = main.ParticipantPhoto.query.one()
        image_path = f'/participant-photos/{photo.id}/image'
        other = main.app.test_client()
        account = main.ClientAccount(email='other-photo@example.com', first_name='Other', last_name='Client')
        main.db.session.add(account)
        main.db.session.commit()
        with self.client.session_transaction() as session:
            session['client_id'] = account.id
            session['client_signed_in'] = datetime.now().timestamp()
        self.assertEqual(self.client.get(self.path).status_code, 404)
        self.assertEqual(self.client.get(image_path).status_code, 404)
        self.assertEqual(self.upload().status_code, 404)
        new_waiver = self.fixture.make_waiver(account.email, 'PHOTO-TRANSFER')
        main.db.session.add(fixtures.Custodian(participant_id=self.person.id,
                                             client_id=account.id, waiver_id=new_waiver.id))
        main.db.session.commit()
        self.assertEqual(self.client.get(self.path).status_code, 200)
        self.assertNotIn(image_path.encode(), self.client.get(self.path).data)
        self.assertEqual(self.client.get(image_path).status_code, 404)
        with other.session_transaction() as session:
            session['client_id'] = self.account.id
            session['client_signed_in'] = datetime.now().timestamp()
        self.assertEqual(other.get(self.path).status_code, 404)
        self.assertEqual(other.get(image_path).status_code, 404)
        self.assertEqual(self.admin.get(image_path).status_code, 200)

    def test_csrf_invalid_images_and_delete(self):
        self.assertEqual(self.upload(csrf_token='wrong').status_code, 400)
        self.assertEqual(self.upload(image=(BytesIO(b'<script>not an image</script>'), 'fake.jpg')).status_code, 400)
        oversized = self.upload(image=(BytesIO(b'x' * 15_000_001), 'huge.jpg'))
        self.assertEqual(oversized.status_code, 400)
        self.assertIn(b'Choose a photograph up to 15 MB.', oversized.data)
        self.assertEqual(main.ParticipantPhoto.query.count(), 0)
        self.upload()
        photo = main.ParticipantPhoto.query.one()
        data = dict(action='delete', photo_id=photo.id, csrf_token=self.fixture.fixture.csrf())
        self.assertEqual(self.client.post(self.path, data=dict(data, csrf_token='bad')).status_code, 400)
        self.assertEqual(self.client.post(self.path, data=data).status_code, 302)
        self.assertEqual(main.ParticipantPhoto.query.count(), 0)

    def test_expired_admin_session_cannot_read_photo(self):
        self.upload()
        photo = main.ParticipantPhoto.query.one()
        with self.admin.session_transaction() as session:
            session['admin_last_activity'] = datetime.utcnow().timestamp() - 1900
        self.assertEqual(self.admin.get(f'/participant-photos/{photo.id}/image').status_code, 302)

    def test_high_resolution_camera_jpeg_is_reduced_and_saved_privately(self):
        # Use synthetic 50 MP grayscale pixels, never a real participant's photo.
        raw = BytesIO()
        exif = Image.Exif()
        exif[274] = 6
        exif[270] = 'PRIVATE CAMERA METADATA'
        Image.new('L', (8000, 6250), 127).save(raw, 'JPEG', exif=exif)
        raw.seek(0)
        response = self.upload(self.admin, self.admin_path, headers={'Accept':'application/json'},
                    image=(raw, '50MP-camera.jpg'))
        self.assertEqual(response.status_code, 200, response.data)
        photo = main.ParticipantPhoto.query.one()
        with Image.open(BytesIO(photo.content)) as saved:
            self.assertEqual(saved.format, 'JPEG')
            self.assertEqual(max(saved.size), 1600)
            self.assertLess(saved.width, saved.height)
            self.assertFalse(saved.getexif())
        self.assertEqual(main.app.test_client().get(f'/participant-photos/{photo.id}/image').status_code, 401)

    def test_large_nonjpeg_and_extreme_jpeg_remain_bounded(self):
        # 26 MP PNG is not safe to decode directly, the browser resizes it.
        png = BytesIO()
        Image.new('L', (5200, 5000), 0).save(png, 'PNG')
        png.seek(0)
        invalid = self.upload(self.admin, self.admin_path, headers={'Accept':'application/json'},
                    image=(png, 'large.png'))
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('too large to decode safely', invalid.json['error'])
        self.assertEqual(main.ParticipantPhoto.query.count(), 0)
        # Alter only JPEG's SOF dimensions (72 MP) to test the safety gate,
        # without allocating 72 MP or attempting to decode its invalid payload.
        jpg = BytesIO()
        Image.new('L', (100, 100), 1).save(jpg, 'JPEG')
        header = bytearray(jpg.getvalue())
        offset = header.index(b'\xff\xc0')
        header[offset+5:offset+7] = (8000).to_bytes(2,'big')
        header[offset+7:offset+9] = (9000).to_bytes(2,'big')
        excessive = self.upload(self.admin, self.admin_path, headers={'Accept':'application/json'},
                    image=(BytesIO(header),'oversized-camera.jpg'))
        self.assertEqual(excessive.status_code, 400)
        self.assertIn('too large to decode safely', excessive.json['error'])
        self.assertEqual(main.ParticipantPhoto.query.count(), 0)

    def test_standard_upload_exposes_automatic_resize_control(self):
        page = self.admin.get(self.admin_path+'?upload=1')
        self.assertEqual(page.status_code,200)
        self.assertIn(b'data-photo-standard',page.data)
        self.assertIn(b'larger images resized automatically',page.data)
        self.assertIn(b'20270101-auto-resize',page.data)

    def test_mobile_dialog_preview_cancel_and_file_choices(self):
        if not browsers.EDGE.is_file():
            self.skipTest('Microsoft Edge is not installed')
        browsers.NativeFormBrowserTest().browser(self.client.get(self.path).data, '''
            const control = document.querySelector('[data-participant-photo]');
            const dialog = control.querySelector('dialog');
            control.querySelector('[data-photo-open]').click();
            assert(dialog.open, 'Add image opens dialog');
            assert(control.querySelector('[data-photo-camera-input]').getAttribute('capture') === 'environment', 'rear camera offered');
            let picked = false;
            const input = control.querySelector('[data-photo-input]');
            input.click = () => { picked = true; };
            control.querySelector('[data-photo-device]').click();
            assert(picked, 'device button opens upload picker');
            const files = new DataTransfer();
            const image = await new Promise(resolve => document.createElement('canvas').toBlob(resolve, 'image/jpeg'));
            files.items.add(new File([image], 'photo.jpg', {type:'image/jpeg'}));
            const camera = control.querySelector('[data-photo-camera-input]');
            let cameraPicked = false;
            camera.click = () => { cameraPicked = true; };
            control.querySelector('[data-photo-camera]').click();
            assert(cameraPicked, 'camera button opens the capture input');
            camera.files = files.files;
            change(camera);
            assert(input.files[0]?.name === 'photo.jpg', 'captured image is selected for upload');
            assert(!control.querySelector('[data-photo-preview]').hidden, 'selected image preview');
            assert(control.querySelector('[data-photo-status]').textContent.includes('photo.jpg'), 'selected filename');
            let requestDestination;
            window.fetch = async (url, options) => {
                requestDestination = url;
                if (options.body.get('image').name !== 'photo.jpg') throw Error('Missing photo in upload');
                return new Response('Forbidden', {status:403});
            };
            control.querySelector('form').requestSubmit();
            await new Promise(resolve => setTimeout(resolve, 50));
            assert(requestDestination === control.querySelector('form').getAttribute('action'), 'upload must target the participant URL, not the hidden action input');
            assert(control.querySelector('[data-photo-status]').textContent.includes('permission to upload'), 'permission denial has actionable message');
            assert(dialog.open && input.files.length === 1, 'permission denial retains the selected image');
            const deviceFiles = new DataTransfer();
            deviceFiles.items.add(new File([image], 'selected-device.jpg', {type:'image/jpeg'}));
            input.files = deviceFiles.files;
            change(input);
            window.fetch = async (url, options) => {
                requestDestination = url;
                if (options.body.get('image').name !== 'selected-device.jpg') throw Error('Missing photo in upload');
                return new Response(JSON.stringify({error:'Choose a smaller photograph.'}), {
                    status:400, headers:{'Content-Type':'application/json'}
                });
            };
            control.querySelector('form').requestSubmit();
            await new Promise(resolve => setTimeout(resolve, 50));
            assert(requestDestination === control.querySelector('form').getAttribute('action'), 'device upload must target the participant URL');
            assert(dialog.open && input.files.length === 1, 'failed upload keeps selected file');
            assert(!control.querySelector('[data-photo-preview]').hidden, 'failed upload keeps preview');
            assert(control.querySelector('[data-photo-status]').textContent === 'Choose a smaller photograph.', 'server error appears in dialog');
            assert(!control.querySelector('[data-photo-save]').disabled, 'failed upload can be retried');
            camera.files = files.files;
            window.DataTransfer = class { constructor() { throw new Error('Unsupported'); } };
            change(camera);
            assert(!input.required, 'capture fallback can submit without a device selection');
            let uploaded;
            window.fetch = async (_, options) => {
                uploaded = options.body.get('image');
                return new Response('{}', {status:400, headers:{'Content-Type':'application/json'}});
            };
            control.querySelector('form').requestSubmit();
            await new Promise(resolve => setTimeout(resolve, 50));
            assert(uploaded?.name === 'photo.jpg', 'camera upload works without DataTransfer');
            control.querySelector('[data-photo-close]').click();
            assert(!dialog.open, 'cancel closes the dialog');
            dialog.dispatchEvent(new Event('close'));
            assert(!input.files.length, 'close resets the file input');
            assert(control.querySelector('[data-photo-preview]').hidden, 'cancel clears preview');
        ''', width=390)

    def test_missing_account_and_waiver_deletion(self):
        orphan_waiver = self.fixture.make_waiver('no-account@example.com', 'PHOTO-NO-ACCOUNT')
        person = main.Participant(waiver_id=orphan_waiver.id, first_name='No', last_name='Account', age=7, gender='Other')
        main.db.session.add(person)
        main.db.session.commit()
        path = f'/admin/participants/{person.id}/photos'
        self.assertIn(b'Create a client account', self.admin.get(path).data)
        self.assertEqual(self.upload(self.admin, path).status_code, 409)
        self.upload()
        self.assertEqual(main.ParticipantPhoto.query.count(), 1)
        with self.admin.session_transaction() as state:
            token = state['client_csrf']
        self.assertEqual(self.admin.post(f'/admin/waivers/{self.person.waiver_id}/delete',
                                        headers={'X-CSRF-Token': token}).status_code, 200)
        self.assertEqual(main.ParticipantPhoto.query.count(), 0)

    def share(self, photo, purposes=('website',), **changes):
        path = f'/client/photos?participant_photo={photo.id}'
        self.assertEqual(self.client.get(path).status_code, 200)
        with self.client.session_transaction() as session:
            token, csrf = session['photo_upload_token'], session['client_csrf']
        name = self.account.first_name + ' ' + self.account.last_name
        data = dict(csrf_token=csrf, submission_token=token, terms_version='2', responsible_name=name,
                    agree='yes', authority='yes',
                    custom_0=json.dumps(dict(name=name, strokes=[[[0.1, 0.2], [0.8, 0.5]]])),
                    people_count_0='1', people_0='Alex Client | Butterfly face paint')
        data.update(dict.fromkeys(purposes, 'yes'))
        data.update(changes)
        return self.client.post(path, data=data)

    def test_send_saved_photo_through_signed_release_review_and_withdrawal(self):
        self.upload()
        source = main.ParticipantPhoto.query.one()
        self.assertIn(b'Choose photo permissions', self.client.get(self.path).data)
        permission_page = self.client.get(f'/client/photos?participant_photo={source.id}').data
        self.assertIn(f'/participant-photos/{source.id}/image'.encode(), permission_page)
        self.assertNotIn(b'name="photo_0"', permission_page)
        for name in (b'social', b'website', b'publications'):
            field = re.search(rb'<input[^>]*name="' + name + rb'"[^>]*>', permission_page).group()
            self.assertNotIn(b'checked', field)
            self.assertNotIn(b'required', field)
        self.assertIn(b'Keep photo private', permission_page)
        self.assertEqual(self.share(source).status_code, 302)
        Form, Submission, Media = main.native_form_models
        item, media = Submission.query.one(), Media.query.one()
        website_photo = main.photo_library_models[0].query.one()
        release = json.loads(item.answers_json)
        self.assertEqual(release['participant_photo_id'], source.id)
        self.assertEqual(release['participant_photo_sha256'], sha256(source.content).hexdigest())
        self.assertEqual(release['permissions'], ['website'])
        self.assertEqual((item.client_id, item.email), (self.account.id, self.account.email))
        self.assertEqual(media.submission_id, item.id)
        self.assertEqual(website_photo.status, 'pending')
        self.assertIsNotNone(main.app.extensions['native_form_records']['submission_record'](item))
        self.assertIn(b'Signed photo permission recorded', self.admin.get(self.admin_path).data)
        # Reopening or resubmitting cannot duplicate an existing active release.
        self.assertEqual(self.client.get(f'/client/photos?participant_photo={source.id}').status_code, 302)
        self.client.post(f'/client/photos?participant_photo={source.id}', data={'csrf_token':self.fixture.fixture.csrf()})
        self.assertEqual(Submission.query.count(), 1)
        self.assertEqual(self.admin.post(self.admin_path, data=dict(csrf_token='admin-token',
            action='send_library', photo_id=source.id)).status_code, 302)
        public_path = f'/website/photos/{website_photo.id}.jpg'
        guest = main.app.test_client()
        self.assertEqual(guest.get(public_path).status_code, 404)
        self.assertEqual(self.admin.post('/admin/photo-library', data=dict(csrf_token='admin-token',
            media_id=media.id, status='approved', reviewed_permissions='yes',
            alt='Colourful face paint', gallery='yes')).status_code, 302)
        self.assertEqual(guest.get(public_path).status_code, 200)
        self.assertIn(public_path.encode(), guest.get('/gallery').data)
        self.client.post('/client/photos', data=dict(csrf_token=self.fixture.fixture.csrf(),
            action='withdraw', submission_id=item.id))
        self.assertEqual(guest.get(public_path).status_code, 404)
        self.assertNotIn(public_path.encode(), guest.get('/gallery').data)
        self.assertNotIn(b'Signed photo permission recorded', self.admin.get(self.admin_path).data)

    def test_library_requires_photo_specific_signed_permission_and_ownership(self):
        self.upload()
        source = main.ParticipantPhoto.query.one()
        for invalid in (dict(authority=''), dict(agree=''), dict(purposes=()), dict(custom_0=''),
                        dict(terms_version='1'), dict(responsible_name='Someone Other')):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.share(source, **invalid).status_code, 200)
                self.assertEqual(main.native_form_models[1].query.count(), 0)
        self.admin.post(self.admin_path, data=dict(csrf_token='admin-token',
            action='send_library', photo_id=source.id))
        self.assertEqual(main.photo_library_models[0].query.count(), 0)
        self.assertEqual(self.client.post(self.path, data=dict(csrf_token=self.fixture.fixture.csrf(),
            action='send_library', photo_id=source.id)).status_code, 403)
        self.assertEqual(self.admin.post(self.admin_path, data=dict(action='send_library', photo_id=source.id)).status_code, 400)
        other_waiver = self.fixture.make_waiver('unrelated@example.com', 'OTHER-PHOTO')
        other_person = main.Participant(waiver_id=other_waiver.id, first_name='Other', last_name='Person', age=8, gender='Other')
        main.db.session.add(other_person)
        main.db.session.flush()
        foreign = main.ParticipantPhoto(participant_id=other_person.id, client_id=self.account.id,
            content=source.content, uploaded_by='admin')
        main.db.session.add(foreign)
        main.db.session.commit()
        self.assertEqual(self.client.get(f'/client/photos?participant_photo={foreign.id}').status_code, 404)
        self.assertEqual(self.client.post(f'/client/photos?participant_photo={foreign.id}').status_code, 404)

    def test_social_and_publications_permissions_do_not_allow_website_use(self):
        _, Submission, Media = main.native_form_models
        WebsitePhoto = main.photo_library_models[0]
        guest = main.app.test_client()
        for purpose in ('social', 'publications'):
            with self.subTest(purpose=purpose):
                self.upload()
                source = main.ParticipantPhoto.query.order_by(main.ParticipantPhoto.id.desc()).first()
                self.assertEqual(self.share(source, purposes=(purpose,)).status_code, 302)
                item = Submission.query.order_by(Submission.id.desc()).first()
                self.assertEqual(json.loads(item.answers_json)['permissions'], [purpose])
                self.assertEqual(self.client.get(f'/client/photos?participant_photo={source.id}').status_code, 302)
                media = Media.query.filter_by(submission_id=item.id).one()
                photo = WebsitePhoto.query.filter_by(media_id=media.id).one()
                self.assertEqual(self.admin.post('/admin/photo-library', data=dict(csrf_token='admin-token',
                    media_id=media.id, status='approved', reviewed_permissions='yes', alt='Face paint',
                    gallery='yes')).status_code, 302)
                self.assertEqual(photo.status, 'pending')
                self.assertFalse(photo.gallery)
                self.admin.post(self.admin_path, data=dict(csrf_token='admin-token', action='send_library',
                                                          photo_id=source.id))
                self.assertEqual(photo.status, 'pending')
                public_path = f'/website/photos/{photo.id}.jpg'
                self.assertEqual(guest.get(public_path).status_code, 404)
                # Public requests must still enforce the signed selection if a placement was saved previously.
                photo.status, photo.gallery = 'approved', True
                main.db.session.commit()
                self.assertEqual(guest.get(public_path).status_code, 404)
                self.assertNotIn(public_path.encode(), guest.get('/gallery').data)

    def test_existing_signed_release_retains_the_channels_it_recorded(self):
        from photo_library import PHOTO_TERMS

        self.upload()
        source = main.ParticipantPhoto.query.one()
        self.assertEqual(self.share(source).status_code, 302)
        _, Submission, Media = main.native_form_models
        item = Submission.query.one()
        old_release = dict(json.loads(item.answers_json), terms_version='1',
                           permissions=['portfolio', 'website', 'social'])
        item.terms_snapshot = PHOTO_TERMS
        item.answers_json = json.dumps(old_release)
        main.db.session.commit()
        media = Media.query.one()
        photo = main.photo_library_models[0].query.one()
        self.assertEqual(self.admin.post('/admin/photo-library', data=dict(csrf_token='admin-token',
            media_id=media.id, status='approved', reviewed_permissions='yes', alt='Face paint',
            gallery='yes')).status_code, 302)
        self.assertEqual(main.app.test_client().get(f'/website/photos/{photo.id}.jpg').status_code, 200)
        self.assertEqual(json.loads(item.answers_json)['permissions'], ['portfolio', 'website', 'social'])

    def test_permission_link_resumes_after_responsible_adult_signs_in(self):
        self.upload(self.admin, self.admin_path)
        source = main.ParticipantPhoto.query.one()
        path = f'/client/photos?participant_photo={source.id}'
        guest = main.app.test_client()
        self.assertIn(path, self.admin.get(self.admin_path).text)
        self.assertIn('/client/login', guest.get(path).location)
        # The fixture requested a code when it created the account. Let the resend cooldown pass.
        original_login = main.ClientLoginCode.query.filter_by(email=self.account.email).one()
        original_login.created_at = datetime.now() - timedelta(seconds=61)
        main.db.session.commit()
        code = self.fixture.fixture.request_code(guest, email=self.account.email, signup=False)
        self.assertEqual(self.fixture.fixture.verify(code, guest).location, path)
        permission_page = guest.get(path)
        self.assertEqual(permission_page.status_code, 200)
        self.assertIn(f'/participant-photos/{source.id}/image'.encode(), permission_page.data)
        self.assertEqual(main.native_form_models[1].query.count(), 0)

    def test_deleting_private_photo_withdraws_linked_public_copy(self):
        self.upload()
        source = main.ParticipantPhoto.query.one()
        self.share(source)
        item = main.native_form_models[1].query.one()
        media = main.native_form_models[2].query.one()
        photo = main.photo_library_models[0].query.one()
        self.admin.post('/admin/photo-library', data=dict(csrf_token='admin-token',
            media_id=media.id, status='approved', reviewed_permissions='yes', alt='Face paint', gallery='yes'))
        public_path = f'/website/photos/{photo.id}.jpg'
        self.assertEqual(main.app.test_client().get(public_path).status_code, 200)
        self.client.post(self.path, data=dict(csrf_token=self.fixture.fixture.csrf(), action='delete', photo_id=source.id))
        self.assertIn('withdrawn_at', json.loads(item.answers_json))
        self.assertEqual(main.app.test_client().get(public_path).status_code, 404)
        self.assertEqual(photo.status, 'withdrawn')
