import csv
from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
import json
import unittest
from openpyxl import Workbook
from werkzeug.security import generate_password_hash

import test_business_tools as fixtures
from record_imports import read_table

main = fixtures.main
Batch, Receipt = main.record_import_models


class RecordImportsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BusinessToolsTest(); self.fixture.setUp()
        self.admin = self.fixture.admin; self.client = self.fixture.client

    def tearDown(self): self.fixture.tearDown()

    def upload(self, kind, content, filename='records.csv'):
        return self.admin.post('/admin/imports', data=dict(csrf_token='admin-token', kind=kind,
            file=(BytesIO(content), filename)), content_type='multipart/form-data')

    def save(self, path, rows=('0',)):
        return self.admin.post(path, data=dict(csrf_token='admin-token',action='save',confirm='yes',row=list(rows)))

    def booking_file(self):
        output=StringIO(); writer=csv.writer(output)
        writer.writerow(['email','first_name','last_name','date_of_birth','event_date','start_time','finish_time','event_address','event_type','total_event_cost','source_reference'])
        writer.writerow(['imported@example.com','Imported','Client','1990-01-01','2027-06-01','10:00','12:00','Venue, London','Birthday party','125.50','OLD-BOOKING-12'])
        return output.getvalue().encode()

    def test_full_address_columns_preview_storage_and_clients_display(self):
        response=self.upload('clients',b'email,first_name,last_name,Address Line 1,Address Line 2,Town,County,Postal Code,Country\nfull@example.com,Full,Address,10 Example Road,Flat 2,London,Greater London,SW1A 1AA,United Kingdom\n')
        address='10 Example Road\nFlat 2\nLondon\nGreater London\nSW1A 1AA\nUnited Kingdom'
        self.assertIn(address.encode(),self.admin.get(response.location).data)
        self.assertEqual(self.save(response.location).status_code,302)
        account=main.ClientAccount.query.filter_by(email='full@example.com').one()
        self.assertEqual(account.address,address)
        self.assertIn(address.encode(),self.admin.get('/admin/clients').data)
        self.assertIn(address.encode(),self.admin.get(f'/admin/clients/{account.id}').data)

    def test_clients_review_mapping_duplicate_and_idempotence(self):
        initial=main.ClientAccount.query.count()
        response=self.upload('clients',b'Contact,Given name,Family name\nNEW@example.com,New,Client\nnew@example.com,Duplicate,Client\n')
        self.assertEqual(response.status_code,302)
        self.assertEqual(main.ClientAccount.query.count(),initial)
        route=response.location
        self.admin.post(route,data=dict(csrf_token='admin-token',action='map',email='0',first_name='1',last_name='2'))
        page=self.admin.get(route)
        self.assertIn(b'Duplicate',page.data)
        self.assertIn('no-store',page.headers['Cache-Control'])
        self.assertEqual(self.save(route,('0','1')).status_code,302)
        batch=Batch.query.one()
        self.assertEqual(batch.imported,1); self.assertEqual(batch.skipped,1)
        self.assertEqual(batch.payload,'{}')
        self.assertEqual(main.ClientAccount.query.count(),initial+1)
        self.assertEqual(main.ClientAccount.query.filter_by(email='new@example.com').one().first_name,'New')
        self.save(route)
        self.assertEqual(main.ClientAccount.query.count(),initial+1)
        second=self.upload('clients',b'email,first_name,last_name\nnew@example.com,Changed,Client\n')
        self.save(second.location)
        self.assertEqual(main.ClientAccount.query.filter_by(email='new@example.com').one().first_name,'New')

    def test_booking_import_preserves_estimate_without_consent_or_payment(self):
        response=self.upload('bookings',self.booking_file())
        self.save(response.location)
        booking=main.Booking.query.filter_by(email='imported@example.com').one()
        self.assertEqual(booking.status,'Under Review')
        self.assertEqual(booking.total_event_cost,125.50)
        self.assertFalse(booking.liability_acknowledged)
        self.assertEqual(booking.terms_version,'imported-unverified')
        self.assertEqual(booking.signature,'')
        self.assertEqual(main.tool_models[1].query.count(),0)
        self.assertEqual(main.notification_models[1].query.count(),0)
        self.assertEqual(Receipt.query.one().source_reference,'OLD-BOOKING-12')
        repeat=self.upload('bookings',self.booking_file())
        self.save(repeat.location)
        self.assertEqual(main.Booking.query.filter_by(email='imported@example.com').count(),1)

    def legacy_waiver_workbook(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['Original waiver code', 'Signed on paper', 'Adult given name', 'People on form', 'Form note', 'Contact'])
        sheet.append(['PAPER-001', date(2020, 7, 14), 'Historic Adult', 'Historic Participant', 'Original handwritten form', 'client@example.com'])
        sheet.append([None, None, 'Undated Adult', None, None])
        output = BytesIO()
        workbook.save(output)
        return output.getvalue()

    def stage_legacy_waiver_workbook(self):
        response = self.upload('waivers', self.legacy_waiver_workbook(), 'historical-waivers.xlsx')
        self.assertEqual(response.status_code, 302)
        self.admin.post(response.location, data=dict(csrf_token='admin-token', action='map',
            source_reference='0', signed_date='1', responsible_first_name='2', participants='3', responsible_email='5'))
        return response.location

    def test_legacy_waiver_xlsx_preserves_incomplete_history_only(self):
        native_waiver_count = main.Waiver.query.count()
        native_participant_count = main.Participant.query.count()
        route = self.stage_legacy_waiver_workbook()
        preview = self.admin.get(route)
        self.assertIn(b'PAPER-001', preview.data)
        self.assertIn(b'Undated Adult', preview.data)
        self.assertIn('no-store', preview.headers['Cache-Control'])
        self.assertEqual(main.LegacyWaiver.query.count(), 0)

        self.assertEqual(self.save(route, ('0', '1')).status_code, 302)
        first, second = main.LegacyWaiver.query.order_by(main.LegacyWaiver.row_number).all()
        self.assertEqual(first.filename, 'historical-waivers.xlsx')
        self.assertEqual(first.row_number, 2)
        self.assertEqual(first.values['source_reference'], 'PAPER-001')
        self.assertEqual(first.values['signed_date'], '2020-07-14T00:00:00')
        self.assertEqual(first.values['participants'], 'Historic Participant')
        self.assertFalse(first.values.get('signature'))
        self.assertFalse(first.values.get('declarations'))
        self.assertFalse(first.values.get('marketing_consent'))
        self.assertEqual(first.source_data['Form note'], 'Original handwritten form')
        self.assertFalse(second.values.get('signed_date'))
        self.assertFalse(second.values.get('source_reference'))
        self.assertEqual(main.Waiver.query.count(), native_waiver_count)
        self.assertEqual(main.Participant.query.count(), native_participant_count)
        self.assertEqual(Batch.query.one().payload, '{}')

        archive = self.admin.get('/admin/waivers/legacy?q=PAPER-001')
        self.assertEqual(archive.status_code, 200)
        self.assertIn('no-store', archive.headers['Cache-Control'])
        self.assertIn(b'PAPER-001', archive.data)
        self.assertIn(b'Not recorded', archive.data)
        self.assertNotIn(b'Undated Adult', archive.data)
        self.assertEqual(self.client.get('/admin/waivers/legacy').status_code, 302)

        repeat = self.stage_legacy_waiver_workbook()
        self.assertEqual(self.save(repeat, ('0', '1')).status_code, 302)
        self.assertEqual(main.LegacyWaiver.query.count(), 2)
        self.assertEqual(Batch.query.filter_by(skipped=2).count(), 1)

        client_waivers = self.client.get('/client/waivers')
        self.assertEqual(client_waivers.status_code, 200)
        self.assertIn(b'Alex Client', client_waivers.data)
        self.assertNotIn(b'PAPER-001', client_waivers.data)
        self.assertNotIn(b'Historic Participant', client_waivers.data)

        event = main.Event(name='Import test fair', event_date=date.today(), status='Open')
        main.db.session.add(event)
        main.db.session.commit()
        self.admin.get('/admin/kiosk')
        self.assertEqual(self.admin.post('/admin/kiosk', data=dict(csrf_token='admin-token', event_id=event.id, pin='583729')).status_code, 302)
        with self.admin.session_transaction() as state:
            kiosk = main.db.session.get(main.KioskSession, state['kiosk_id'])
        response = self.admin.post('/kiosk/lookup-id', data=dict(csrf_token=kiosk.csrf, reference='PAPER-001'), follow_redirects=True)
        self.assertIn(b'We could not find a current waiver', response.data)
        self.assertNotIn(b'Historic Participant', response.data)

    def test_reused_legacy_reference_with_different_data_is_flagged(self):
        first = self.upload('waivers', b'waiver_reference,responsible_name\nPAPER-001,Original Adult\n')
        self.assertEqual(self.save(first.location).status_code, 302)
        changed = self.upload('waivers', b'waiver_reference,responsible_name\nPAPER-001,Different Adult\n')
        self.assertIn(b'already imported with different details', self.admin.get(changed.location).data)
        self.assertEqual(self.save(changed.location).status_code, 200)
        self.assertEqual(main.LegacyWaiver.query.one().values['responsible_name'], 'Original Adult')

    def test_legacy_waiver_staff_import_requires_both_permissions(self):
        access = main.app.extensions['pos_access']
        digest = generate_password_hash('2248')
        staff = access.Staff(username='waiver-imports-test', name='Imports staff', role='cashier', enabled=True,
            password_hash=digest, pin_hash=digest, pin_digest=access.pin_digest('2248'), permissions_json='[]')
        main.db.session.add(staff)
        main.db.session.commit()
        actor = main.app.test_client()
        with actor.session_transaction() as state:
            state.update(pos_staff_id=staff.id, pos_last_activity=datetime.utcnow().timestamp(),
                         pos_signed_in_at=datetime.utcnow().timestamp(), client_csrf='staff-token')

        workbook = self.legacy_waiver_workbook()
        review_path = None
        for grants, page_status, archive_status, upload_status in (
            (['imports'], 200, 403, 403),
            (['waivers'], 403, 200, 403),
            (['imports', 'waivers'], 200, 200, 302),
        ):
            with self.subTest(grants=grants):
                staff.permissions_json = json.dumps(grants)
                main.db.session.commit()
                page = actor.get('/admin/imports')
                self.assertEqual(page.status_code, page_status)
                if page_status == 200:
                    self.assertEqual(b'<option value="waivers"' in page.data, 'waivers' in grants)
                self.assertEqual(actor.get('/admin/waivers/legacy').status_code, archive_status)
                upload = actor.post('/admin/imports', data=dict(csrf_token='staff-token', kind='waivers',
                    file=(BytesIO(workbook), 'historical-waivers.xlsx')), content_type='multipart/form-data')
                self.assertEqual(upload.status_code, upload_status)
                if upload_status == 302:
                    review_path = upload.location
                    self.assertEqual(actor.get(review_path).status_code, 200)

        staff.permissions_json = '["imports"]'
        main.db.session.commit()
        self.assertIsNotNone(review_path)
        self.assertEqual(actor.get(review_path).status_code, 403)

    def test_auth_csrf_batch_ownership_expiry_and_invalid_rows(self):
        self.assertEqual(self.client.get('/admin/imports').status_code,302)
        self.assertEqual(self.admin.post('/admin/imports',data={}).status_code,400)
        response=self.upload('clients',b'email,first_name,last_name\nnot-an-email,Wrong,Client\n')
        route=response.location
        self.assertEqual(self.admin.post(route,data=dict(csrf_token='bad',action='save')).status_code,400)
        self.assertIn(b'valid email',self.admin.get(route).data)
        self.save(route)
        self.assertEqual(Batch.query.one().state,'Pending')
        other=main.app.test_client()
        with other.session_transaction() as session: session['admin_authenticated']=True
        self.assertEqual(other.get(route).status_code,404)
        batch=Batch.query.one(); batch.expires_at=datetime.utcnow()-timedelta(seconds=1)
        main.db.session.commit()
        self.assertEqual(self.admin.get(route).status_code,410)
        self.admin.get('/admin/imports')
        self.assertEqual(batch.payload,'{}')
        self.assertEqual(self.upload('clients',b'%PDF-content','records.pdf').status_code,200)

    def test_xlsx_reader_and_formula_size_and_structure_limits(self):
        workbook=Workbook(); sheet=workbook.active
        sheet.append(['email','first_name','last_name'])
        sheet.append(['excel@example.com','Excel','Client'])
        output=BytesIO(); workbook.save(output)
        response=self.upload('clients',output.getvalue(),'records.xlsx')
        self.assertEqual(response.status_code,302)
        self.save(response.location)
        self.assertIsNotNone(main.ClientAccount.query.filter_by(email='excel@example.com').first())
        sheet['B2']='=1+1'; output=BytesIO(); workbook.save(output)
        with self.assertRaisesRegex(ValueError,'formulas'): read_table('records.xlsx',output.getvalue())
        with self.assertRaises(ValueError): read_table('records.csv',b'email,email\na,b\n')
        with self.assertRaises(ValueError): read_table('records.csv',b'a,b\n'+b'x,y\n'*501)
        with self.assertRaises(ValueError): read_table('records.csv',b'a'*5_000_001)


if __name__ == '__main__': unittest.main()
