"""Generate a printable copy of a booking request."""
from datetime import date
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
from xml.sax.saxutils import escape


BOOKING_CONTACT_LABELS = {
    'contact_email': 'Email',
    'phone': 'Phone',
    'website': 'Website',
    'registered_office': 'Registered office',
}


class BookingTermsText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in ('p', 'li', 'h2', 'h3', 'h4', 'summary'):
            self.parts.append('\n')

    def text(self):
        return '\n'.join(' '.join(line.split()) for line in ''.join(self.parts).splitlines() if line.strip())


def booking_request_sections(booking, schedule, saved, design_files=()):
    sections = []
    sections.append((None, [
        ('Status', booking.status),
        ('Submitted', booking.submitted_at.strftime('%d %b %Y')),
    ]))
    sections.append(('Client details', [
        ('Client type', (booking.client_type or '').capitalize()),
        ('Name', ' '.join(filter(None, (booking.title, booking.first_name, booking.last_name)))),
        ('Business', booking.business_name),
        ('Job title', booking.job_title),
        ('Date of birth', booking.date_of_birth.strftime('%d %b %Y') if booking.date_of_birth else None),
        ('Confirmed aged 18 or over', 'Yes' if booking.is_over_18 else 'No confirmation recorded'),
        ('Email', booking.email),
        ('Phone', booking.phone),
        ('Address', booking.client_address),
    ]))
    events = schedule(booking, saved)
    sections.append(('Event schedule', [
        ('Number of event dates', len(events)),
        ('Same details for all dates', 'Yes' if saved.get('same_details') else 'No'
         if 'same_details' in saved else None),
    ]))
    for day, event in enumerate(events, 1):
        if day == 1:
            event = {
                'expected_attendees': booking.expected_attendees,
                'location_type': booking.location_type,
                'charge_type': booking.charge_type,
                'celebrates_christmas_easter': booking.celebrates_christmas_easter,
                'additional_info': booking.additional_info,
                **event,
            }
        pitch_fee = event.get('pitch_fee_required')
        holidays = event.get('celebrates_christmas_easter')
        share = event.get('revenue_share_percent')
        sections.append((f'Event day {day}', [
            ('Date', event.get('date')),
            ('Time', ' – '.join(time for time in (event.get('start_time'), event.get('finish_time')) if time)),
            ('Venue', event.get('event_address')),
            ('Event type', event.get('event_type')),
            ('Theme', event.get('theme')),
            ('Expected attendees', event.get('expected_attendees')),
            ('Event setting', event.get('publicity_type')),
            ('Painting location', event.get('location_type')),
            ('Who pays for face painting', event.get('charge_type')),
            ('Duration', f"{event['duration_hours']} hours" if event.get('duration_hours') else None),
            ('Pitch fee required', {True: 'Yes', False: 'No', 'yes': 'Yes', 'no': 'No'}.get(pitch_fee)),
            ('Pitch fee payable by CL Paints', f"£{event['pitch_fee_amount']}" if event.get('pitch_fee_amount') is not None else None),
            ('Revenue share to organiser', f'{share}%' if share is not None else None),
            ('Celebrates Christmas and Easter', {True: 'Yes', False: 'No', 'yes': 'Yes', 'no': 'No'}.get(holidays)),
            ('Estimated event cost', f"£{event['estimated_cost']}" if event.get('estimated_cost') is not None else None),
            ('Additional information', event.get('additional_info')),
        ]))
    intake = saved.get('intake_options') or {}
    package = intake.get('package') or {}
    sections.append(('Package and extras', [
        ('Package', package.get('name') or 'Standard hourly pricing'),
        ('Package price per event', f"£{package['price']}" if package.get('price') is not None else None),
        ('Package duration', f"{package['hours']} hours" if package.get('hours') else None),
        *[('Extra', f"{extra['name']} · £{extra['price']}") for extra in intake.get('extras') or []],
        ('Design photo captions', intake.get('design_captions')),
        ('Design uploads', ', '.join(design_files)),
    ]))
    sections.append(('Payment preferences', [
        ('Payment arrangement', booking.payment_preference),
        ('Referral code', booking.promo_code),
        ('Loyalty reward applied', 'Yes' if saved.get('booking_reward') else None),
        ('Giveaway prize applied', 'Yes' if saved.get('giveaway_prize') else None),
        ('Estimated event subtotal', f'£{booking.total_event_cost or 0:,.2f}'),
    ]))
    accepted_at = booking.terms_accepted_at
    accepted = (booking.liability_acknowledged and accepted_at and accepted_at.date() != date.min
                and booking.terms_version and booking.terms_version not in ('pending-client', 'import-unverified'))
    agreement = [
        ('Agreed to terms and conditions', 'Yes' if accepted else 'No acceptance recorded'),
        ('Liability statement acknowledged', 'Yes' if booking.liability_acknowledged else 'No acknowledgement recorded'),
        ('Client signature', booking.signature or None),
    ]
    if accepted:
        agreement.extend([
            ('Accepted on', accepted_at.strftime('%d %b %Y')),
            ('Terms version', booking.terms_version),
        ])
    sections.append(('Terms and conditions', agreement))
    seasonal = saved.get('seasonal_form') or {}
    if seasonal:
        answers = [(label, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
                   for label, value in (seasonal.get('answers') or {}).items()]
        sections.append((seasonal.get('title') or 'Seasonal booking form',
                         answers + [('Seasonal booking information', seasonal.get('terms'))]))
    legal = saved.get('booking_legal') or {}
    if accepted and legal.get('html'):
        parser = BookingTermsText()
        parser.feed(legal['html'])
        sections.append(('Saved terms and liability statement', [('Text', parser.text())]))
    return [(heading, [(label, value) for label, value in pairs if value is not None and value != ''])
            for heading, pairs in sections]


def booking_request_pdf(booking, sections, business):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table

    output = BytesIO()
    styles = getSampleStyleSheet()
    story = []

    def paragraph(value, style='BodyText'):
        story.append(Paragraph(escape(str(value)).replace('\n', '<br/>'), styles[style]))

    logo = Image(str(Path(__file__).with_name('static') / 'cl-paints-logo.jpg'),
                 width=54, height=54, kind='proportional')
    contact = [f'{label}: {business[key]}' for key, label in BOOKING_CONTACT_LABELS.items() if business.get(key)]
    company = '<b>' + escape(business['legal_company_name']) + '</b>'
    header = Paragraph('<br/>'.join([company, *(escape(value) for value in contact)]), styles['BodyText'])
    story.extend([
        Table([[logo, header]], colWidths=[64, 380], hAlign='LEFT',
              style=[('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LEFTPADDING', (0, 0), (-1, -1), 0)]),
        Spacer(1, 10),
    ])
    paragraph(f'Booking request {booking.public_reference}', 'Heading1')
    for heading, details in sections:
        if heading:
            paragraph(heading, 'Heading2')
        for label, value in details:
            paragraph(f'{label}: {value}')

    SimpleDocTemplate(output, pagesize=A4, title='CL Paints booking requests').build(story)
    output.seek(0)
    return output
