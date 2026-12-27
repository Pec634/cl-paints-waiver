import json
import re
import unittest
from datetime import datetime
from html import unescape

import test_booking_messages as fixtures
import test_native_form_browser as browsers
from test_admin_polish_browser import BrowserChecks

main=fixtures.main
class CommunicationsTest(unittest.TestCase):
    def setUp(self):self.fixture=fixtures.BookingMessagesTest();self.fixture.setUp()
    def tearDown(self):self.fixture.tearDown()
    def test_sections_auth_templates_and_configuration_save(self):
        for path in ['/admin/notifications','/admin/communications/messages','/admin/communications/history','/admin/communications/templates','/admin/communications/configuration']:
            page=self.fixture.admin.get(path)
            self.assertEqual(page.status_code,200,page.data[:400])
            self.assertIn(b'Communications sections',page.data)
            self.assertEqual(main.app.test_client().get(path).status_code,302)
        page=self.fixture.admin.get('/admin/communications/templates')
        self.assertIn(b'data-email-composer="booking"',page.data)
        with self.fixture.admin.session_transaction() as state: csrf=state['settings_csrf']
        response=self.fixture.admin.post('/admin/settings',data=dict(section='operations',return_to='communications',csrf_token=csrf,calendar_buffer_minutes='60',reminder_days='3',public_app_url='https://clpaints.com'))
        self.assertTrue(response.location.endswith('/admin/communications/configuration'))
        self.assertEqual(main.get_business_settings()['reminder_days'],'3')
    def test_message_filters_do_not_mark_read_and_history_search(self):
        self.fixture.client.post(self.fixture.client_path,data=self.fixture.data(self.fixture.client,self.fixture.client_path,'Client question'))
        page=self.fixture.admin.get('/admin/communications/messages?view=unread')
        self.assertIn(b'Client question',page.data)
        self.assertIsNone(main.BookingMessage.query.one().read_at)
        self.fixture.admin.post(self.fixture.admin_path,data=self.fixture.data(self.fixture.admin,self.fixture.admin_path,'Admin response'))
        page=self.fixture.admin.get('/admin/communications/messages?view=sent')
        self.assertIn(b'Admin response',page.data);self.assertNotIn(b'Client question',page.data)
        Notice=main.notification_models[1]
        main.db.session.add(Notice(email='client@example.com',kind='booking',reference='REF-HUB',details='Recorded update',email_sent=True));main.db.session.commit()
        page=self.fixture.admin.get('/admin/communications/history?q=REF-HUB&state=accepted')
        self.assertIn(b'Recorded update',page.data)
        self.assertNotIn(b'Recorded update',self.fixture.admin.get('/admin/communications/history?state=failed').data)
        self.assertEqual(self.fixture.admin.get('/admin/communications/history?source=campaigns').status_code,200)
    def test_history_fragment_keeps_separated_records_and_details(self):
        Notice=main.notification_models[1]
        main.db.session.add_all([
            Notice(email='sample@example.test',kind='booking',reference='SAMPLE-ACCEPTED',details='Recorded accepted update',email_sent=True),
            Notice(email='sample@example.test',kind='reward',reference='SAMPLE-FAILED',details='Recorded failed update',email_sent=False)])
        main.db.session.commit()
        fragment=self.fixture.admin.get('/admin/communications/history',headers={'X-Email-History-Results':'1'})
        self.assertEqual(fragment.status_code,200)
        self.assertEqual(fragment.data.count(b'class="client-record admin-email-card"'),2)
        self.assertIn(b'data-email-tone="info"',fragment.data)
        self.assertIn(b'data-email-tone="danger"',fragment.data)
        self.assertEqual(fragment.data.count(b'<summary>View recorded details</summary>'),2)
        self.assertIn(b'Recorded accepted update',fragment.data)
        self.assertIn(b'Recorded failed update',fragment.data)
        self.assertTrue(fragment.cache_control.no_store)

    @unittest.skipUnless(browsers.EDGE.is_file(),'Microsoft Edge is not installed')
    def test_hub_mobile_sections(self):
        page=self.fixture.admin.get('/admin/communications/messages')
        browsers.NativeFormBrowserTest().browser(page.data, '''
          const nav=document.querySelector('nav[aria-label="Communications sections"]');
          assert(Array.from(nav.querySelectorAll('a')).some(link => link.textContent==='Outgoing emails'),'Outgoing email section accessible');
          assert(nav.getBoundingClientRect().right<=innerWidth+1,'Hub navigation fits phone');
          assert(nav.querySelector('[aria-current="page"]').textContent==='Chat history','Active section announced');
        ''',width=390)
    def test_enquiry_reply_and_accepted_campaign_history(self):
        enquiry=main.ClientEnquiry(client_id=self.fixture.fixture.account.id,subject='Central enquiry',message='Question for admin')
        main.db.session.add(enquiry);main.db.session.commit()
        page=self.fixture.admin.get('/admin/communications/messages?view=enquiries')
        self.assertIn(b'Central enquiry',page.data)
        response=self.fixture.admin.post(f'/admin/enquiries/{enquiry.id}/update',data=dict(csrf_token='admin-token',return_to='communications',status='replied',reply='Central reply'))
        self.assertIn('view=enquiries',response.location)
        self.assertIn(b'Central reply',self.fixture.admin.get('/admin/communications/history').data)
        Campaign,Delivery=main.marketing_models[1:]
        campaign=Campaign(subject='Accepted campaign',body='Campaign content')
        main.db.session.add(campaign);main.db.session.flush()
        main.db.session.add(Delivery(campaign_id=campaign.id,email='client@example.com',status='accepted'));main.db.session.commit()
        self.assertIn(b'Accepted campaign',self.fixture.admin.get('/admin/communications/history?source=campaigns&state=accepted').data)

    def test_giveaway_history_filters_by_message_recipient_and_uk_date_across_pages(self):
        Notice = main.notification_models[1]
        winning_account = 'CL-2026_WIN'
        winner = Notice(email='Winner@Example.com', kind='reward', reference='Giveaway-42',
                        details=f'Congratulations, winning account {winning_account}', email_sent=True,
                        created_at=datetime(2026, 7, 1, 23, 30))
        main.db.session.add(winner)
        main.db.session.add_all([
            Notice(email='winner@example.com', kind='reward', reference='Giveaway-42',
                   details=f'Giveaway update {index} for {winning_account}', email_sent=True,
                   created_at=datetime(2026, 7, 2, 9))
            for index in range(25)
        ])
        for email, reference, message, sent, created in (
            ('someone@example.com', 'Giveaway-42', 'Different recipient', True, datetime(2026, 7, 2, 10)),
            ('winner@example.com', 'Giveaway-import-42', 'Imported entry', True, datetime(2026, 7, 2, 10)),
            ('winner@example.com', 'Referral-42', 'Other reward', True, datetime(2026, 7, 2, 10)),
            ('winner@example.com', 'Giveaway-42', 'Not sent', False, datetime(2026, 7, 2, 10)),
            ('winner@example.com', 'Giveaway-42', 'Outside UK date', True, datetime(2026, 7, 1, 22, 30)),
        ):
            main.db.session.add(Notice(email=email, kind='reward', reference=reference,
                                       details=f'{message}: {winning_account}', email_sent=sent, created_at=created))
        main.db.session.add(Notice(email='winner@example.com', kind='reward', reference='Giveaway-42',
                                   details='Similar account CL-2026XWIN', email_sent=True,
                                   created_at=datetime(2026, 7, 2, 10)))
        main.db.session.commit()

        path = '/admin/communications/history'
        filters = {'source': 'giveaway', 'state': 'accepted', 'recipient': 'WINNER@EXAMPLE',
                   'q': winning_account, 'from': '2026-07-02', 'to': '2026-07-02'}
        page = self.fixture.admin.get(path, query_string=filters)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Page 1 of 2', page.data)
        self.assertIn(b'Giveaway update 0', page.data)
        for unexpected in (b'Different recipient:', b'Imported entry:', b'Other reward:', b'Not sent:',
                           b'Outside UK date:', b'Similar account'):
            self.assertNotIn(unexpected, page.data)
        next_page = re.search(r'href="([^"]+)"[^>]*>\s*Next\s*</a>', page.get_data(as_text=True))
        self.assertIsNotNone(next_page)

        headers = {'X-Email-History-Results': '1'}
        fragment = self.fixture.admin.get(path, query_string=filters, headers=headers)
        self.assertEqual(fragment.status_code, 200)
        self.assertTrue(fragment.cache_control.no_store)
        self.assertIn(b'data-email-history-results', fragment.data)
        self.assertIn(b'26 matching email records', fragment.data)
        self.assertIn(next_page.group(1).encode(), fragment.data)
        self.assertNotIn(b'Communications sections', fragment.data)
        self.assertNotIn(b'data-email-history-search', fragment.data)
        self.assertEqual(main.app.test_client().get(path, headers=headers).status_code, 302)

        page = self.fixture.admin.get(unescape(next_page.group(1)))
        self.assertIn(b'Page 2 of 2', page.data)
        self.assertIn(b'Congratulations, winning account CL-2026_WIN', page.data)
        self.assertNotIn(b'Giveaway update 0', page.data)

        rewards = self.fixture.admin.get(path, query_string={'source': 'reward', 'q': winning_account})
        self.assertIn(b'Other reward: CL-2026_WIN', rewards.data)
        self.assertNotIn(b'Congratulations, winning account', rewards.data)

    @unittest.skipUnless(browsers.EDGE.is_file(), 'Microsoft Edge is not installed')
    def test_typing_refreshes_email_history_and_ignores_a_stale_response(self):
        Notice = main.notification_models[1]
        main.db.session.add_all([
            Notice(email=email, kind='booking', reference='REF-HUB', details=details,
                   created_at=datetime(2026, 7, 2, 9), email_sent=True)
            for email, details in (
                ('old@example.com', 'Booking update for old recipient'),
                ('winner@example.com', 'Booking update for winner'),
            )
        ])
        main.db.session.commit()

        path = '/admin/communications/history'
        filters = {'source': 'booking', 'state': 'accepted', 'from': '2026-07-02', 'to': '2026-07-02'}
        page = self.fixture.admin.get(path, query_string={**filters, 'page': 2})
        fragments = {}
        for recipient in ('old', 'winner'):
            response = self.fixture.admin.get(path, query_string={**filters, 'q': 'Booking update', 'recipient': recipient},
                                              headers={'X-Email-History-Results': '1'})
            fragments[recipient] = response.get_data(as_text=True)
        BrowserChecks.browser(self, page.data, '''
            const fragments = %s;
            const form = document.querySelector('[data-email-history-search]');
            const keyword = form.elements.q;
            const recipient = form.elements.recipient;
            const requests = [];
            let replacedUrl;
            window.fetch = (url, options) => new Promise(resolve => {
                requests.push({url: new URL(url, location.href), options, resolve});
            });
            window.history.replaceState = (_state, _unused, url) => { replacedUrl = new URL(url, location.href); };
            const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
            const html = body => new Response(body, {headers: {'Content-Type': 'text/html'}});
            const type = (input, value) => {
                input.value = value;
                input.focus();
                input.dispatchEvent(new Event('input', {bubbles: true}));
            };

            type(recipient, 'old');
            await wait(230);
            assert(requests.length === 1, 'Typing a recipient should start a live search');
            type(keyword, 'Book');
            type(keyword, 'Booking update');
            type(recipient, 'winner');
            await wait(230);
            assert(requests.length === 2, 'Fast typing should refresh once after the pause');
            const latest = requests[1];
            const params = latest.url.searchParams;
            assert(requests[0].options.signal.aborted, 'The previous search should be cancelled');
            assert(!params.has('page') && params.get('q') === 'Booking update' && params.get('recipient') === 'winner',
                'Search should send both terms and reset pagination');
            assert(params.get('source') === 'booking' && params.get('state') === 'accepted' &&
                params.get('from') === '2026-07-02' && params.get('to') === '2026-07-02', 'Filters should be preserved');
            latest.resolve(html(fragments.winner));
            await wait(40);
            requests[0].resolve(html(fragments.old));
            await wait(40);
            const results = document.querySelector('[data-email-history-results]');
            assert(results.textContent.includes('Booking update for winner') &&
                !results.textContent.includes('Booking update for old recipient'), 'An older response replaced the latest results');
            assert(document.activeElement === recipient && recipient.value === 'winner', 'Typing focus or value was lost');
            assert(replacedUrl.search === latest.url.search, 'The URL should represent the displayed results');

            type(recipient, '');
            await wait(230);
            assert(requests.length === 3, 'Clearing a search field should refresh the results');
            requests[2].resolve(new Response('', {status: 500}));
            await wait(40);
            const error = document.querySelector('[data-email-history-error]');
            assert(error.textContent.trim(), 'The refresh failure should be announced');
            assert(document.querySelector('[data-email-history-results]').textContent.includes('Booking update for winner'),
                'A failed refresh discarded the previous results');
        ''' % json.dumps(fragments), width=390)

    def test_campaign_history_filters_by_attempt_date_and_status(self):
        Campaign, Delivery = main.marketing_models[1:]
        campaign = Campaign(subject='Summer campaign', body='Early access offer',
                            created_at=datetime(2026, 6, 29), started_at=datetime(2026, 7, 1, 23, 15))
        main.db.session.add(campaign)
        main.db.session.flush()
        main.db.session.add_all([
            Delivery(campaign_id=campaign.id, email='accepted@example.com', status='accepted',
                     attempted_at=datetime(2026, 7, 1, 23, 30)),
            Delivery(campaign_id=campaign.id, email='skipped@example.com', status='skipped',
                     attempted_at=datetime(2026, 7, 1, 23, 35)),
            Delivery(campaign_id=campaign.id, email='pending@example.com', status='pending'),
            Delivery(campaign_id=campaign.id, email='other-date@example.com', status='accepted',
                     attempted_at=datetime(2026, 7, 1, 22, 30)),
        ])
        main.db.session.commit()

        path = '/admin/communications/history'
        filters = {'source': 'campaigns', 'q': 'early access', 'from': '2026-07-02', 'to': '2026-07-02'}
        for state in ('accepted', 'skipped', 'pending'):
            with self.subTest(state=state):
                page = self.fixture.admin.get(path, query_string={**filters, 'state': state})
                self.assertEqual(page.status_code, 200)
                self.assertIn(f'{state}@example.com'.encode(), page.data)
                self.assertNotIn(b'other-date@example.com', page.data)
                for different_state in {'accepted', 'skipped', 'pending'} - {state}:
                    self.assertNotIn(f'{different_state}@example.com'.encode(), page.data)
