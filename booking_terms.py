"""Admin-managed booking terms with safe formatting and saved agreement versions."""
import hashlib
import json
import re
import secrets
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from flask import abort, flash, redirect, render_template, request, session, url_for
from markupsafe import Markup, escape


PREVIOUS_CANCELLATION_CLAUSE = "Where less than 48 hours' notice is provided, CL Paints reserves the right to retain the deposit, subject to the client's applicable statutory rights."


def format_terms(text):
    blocks = []
    for block in text.replace('\r\n', '\n').split('\n\n'):
        block = block.strip()
        if not block:
            continue
        heading = block.startswith('# ')
        tag = 'h3' if heading else 'p'
        content = escape(block[2:] if heading else block).replace('\n', Markup('<br>'))
        blocks.append(Markup(f'<{tag}>') + content + Markup(f'</{tag}>'))
    return Markup('\n').join(blocks)


class DefaultText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.tag = None
        self.content = []

    def handle_starttag(self, tag, attrs):
        if tag in ('h3', 'p'):
            self.tag, self.content = tag, []

    def handle_data(self, data):
        if self.tag:
            self.content.append(data)

    def handle_endtag(self, tag):
        if tag == self.tag:
            self.blocks.append(('# ' if tag == 'h3' else '') + ''.join(self.content).strip())
            self.tag = None


def arrange_rescheduling_terms(text, html=False):
    """Place amendments after duration and update numbering and cross-references."""
    pattern = r'<h3>(\d+)\. ([^<]+)</h3>' if html else r'^# (\d+)\. ([^\n]+)'
    headings = list(re.finditer(pattern, text, re.MULTILINE))
    amendment = next((i for i, heading in enumerate(headings)
                      if heading[2] == 'Booking amendments and rescheduling'), None)
    if amendment is None:
        return text
    sections = [(heading, text[heading.start():headings[i + 1].start() if i + 1 < len(headings) else len(text)])
                for i, heading in enumerate(headings)]
    moved = sections.pop(amendment)
    duration = next((i for i, (heading, _) in enumerate(sections) if heading[2] == 'Booking duration'), None)
    if duration is None:
        # Keep bespoke published terms intact when the standard anchor is absent.
        return text
    sections.insert(duration + 1, moved)
    numbers = {heading[1]: str(i + 1) for i, (heading, _) in enumerate(sections)}
    result = [text[:headings[0].start()]]
    for heading, section in sections:
        old, new = heading[1], numbers[heading[1]]
        prefix = r'(<(?:h3|p)>)' if html else r'(^# |^)'
        section = re.sub(prefix + re.escape(old) + r'\.(?=\d| )',
                         lambda match: match[1] + new + '.', section, flags=re.MULTILINE)
        section = re.sub(r'\bSection (\d+)\b',
                         lambda match: 'Section ' + numbers.get(match[1], match[1]), section)
        result.append(section.rstrip() + '\n\n')
    return ''.join(result).rstrip()


