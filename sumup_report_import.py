"""Preview and import individual SumUp transactions into the reporting ledger."""
import csv
import hashlib
import io
import re
import secrets
from datetime import date, datetime
from decimal import Decimal

from flask import abort, flash, make_response, redirect, render_template, request, session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy.exc import IntegrityError


HEADERS = {
    'date': ('date', 'transaction date', 'date time', 'transaction date time', 'timestamp', 'payment date'),
    'amount': ('amount', 'amount gbp', 'total amount', 'total amount gbp', 'total', 'gross amount'),
    'reference': ('transaction code', 'transaction id', 'transaction reference', 'reference', 'bill number', 'receipt number'),
    'description': ('description', 'reason', 'details', 'transaction description', 'note'),
    'type': ('transaction type', 'type', 'direction'),
    'currency': ('currency',),
    'status': ('transaction status', 'status'),
    'method': ('payment method', 'payment type', 'method'),
}
TYPES = {
    'payment': 'payment', 'sale': 'payment', 'income': 'payment', 'card payment': 'payment',
    'refund': 'refund', 'expense': 'expense', 'expenditure': 'expense', 'fee': 'expense',
    'transaction fee': 'expense',
}
MODES = {'mixed': 'Income and expenditure', 'income': 'Income and refunds', 'expense': 'Expenditure'}


def normalize(value):
    return ' '.join(re.findall(r'[a-z0-9]+', value.casefold()))


def transaction_day(value, zone):
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        for pattern in ('%d/%m/%Y', '%d/%m/%Y %H:%M', '%d/%m/%Y %H:%M:%S'):
            try:
                return datetime.strptime(value, pattern).date()
            except ValueError:
                continue
        raise ValueError('Use a date such as 2025-04-06 or 06/04/2025.') from None
    return parsed.astimezone(zone).date() if parsed.tzinfo else parsed.date()


def read_transactions(upload, mode, today, zone, normalize_method):
    raw = upload.read(1024 * 1024 + 1) if upload else b''
    if not raw or len(raw) > 1024 * 1024:
        raise ValueError('Choose a CSV file up to 1 MB.')
    try:
        text = raw.decode('utf-8-sig')
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=',;\t')
        reader = csv.DictReader(io.StringIO(text), dialect=dialect, strict=True)
        names = {normalize(field): field for field in reader.fieldnames or []}
        if len(names) != len(reader.fieldnames or []):
            raise ValueError('Use a different heading for each CSV column.')
        columns = {key: next((names[label] for label in aliases if label in names), None)
                   for key, aliases in HEADERS.items()}
        required = ('date', 'amount', 'reference', 'type') if mode == 'mixed' else ('date', 'amount', 'reference')
        if not all(columns[field] for field in required):
            raise ValueError('The CSV needs Date, Amount and a unique Reference for each row. Mixed reports also need Type.')
        rows, skipped = [], []
        for index, row in enumerate(reader, 1):
            if index > 500:
                raise ValueError('Upload up to 500 transactions at a time.')
            def value(field):
                return (row.get(columns[field]) or '').strip()
            line = reader.line_num
            try:
                if None in row or not all(row.get(columns[field]) is not None for field in required):
                    raise ValueError('Row does not match the CSV headings.')
                currency = value('currency').upper()
                if currency and currency != 'GBP':
                    raise ValueError('Only GBP transactions can be imported.')
                status = normalize(value('status'))
                if status and status not in ('paid', 'completed', 'successful', 'success', 'succeeded', 'settled', 'approved', 'refunded'):
                    raise ValueError('Transaction is not marked as completed.')
                day = transaction_day(value('date'), zone)
                if day.year < 1900 or day > today:
                    raise ValueError('Use a past or current transaction date from 1900 onward.')
                amount_text = value('amount').removeprefix('£').strip()
                if not re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?', amount_text):
                    raise ValueError('Enter an amount with up to two decimal places.')
                amount = Decimal(amount_text.replace(',', ''))
                if not 0 < abs(amount) <= Decimal('9999999999.99'):
                    raise ValueError('Amount must be non-zero and in range.')
                raw_type = normalize(value('type'))
                kind = TYPES.get(raw_type)
                if not raw_type and mode != 'mixed':
                    kind = 'expense' if mode == 'expense' else 'refund' if amount < 0 else 'payment'
                elif mode == 'expense' and raw_type in ('payment', 'card payment'):
                    kind = 'expense'
                if status == 'refunded' and kind != 'refund':
                    raise ValueError('Use the individual sale and refund rows for a refunded transaction.')
                if (not kind or (mode == 'income' and kind == 'expense')
                        or (mode == 'expense' and kind != 'expense') or (kind == 'payment' and amount < 0)):
                    raise ValueError('Transaction type does not match this import. Use income, refund or expense rows.')
                reference = value('reference')
                description = value('description') or f'SumUp {kind}'
                if not 1 <= len(reference) <= 120 or len(description) > 300:
                    raise ValueError('A unique reference and a description of up to 300 characters are required.')
                rows.append(dict(line=line, paid_date=day.isoformat(), amount=f'{abs(amount):.2f}', kind=kind,
                    reference=reference, description=description, method=normalize_method(value('method'))))
            except ValueError as exc:
                skipped.append((line, str(exc)))
        return rows, skipped
    except (UnicodeDecodeError, csv.Error, IndexError):
        raise ValueError('Choose a UTF-8 CSV with one row per transaction.') from None


