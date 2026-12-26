"""Fixture-only recovery checks: no actual reader calls or customer records."""
from datetime import datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from test_pos_library import PosLibraryTest
from test_native_form_browser import NativeFormBrowserTest
import test_native_form_browser as browser_helpers


class PosRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.fixture = PosLibraryTest()
        self.fixture.setUp()
        self.env = patch.dict(os.environ, SUMUP_API_KEY='test', SUMUP_MERCHANT_CODE='MERCHANT',
            SUMUP_POS_AFFILIATE_KEY='test', POS_BACKGROUND_VERIFICATION='false')
        self.env.start()
        self.client, self.db, self.Sale, self.Product = (self.fixture.client, self.fixture.db,
            self.fixture.Sale, self.fixture.Product)
    def tearDown(self):
        self.env.stop(); self.fixture.tearDown()
    def checkout(self, product=None, token='a'*24, **values):
        tile = self.fixture.saved_tile() if product is None else dict(product_id=product.id,name=product.name,quantity=1,price=str(product.price))
        self.client.post('/admin/pos/sales',data=dict(csrf_token='token',sale_token=token,method='Card',items=json.dumps([tile]),**values))
        sale=self.Sale.query.filter_by(reference='POS-'+token).one()
        return sale, f'/admin/pos/sales/{sale.id}'
    def fail_sale(self, sale, path, status='FAILED'):
        self.assertEqual(self.client.post(path+'/start',data={'csrf_token':'token'}).status_code,200)
        with patch('pos.reader_transaction',return_value=dict(status=status, currency='GBP',amount=str(sale.amount),foreign_transaction_id=sale.reference)):
            self.client.post(path+'/verify',data={'csrf_token':'token'})
        self.assertEqual(sale.status,'Failed' if status=='FAILED' else 'Cancelled')
    def payload(self, path):
        response=self.client.post(path+'/restore-basket',data={'csrf_token':'token'})
        self.assertEqual(response.status_code,302)
        page=self.client.get(response.location)
        raw=re.search(rb'<script type="application/json" id="pos-recovery-payload">(.*?)</script>',page.data)
        self.assertIsNotNone(raw,page.data[:300])
        return json.loads(raw.group(1)),page
    def test_terminal_status_restores_current_tiles_once_and_never_starts_reader(self):
        product=self.Product(name='Paint',price=Decimal('7.50'),stock_quantity=5)
        self.db.session.add(product);self.db.session.commit()
        sale,path=self.checkout(product,receipt_requested='1',receipt_email='private@example.com')
        self.fail_sale(sale,path)
        self.assertEqual(product.stock_quantity,5)
        self.assertIn(b'Restore basket',self.client.get(path).data)
        self.assertEqual(self.client.post(path+'/restore-basket',data={'csrf_token':'bad'}).status_code,400)
        payload,page=self.payload(path)
        self.assertEqual(payload['items'],[dict(product_id=product.id,name='Paint',quantity=1,pence=750,variation='')])
        self.assertNotIn(b'private@example.com',re.search(rb'id="pos-recovery-payload">(.*?)</script>',page.data).group(1))
        self.assertNotEqual(payload['sale_token'],sale.reference[4:])
        self.assertEqual(self.payload(path)[0]['sale_token'],payload['sale_token'])
        self.assertEqual(self.Sale.query.count(),1)
        self.assertEqual(product.stock_quantity,5)
        item=payload['items'][0]
        data=dict(csrf_token='token',sale_token=payload['sale_token'],method='Card',items=json.dumps([dict(name=item['name'],quantity=item['quantity'],price='7.50',product_id=item['product_id'])]))
        first=self.client.post('/admin/pos/sales',data=data)
        second=self.client.post('/admin/pos/sales',data=data)
        self.assertEqual(first.location,second.location)
        self.assertEqual(self.Sale.query.count(),2)
        replacement=self.Sale.query.filter_by(reference='POS-'+payload['sale_token']).one()
        self.assertEqual(replacement.status,'Ready')
        self.assertEqual(product.stock_quantity,5)
        redirect=self.client.post(path+'/restore-basket',data={'csrf_token':'token'})
        self.assertIn(f'/admin/pos/sales/{replacement.id}?review=1',redirect.location)
        self.assertNotIn('start_reader',redirect.location)
        self.assertIn(f'Replacement checkout for'.encode(),self.client.get(redirect.location).data)
        self.assertEqual(sale.status,'Failed')
        self.assertEqual(self.client.post('/admin/pos/sales', data={**data,'sale_token':'retry-9999999999999999999-'+'a'*24}).status_code,409)
    def test_unresolved_paid_and_unknown_cancellation_never_restore(self):
        sale,path=self.checkout()
        self.client.post(path+'/start',data={'csrf_token':'token'})
        for status in ['Awaiting verification','Cancellation review','Paid']:
            sale.status=status;self.db.session.commit()
            self.assertNotIn(b'>Restore basket</button>',self.client.get(path+'?review=1').data)
            self.assertEqual(self.client.post(path+'/restore-basket',data={'csrf_token':'token'}).status_code,409)
            self.assertEqual(self.client.get(f'/admin/pos?restore_sale={sale.id}').status_code,409)
        self.assertEqual(self.Sale.query.count(),1)
    def test_confirmed_cancellation_reprices_and_checks_stock(self):
        product=self.Product(name='Paint',price=Decimal('7.50'),stock_quantity=2)
        self.db.session.add(product);self.db.session.commit()
        sale,path=self.checkout(product)
        self.fail_sale(sale,path,'CANCELLED')
        product.price=Decimal('8.25');self.db.session.commit()
        payload,_=self.payload(path)
        self.assertTrue(payload['changed']);self.assertEqual(payload['items'][0]['pence'],825)
        product.stock_quantity=0;self.db.session.commit()
        page=self.client.get(f'/admin/pos?restore_sale={sale.id}')
        self.assertIn(b'Insufficient stock',page.data);self.assertNotIn(b'id="pos-recovery-payload"',page.data)
        product.stock_quantity=1; product.archived_at=datetime.utcnow();self.db.session.commit()
        page=self.client.get(f'/admin/pos?restore_sale={sale.id}')
        self.assertIn(b'no longer available',page.data);self.assertNotIn(b'id="pos-recovery-payload"',page.data)
    def test_staff_can_restore_own_terminal_sale_but_not_anothers(self):
        first=self.fixture.named_staff('cashier','first');self.fixture.as_staff(first)
        sale,path=self.checkout();self.fail_sale(sale,path)
        self.assertIn(b'>Restore basket</button>',self.client.get(path).data)
        another=self.fixture.named_staff('cashier','another');self.fixture.as_staff(another)
        self.assertNotIn(b'>Restore basket</button>',self.client.get(path).data)
        self.assertEqual(self.client.post(path+'/restore-basket',data={'csrf_token':'token'}).status_code,403)
        manager=self.fixture.named_staff('manager','mgr');self.fixture.as_staff(manager)
        self.assertIn(b'>Restore basket</button>',self.client.get(path).data)
    def test_expired_ready_is_abandoned_only_before_reader_started(self):
        sale,path=self.checkout()
        self.assertEqual(self.client.post(path+'/restore-basket',data={'csrf_token':'token'}).status_code,409)
        sale.created_at=datetime.utcnow()-timedelta(seconds=35);self.db.session.commit()
        with patch('pos.reader_transaction') as reader:
            self.assertIn(b'Checkout expired',self.client.get(path+'?review=1').data)
            self.assertIn(b'>Restore basket</button>',self.client.get(path+'?review=1').data)
            self.payload(path)
            self.client.post(path+'/start',data={'csrf_token':'token'})
            reader.assert_not_called()
        self.assertEqual(sale.status,'Cancelled');self.assertIsNotNone(sale.order_cancelled_at);self.assertIsNone(sale.paid_at)
    def test_reward_lines_return_to_current_positive_price_without_loyalty_data(self):
        product=self.Product(name='Paint',price=Decimal('7.50'),stock_quantity=5,loyalty_reward=True)
        self.db.session.add(product);self.db.session.commit()
        sale,path=self.checkout(product)
        sale.status='Failed'; sale.items_json=json.dumps([dict(product_id=product.id,name='Paint',price='0.00',quantity=1,reward_participant_id=123),dict(product_id=product.id,name='Paint',price='7.50',quantity=1)])
        sale.amount=Decimal('7.50');self.db.session.commit()
        payload,_=self.payload(path)
        self.assertEqual(payload['items'],[dict(product_id=product.id,name='Paint',quantity=2,pence=750,variation='')]);self.assertTrue(payload['changed'])
    @unittest.skipUnless(browser_helpers.EDGE.is_file() or Path('/usr/lib/chromium/chromium').is_file(), 'No headless browser available')
    def test_recovery_browser_entry_point_keeps_existing_draft_and_no_payment_is_started(self):
        sale,path=self.checkout();self.fail_sale(sale,path)
        payload,page=self.payload(path)
        chrome=browser_helpers.EDGE if browser_helpers.EDGE.is_file() else Path('/usr/bin/chromium')
        with patch.object(browser_helpers,'EDGE',chrome):
            NativeFormBrowserTest.browser(self,page.data,'''const get=id=>document.getElementById(id);
              assert(JSON.parse(get('pos-items').value)[0].name==='Painting','Saved item not restored');
              assert(get('pos-checkout').elements.sale_token.value.startsWith('retry-'),'New sale token missing');
              assert(!get('pos-receipt-requested').checked&&!get('pos-waiver-id').value,'Private options copied');
              assert(get('pos-cash-panel').hidden,'Payment opened automatically');
              assert(get('pos-recovery-message').textContent.includes('No charge'),'Review message missing');
              assert(window.attempts===0,'Unexpected payment submission');
            ''',setup="window.attempts=0;HTMLFormElement.prototype.submit=function(){window.attempts++};HTMLFormElement.prototype.requestSubmit=function(){window.attempts++};")
            NativeFormBrowserTest.browser(self,page.data,'''const get=id=>document.getElementById(id);
              assert(JSON.parse(get('pos-items').value)[0].name==='Other draft','Other draft overwritten');
              assert(!get('pos-recovery-apply').hidden,'Clear-first action missing');
              get('pos-clear-basket').click(); get('pos-recovery-apply').click();
              assert(JSON.parse(get('pos-items').value)[0].name==='Painting','Restore after clear failed');
              assert(get('pos-checkout').elements.sale_token.value.startsWith('retry-'),'Replacement token missing');
            ''',setup="sessionStorage.setItem('clpaints-pos-draft',JSON.stringify({saleToken:'a'.repeat(24),items:[{name:'Other draft',product_id:99,pence:500,quantity:1}]}));")
