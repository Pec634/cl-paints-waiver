"""Regression coverage for the compact till filters, favourites and mobile controls."""
import unittest
from datetime import date
from decimal import Decimal
import test_pos_library as fixtures


class CompactTillToolsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PosLibraryTest()
        self.fixture.setUp()
        self.client = self.fixture.client
        self.db = self.fixture.db
        self.Product = self.fixture.Product

    def tearDown(self):
        self.fixture.tearDown()

    def test_favourites_require_manager_and_preserve_product_details(self):
        paint = self.Product(name='Painting', price=Decimal('7.50'), stock_quantity=4, tile_position=7)
        self.db.session.add(paint); self.db.session.commit()
        endpoint = f'/admin/pos/library/{paint.id}/favourite'
        self.assertEqual(self.client.post(endpoint, data={'csrf_token':'bad', 'favourite':'yes'}).status_code, 400)
        self.assertEqual(self.client.post(endpoint, data={'csrf_token':'token', 'favourite':'invalid'}).status_code, 400)
        self.assertFalse(paint.shortcut)
        self.fixture.as_staff(self.fixture.named_staff('cashier'))
        self.assertEqual(self.client.post(endpoint, data={'csrf_token':'token', 'favourite':'yes'}).status_code,403)
        self.assertNotIn(b'id="pos-edit-favourites"', self.client.get('/admin/pos').data)
        self.fixture.as_staff(self.fixture.named_staff('manager','pin-manager'))
        response = self.client.post(endpoint, data={'csrf_token':'token','favourite':'yes'})
        self.assertEqual(response.json,{'product_id':paint.id,'favourite':True})
        self.assertTrue(paint.shortcut)
        self.assertEqual(paint.price,Decimal('7.50'))
        self.assertEqual(paint.stock_quantity,4)
        self.assertEqual(paint.tile_position,7)
        self.assertIn(b'data-product-shortcut="true"',self.client.get('/admin/pos').data)
        self.assertEqual(self.client.post(endpoint,data={'csrf_token':'token','favourite':'no'}).json['favourite'],False)
        self.assertFalse(paint.shortcut)
        self.assertEqual(self.client.post('/admin/pos/library/999999/favourite',data={'csrf_token':'token','favourite':'yes'}).status_code,404)

    def test_filters_collapsible_and_event_selection_still_submits_with_checkout(self):
        self.db.session.add(self.Product(name='Painting',price=Decimal('7.50'),shortcut=True))
        event=self.fixture.Event(name='Sample event',event_date=date.today(),status='Open')
        self.db.session.add(event);self.db.session.commit()
        page=self.client.get('/admin/pos').get_data(as_text=True)
        self.assertIn('id="pos-library-filter-options"',page)
        self.assertIn('id="pos-mobile-columns"',page)
        self.assertIn('data-mobile-columns="2"',page)
        self.assertIn('id="pos-event-options"',page)
        self.assertIn('id="pos-event-selection-label"',page)
        self.assertIn('id="pos-edit-favourites"',page)
        self.assertIn('name="pos_event_id" form="pos-checkout"',page)
        # Collapsing the selector does not break sale-to-event allocation.
        response=self.client.post('/admin/pos/till-event',data={'csrf_token':'token','pos_event_id':str(event.id)})
        self.assertEqual(response.json,{'saved':True})


if __name__ == '__main__':
    unittest.main()
