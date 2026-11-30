"""Daily cash accounting CSVs, immutable batches and manual import tracking."""
import csv
import json
import secrets
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo
from flask import abort, flash, redirect, render_template, request, session, url_for, Response
from sqlalchemy.exc import IntegrityError

UK = ZoneInfo('Europe/London')
DEFAULT_HEADERS = dict(date='Date', description='Description', amount='Amount', currency='Currency', reference='Reference')
DATE_FORMATS = {'iso': '%Y-%m-%d', 'uk': '%d/%m/%Y', 'us': '%m/%d/%Y'}


def define_models(db):
    class PosCashExport(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
        created_by = db.Column(db.String(255), nullable=False)
        start_day = db.Column(db.Date, nullable=False)
        end_day = db.Column(db.Date, nullable=False)
        status = db.Column(db.String(20), nullable=False, default='Prepared')
        imported_at = db.Column(db.DateTime)
        rows_json = db.Column(db.Text, nullable=False)
        layout_json = db.Column(db.Text, nullable=False)
        @property
        def rows(self): return json.loads(self.rows_json)
        @property
        def total(self): return sum((Decimal(row['amount']) for row in self.rows), Decimal('0.00'))
    class PosCashExportLine(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        batch_id = db.Column(db.Integer, db.ForeignKey('pos_cash_export.id'), nullable=False, index=True)
        source_key = db.Column(db.String(80), nullable=False, unique=True)
    return PosCashExport, PosCashExportLine


def register(app, db, Sale, staff_required):
    Batch, Line = Sale.CashExport, Sale.CashExportLine
    def manager():
        access = app.extensions.get('pos_access')
        if access: access.require_manager()
    def csrf():
        token = session.setdefault('client_csrf', secrets.token_urlsafe(32))
        if request.method == 'POST' and not secrets.compare_digest(token, request.form.get('csrf_token', '')):
            abort(400)
        return token
    def bounds(day):
        return datetime.combine(day, time.min, tzinfo=UK).astimezone(timezone.utc).replace(tzinfo=None)
    def pending(start, end):
        first, last = bounds(start), bounds(end + timedelta(days=1))
        paid_at = db.func.coalesce(Sale.paid_at, Sale.created_at)
        rows = []
        for sale in Sale.query.filter(Sale.method == 'Cash', Sale.status == 'Paid', paid_at >= first, paid_at < last).all():
            at = (sale.paid_at or sale.created_at).replace(tzinfo=timezone.utc).astimezone(UK)
            rows.append(dict(key=f'sale:{sale.id}', date=at.date().isoformat(), description=f'Cash sale #{sale.id} | {sale.reference}', amount=f'{sale.amount:.2f}', currency='GBP', reference=sale.reference))
        ledger = app.extensions.get('pos_ledger')
        if ledger:
            Refund = ledger.Refund
            for refund in Refund.query.filter(Refund.method == 'Cash', Refund.status == 'Refunded', Refund.completed_at >= first, Refund.completed_at < last).all():
                sale = db.session.get(Sale, refund.sale_id)
                at = refund.completed_at.replace(tzinfo=timezone.utc).astimezone(UK)
                rows.append(dict(key=f'refund:{refund.id}', date=at.date().isoformat(), description=f'Cash refund #{refund.id} | {sale.reference}', amount=f'{-refund.amount:.2f}', currency='GBP', reference=f'REF-{refund.id}'))
        keys = [row['key'] for row in rows]
        used = set()
        for offset in range(0, len(keys), 500):
            used.update(value[0] for value in db.session.query(Line.source_key).filter(Line.source_key.in_(keys[offset:offset+500])).all())
        return sorted((row for row in rows if row['key'] not in used), key=lambda row: (row['date'], row['key']))

    @app.route('/admin/pos/cash-accounting', methods=['GET', 'POST'])
    @staff_required
    def pos_cash_accounting():
        manager(); token = csrf()
        today = datetime.now(UK).date()
        start = end = today
        rows, error = [], None
        headers, date_format = dict(DEFAULT_HEADERS), 'iso'
        latest=Batch.query.filter(Batch.status != 'Cancelled').order_by(Batch.id.desc()).first()
        if latest:
            layout=json.loads(latest.layout_json)
            headers.update(layout['headers']);date_format=layout['date_format']
        try:
            values = request.form if request.method == 'POST' else request.args
            start = date.fromisoformat(values.get('start', today.isoformat()))
            end = date.fromisoformat(values.get('end', start.isoformat()))
            if end < start or (end-start).days > 366:
                raise ValueError('Choose a date range of up to 367 days, with the end on or after the start.')
            rows = pending(start, end)
            if request.method == 'POST':
                if request.form.get('action') != 'prepare': abort(400)
                headers = {key: request.form.get('header_'+key, value).strip() for key, value in headers.items()}
                names = [value for value in headers.values() if value]
                if any(not headers[key] for key in ('date','description','amount')) or len({name.casefold() for name in names}) != len(names) or any(len(name)>60 or not name.isprintable() or name[0] in '=+-@' for name in names):
                    raise ValueError('Give date, description and amount unique column names, up to 60 characters. Currency and reference may be left blank.')
                date_format = request.form.get('date_format', date_format)
                if date_format not in DATE_FORMATS: raise ValueError('Choose a supported date format.')
                if not rows: raise ValueError('There are no new cash transactions in this date range. Download an existing batch again if needed.')
                access = app.extensions.get('pos_access')
                batch = Batch(start_day=start, end_day=end, created_by=access.actor() if access else 'Portal administrator', rows_json=json.dumps(rows), layout_json=json.dumps(dict(headers=headers, date_format=date_format)))
                db.session.add(batch); db.session.flush()
                for row in rows: db.session.add(Line(batch_id=batch.id, source_key=row['key']))
                db.session.commit()
                return redirect(url_for('pos_cash_batch', batch_id=batch.id))
        except IntegrityError:
            db.session.rollback();error='These cash transactions were just included in another batch. Refresh to see the latest exports.'
        except (ValueError, OverflowError) as exc:
            error = str(exc) if 'Invalid isoformat' not in str(exc) else 'Choose valid start and end dates.'
        return render_template('pos_cash_accounting.html', csrf=token, start=start, end=end, rows=rows, headers=headers, date_format=date_format, error=error, batches=Batch.query.order_by(Batch.id.desc()).limit(50).all())

    @app.get('/admin/pos/cash-accounting/<int:batch_id>')
    @staff_required
    def pos_cash_batch(batch_id):
        manager();token=csrf()
        return render_template('pos_cash_batch.html', batch=db.get_or_404(Batch,batch_id), csrf=token)

    @app.get('/admin/pos/cash-accounting/<int:batch_id>/download')
    @staff_required
    def pos_cash_batch_download(batch_id):
        manager();batch=db.get_or_404(Batch,batch_id)
        if batch.status == 'Cancelled': abort(409, 'This batch was cancelled. Prepare a new batch instead.')
        layout=json.loads(batch.layout_json);fields=[key for key in DEFAULT_HEADERS if layout['headers'][key]]
        output=StringIO();writer=csv.writer(output)
        writer.writerow([layout['headers'][key] for key in fields])
        for row in batch.rows:
            values=dict(row);values['date']=date.fromisoformat(row['date']).strftime(DATE_FORMATS[layout['date_format']])
            # References are retained; formulas from imported legacy references are neutralised.
            values['reference']=("'" if values['reference'].lstrip().startswith(('=','+','-','@')) else '')+values['reference']
            writer.writerow([values[key] for key in fields])
        return Response(output.getvalue(),mimetype='text/csv',headers={'Content-Disposition':f'attachment; filename="cl-paints-cash-batch-{batch.id}-{batch.start_day}-{batch.end_day}.csv"'})

    @app.post('/admin/pos/cash-accounting/<int:batch_id>/status')
    @staff_required
    def pos_cash_batch_status(batch_id):
        manager();csrf()
        batch=Batch.query.filter_by(id=batch_id).with_for_update().first_or_404()
        if batch.status != 'Prepared': abort(409, 'Only a prepared batch can be changed.')
        if request.form.get('confirm') != 'yes': abort(400, 'Confirm the batch action.')
        action=request.form.get('action')
        if action not in ('imported','cancel'): abort(400)
        update=dict(status='Imported',imported_at=datetime.utcnow()) if action=='imported' else dict(status='Cancelled')
        changed=Batch.query.filter_by(id=batch.id,status='Prepared').update(update,synchronize_session=False)
        if not changed:
            db.session.rollback();abort(409,'This batch was already changed by another manager.')
        if action=='cancel': Line.query.filter_by(batch_id=batch.id).delete(synchronize_session=False)
        db.session.commit();flash('Batch marked imported.' if action=='imported' else 'Batch cancelled; its transactions can be included in a new export.','success')
        return redirect(url_for('pos_cash_batch',batch_id=batch.id))
