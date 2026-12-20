"""Editable receipt wording around an immutable point-of-sale summary."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import re
import secrets
from types import SimpleNamespace

from flask import abort, flash, redirect, render_template, request, session, url_for

SETTING = 'pos_receipt_template'
DEFAULTS = dict(subject='CL Paints receipt', heading='Your receipt', intro='',
                footer='Thank you for visiting CL Paints.', accent='#a71659')


def validate(values):
    fields = {}
    for field, label, limit, required in (
        ('subject', 'Subject', 140, True), ('heading', 'Heading', 100, True),
        ('intro', 'Opening message', 600, False), ('footer', 'Closing message', 600, False),
    ):
        value = values.get(field, DEFAULTS[field])
        if not isinstance(value, str):
            raise ValueError(f'{label} must be text.')
        if field in ('subject', 'heading') and len(value.splitlines()) > 1:
            raise ValueError(f'{label} must be on one line.')
        value = value.replace('\r\n', '\n').replace('\r', '\n').strip()
        if len(value) > limit or (required and not value) or re.search(r'[\x00-\x08\x0b-\x1f\x7f]', value):
            raise ValueError(f'Enter a valid {label.lower()} of up to {limit} characters.')
        fields[field] = value
    accent = values.get('accent', DEFAULTS['accent'])
    if not isinstance(accent, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', accent):
        raise ValueError('Choose a valid accent colour.')
    fields['accent'] = accent
    return fields


def render_receipt(app, sale, items, wording=None):
    if wording is None:
        wording = app.extensions.get('pos_receipt_wording', lambda: DEFAULTS)()
    subject = f"{wording['subject']} — Sale #{sale.id}"
    time = app.jinja_env.filters['pos_timestamp'](sale.paid_at)
    lines = [subject]
    if wording['heading'] != DEFAULTS['heading']:
        lines.append(wording['heading'])
    if wording['intro']:
        lines.extend(['', wording['intro'], ''])
    lines.extend([f'Reference: {sale.reference}', f'Paid: {time}', f'Payment: {sale.method}', ''])
    lines.extend(f"{item['quantity']} x {item['name']} @ £{item['price']}" for item in items)
    lines.append(f'\nTotal paid: £{sale.amount:.2f}')
    if sale.cash_tender is not None:
        lines.extend([f'Cash received: £{sale.cash_tender:.2f}', f'Change: £{sale.change_due:.2f}'])
    if wording['footer']:
        lines.extend(['', wording['footer']])
    lines.extend(['', 'Questions about your receipt? Contact info@clpaints.com with the sale reference.'])
    html = app.jinja_env.get_template('pos_receipt_email.html').render(sale=sale, items=items, wording=wording)
    return subject, '\n'.join(lines), html


def register(app, db, Setting, admin_required):
    def saved():
        row = db.session.get(Setting, SETTING)
        if row:
            try:
                fields = json.loads(row.value)
                if isinstance(fields, dict):
                    return validate(fields)
            except ValueError:
                pass  # Preserve delivery with the original template if stored settings are invalid.
        return DEFAULTS.copy()

    app.extensions['pos_receipt_wording'] = saved

    @app.route('/admin/communications/templates/till-receipt', methods=['GET', 'POST'])
    @admin_required
    def pos_receipt_template():
        token = session.setdefault('settings_csrf', secrets.token_urlsafe(32))
        wording = saved()
        draft = wording
        error = None
        if request.method == 'POST':
            if not secrets.compare_digest(token, request.form.get('csrf_token', '')):
                abort(400)
            action = request.form.get('action')
            if action not in ('preview', 'save'):
                abort(400)
            draft = {key: request.form.get(key, '') for key in DEFAULTS}
            try:
                wording = validate(draft)
            except ValueError as exc:
                error = str(exc)
            if not error and action == 'save':
                row = db.session.get(Setting, SETTING)
                if row is None:
                    row = Setting(key=SETTING)
                    db.session.add(row)
                row.value = json.dumps(wording)
                db.session.commit()
                flash('Till receipt template saved.', 'success')
                return redirect(url_for('pos_receipt_template'))
        sample = SimpleNamespace(id=101, reference='SAMPLE-POS-101', method='Cash',
            paid_at=datetime(2026, 6, 12, 13, 0, tzinfo=timezone.utc), amount=Decimal('7.50'),
            cash_tender=Decimal('10.00'), change_due=Decimal('2.50'))
        subject, _, html = render_receipt(app, sample, [dict(quantity=1, name='Face paint', price='7.50')], wording)
        response = app.make_response((render_template('admin_pos_receipt_template.html',
            receipt=draft, sample_subject=subject, sample_html=html, csrf_token=token, error=error,
            preview_only=request.method == 'POST' and not error), 400 if error else 200))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
