"""Historical waiver records submitted through the staged importer."""

import hashlib
import json
import re
from datetime import datetime


FIELDS = [
    ('source_reference', 'Original waiver reference', False),
    ('signed_date', 'Original signing date', False),
    ('expiry_date', 'Original expiry date', False),
    ('responsible_name', 'Responsible adult full name', False),
    ('responsible_first_name', 'Responsible adult first name', False),
    ('responsible_last_name', 'Responsible adult surname', False),
    ('responsible_email', 'Responsible adult email', False),
    ('event_name', 'Event name', False),
    ('event_date', 'Event date', False),
    ('participants', 'Participants', False),
    ('signature', 'Original signature (as exported)', False),
    ('declarations', 'Original declarations (as exported)', False),
    ('marketing_consent', 'Original marketing consent (as exported)', False),
]

ALIASES = {
    'source_reference': ('waiver_reference', 'waiver_id', 'entry_number', 'entry_id', 'reference'),
    'signed_date': ('signing_date', 'date_signed'),
    'expiry_date': ('valid_until', 'expiration_date'),
    'responsible_name': ('responsible_adult_name', 'responsible_person_name', 'full_name'),
    'responsible_first_name': ('responsible_name_first', 'responsible_adult_first_name', 'first_name'),
    'responsible_last_name': ('responsible_name_last', 'responsible_adult_last_name', 'last_name', 'surname'),
    'responsible_email': ('responsible_adult_email', 'email', 'email_address'),
    'event_name': ('event',),
    'participants': ('participant_names', 'participants_covered', 'people_covered'),
    'signature': ('signature_text',),
    'declarations': ('acknowledgements', 'declaration'),
    'marketing_consent': ('marketing_opt_in',),
}


def define_model(db):
    class LegacyWaiver(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        import_key = db.Column(db.String(64), nullable=False, unique=True)
        batch_id = db.Column(db.String(64), db.ForeignKey('record_import_batch.id'), nullable=False)
        filename = db.Column(db.String(255), nullable=False)
        row_number = db.Column(db.Integer, nullable=False)
        imported_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
        values = db.Column(db.JSON, nullable=False)
        source_data = db.Column(db.JSON, nullable=False)
        search_text = db.Column(db.Text, nullable=False)

    return LegacyWaiver


def column_name(value):
    return re.sub(r'[^a-z0-9]', '', value.casefold())


def suggested_mapping(headers):
    positions = {column_name(header): index for index, header in enumerate(headers)}
    used = set()
    mapping = {}
    for key, label, _ in FIELDS:
        for name in (key, label, *ALIASES.get(key, ())):
            index = positions.get(column_name(name))
            if index is not None and index not in used:
                used.add(index)
                mapping[key] = index
                break
    return mapping


def import_key(values, source_data):
    reference = values['source_reference']
    identity = ['reference', reference.casefold()] if reference else [
        'row', sorted((header, value) for header, value in source_data.items())
    ]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def preview_rows(model, payload, mapping, selected):
    rows = []
    numbers = payload.get('row_numbers', [])
    for index, cells in enumerate(payload['rows']):
        if selected is not None and index not in selected:
            continue
        values = {key: cells[mapping[key]] if key in mapping else '' for key, _, _ in FIELDS}
        source_data = {header: cell for header, cell in zip(payload['headers'], cells) if cell}
        error = '' if any(values.values()) else 'Match a column with recorded waiver information for this row.'
        rows.append(dict(index=index, number=numbers[index] if numbers else index + 2,
                         values=values, source_data=source_data, error=error,
                         key=import_key(values, source_data) if not error else '', duplicate=False))

    keys = {row['key'] for row in rows if not row['error']}
    existing = dict(model.query.with_entities(model.import_key, model.source_data)
                    .filter(model.import_key.in_(keys)).all())
    seen = {}
    for row in rows:
        if row['error']:
            continue
        key = row['key']
        if key in existing:
            if existing[key] == row['source_data']:
                row['duplicate'] = True
            else:
                row['error'] = 'This reference is already imported with different details. Check the source reference.'
        elif key in seen:
            if seen[key] == row['source_data']:
                row['duplicate'] = True
            else:
                row['error'] = 'This reference appears in another row with different details. Use one row per waiver.'
        else:
            seen[key] = row['source_data']
    return rows


def make_record(model, batch, row):
    values = row['values']
    search_fields = [
        values['source_reference'],
        values['responsible_name'],
        ' '.join(part for part in (values['responsible_first_name'], values['responsible_last_name']) if part),
        values['responsible_email'], values['event_name'], values['participants'],
    ]
    return model(import_key=row['key'], batch_id=batch.id, filename=batch.filename,
                 row_number=row['number'], values=values, source_data=row['source_data'],
                 search_text='\n'.join(search_fields).casefold())
