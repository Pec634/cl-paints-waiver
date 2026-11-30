import csv
from datetime import datetime
from io import StringIO
import unittest
from sqlalchemy.exc import IntegrityError
import test_pos_library as fixtures


class CashExportsTest(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.PosLibraryTest();self.fixture.setUp()
        self.client,self.db,self.Sale,self.Refund=self.fixture.client,self.fixture.db,self.fixture.Sale,self.fixture.Refund
        self.Batch,self.Line=self.Sale.CashExport,self.Sale.CashExportLine
        self.path='/admin/pos/cash-accounting'

    def tearDown(self): self.fixture.tearDown()

    def sale(self,reference='POS-CASH-1',**values):
        data=dict(reference=reference,items_json='[]',amount='15.00',cash_tender='20.00',method='Cash',status='Paid',paid_at=datetime(2026,6,15,12),customer_label='Private customer')
        data.update(values)
        row=self.Sale(**data);self.db.session.add(row);self.db.session.commit();return row

    def prepare(self,day='2026-06-15',**values):
        data=dict(csrf_token='token',action='prepare',start=day,end=day);data.update(values)
        return self.client.post(self.path,data=data)

    def download(self,batch):
        return self.client.get(f'{self.path}/{batch.id}/download')

    def status(self,batch,action,**values):
        data=dict(csrf_token='token',action=action,confirm='yes');data.update(values)
        return self.client.post(f'{self.path}/{batch.id}/status',data=data)

    def test_daily_cash_only_export_uses_uk_dates_and_sale_amount_not_tender(self):
        self.sale(paid_at=datetime(2026,6,14,23,30))
        self.sale('POS-NEXT-DAY',paid_at=datetime(2026,6,15,23))
        self.sale('POS-CARD',method='Card')
        self.sale('POS-UNPAID',status='Ready')
        response=self.prepare();self.assertEqual(response.status_code,302)
        batch=self.Batch.query.one()
        self.assertEqual(len(batch.rows),1)
        result=self.download(batch)
        rows=list(csv.DictReader(StringIO(result.get_data(as_text=True))))
        self.assertEqual(rows[0]['Date'],'2026-06-15')
        self.assertEqual(rows[0]['Amount'],'15.00')
        self.assertEqual(rows[0]['Currency'],'GBP')
        self.assertEqual(rows[0]['Reference'],'POS-CASH-1')
        self.assertNotIn('Private customer',result.get_data(as_text=True))
        self.assertEqual(result.headers['Cache-Control'],'no-store')

    def test_duplicate_batches_are_prevented_and_redownload_is_immutable(self):
        sale=self.sale();self.prepare();batch=self.Batch.query.one()
        original=self.download(batch).data
        self.assertIn(b'no new cash transactions',self.prepare().data)
        self.assertEqual(self.Batch.query.count(),1)
        sale.amount=25;self.db.session.commit()
        self.assertEqual(self.download(batch).data,original)
        self.assertEqual(self.status(batch,'imported').status_code,302)
        self.assertEqual(batch.status,'Imported')
        self.assertIsNotNone(batch.imported_at)
        self.assertEqual(self.status(batch,'cancel').status_code,409)
        self.assertIn(b'no new cash transactions',self.prepare().data)
        self.db.session.add(self.Line(batch_id=batch.id,source_key=f'sale:{sale.id}'))
        with self.assertRaises(IntegrityError):self.db.session.commit()
        self.db.session.rollback()

    def test_unused_batch_can_be_cancelled_and_replaced(self):
        self.sale();self.prepare();batch=self.Batch.query.one()
        self.assertEqual(self.status(batch,'cancel',confirm='').status_code,400)
        self.assertEqual(self.status(batch,'cancel').status_code,302)
        self.assertEqual(self.download(batch).status_code,409)
        self.assertEqual(self.prepare().status_code,302)
        self.assertEqual(self.Batch.query.count(),2)

    def test_later_refund_is_new_negative_transaction_without_changing_old_batch(self):
        sale=self.sale();self.prepare();original=self.Batch.query.one();csv_before=self.download(original).data
        self.status(original,'imported')
        refund=self.Refund(sale_id=sale.id,token='refund-test',items_json='[]',amount='5.00',method='Cash',status='Refunded',reason='Test refund',recorded_by='Manager',completed_at=datetime(2026,6,16,12))
        self.db.session.add(refund);self.db.session.commit()
        self.assertEqual(self.prepare('2026-06-16').status_code,302)
        batch=self.Batch.query.order_by(self.Batch.id.desc()).first()
        self.assertEqual(batch.rows[0]['amount'],'-5.00')
        self.assertEqual(batch.rows[0]['reference'],f'REF-{refund.id}')
        self.assertEqual(self.download(original).data,csv_before)
        self.assertEqual(self.download(batch).status_code,200)

    def test_configurable_headers_formats_and_validation(self):
        self.sale()
        self.assertIn(b'unique column names',self.prepare(header_date='Amount').data)
        self.assertIn(b'unique column names',self.prepare(header_date='=1+1').data)
        self.assertEqual(self.prepare(header_date='Transaction date',header_amount='Value',header_currency='',header_reference='',date_format='uk').status_code,302)
        rows=list(csv.reader(StringIO(self.download(self.Batch.query.one()).get_data(as_text=True))))
        self.assertEqual(rows[0],['Transaction date','Description','Value'])
        self.assertEqual(rows[1][0],'15/06/2026')
        self.assertIn('POS-CASH-1',rows[1][1])
        self.assertIn(b'value="Transaction date"',self.client.get(self.path).data)
        self.assertIn(b'valid start and end dates',self.client.get(self.path+'?start=not-a-date').data)

    def test_manager_permissions_and_csrf(self):
        self.sale()
        self.assertNotEqual(self.fixture.app.test_client().get(self.path).status_code,200)
        self.assertEqual(self.prepare(csrf_token='bad').status_code,400)
        self.fixture.as_staff(self.fixture.named_staff())
        self.assertEqual(self.client.get(self.path).status_code,403)
        self.fixture.as_staff(self.fixture.named_staff(role='manager',username='export-manager'))
        self.assertEqual(self.client.get(self.path).status_code,200)
        self.assertEqual(self.prepare().status_code,302)

    @unittest.skipUnless(fixtures.EDGE.is_file(),'Edge is not installed')
    def test_export_batch_review_and_confirmation_fit_mobile_screen(self):
        self.sale();self.prepare();batch=self.Batch.query.one()
        page=self.client.get(f'{self.path}/{batch.id}')
        fixtures.BrowserChecks.browser(self,page.data, '''
            const checkbox=document.querySelector('.pos-export-confirm input');
            assert(checkbox.offsetWidth===20,'Import confirmation checkbox should be compact');
            const form=checkbox.closest('form');
            assert(!form.checkValidity(),'Import must require explicit confirmation');
            checkbox.click();assert(form.checkValidity(),'Import confirmation must validate');
            assert(document.querySelector('.pos-export-table').textContent.includes('15.00'),'Export review must show sale amount');
            assert(document.documentElement.scrollWidth<=innerWidth,'Export review overflows mobile screen');
        ''',width=390)


if __name__=='__main__':unittest.main()
