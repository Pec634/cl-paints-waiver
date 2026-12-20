"""Exercise the standalone Moodboard QR layout in headless Edge."""
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from pypdf import PdfReader

import test_client_portal as fixtures
import test_native_form_browser as browser_helpers


@unittest.skipUnless(browser_helpers.EDGE.is_file(), 'Microsoft Edge is not installed')
class MoodboardSignGridTest(unittest.TestCase):
    browser = browser_helpers.NativeFormBrowserTest.browser
    codes = ('moodboard', 'waiver', 'account', 'loyalty', 'cl-creates', 'website')

    def setUp(self):
        self.fixture = fixtures.ClientPortalTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.client = self.fixture.client
        with self.client.session_transaction() as session:
            session['admin_authenticated'] = True
        main = fixtures.main
        event = main.Event(name='QR layout test', status='Open')
        main.db.session.add(event)
        main.db.session.flush()
        self.event_id = event.id
        main.db.session.add(main.loyalty_models[0](event_id=event.id, token='sign-grid-test-loyalty'))
        main.db.session.commit()
        self.key = f'cl-moodboard-sign-v1-{self.event_id}'

    def sign_markup(self, broken_code=None):
        root = f'/admin/events/{self.event_id}'
        page = self.client.get(f'{root}/moodboard/print?layout=sign')
        self.assertEqual(page.status_code, 200)
        markup = page.data
        for code in self.codes:
            url = f'{root}/{code}/qr'
            response = self.client.get(url)
            self.assertEqual(response.mimetype, 'image/svg+xml')
            data = b'broken' if code == broken_code else base64.b64encode(response.data)
            markup = markup.replace(url.encode(), b'data:image/svg+xml;base64,' + data)
        return markup

    def browser_setup(self, saved):
        return (
            f'window.signStorageKey = {json.dumps(self.key)};'
            f'localStorage.setItem(window.signStorageKey, {json.dumps(json.dumps(saved))});'
        )

    def test_add_move_swap_and_save_a_brick_layout(self):
        original_text = {
            'heading': 'My saved heading. ' * 9 + 'End',
            'reward': 'My saved message. ' * 12 + 'End',
            'instructions': 'Step-by-step instructions. ' * 10 + 'End',
            'footer': 'My saved footer. ' * 10 + 'End',
        }
        self.browser(self.sign_markup(), '''
            const board = document.querySelector('[data-sign-qr-board]');
            const slots = [...board.querySelectorAll('[data-sign-qr-slot]')];
            const codeIn = slot => slot.querySelector('[data-sign-qr-code]')?.dataset.signQrCode ?? null;
            const buttonIn = slot => slot.querySelector('.sign-qr-slot-control');
            const choices = [...document.querySelectorAll('[data-sign-qr-choice]')];
            const form = document.getElementById('sign-controls');
            const footer = document.querySelector('[data-sign-text="footer"]');
            footer.click();
            assert(document.activeElement === form.elements.footer, 'selecting canvas text did not open the original setting');
            assert(form.elements.footer.closest('details').open, 'text settings are not visible');
            assert(slots.length === 6, 'Show six positions for the printable blocks');
            assert(choices.filter(choice => choice.checked).map(choice => choice.value).join() === 'moodboard',
                   'A previous sign should start with its usual Moodboard QR');
            assert(codeIn(slots[1]) === 'moodboard', 'The original QR starts in the centre');
            const originalText = JSON.parse(localStorage.getItem(window.signStorageKey));
            for (const [name, text] of Object.entries(originalText)) {
                assert(form.elements[name].maxLength === -1 && form.elements[name].value === text, 'Restore full text: ' + name);
                assert(document.querySelector('[data-sign-text="' + name + '"]').textContent === text, 'Preview full text: ' + name);
            }

            const empty = slots.find(slot => !codeIn(slot));
            buttonIn(slots[1]).click();
            assert(buttonIn(slots[1]).getAttribute('aria-pressed') === 'true', 'Announce the selected block');
            buttonIn(empty).click();
            assert(codeIn(empty) === 'moodboard' && codeIn(slots[1]) === null, 'Move a block into an empty position');

            choices.find(choice => choice.value === 'cl-creates').click();
            assert(slots.map(codeIn).includes('cl-creates'), 'Add the CL Creates code individually');
            document.getElementById('sign-add-all').click();
            assert(choices.every(choice => choice.checked), 'Add all available codes in one step');
            const selected = slots.map(codeIn).filter(Boolean).sort();
            assert(selected.join() === 'account,cl-creates,loyalty,moodboard,waiver,website', 'Show all six printable blocks');
            assert(codeIn(empty) === 'moodboard', 'Adding codes preserves an existing position');

            const target = slots.find(slot => codeIn(slot) === 'website');
            const transfer = new DataTransfer();
            const drag = (slot, name) => buttonIn(slot).dispatchEvent(
                new DragEvent(name, {bubbles: true, cancelable: true, dataTransfer: transfer})
            );
            drag(empty, 'dragstart');
            drag(target, 'dragover');
            drag(target, 'drop');
            drag(empty, 'dragend');
            assert(codeIn(target) === 'moodboard' && codeIn(empty) === 'website', 'Dragging onto the website block swaps them');

            const left = slot => slot.getBoundingClientRect().left;
            assert(Math.abs(left(slots[3]) - left(slots[0])) < 1, 'Grid rows start aligned');
            form.elements.qrLayout.value = 'brick';
            change(form.elements.qrLayout);
            assert(left(slots[3]) > left(slots[0]) + 1, 'Brick layout offsets the lower row');
            assert(document.documentElement.scrollWidth <= innerWidth + 1, 'The blocks fit a phone screen');

            document.getElementById('save-sign').click();
            const saved = JSON.parse(localStorage.getItem(window.signStorageKey));
            assert(saved.qrLayout === 'brick' && saved.qrSlots.join() === slots.map(codeIn).join(),
                   'Save the layout and every block position');
            for (const [name, text] of Object.entries(originalText)) {
                assert(saved[name] === text, 'Save full text alongside the QR layout: ' + name);
            }

            const print = document.getElementById('print-sign');
            for (let attempt = 0; print.disabled && attempt < 40; attempt += 1) {
                await new Promise(resolve => setTimeout(resolve, 20));
            }
            let prints = 0;
            window.print = () => { prints += 1; };
            print.click();
            assert(prints === 1, 'Print with all six codes selected');
        ''', width=390, setup=self.browser_setup(original_text))

    def test_restore_selected_codes_and_block_print_for_failed_selection(self):
        saved = {
            'qrSlots': ['account', None, 'moodboard', None, None, 'waiver'],
            'qrLayout': 'brick',
            'paper': 'A5',
            'orientation': 'landscape',
        }
        self.browser(self.sign_markup(broken_code='loyalty'), '''
            const slots = [...document.querySelectorAll('[data-sign-qr-slot]')];
            const codeIn = slot => slot.querySelector('[data-sign-qr-code]')?.dataset.signQrCode ?? null;
            const chosen = code => document.querySelector('[data-sign-qr-choice][value="' + code + '"]');
            const print = document.getElementById('print-sign');
            const until = async (condition, message) => {
                for (let attempt = 0; attempt < 40; attempt += 1) {
                    if (condition()) return;
                    await new Promise(resolve => setTimeout(resolve, 20));
                }
                throw Error(message);
            };
            assert(slots.map(codeIn).join() === 'account,,moodboard,,,waiver', 'Restore placements including empty slots');
            assert(document.getElementById('sign-controls').elements.qrLayout.value === 'brick', 'Restore the saved layout');
            assert(document.getElementById('print-page-size').textContent.includes('A5 landscape'), 'Restore the saved paper settings');
            await until(() => !print.disabled, 'An unselected broken image must not block printing');
            let prints = 0;
            window.print = () => { prints += 1; };
            print.click();
            assert(prints === 1, 'Print the selected QR codes');

            chosen('loyalty').click();
            const loyalty = () => document.querySelector('[data-sign-qr-code="loyalty"] img');
            await until(() => slots.map(codeIn).includes('loyalty') && loyalty().complete && !loyalty().naturalWidth,
                        'Exercise a failed QR load');
            assert(print.disabled, 'Block printing when a selected QR cannot load');
            print.click();
            assert(prints === 1, 'A failed selection must not print blank');
            chosen('loyalty').click();
            await until(() => !print.disabled, 'Resume printing after removing the failed QR');

            document.getElementById('reset-sign').click();
            assert(slots.map(codeIn).filter(Boolean).join() === 'moodboard' && codeIn(slots[1]) === 'moodboard',
                   'Reset to the single centred QR');
            assert(document.getElementById('sign-controls').elements.qrLayout.value === 'grid', 'Reset to the aligned grid');
            assert(localStorage.getItem(window.signStorageKey) === null, 'Reset also clears the saved layout');
        ''', setup=self.browser_setup(saved))

    def test_a5_landscape_prints_all_six_codes_on_one_page(self):
        saved = {
            'qrSlots': ['waiver', 'moodboard', 'cl-creates', 'website', 'account', 'loyalty'],
            'qrLayout': 'brick',
            'paper': 'A5',
            'orientation': 'landscape',
            'qrSize': 'large',
            'headingSize': 'large',
            'theme': 'brand',
            'logo': True,
        }
        static = (Path(__file__).resolve().parent / 'static').as_uri() + '/'
        markup = self.sign_markup().decode().replace('src="/static/', 'src="' + static).replace('href="/static/', 'href="' + static)
        markup = markup.replace('<head>', '<head><script>' + self.browser_setup(saved) + '</script>', 1)
        with tempfile.TemporaryDirectory(prefix='cl-paints-sign-pdf-') as directory:
            root = Path(directory)
            source, pdf = root / 'sign.html', root / 'sign.pdf'
            source.write_text(markup, encoding='utf-8')
            result = subprocess.run(
                [str(browser_helpers.EDGE), '--headless', '--disable-gpu', '--no-first-run',
                 '--allow-file-access-from-files', '--no-pdf-header-footer',
                 '--virtual-time-budget=1500', f'--user-data-dir={root / "profile"}',
                 f'--print-to-pdf={pdf}', source.as_uri()],
                timeout=40, capture_output=True, text=True, encoding='utf-8', errors='replace',
            )
            self.assertTrue(pdf.exists(), result.stderr[-1500:])
            pages = PdfReader(pdf).pages
            self.assertEqual(len(pages), 1)
            page = pages[0]
            for actual, expected in zip((page.mediabox.width, page.mediabox.height), (210, 148)):
                self.assertAlmostEqual(float(actual) * 25.4 / 72, expected, delta=1)
            printed_text = ' '.join(page.extract_text().split())
            for label in ('Event waiver', 'Moodboard', 'Sign up / sign in', 'Loyalty check-in',
                          'CL Creates', 'CL Paints website'):
                self.assertIn(label, printed_text)
            self.assertNotIn('Add all QR codes', printed_text)
            self.assertNotIn('Print / save as PDF', printed_text)
