"""Owner-maintained review dates for business documents; no files or guessed dates."""
from datetime import date, timedelta
from hashlib import sha256
import json
import secrets
from uuid import uuid4

from flask import abort, flash, redirect, render_template, request, session, url_for
from sqlalchemy.exc import IntegrityError
from waiver_eligibility import uk_today

KEY='document_review_dates'

def register(app,db,Setting,admin_required):
    def snapshot():
        row=db.session.get(Setting,KEY)
        raw=row.value if row else '[]'
        try:
            records=json.loads(raw)
            if not isinstance(records,list): raise ValueError()
            items=[dict(id=str(record['id']), title=str(record['title']), due=date.fromisoformat(record['due'])) for record in records]
        except (ValueError,TypeError,KeyError):
            return dict(items=[],version=None,error=True)
        today=uk_today()
        items.sort(key=lambda item:(item['due'],item['title'].casefold()))
        for item in items:
            item['status']='Overdue' if item['due']<today else 'Due soon' if item['due']<=today+timedelta(days=30) else 'Scheduled'
        return dict(items=items,version=sha256(raw.encode()).hexdigest(),error=False)

    app.extensions['document_review_snapshot']=snapshot

    @app.get('/admin/safety/document-reviews')
    @admin_required
    def admin_document_review_page():
        if session.get('pos_staff_id') or not session.get('admin_authenticated'):
            abort(403)
        return render_template('admin_document_reviews.html', document_reviews=snapshot(), review_csrf=session.setdefault('client_csrf', secrets.token_urlsafe(32)))

    @app.post('/admin/dashboard/document-reviews')
    @admin_required
    def admin_document_reviews():
        if session.get('pos_staff_id') or not session.get('admin_authenticated'):
            abort(403)
        token=session.get('client_csrf')
        if not token or not secrets.compare_digest(token,request.form.get('csrf_token','')):
            abort(400)
        row=Setting.query.filter_by(key=KEY).with_for_update().first()
        data=snapshot()
        if data['error'] or request.form.get('version')!=data['version']:
            flash('The document review list changed or could not be read. Reload it before editing.','error')
            return redirect(url_for('admin_document_review_page'))
        records=[dict(id=item['id'],title=item['title'],due=item['due'].isoformat()) for item in data['items']]
        identity=request.form.get('id','')
        action=request.form.get('action')
        current=next((record for record in records if record['id']==identity),None)
        if action=='remove':
            if not current: abort(404)
            records.remove(current)
        elif action=='save':
            title=request.form.get('title','').strip()
            try: due=date.fromisoformat(request.form.get('due',''))
            except ValueError: due=None
            if not title or len(title)>120 or not due or not 2000<=due.year<=2100:
                flash('Enter a document name and a valid review or expiry date.','error')
                return redirect(url_for('admin_document_review_page'))
            if identity and not current: abort(404)
            if current:
                current.update(title=title,due=due.isoformat())
            elif len(records)<100:
                records.append(dict(id=uuid4().hex,title=title,due=due.isoformat()))
            else:
                flash('The document review list supports up to 100 entries.','error')
                return redirect(url_for('admin_document_review_page'))
        else: abort(400)
        try:
            if row is None:
                row=Setting(key=KEY,value='[]')
                db.session.add(row)
            row.value=json.dumps(records,ensure_ascii=False)
            db.session.commit()
            flash('Document review dates updated.','success')
        except IntegrityError:
            db.session.rollback()
            flash('The list changed. Reload and try again.','error')
        return redirect(url_for('admin_document_review_page'))