def import_token(row):
    identity = f"sumup-report:{row['kind']}:{row['reference'].casefold()}"
    return hashlib.sha256(identity.encode()).hexdigest()


def register(app, db, Receipt, existing_rows, zone, normalize_method, admin_required):
    def review(rows):
        if not rows:
            return [], []
        dates = [date.fromisoformat(row['paid_date']) for row in rows]
        tokens = {import_token(row) for row in rows}
        used = {token for (token,) in db.session.query(Receipt.token).filter(Receipt.token.in_(tokens))}
        refs, amounts = set(), set()
        for record in existing_rows(min(dates), max(dates)):
            reference = record['reference'].casefold()
            refs.add((record['kind'], reference))
            if record['description'].startswith('SumUp transaction '):
                refs.add((record['kind'], record['description'].removeprefix('SumUp transaction ').casefold()))
            if record['source'] != 'sumup' and record['date']:
                amounts.add((record['kind'], record['date'].isoformat(), record['amount']))
        ready, skipped = [], []
        for row in rows:
            token = import_token(row)
            if token in used or (row['kind'], row['reference'].casefold()) in refs:
                skipped.append((row['line'], 'Duplicate reference.'))
            elif (row['kind'], row['paid_date'], Decimal(row['amount'])) in amounts:
                skipped.append((row['line'], 'Possible duplicate: the portal has a transaction of the same type, date and amount.'))
            else:
                ready.append(row)
            used.add(token)
        return ready, skipped

    @app.route('/admin/income/import-sumup', methods=['GET', 'POST'])
    @admin_required
    def admin_income_import_sumup():
        csrf = session.setdefault('client_csrf', secrets.token_urlsafe(32))
        signer = URLSafeTimedSerializer(app.secret_key, salt='sumup-report:' + csrf)
        ready, skipped, error, preview = [], [], '', ''
        if request.method == 'POST':
            if not secrets.compare_digest(csrf.encode(), request.form.get('csrf_token', '').encode()):
                abort(400)
            action = request.form.get('action')
            if action == 'preview':
                mode = request.form.get('mode')
                if mode not in MODES:
                    abort(400)
                try:
                    rows, skipped = read_transactions(request.files.get('report'), mode, datetime.now(zone).date(), zone, normalize_method)
                except ValueError as exc:
                    error = str(exc)
                else:
                    ready, duplicates = review(rows)
                    skipped.extend(duplicates)
                    preview = signer.dumps(ready) if ready else ''
                    if not ready and not skipped:
                        error = 'The file has no transaction rows.'
            elif action == 'confirm':
                try:
                    rows = signer.loads(request.form.get('preview', ''), max_age=900)
                except BadData:
                    abort(400, 'The preview expired or changed. Upload the CSV again.')
                ready, skipped = review(rows)
                db.session.add_all(Receipt(token=import_token(row), source='sumup', kind=row['kind'],
                    paid_date=date.fromisoformat(row['paid_date']), amount=Decimal(row['amount']), method=row['method'],
                    reference=row['reference'], description=row['description'],
                    recorded_by=app.config.get('ADMIN_EMAIL') or 'CL Paints admin') for row in ready)
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    abort(409, 'Records changed during import. Preview the CSV again.')
                flash(f'Imported {len(ready)} SumUp transactions. Skipped {len(skipped)} duplicates or possible matches during confirmation.', 'success')
                return redirect(url_for('admin_income', tax_year='all', source='sumup'))
            else:
                abort(400)
        response = make_response(render_template('admin_income_import_sumup.html', csrf=csrf, modes=MODES,
            preview=preview, ready=ready, skipped=sorted(skipped), error=error), 400 if error else 200)
        response.cache_control.no_store = True
        return response