class SavedTermsDisplay(HTMLParser):
    """Render only the wording and inert formatting from a stored agreement.

    Never mark raw database HTML as trusted. Nested details are opened into
    headings so the outer booking disclosure reveals the whole agreement.
    """
    tags = {
        'details': 'section', 'summary': 'h3', 'div': 'div', 'section': 'section',
        'h1': 'h4', 'h2': 'h4', 'h3': 'h4', 'h4': 'h4',
        'p': 'p', 'ul': 'ul', 'ol': 'ol', 'li': 'li',
        'strong': 'strong', 'b': 'strong', 'em': 'em', 'i': 'em',
        'span': 'span', 'a': 'span',
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.stack = []
        self.invalid = False
        self.has_text = False

    def handle_starttag(self, tag, attrs):
        if tag == 'br':
            self.parts.append(Markup('<br>'))
        elif tag in self.tags:
            mapped = self.tags[tag]
            self.parts.append(Markup(f'<{mapped}>'))
            self.stack.append((tag, mapped))
        else:
            # An unexpected/active element is not a verifiable original.
            self.invalid = True

    def handle_endtag(self, tag):
        if tag == 'br':
            return
        if self.stack and self.stack[-1][0] == tag:
            _, mapped = self.stack.pop()
            self.parts.append(Markup(f'</{mapped}>'))
        else:
            self.invalid = True

    def handle_data(self, data):
        self.has_text |= bool(data.strip())
        self.parts.append(escape(data))

    def formatted(self):
        return None if self.invalid or self.stack or not self.has_text else Markup('').join(self.parts)


def accepted_booking_terms(booking):
    """Read the terms captured at acceptance, not the currently published policy."""
    accepted_at = booking.terms_accepted_at
    version = booking.terms_version
    result = dict(status='unconfirmed', accepted_at=None, version=None, html=None)
    if (not booking.liability_acknowledged or not booking.signature or not accepted_at
            or accepted_at == datetime.min or not version or version in ('pending-client', 'import-unverified')):
        return result
    result.update(status='unavailable', accepted_at=accepted_at, version=version)
    try:
        data = json.loads(booking.event_schedule or '{}')
    except (TypeError, ValueError):
        return result
    if not isinstance(data, dict):
        return result
    snapshot = data.get('booking_legal')
    html = None
    if isinstance(snapshot, dict) and snapshot.get('version') == version:
        html = snapshot.get('html')
    elif isinstance(data.get('on_behalf'), dict):
        # The original on-behalf workflow also stored the signed wording
        # and its digest before booking_legal was introduced.
        agreement = data['on_behalf']
        saved = agreement.get('terms_snapshot')
        if (not agreement.get('pending') and isinstance(saved, str)
                and hashlib.sha256(saved.encode()).hexdigest() == agreement.get('terms_hash')):
            html = saved
    if not isinstance(html, str) or not html.strip():
        return result
    formatter = SavedTermsDisplay()
    try:
        formatter.feed(html)
        formatter.close()
        formatted = formatter.formatted()
    except (ValueError, TypeError):
        return result
    if formatted is not None:
        result.update(status='available', html=formatted)
    return result


def register(app, db, Setting, admin_required):
    default_html = (Path(app.root_path) / 'templates/_booking_terms_default.html').read_text(encoding='utf-8')
    amendment_html = (Path(app.root_path) / 'templates/_booking_rescheduling_terms.html').read_text(encoding='utf-8')
    amendment_parser = DefaultText()
    amendment_parser.feed(amendment_html)
    amendment_text = '\n\n'.join(amendment_parser.blocks)
    default_html += '\n' + amendment_html
    default_html = arrange_rescheduling_terms(default_html, html=True)
    parser = DefaultText()
    parser.feed(default_html)
    default_text = '\n\n'.join(parser.blocks)
    cancellation_clause = next(block.split(' ', 1)[1] for block in parser.blocks
                               if block.startswith('9.3 '))

    def current():
        row = db.session.get(Setting, 'booking_terms')
        data = json.loads(row.value) if row else dict(text=default_text, updated_at=None)
        data['text'] = data['text'].replace(PREVIOUS_CANCELLATION_CLAUSE, cancellation_clause)
        if row and not re.search(r'^# \d+\. Booking amendments and rescheduling\s*$', data['text'], re.MULTILINE):
            data['text'] = data['text'].rstrip() + '\n\n' + amendment_text
        data['text'] = arrange_rescheduling_terms(data['text'])
        return data

    def version():
        return 'bt-' + hashlib.sha256(current()['text'].encode()).hexdigest()[:20]

    def terms_html():
        row = db.session.get(Setting, 'booking_terms')
        return format_terms(current()['text']) if row else Markup(default_html)

    def snapshot():
        return dict(version=version(), html=str(app.jinja_env.get_template('_booking_legal_text.html').render()))

    app.jinja_env.globals.update(booking_terms_html=terms_html, booking_terms_version=version,
                                 accepted_booking_terms=accepted_booking_terms)
    app.extensions['booking_terms_snapshot'] = snapshot

    @app.route('/admin/booking-terms', methods=['GET', 'POST'])
    @admin_required
    def admin_booking_terms():
        token = session.setdefault('booking_terms_csrf', secrets.token_urlsafe(32))
        data = current()
        text, error = data['text'], None
        if request.method == 'POST':
            if not secrets.compare_digest(token, request.form.get('csrf_token', '')):
                abort(400)
            text = request.form.get('terms', '').replace('\r\n', '\n').strip()
            if not text or len(text) > 50000:
                error = 'Enter booking terms between 1 and 50,000 characters.'
            elif any(ord(char) < 32 and char not in '\n\t' for char in text):
                error = 'Remove unsupported characters from the terms.'
            elif request.form.get('action') == 'publish':
                if request.form.get('version') != version():
                    error = 'The terms were updated in another window. Reload this page and review the latest wording before publishing.'
                else:
                    db.session.merge(Setting(key='booking_terms', value=json.dumps(dict(text=text, updated_at=datetime.utcnow().isoformat()))))
                    db.session.commit()
                    flash('Booking terms published. The booking form now shows your updated wording.', 'success')
                    return redirect(url_for('admin_booking_terms'))
            elif request.form.get('action') != 'preview':
                abort(400)
        return render_template('admin_booking_terms.html', text=text, preview=format_terms(text),
                               version=version(), updated_at=data['updated_at'], csrf=token, error=error)
