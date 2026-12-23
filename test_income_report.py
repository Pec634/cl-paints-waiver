import csv
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO, StringIO
import json
import re
import unittest

from flask import template_rendered

import test_business_tools as fixtures


main = fixtures.main


class IncomeReportTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.BusinessToolsTest()
        self.fixture.setUp()
        self.admin = self.fixture.admin
        self.booking = self.fixture.booking

    def tearDown(self):
        self.fixture.tearDown()

    def report(self, **query):
        contexts = []

        def capture(sender, template, context, **unused):
            if template.name == 'admin_income.html':
                contexts.append(context)

        with template_rendered.connected_to(capture, main.app):
            response = self.admin.get('/admin/income', query_string=query)
        self.assertEqual(response.status_code, 200)
        return contexts[-1]

    def add_manual(self, source='other', order_id=None, **fields):
        path = '/admin/income/record'
        if order_id:
            path += f'?source={source}&order_id={order_id}'
        self.assertEqual(self.admin.get(path).status_code, 200)
        with self.admin.session_transaction() as state:
            data = dict(csrf_token=state['client_csrf'], entry_token=state[f'income_receipt_{source}_{order_id or 0}'])
        data.update(dict(paid_date='2025-04-06', amount='10.00', method='Bank transfer',
                         kind='payment', reference='BANK-101', description='Payment from bank statement'))
        data.update(fields)
        return self.admin.post(path, data=data), path, data

    def test_sumup_preview_checks_duplicates_and_imports_income_and_expenses_once(self):
        main.db.session.add(main.tool_models[1](booking_id=self.booking.id, token='sumup-prior', kind='payment',
            amount=Decimal('12.00'), method='SumUp', paid_date=date(2025, 4, 6)))
        main.db.session.commit()
        path = '/admin/income/import-sumup'
        self.assertEqual(main.app.test_client().get(path).status_code, 302)
        data = b'''Date,Amount,Transaction ID,Type,Description,Currency,Status
06/04/2025,12.00,SUM-PRIOR,Income,Already recorded,GBP,Completed
06/04/2025,40.00,SUM-IN,Income,Event income,GBP,Paid
06/04/2025,-7.50,SUM-OUT,Expenditure,Supplies,GBP,Completed
06/04/2025,-5.00,SUM-REF,Refund,Refund sent,GBP,Refunded
06/04/2025,20.00,SUM-PENDING,Income,Pending,GBP,Pending
'''
        with self.admin.session_transaction() as state:
            csrf = state['client_csrf']
        page = self.admin.post(path, data={'csrf_token': csrf, 'action': 'preview', 'mode': 'mixed',
            'report': (BytesIO(data), 'sumup.csv')})
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'3 ready to import', page.data)
        self.assertIn(b'Possible duplicate', page.data)
        self.assertIn(b'not marked as completed', page.data)
        self.assertEqual(main.IncomeReceipt.query.count(), 0)
        token = re.search(rb'name="preview" value="([^"]+)"', page.data)[1].decode()
        confirm = {'csrf_token': csrf, 'action': 'confirm', 'preview': token}
        self.assertEqual(self.admin.post(path, data={**confirm, 'preview': 'changed'}).status_code, 400)
        for _ in range(2):
            self.assertEqual(self.admin.post(path, data=confirm).status_code, 302)
        self.assertEqual(main.IncomeReceipt.query.count(), 3)
        totals = self.report(tax_year='2025', source='sumup')['totals']
        self.assertEqual((totals['received'], totals['refunds'], totals['expenses'], totals['after_expenses']),
                         (Decimal(40), Decimal(5), Decimal('7.50'), Decimal('27.50')))
        expense_file = self.admin.get('/admin/income/export.csv?tax_year=2025&kind=expense')
        self.assertIn(b'7.50,-7.50', expense_file.data)

    def test_tax_year_totals_use_receipts_and_refunds_once(self):
        self.booking.status = 'Awaiting Payment'
        old_date, new_date = date(2025, 4, 5), date(2025, 4, 6)
        for token, amount, kind, day in [('manual-receipt', '34', 'payment', old_date),
                                            ('sumup-invoice-test', '60', 'payment', new_date),
                                            ('manual-refund', '4', 'refund', new_date)]:
            main.db.session.add(fixtures.Entry(booking_id=self.booking.id, token=token,
                amount=Decimal(amount), kind=kind, method='Cash', note='', paid_date=day))
        paid = main.PosSale(reference='TILL-PAID', items_json='[]', amount=Decimal('30'), method='Card', status='Paid',
            paid_at=datetime(2025, 4, 5, 23, 40))
        main.db.session.add_all([paid, main.PosSale(reference='TILL-PENDING', items_json='[]', amount=Decimal('99'),
            method='Card', status='Awaiting verification', created_at=datetime(2025, 4, 6))])
        main.db.session.flush()
        main.db.session.add(main.PosRefund(sale_id=paid.id, token='till-refund-test', items_json='[]', amount=Decimal('5'),
            method='Card', status='Refunded', completed_at=datetime(2025, 4, 6), reason='Test', recorded_by='Admin'))
        for revision, cash in [(1, '25.00'), (2, '20.00')]:
            main.db.session.add(main.BookingCashup(booking_id=self.booking.id, event_index=0,
                event_date=new_date.isoformat(), revision=revision, phase='Closed', recorded_by='Admin',
                data_json=json.dumps(dict(cash_sales=cash, pos_card_sales='30.00', pos_card_refunds='5.00',
                                          invoice_cash_till='60.00', till_other_in='140.00', share_till='10.00'))))
        main.db.session.commit()
        report = self.report(tax_year='2025', sort='highest')
        self.assertEqual(report['totals'], dict(received=Decimal(110), refunds=Decimal(9), net=Decimal(101),
            expenses=Decimal(0), after_expenses=Decimal(101), count=5))
        self.assertEqual(report['payment_breakdown'], {
            'Cash': {'received': 80, 'refunds': 4},
            'Card': {'received': 30, 'refunds': 5},
            'Other methods': {'received': 0, 'refunds': 0},
        })
        self.assertEqual([item['amount'] for item in report['rows']], [60, 30, 20, 5, 4])
        booking_payment = report['rows'][0]
        payment_path, _, payment_anchor = booking_payment['url'].partition('#')
        self.assertTrue(payment_anchor.startswith('payment-'))
        payments_page = self.admin.get(payment_path)
        self.assertEqual(payments_page.status_code, 200)
        self.assertIn(f'id="{payment_anchor}"'.encode(), payments_page.data)
        self.assertIn(f'href="/admin/bookings/{self.booking.id}">Booking details'.encode(), payments_page.data)
        preview = self.admin.get(f'{payment_path}&income_detail=1')
        self.assertEqual(preview.status_code, 200)
        self.assertIn(b'Client details', preview.data)
        self.assertIn(b'Booking details', preview.data)
        self.assertIn(self.booking.email.encode(), preview.data)
        self.assertIn(self.booking.event_address.encode(), preview.data)
        self.assertIn(b'Payment <strong>&pound;60.00</strong>', preview.data)
        self.assertIn(b'<dt>Payment method</dt><dd>Cash</dd>', preview.data)
        self.assertIn(b'Current booking balance', preview.data)
        self.assertIn(b'<dt>Outstanding</dt><dd>&pound;10.00</dd>', preview.data)
        self.assertNotIn(b'Refund <strong>', preview.data)
        wrong_entry = self.admin.get(f"/admin/bookings/{self.booking.id}/payments?income_detail=1&payment_entry=999999")
        self.assertEqual(wrong_entry.status_code, 404)
        booking_page = self.admin.get(f"/admin/bookings/{booking_payment['booking_id']}")
        self.assertEqual(booking_page.status_code, 200)
        self.assertIn(self.booking.email.encode(), booking_page.data)
        refund_path, _, refund_anchor = report['rows'][3]['url'].partition('#')
        self.assertTrue(refund_anchor.startswith('refund-'))
        till_page = self.admin.get(refund_path)
        self.assertIn(b'Back to till / new sale', till_page.data)
        detail = self.admin.get(refund_path, query_string={'income_detail': '1'})
        self.assertEqual(detail.status_code, 200)
        self.assertIn(f'id="{refund_anchor}"'.encode(), detail.data)
        self.assertNotIn(b'Back to till / new sale', detail.data)
        self.assertNotIn(b'id="pos-popup"', detail.data)
        self.assertIn(b'/static/income-preview.css', detail.data)
        self.assertNotIn(b'/static/pos.css', detail.data)
        self.assertNotIn(b'/static/admin-polish.css', detail.data)
        self.assertEqual(self.report(tax_year='2024')['totals']['received'], 34)
        self.assertEqual(self.report(tax_year='custom', start='2025-04-06', end='2025-04-06', source='pos',
                                     method='Card', kind='refund')['totals']['net'], -5)

    def test_entered_dates_override_tax_year_for_rows_totals_and_csv(self):
        for reference, day, amount, kind in (
            ('BEFORE', '2025-04-04', '900.00', 'payment'),
            ('FIRST-DAY', '2025-04-05', '30.00', 'payment'),
            ('LAST-DAY', '2025-04-06', '5.00', 'refund'),
            ('AFTER', '2025-04-07', '800.00', 'payment'),
        ):
            response, _, _ = self.add_manual(reference=reference, paid_date=day, amount=amount, kind=kind)
            self.assertEqual(response.status_code, 302)

        filters = dict(tax_year='2025', start='2025-04-05', end='2025-04-06', source='other')
        report = self.report(**filters)
        self.assertEqual(report['filters']['tax_year'], 'custom')
        self.assertEqual([row['reference'] for row in report['rows']], ['LAST-DAY', 'FIRST-DAY'])
        self.assertEqual(report['totals'], dict(received=30, refunds=5, net=25, expenses=0, after_expenses=25, count=2))
        self.assertEqual(report['payment_breakdown']['Other methods'], {'received': 30, 'refunds': 5})
        self.assertEqual(report['payment_breakdown']['Cash'], {'received': 0, 'refunds': 0})
        self.assertEqual(report['payment_breakdown']['Card'], {'received': 0, 'refunds': 0})
        exported = self.admin.get('/admin/income/export.csv', query_string=filters)
        self.assertEqual(exported.status_code, 200)
        rows = csv.DictReader(StringIO(exported.data.decode('utf-8-sig')))
        self.assertEqual([row['Reference'] for row in rows], ['LAST-DAY', 'FIRST-DAY'])

    def test_undated_order_instalments_and_void_preserve_totals(self):
        order = main.creates_models[0](first_name='Test', last_name='Buyer', email='test@example.com', address='',
            fulfilment='collection', items_json='[]', total=Decimal(24), paid=Decimal(24))
        main.db.session.add(order)
        main.db.session.commit()
        before = self.report(tax_year='2025')
        self.assertEqual((before['totals']['count'], before['undated_total']), (0, 24))
        result, path, data = self.add_manual('creates', order.id, amount='15', paid_date='2025-04-05')
        self.assertEqual(result.status_code, 302)
        self.assertEqual(self.admin.post(path, data=data).status_code, 302)
        self.assertEqual(main.IncomeReceipt.query.count(), 1)
        self.assertEqual(self.report(tax_year='2024')['totals']['net'], 15)
        self.assertEqual(self.report(tax_year='undated')['totals']['net'], 9)
        reject, _, _ = self.add_manual('creates', order.id, amount='10')
        self.assertEqual(reject.status_code, 400)
        valid, _, _ = self.add_manual('creates', order.id, amount='9', reference='BANK-102')
        self.assertEqual(valid.status_code, 302)
        self.assertEqual(self.report(tax_year='all')['totals']['net'], 24)
        self.assertEqual(self.report(tax_year='undated')['totals']['count'], 0)
        receipt = main.IncomeReceipt.query.filter_by(reference='BANK-102').one()
        detail = f'/admin/income/receipts/{receipt.id}'
        self.assertEqual(self.admin.get(detail).status_code, 200)
        self.assertEqual(self.admin.post(detail, data={'csrf_token': data['csrf_token'],
            'reason': 'Wrong date on first review'}).status_code, 302)
        self.assertEqual(self.report(tax_year='undated')['totals']['net'], 9)
        self.assertIn(b'Wrong date on first review', self.admin.get(detail).data)

    def test_export_filters_spreadsheet_values_and_access(self):
        self.assertEqual(self.add_manual(reference='=1+1')[0].status_code, 302)
        self.assertEqual(self.add_manual(kind='refund', amount='3.25', reference='REF123')[0].status_code, 302)
        self.assertEqual(self.report(tax_year='2025', q='REF123')['totals']['net'], Decimal('-3.25'))
        path = '/admin/income/export.csv?tax_year=2025&method=Bank+transfer'
        response = self.admin.get(path)
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(StringIO(response.data.decode('utf-8-sig'))))
        self.assertEqual([item['Signed amount (GBP)'] for item in rows], ['-3.25', '10.00'])
        self.assertEqual(rows[1]['Reference'], "'=1+1")
        self.assertEqual(self.admin.get('/admin/income?tax_year=custom&start=2026-02-01&end=2026-01-01').status_code, 400)
        self.assertEqual(self.admin.get('/admin/income/export.csv?source=invalid').status_code, 400)
        self.assertEqual(main.app.test_client().get(path).status_code, 302)


if __name__ == '__main__':
    unittest.main()
