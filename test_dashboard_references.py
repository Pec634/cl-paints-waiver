import unittest
import test_loyalty as fixtures
import test_native_form_browser as browsers
import rewards

main=fixtures.main

class DashboardReferencesTest(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.LoyaltyTest(); self.fixture.setUp()
    def tearDown(self): self.fixture.tearDown()
    def test_owned_references_codes_and_transfer_privacy(self):
        rewards.execute("INSERT INTO referrals(customer_name,code,original_event_date,expires_date,status) VALUES ('Test','FRIEND-123','2026-01-01','2027-01-01','active')")
        main.db.session.add(main.ClientRewardOwner(code='FRIEND-123',client_id=self.fixture.account.id))
        private=self.fixture.make_waiver('other@example.com','OTHER-PRIVATE')
        other=main.ClientAccount(email='other@example.com',first_name='Other',last_name='Client')
        main.db.session.add(other); main.db.session.flush()
        main.db.session.add(main.loyalty_models[3](participant_id=self.fixture.person.id,client_id=other.id,waiver_id=private.id))
        main.db.session.commit()
        page=self.fixture.client.get('/client/')
        self.assertEqual(page.status_code,200)
        self.assertIn(self.fixture.waiver.public_reference.encode(),page.data)
        self.assertIn(self.fixture.other.loyalty_reference.encode(),page.data)
        self.assertIn(b'FRIEND-123',page.data)
        self.assertNotIn(private.public_reference.encode(),page.data)
        self.assertNotIn(self.fixture.person.loyalty_reference.encode(),page.data)

    def test_next_booking_links_directly_to_the_published_party_checklist(self):
        booking = self.fixture.fixture.booking(self.fixture.account.email, status='Accepted')
        pack = main.BookingPreparationPack(booking_id=booking.id, published=True,
            insurance_filename='', insurance=b'', include_checklist=True, checklist='Confirm the timings')
        main.db.session.add(pack)
        main.db.session.commit()
        link = f'/client/bookings/{booking.id}/party-checklist'.encode()
        self.assertIn(link, self.fixture.client.get('/client/').data)
        self.assertIn(booking.public_reference.encode(), self.fixture.client.get('/client/bookings').data)
        pack.unpublished = True
        main.db.session.commit()
        self.assertNotIn(link, self.fixture.client.get('/client/').data)
    @unittest.skipUnless(browsers.EDGE.is_file(),'Microsoft Edge is not installed')
    def test_reference_cards_at_phone_width(self):
        page=self.fixture.client.get('/client/')
        browsers.NativeFormBrowserTest().browser(page.data, '''
            const section=document.querySelector('#your-references');
            const references=section.closest('details.client-dashboard-dropdown');
            assert(references && !references.open,'References start collapsed');
            assert(document.querySelector('.client-main > header, .client-main > section').classList.contains('client-welcome'),'Welcome first dashboard section');
            const priority=document.querySelector('.client-home-priority');
            assert(priority.querySelector('.portal-next-steps') && priority.querySelector('.client-home-event'),'Next steps and the next event are visible on arrival');
            assert(priority.getBoundingClientRect().bottom <= references.getBoundingClientRect().top,'Actions come before references');
            references.querySelector('summary').click();
            assert(section && section.querySelectorAll('h3').length===4,'Four clearly labelled reference groups');
            for(const code of section.querySelectorAll('.dashboard-reference-code')) {
              assert(getComputedStyle(code).userSelect==='text','Code selectable');
              assert(code.getBoundingClientRect().right<=innerWidth+1,'Code fits phone width');
            }
            assert(section.textContent.includes('No refer-a-friend code linked yet'),'Helpful referral empty state');
            const dropdowns=[...document.querySelectorAll('[data-dashboard-accordion] > details')];
            assert(dropdowns.length>=3,'Dashboard sections are collapsible');
            const counts=document.querySelector('.client-main > .client-summary');
            assert(counts && !counts.closest('details'),'Request and reward counts always visible');
            assert(priority.compareDocumentPosition(counts) & Node.DOCUMENT_POSITION_FOLLOWING,'Counts follow the priority cards');
            const other=dropdowns.find(item=>item!==references);
            other.querySelector('summary').click();
            assert(other.open && !references.open,'Only one secondary section opens at a time');
            assert(document.documentElement.scrollWidth<=innerWidth,'Dashboard fits phone width');
        ''',viewport=(390,844))
