import json
import re
from decimal import Decimal
from datetime import date
import test_event_finances as base
import unittest
main=base.main


class PitchFeesTest(unittest.TestCase):
    create=base.EventFinancesTest.create
    pay=base.EventFinancesTest.pay
    tearDown=base.EventFinancesTest.tearDown
    def setUp(self):
        base.EventFinancesTest.setUp(self)
        self.path = f'/admin/cash-movements?fee_booking={self.booking.id}'
        self.booking.event_schedule = json.dumps({'events': [
            dict(date='2027-02-21', publicity_type='Public', event_type='Market', event_address='Town hall', pitch_fee_required=True, pitch_fee_amount='30.00'),
            dict(date='2027-03-28', publicity_type='Public', event_type='Market', event_address='Town hall', pitch_fee_required=True, pitch_fee_amount='30.00'),
            dict(date='2027-04-18', publicity_type='Public', event_type='Market', event_address='Town hall', pitch_fee_required=True, pitch_fee_amount='50.00')]})
        main.db.session.commit()

    def form(self):
        page=self.admin.get(self.path)
        self.assertEqual(page.status_code, 200)
        return {name: re.search(fr'name="{name}" value="([^"]*)"', page.get_data(as_text=True))[1]
                for name in ('csrf_token','movement_token','version')}

    def record(self, total, **alloc):
        data=dict(self.form(), action='pitch_fee', source='bank', amount=total, payment_date='2026-12-28',
                  payment_method='Bank transfer', reason='Wool Market fees', checked_by='Manager')
        data.update(alloc)
        return self.admin.post(self.path, data=data)

    def tracker(self):
        return main.app.extensions['pitch_fee_tracker'](self.booking)

    def test_multiple_dates_one_payment_and_refund(self):
        before=main.app.extensions['payment_summary'](self.booking)
        cash=main.app.extensions['cash_journal_position']()
        result=self.record('40', **{'fee_1_2027-02-21':'30','fee_2_2027-03-28':'10'})
        self.assertEqual(result.status_code,302)
        self.assertEqual(main.CashMovement.query.count(),1)
        self.assertEqual(main.PitchFeeAllocation.query.count(),2)
        self.assertEqual([r['status'] for r in self.tracker()['rows']],['paid','partial','unpaid'])
        self.assertEqual(self.tracker()['remaining'],Decimal('70'))
        self.assertEqual(main.app.extensions['payment_summary'](self.booking),before)
        self.assertEqual(main.app.extensions['cash_journal_position'](),cash)
        page=self.admin.get(f'/admin/bookings/{self.booking.id}').data
        self.assertIn(b'Pitch fee tracker',page)
        self.assertEqual(page.count(f'name="pitch-fee-booking-{self.booking.id}"'.encode()),3)
        self.assertIn(b'Bank transfer',page)
        self.create()
        events_page=self.admin.get('/admin/events').data
        self.assertIn(b'Recorded pitch fee payments: &pound;30.00',events_page)
        result=self.record('5',action='pitch_refund',**{'fee_1_2027-02-21':'5'})
        self.assertEqual(result.status_code,302)
        self.assertEqual(self.tracker()['remaining'],Decimal('75'))
        self.assertEqual(self.tracker()['rows'][0]['status'],'partial')
        history=self.admin.get('/admin/cash-movements?start=2026-12-28&end=2026-12-28').data
        self.assertIn(b'Pitch fee refund',history)
        self.assertIn(b'Allocated to',history)

    def test_existing_record_link_without_duplicate(self):
        self.pay('', '30')
        movement=main.CashMovement.query.one()
        data=dict(self.form(),action='pitch_link',existing_movement=movement.id,**{'fee_1_2027-02-21':'30'})
        response=self.admin.post(self.path,data=data)
        self.assertEqual(response.status_code,302)
        self.admin.post(self.path,data=data)
        self.assertEqual(main.CashMovement.query.count(),1)
        self.assertEqual(main.PitchFeeAllocation.query.count(),1)
        self.assertEqual(self.tracker()['rows'][0]['paid'],Decimal('30'))

    def test_limit_stale_date_mismatch_and_csrf(self):
        for total, alloc in [('40',{'fee_1_2027-02-21':'40'}),('30',{'fee_2_2027-03-29':'30'}),('30',{'fee_1_2027-02-21':'20'})]:
            response=self.record(total,**alloc)
            self.assertEqual(response.status_code,200,response.data[:500])
        self.assertEqual(main.CashMovement.query.count(),0)
        self.assertEqual(self.record('30',csrf_token='wrong',**{'fee_1_2027-02-21':'30'}).status_code,400)

    def test_legacy_existing_event_payment_and_changed_date_not_reassigned(self):
        self.create()
        first=main.Event.query.filter_by(booking_id=self.booking.id,booking_day_number=1).one()
        self.pay(first.id,'10')
        self.assertEqual(self.tracker()['rows'][0]['paid'],Decimal('10'))
        self.record('20',**{'fee_1_2027-02-21':'20'})
        self.assertEqual(self.tracker()['rows'][0]['status'],'paid')
        schedule=json.loads(self.booking.event_schedule)
        schedule['events'][0]['date']='2027-02-22'
        self.booking.event_schedule=json.dumps(schedule)
        main.db.session.commit()
        self.assertEqual(self.tracker()['rows'][0]['paid'],0)
        self.assertEqual(self.tracker()['unmatched'],1)


    def test_payment_evidence_shared_across_dates_and_private(self):
        from io import BytesIO
        pdf = b'%PDF-1.4\nExample receipt'
        png = b'\x89PNG\r\n\x1a\nExample invoice'
        result=self.record('40', **{'fee_1_2027-02-21':'30','fee_2_2027-03-28':'10',
            'pitch_receipt':(BytesIO(pdf),'organiser-receipt.pdf')})
        self.assertEqual(result.status_code,302)
        payment=main.CashMovement.query.one()
        doc=main.PitchFeeDocument.query.one()
        self.assertEqual(doc.movement_id,payment.id)
        booking=self.admin.get(f'/admin/bookings/{self.booking.id}').data
        download=f'/admin/cash-movements/documents/{doc.id}/download'
        self.assertEqual(booking.count(download.encode()),2)
        self.assertIn(download.encode(),self.admin.get('/admin/cash-movements').data)
        response=self.admin.get(download)
        self.assertEqual(response.data,pdf)
        self.assertIn('attachment',response.headers['Content-Disposition'])
        self.assertIn('no-store',response.headers['Cache-Control'])
        self.assertEqual(main.app.test_client().get(download).status_code,302)
        path=f'/admin/cash-movements/{payment.id}/documents?booking_id={self.booking.id}'
        page=self.admin.get(path).get_data(as_text=True)
        csrf=re.search(r'name="csrf_token" value="([^"]+)"',page)[1]
        self.assertEqual(self.admin.post(path,data={'csrf_token':'wrong','pitch_invoice':(BytesIO(png),'invoice.png')}).status_code,400)
        self.assertEqual(main.PitchFeeDocument.query.count(),1)
        for _ in range(2):
            response=self.admin.post(path,data={'csrf_token':csrf,'pitch_invoice':(BytesIO(png),'invoice.png')})
            self.assertEqual(response.status_code,302)
        self.assertEqual(main.PitchFeeDocument.query.count(),2)
        self.assertEqual(main.CashMovement.query.count(),1)
        self.assertEqual(self.tracker()['paid'],Decimal('40'))
        response=self.admin.get(path)
        self.assertIn(b'Back to booking',response.data)
        self.assertIn(b'invoice.png',response.data)

    def test_invalid_document_does_not_save_payment(self):
        from io import BytesIO
        response=self.record('30', **{'fee_1_2027-02-21':'30', 'pitch_receipt':(BytesIO(b'<html>fake</html>'),'receipt.pdf')})
        self.assertEqual(response.status_code,200)
        self.assertIn(b'Choose a PDF',response.data)
        self.assertEqual(main.CashMovement.query.count(),0)
        self.assertEqual(main.PitchFeeDocument.query.count(),0)

    def test_booking_overview_optional_deadline_and_dashboard_missing_evidence(self):
        from datetime import timedelta
        from io import BytesIO
        self.record('40', **{'fee_1_2027-02-21':'30','fee_2_2027-03-28':'10'})
        movement=main.CashMovement.query.one()
        dashboard=self.admin.get('/admin/dashboard')
        self.assertEqual(dashboard.status_code,200)
        self.assertIn(b'Pitch fee document missing',dashboard.data)
        self.assertIn(f'/admin/cash-movements/{movement.id}/documents'.encode(),dashboard.data)
        self.assertIn(b'1 pitch fee payment without a receipt or invoice',dashboard.data)
        self.assertEqual(dashboard.data.count(b'Pitch fee document missing'),1)
        missing=self.admin.get('/admin/cash-movements?fee_documents=missing').data
        self.assertIn(b'Wool Market fees',missing)
        overview=self.admin.get('/admin/bookings?filter=pitch_fees').data
        self.assertIn(b'70.00 pitch fees outstanding',overview)
        self.assertIn(b'70.00 left to pay',overview)
        detail=self.admin.get(f'/admin/bookings/{self.booking.id}').data
        with self.admin.session_transaction() as state: csrf=state['pitch_fee_edit_csrf']
        deadline=f'/admin/bookings/{self.booking.id}/pitch-fees/deadline'
        yesterday=(date.today()-timedelta(days=1)).isoformat()
        self.assertEqual(self.admin.post(deadline,data={'csrf_token':'bad','day_key':'2_2027-03-28','due_date':yesterday}).status_code,400)
        self.assertEqual(self.admin.post(deadline,data={'csrf_token':csrf,'day_key':'2_2027-03-28','due_date':yesterday}).status_code,302)
        self.assertTrue(self.tracker()['rows'][1]['overdue'])
        self.assertIn(b'Pitch fee overdue',self.admin.get('/admin/dashboard').data)
        doc=f'/admin/cash-movements/{movement.id}/documents'
        self.admin.get(doc)
        with self.admin.session_transaction() as state: doccsrf=state['pitch_document_csrf']
        self.admin.post(doc,data={'csrf_token':doccsrf,'pitch_receipt':(BytesIO(b'%PDF-1.4\nsample'),'sample.pdf')})
        self.assertNotIn(b'Pitch fee document missing',self.admin.get('/admin/dashboard').data)
        self.assertNotIn(b'Wool Market fees',self.admin.get('/admin/cash-movements?fee_documents=missing').data)
        self.admin.post(deadline,data={'csrf_token':csrf,'day_key':'2_2027-03-28','due_date':''})
        self.assertFalse(self.tracker()['rows'][1]['overdue'])
        self.assertNotIn(b'Pitch fee overdue',self.admin.get('/admin/dashboard').data)

    def test_correction_retains_original_payment_documents_and_audit(self):
        from io import BytesIO
        self.record('40', **{'fee_1_2027-02-21':'30','fee_2_2027-03-28':'10',
            'pitch_receipt':(BytesIO(b'%PDF-1.4\nreceipt'),'receipt.pdf')})
        movement=main.CashMovement.query.one()
        cash=main.app.extensions['cash_journal_position']()
        payment=main.app.extensions['payment_summary'](self.booking)
        path=f'/admin/bookings/{self.booking.id}/pitch-fees/{movement.id}/correct'
        page=self.admin.get(path)
        self.assertIn(b'Correct pitch fee allocation',page.data)
        with self.admin.session_transaction() as state: csrf=state['pitch_fee_edit_csrf']
        data={'csrf_token':csrf,'revision':'0','reason':'Payment applied to wrong date','fee_2_2027-03-28':'20','fee_3_2027-04-18':'20'}
        self.assertEqual(self.admin.post(path,data=data).status_code,302)
        self.assertEqual([r['paid'] for r in self.tracker()['rows']],[0,20,20])
        self.assertEqual(main.CashMovement.query.count(),1)
        self.assertEqual(main.PitchFeeDocument.query.count(),1)
        self.assertEqual(main.CashMovement.query.one().amount,Decimal('40'))
        self.assertEqual(main.app.extensions['cash_journal_position'](),cash)
        self.assertEqual(main.app.extensions['payment_summary'](self.booking),payment)
        audit=main.PitchFeeCorrection.query.one()
        self.assertEqual(len(json.loads(audit.before_json)),2)
        self.assertEqual(len(json.loads(audit.after_json)),2)
        self.assertEqual(audit.reason,data['reason'])
        self.assertIn(b'Payment applied to wrong date',self.admin.get(path).data)
        self.admin.post(path,data=data)
        self.assertEqual(main.PitchFeeCorrection.query.count(),1)
        self.assertEqual(main.CashMovement.query.count(),1)
        self.assertEqual(main.app.test_client().get(path).status_code,302)

    def test_correction_cannot_leave_refund_uncovered(self):
        self.record('30',**{'fee_1_2027-02-21':'30'})
        movement=main.CashMovement.query.one()
        self.record('10',action='pitch_refund',**{'fee_1_2027-02-21':'10'})
        path=f'/admin/bookings/{self.booking.id}/pitch-fees/{movement.id}/correct'
        self.admin.get(path)
        with self.admin.session_transaction() as state: csrf=state['pitch_fee_edit_csrf']
        self.admin.post(path,data={'csrf_token':csrf,'revision':'0','reason':'wrong date',
            'fee_2_2027-03-28':'30'})
        self.assertEqual(main.PitchFeeCorrection.query.count(),0)
        self.assertEqual(self.tracker()['rows'][0]['paid'],20)
