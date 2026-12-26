import unittest
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch
import json
from test_reports import ReportsTest, main

class ReportRewindChecks(unittest.TestCase):
    def setUp(self):
        self.fixture = ReportsTest()
        self.fixture.setUp()
        self.admin = self.fixture.client
    def tearDown(self):
        self.fixture.tearDown()
    def view(self, as_of=None, **args):
        query = dict(period='custom', start='2026-12-01', end='2026-12-26', **args)
        if as_of: query['as_of'] = as_of
        with patch('reports.report_today', return_value=date(2026,12,26)), patch('report_rewind.today', return_value=date(2026,12,26)):
            return self.fixture.data(query)
    def test_date_rewind_restores_logged_values_and_filters_income(self):
        b=self.fixture.booking(submitted_at=datetime(2026,12,2), status='Accepted',total_event_cost=120,travel_charge=0)
        other=self.fixture.booking(submitted_at=datetime(2026,12,13), status='Accepted', email='other@example.com')
        Change=main.notification_models[0]
        Activity=main.booking_lifecycle_models[0]
        # Test historical logs at their actual recorded times.
        Activity.query.filter(Activity.role=='report').delete()
        main.db.session.add_all([
            Change(booking_id=b.id,created_at=datetime(2026,12,5),changes_json=json.dumps({'Status':{'before':'Under Review','after':'Accepted'},'Estimated total':{'before':'£90.00','after':'£120.00'}})),
            main.tool_models[1](booking_id=b.id,token='preview-p1',kind='payment',amount=Decimal(35),method='Cash',paid_date=date(2026,12,4)),
            main.tool_models[1](booking_id=b.id,token='preview-p2',kind='payment',amount=Decimal(40),method='Cash',paid_date=date(2026,12,9)),
            main.PosSale(reference='preview-s1',items_json='[]',amount=Decimal('5'),status='Paid',method='Card',paid_at=datetime(2026,12,4,10)),
            main.PosSale(reference='preview-pending',items_json='[]',amount=Decimal('5'),status='Awaiting verification',method='Card',created_at=datetime(2026,12,4,10)),
        ])
        main.db.session.commit()
        early,page=self.view('2026-12-04')
        self.assertEqual(early['booking_count'],1)
        self.assertEqual(early['outcomes'][0]['label'],'Under Review')
        self.assertEqual(early['estimated_value'],'0.00')
        self.assertEqual(early['finance']['received'],Decimal(40))
        self.assertEqual(early['finance']['till_sales'],1)
        self.assertIn(b'Viewing 04 December 2026',page.data)
        mid,_=self.view('2026-12-07')
        self.assertEqual(mid['outcomes'][0]['label'],'Accepted')
        self.assertEqual(mid['estimated_value'],'120.00')
        latest,_=self.view()
        self.assertEqual(latest['booking_count'],2)
        self.assertEqual(latest['finance']['received'],Decimal(80))
        with patch('report_rewind.today',return_value=date(2026,12,26)):
            out=self.admin.get('/admin/reports/export?period=custom&start=2026-12-01&end=2026-12-26&as_of=2026-12-04')
        self.assertEqual(out.status_code,200)
        self.assertIn(b'2026-12-04',out.data)
        self.assertIn(b'till_sales,1',out.data)
    def test_missing_history_distinct_from_zero(self):
        b=self.fixture.booking(submitted_at=datetime(2026,12,2))
        main.booking_lifecycle_models[0].query.filter_by(booking_id=b.id,role='report').delete()
        main.db.session.commit()
        data,page=self.view('2026-12-10')
        self.assertEqual(data['unknown_status'],1)
        self.assertEqual(data['outcomes'][0]['label'],'Status not recorded')
        self.assertIn(b'without reconstructable status',page.data)
    def test_new_booking_and_edit_record_non_sensitive_history(self):
        b=self.fixture.booking(first_name='Secret fixture',status='Under Review')
        Activity=main.booking_lifecycle_models[0]
        initial=Activity.query.filter_by(booking_id=b.id,role='report').all()
        self.assertEqual(len(initial),1)
        self.assertNotIn('Secret fixture',initial[0].details)
        b.status='Accepted'; b.total_event_cost=Decimal('110')
        main.db.session.commit()
        rows=Activity.query.filter_by(booking_id=b.id,role='report').order_by(Activity.id).all()
        self.assertEqual(len(rows),2)
        self.assertEqual(json.loads(rows[-1].details)['Status']['after'],'Accepted')
        self.assertEqual(json.loads(rows[-1].details)['Estimated total']['after'],'120.00')
        self.assertNotIn('Secret fixture',rows[-1].details)
    def test_baseline_records_current_state_without_backdating(self):
        b=self.fixture.booking(submitted_at=datetime(2026,12,2))
        A=main.booking_lifecycle_models[0]
        A.query.filter_by(booking_id=b.id,role='report').delete()
        main.db.session.commit()
        main.migrate_report_history_baseline()
        main.db.session.commit()
        row=A.query.filter_by(booking_id=b.id,role='report').one()
        self.assertEqual(json.loads(row.details)['Status']['after'],b.status)
        self.assertIsNone(json.loads(row.details)['Status']['before'])
        self.assertGreater(row.created_at,b.submitted_at)
        main.migrate_report_history_baseline()
        main.db.session.commit()
        self.assertEqual(A.query.filter_by(booking_id=b.id,role='report').count(),1)

    def test_invalid_date_rejected_in_export(self):
        with patch('report_rewind.today', return_value=date(2026,12,26)):
            resp=self.admin.get('/admin/reports/export?period=custom&start=2026-12-01&end=2026-12-26&as_of=2026-12-27')
        self.assertEqual(resp.status_code,400)
