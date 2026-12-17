"""Check booking actions fit the viewport and keep working after filtering."""
import unittest

import test_business_tools as fixtures
import test_native_form_browser as browser_helpers

main = fixtures.main


@unittest.skipUnless(browser_helpers.EDGE.is_file(), 'Microsoft Edge is not installed')
class BookingLayoutTest(unittest.TestCase):
    browser = browser_helpers.NativeFormBrowserTest.browser

    def setUp(self):
        self.fixture = fixtures.BusinessToolsTest()
        self.fixture.setUp()
        self.booking = self.fixture.booking
        self.booking.email = 'a-very-long-customer-address-for-testing-layout@example.com'
        self.booking.event_address = 'A long event address ' * 12
        main.db.session.commit()

    def tearDown(self):
        self.fixture.tearDown()

    def check_layout(self, width):
        page = self.fixture.admin.get('/admin/bookings?filter=all')
        self.assertEqual(page.status_code, 200)
        self.browser(page.data, '''
            const menu = document.querySelector('.booking-actions-menu');
            assert(menu && !menu.open, 'Booking actions should start collapsed');
            menu.querySelector('summary').click();
            assert(menu.open, 'Actions menu should open');
            assert(menu.querySelectorAll('nav a').length === 4, 'All booking actions should remain available');
            const menuBounds = menu.querySelector('nav').getBoundingClientRect();
            assert(menuBounds.left >= 0 && menuBounds.right <= innerWidth + 1, 'Actions menu must fit the screen');
            menu.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', bubbles:true}));
            assert(!menu.open && document.activeElement === menu.querySelector('summary'), 'Escape should close the menu and return focus');
            menu.querySelector('summary').click();
            document.querySelector('h1').click();
            assert(!menu.open, 'Clicking outside should close the menu');
            const card = document.querySelector('.booking-request-card');
            assert(card.querySelector('.booking-card-event time').textContent.trim(), 'Event date should be visible');
            assert(card.querySelector('a[href^="/admin/bookings/"]').textContent.includes('View booking details'), 'Booking must open its detail page');
            assert(!card.querySelector('.booking-manage-form'), 'The list should only show summaries');
            assert(document.getElementById('bookingSearch').form.method === 'get', 'Search should preserve its URL');
            assert(document.documentElement.scrollWidth <= innerWidth + 1, 'List must fit the screen');
        ''', width=width)

        detail = self.fixture.admin.get(f'/admin/bookings/{self.booking.id}')
        self.assertEqual(detail.status_code, 200)
        self.browser(detail.data, '''
            const more = document.querySelector('.booking-more-actions');
            const deletion = document.querySelector('.booking-delete-detail');
            const manage = document.querySelector('.booking-manage-detail');
            const withinScreen = element => {
                const bounds = element.getBoundingClientRect();
                return bounds.left >= 0 && bounds.right <= innerWidth + 1;
            };
            assert(!more.open && more.contains(deletion), 'Secondary actions should start collapsed');
            more.querySelector('summary').click();
            assert(withinScreen(deletion.querySelector('summary')), 'Delete control must fit the screen');
            deletion.querySelector('summary').click();
            assert(deletion.open && !deletion.querySelector('form').checkValidity(), 'Delete needs confirmation');
            assert(withinScreen(deletion.querySelector('button[type=submit]')), 'Delete button must fit the screen');
            manage.querySelector('summary').click();
            assert(manage.open && withinScreen(manage.querySelector('textarea')), 'Management fields must fit the screen');
            assert(!manage.querySelector('select[name="status"]'), 'Status should be read-only');
            assert(document.documentElement.scrollWidth <= innerWidth + 1, 'Detail must fit the screen');
        ''', width=width)

    def test_desktop_actions_fit_without_horizontal_scroll(self):
        self.check_layout(1280)

    def test_phone_actions_fit_without_horizontal_scroll(self):
        self.check_layout(390)

    def test_narrow_desktop_actions_fit_without_horizontal_scroll(self):
        self.check_layout(1000)
