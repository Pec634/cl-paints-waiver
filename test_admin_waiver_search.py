import unittest
from datetime import date, datetime, timedelta
from html import unescape
from io import BytesIO

import test_loyalty as fixtures


main = fixtures.main


class AdminWaiverSearchTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.LoyaltyTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.admin = self.fixture.admin
        self.participant = self.fixture.person
        self.valid = self.fixture.waiver
        self.valid.waiver_reference = 'CURRENT-REF-24'
        self.valid.responsible_first_name = 'Moira'
        self.valid.responsible_last_name = 'Quill'
        self.valid.responsible_email = 'old-waiver@example.com'
        self.valid.responsible_account_id = self.fixture.account.id
        self.valid.event_name = 'Riverlight Market April'
        self.valid.event_date = date(2025, 4, 7)
        self.participant.first_name = 'Juniper'
        self.participant.last_name = 'Fern'

        self.expired = self.make_waiver('EXPIRED-REF-34', status='Expired')
        self.expired.expiry_date = datetime.utcnow() - timedelta(days=3)
        self.archived = self.make_waiver('ARCHIVED-REF-56', is_archived=True)
        self.superseded = self.make_waiver('SUPERSEDED-REF-78', status='Superseded')
        main.db.session.commit()

        source = BytesIO(
            b'waiver_reference,responsible_name,responsible_email,event_name,event_date,participants,Participant 2 Name\n'
            b'PAPER-REF-99,Lina Alder,history@example.com,Riverlight Market Legacy,2020-12-03,Oak Moss,Cedar Branch\n'
            b'MINT-REF-18,Another Adult,another-history@example.com,Unrelated Fair,2021-04-15,Maple Moss,\n'
        )
        upload = self.admin.post('/admin/imports', data={
            'csrf_token': 'admin-token',
            'kind': 'waivers',
            'file': (source, 'old-waivers.csv'),
        })
        self.assertEqual(upload.status_code, 302)
        saved = self.admin.post(upload.location, data={
            'csrf_token': 'admin-token', 'action': 'save', 'confirm': 'yes', 'row': ['0', '1'],
        })
        self.assertEqual(saved.status_code, 302)
        self.legacy = main.LegacyWaiver.query.filter_by(row_number=2).one()

    def make_waiver(self, reference, **values):
        waiver = self.fixture.make_waiver('another-waiver@example.com', reference)
        waiver.event_name = 'Riverlight Market Summer'
        for key, value in values.items():
            setattr(waiver, key, value)
        return waiver

    def search(self, query, **params):
        return self.admin.get('/admin/participants', query_string={'q': query, **params})

    def waiver_link(self, waiver):
        return f'href="/admin/waivers/{waiver.id}"'.encode()

    def legacy_link(self):
        return f'href="/admin/waivers/legacy?record={self.legacy.id}"'.encode()

    def test_one_search_finds_all_retained_waiver_sources(self):
        response = self.search('riverlight market')
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response.headers['Cache-Control'])
        for waiver in (self.valid, self.expired, self.archived, self.superseded):
            with self.subTest(reference=waiver.waiver_reference):
                self.assertEqual(response.data.count(self.waiver_link(waiver)), 1)
        self.assertIn(self.legacy_link(), response.data)

        page = unescape(response.get_data(as_text=True))
        locations = (
            ('waiver', self.valid.id, 'Participant Records'),
            ('waiver', self.expired.id, 'Participant Records'),
            ('waiver', self.archived.id, 'Archived Waivers'),
            ('waiver', self.superseded.id, 'Participants search · Superseded waivers'),
            ('legacy-waiver', self.legacy.id, 'Legacy waivers'),
        )
        for source, record_id, location in locations:
            with self.subTest(location=location):
                result = page.split(f'data-{source}-result="{record_id}"', 1)[1].split('</article>', 1)[0]
                self.assertIn('<dt>Filed under</dt>', result)
                filed_under = result.split('<dt>Filed under</dt>', 1)[1].split('</dd>', 1)[0]
                self.assertIn(location, filed_under)
                if record_id == self.valid.id and source == 'waiver':
                    self.assertIn('<dt>Event folder</dt>', result)
                    self.assertIn('Riverlight Market April · 07/04/2025', result)
                elif record_id == self.expired.id and source == 'waiver':
                    self.assertNotIn('<dt>Event folder</dt>', result)

        archived_detail = self.admin.get(f'/admin/waivers/{self.archived.id}')
        self.assertIn(b'class="status-badge">', archived_detail.data)
        self.assertIn(b'\n                Archived\n', archived_detail.data)
        self.assertNotIn(b'data-waiver-id=', archived_detail.data)

        legacy_detail = self.admin.get('/admin/waivers/legacy', query_string={'record': self.legacy.id})
        self.assertEqual(legacy_detail.status_code, 200)
        self.assertIn(b'PAPER-REF-99', legacy_detail.data)
        self.assertIn(b'Oak Moss', legacy_detail.data)
        self.assertNotIn(b'MINT-REF-18', legacy_detail.data)

    def test_search_matches_names_contacts_dates_and_references(self):
        for term in (
            'juniper fern', 'FERN   JUNIPER', 'moira quill', self.valid.responsible_email,
            self.fixture.account.email, '7/4/2025', '2025-04-07',
            self.valid.waiver_reference, self.valid.public_reference,
        ):
            with self.subTest(term=term):
                self.assertIn(self.waiver_link(self.valid), self.search(term).data)
        for term in ('Oak Moss', 'Cedar Branch', 'Lina Alder', 'history@example.com', 'paper-ref-99',
                     '3/12/2020', '2020-12-03'):
            with self.subTest(term=term):
                self.assertIn(self.legacy_link(), self.search(term).data)

        forged_reference = '01/01/2000 - ' + self.valid.public_reference.split(' - ', 1)[1]
        for term in (forged_reference, '%', '_'):
            with self.subTest(term=term):
                response = self.search(term)
                self.assertNotIn(self.waiver_link(self.valid), response.data)
                self.assertNotIn(self.legacy_link(), response.data)

    def test_mixed_results_paginate_without_losing_the_query(self):
        for index in range(23):
            waiver = self.make_waiver(f'PAGINATION-REF-{index:02d}')
            waiver.signed_date = datetime(2024, 1, 1) + timedelta(days=index)
        main.db.session.commit()
        oldest = main.Waiver.query.filter_by(waiver_reference='PAGINATION-REF-00').one()

        first = self.search('Riverlight Market')
        self.assertIn(b'q=Riverlight+Market&amp;page=2', first.data)
        self.assertIn(self.legacy_link(), first.data)
        self.assertEqual(first.data.count(b'data-waiver-result=') + first.data.count(b'data-legacy-waiver-result='), 25)
        self.assertNotIn(self.waiver_link(oldest), first.data)

        second = self.search('Riverlight Market', page=2)
        self.assertIn(b'q=Riverlight+Market&amp;page=1', second.data)
        self.assertEqual(second.data.count(b'data-waiver-result='), 3)
        self.assertIn(self.waiver_link(oldest), second.data)

    def test_a_transferred_participant_finds_original_and_current_waivers(self):
        custodian = main.loyalty_models[3](participant_id=self.participant.id,
            client_id=self.fixture.account.id, waiver_id=self.expired.id)
        main.db.session.add(custodian)
        main.db.session.commit()

        for term in ('Juniper Fern', self.participant.loyalty_reference):
            with self.subTest(term=term):
                response = self.search(term)
                self.assertIn(self.waiver_link(self.valid), response.data)
                self.assertIn(self.waiver_link(self.expired), response.data)

    def test_browse_pos_and_permissions_keep_existing_boundaries(self):
        browse = self.admin.get('/admin/participants')
        self.assertIn(b'Recent event folders', browse.data)
        self.assertIn(b'Riverlight Market April', browse.data)
        self.assertNotIn(b'Juniper', browse.data)
        self.assertNotIn(self.waiver_link(self.valid), browse.data)
        folder = {'folder': 'history', 'event_name': self.valid.event_name, 'event_date': self.valid.event_date.isoformat()}
        people = self.admin.get('/admin/participants', query_string=folder)
        self.assertIn(self.waiver_link(self.valid), people.data)
        self.assertIn(b'Juniper', people.data)
        self.assertNotIn(self.waiver_link(self.expired), people.data)
        self.assertNotIn(self.waiver_link(self.archived), browse.data)
        self.assertNotIn(self.waiver_link(self.superseded), browse.data)
        self.assertNotIn(self.legacy_link(), browse.data)

        for reference in (self.archived.waiver_reference, self.superseded.waiver_reference, 'PAPER-REF-99'):
            with self.subTest(reference=reference):
                response = self.admin.get('/admin/pos/waivers', query_string={'q': reference})
                self.assertEqual(response.get_json()['count'], 0)

        self.assertEqual(self.fixture.client.get('/admin/participants', query_string={'q': 'riverlight'}).status_code, 302)

    def test_fragment_keeps_search_private_and_contains_only_records(self):
        params = {'q': 'Juniper Fern', 'fragment': 'records'}
        result = self.admin.get('/admin/participants', query_string=params)
        self.assertIn('no-store', result.headers['Cache-Control'])
        self.assertIn(self.waiver_link(self.valid), result.data)
        self.assertNotIn(b'participantStats', result.data)
        self.assertNotIn(b'participantSearchForm', result.data)
        self.assertEqual(self.fixture.client.get('/admin/participants', query_string=params).status_code, 302)


if __name__ == '__main__':
    unittest.main()
