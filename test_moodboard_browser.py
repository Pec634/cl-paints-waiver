"""Exercise Moodboard controls and mobile layout in headless Edge."""
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from PIL import Image
import test_moodboard_payments as fixtures
import test_native_form_browser as browser_helpers


@unittest.skipUnless(browser_helpers.EDGE.is_file(), 'Microsoft Edge is not installed')
class MoodboardBrowserTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.MoodboardPaymentTest()
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def test_admin_library_updates_cards_without_losing_other_edits(self):
        main = fixtures.main
        client = self.fixture.client
        primary = main.MoodboardImage.query.filter_by(title='Butterfly').one()
        other = main.MoodboardImage(title='Tiger', image_url='https://example.com/tiger.png', design_type='large')
        main.db.session.add(other)
        main.db.session.commit()
        with client.session_transaction() as session:
            session['admin_authenticated'] = True
        page = client.get('/admin/moodboard')
        csrf = self.fixture.fixture.csrf()
        headers = {'Accept': 'application/json'}
        rename = f'/admin/moodboard/{primary.id}/rename'
        title = 'Butterfly & flowers'
        failed = client.post(rename, headers=headers, data={'csrf_token': csrf, 'title': '  ', 'design_type': 'large'})
        saved = client.post(rename, headers=headers, data={'csrf_token': csrf, 'title': title, 'design_type': 'large'})
        buffer = BytesIO()
        Image.new('RGB', (16, 16), 'pink').save(buffer, format='PNG')
        buffer.seek(0)
        config = SimpleNamespace(cloud_name=None, api_key=None, api_secret=None)
        with patch.object(main.cloudinary, 'config', return_value=config):
            uploaded = client.post('/admin/moodboard/upload', headers=headers, data={
                'csrf_token': csrf, 'images': (buffer, 'Rose.png'), 'design_type': 'small',
            })
        new_card, = uploaded.json['cards']
        deleted = client.post(f'/admin/moodboard/{new_card["id"]}/delete', headers=headers, data={'csrf_token': csrf})
        setup = 'window.libraryTest = ' + json.dumps({
            'primary': primary.id, 'other': other.id, 'uploadId': new_card['id'], 'title': title,
            'saved': saved.json, 'failed': failed.json, 'uploaded': uploaded.json, 'deleted': deleted.json,
        }) + ';'
        browser_helpers.NativeFormBrowserTest.browser(self, page.data, '''
            const fixture = window.libraryTest;
            const root = document.querySelector('[data-moodboard-library]');
            const card = id => root.querySelector(`[data-library-card][data-image-id="${id}"]`);
            const form = (container, action) => container.querySelector(`[data-library-action="${action}"]`);
            const submit = element => element.querySelector('button[type="submit"]').click();
            const category = node => node.closest('[data-library-category]').dataset.libraryCategory;
            const until = async (condition, message) => {
                for (let count = 0; count < 20; count += 1) {
                    if (condition()) return;
                    await new Promise(resolve => setTimeout(resolve, 20));
                }
                throw Error(message);
            };
            const feedback = node => node.querySelector('[data-library-feedback]').textContent;
            const requests = [];
            window.fetch = async (url, options) => {
                assert(new Headers(options.headers).get('Accept') === 'application/json', 'Request in-place feedback');
                const target = new URL(url, location.href).pathname;
                requests.push(target);
                const body = options.body;
                let result, status = 200;
                if (target.endsWith('/rename')) {
                    assert(body.get('design_type') === 'large', 'Submit the selected category');
                    if (body.get('title') === '  ') {
                        result = fixture.failed;
                        status = 400;
                    } else {
                        assert(body.get('title') === fixture.title, 'Submit the edited title');
                        result = fixture.saved;
                    }
                } else if (target.endsWith('/upload')) {
                    assert(body.get('images').name === 'Rose.png', 'Submit the selected image file');
                    result = fixture.uploaded;
                } else if (target.endsWith('/delete')) {
                    result = fixture.deleted;
                } else {
                    throw Error('Unexpected request to ' + target);
                }
                return new Response(JSON.stringify(result), {status, headers: {'Content-Type': 'application/json'}});
            };
            const untouched = form(card(fixture.other), 'rename').elements.title;
            untouched.value = 'My unsaved Tiger edit';
            input(untouched);
            const edit = form(card(fixture.primary), 'rename');
            edit.elements.title.value = '  ';
            edit.elements.design_type.value = 'large';
            submit(edit);
            await until(() => feedback(card(fixture.primary)).includes(fixture.failed.error), 'Show an inline error');
            assert(edit.elements.title.value === '  ' && category(card(fixture.primary)) === 'small', 'Failed save must keep the form and its category');
            edit.elements.title.value = fixture.title;
            submit(edit);
            await until(() => category(card(fixture.primary)) === 'large', 'Move just the saved card to the new category');
            assert(feedback(card(fixture.primary)).includes(fixture.saved.messages[0].message), 'Show inline save feedback');
            assert(untouched.isConnected && untouched.value === 'My unsaved Tiger edit', 'Preserve edits made to other images');
            card(fixture.primary).querySelector('[data-preview-src]').click();
            assert(document.querySelector('#design-preview').open, 'The moved card must still preview');
            assert(document.querySelector('#design-preview-title').textContent === fixture.title, 'Preview uses the saved title');
            document.querySelector('#close-design-preview').click();

            const upload = form(root, 'upload');
            const files = new DataTransfer();
            files.items.add(new File(['image'], 'Rose.png', {type: 'image/png'}));
            upload.elements.images.files = files.files;
            upload.elements.design_type.value = 'small';
            submit(upload);
            await until(() => card(fixture.uploadId), 'Add the uploaded card in the existing library');
            assert(category(card(fixture.uploadId)) === 'small', 'Place the uploaded card in its category');
            card(fixture.uploadId).querySelector('[data-preview-src]').click();
            assert(document.querySelector('#design-preview').open, 'The new card must preview');
            document.querySelector('#close-design-preview').click();
            window.confirm = () => false;
            const remove = form(card(fixture.uploadId), 'delete');
            submit(remove);
            assert(requests.length === 3 && card(fixture.uploadId), 'Cancellation must leave the card and skip the request');
            window.confirm = () => true;
            submit(remove);
            await until(() => !card(fixture.uploadId), 'Remove the deleted card without refreshing');
            assert(untouched.isConnected && untouched.value === 'My unsaved Tiger edit', 'Upload and deletion must preserve the other edit');
        ''', width=390, setup=setup)

    def test_public_image_preview_fits_mobile_and_restores_focus(self):
        page = self.fixture.client.get(f'/moodboard/event/{self.fixture.event.id}')
        browser_helpers.NativeFormBrowserTest.browser(self, page.data, '''
            const preview = document.querySelector('[data-preview-src]');
            preview.focus();
            preview.click();
            const dialog = document.getElementById('design-preview');
            assert(dialog.open, 'Public preview should open');
            assert(dialog.querySelector('h2').textContent === preview.dataset.previewLabel, 'Preview should show the design label');
            assert(dialog.querySelector('img').src === preview.dataset.previewSrc, 'Preview should show the selected image');
            const rect = dialog.getBoundingClientRect();
            assert(rect.left >= 0 && rect.right <= innerWidth + 1, 'Preview should fit on mobile');
            document.getElementById('close-design-preview').click();
            assert(!dialog.open, 'Preview should close');
            await new Promise(resolve => setTimeout(resolve, 50));
            assert(document.activeElement === preview, 'Closing preview should restore focus');
        ''', width=390)


if __name__ == '__main__':
    unittest.main()
