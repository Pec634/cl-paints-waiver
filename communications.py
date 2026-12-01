"""One admin workspace for messages, notification history and configuration."""
import secrets
from flask import abort, render_template, request, session
from sqlalchemy import or_
from outgoing_emails import filter_email_dates


EMAIL_HISTORY_SOURCES = {
    'notifications': 'All client notifications',
    'giveaway': 'Giveaway results',
    'reward': 'Other rewards',
    'booking': 'Bookings & reminders',
    'enquiry': 'Enquiries & replies',
    'campaigns': 'Marketing campaigns',
}
EMAIL_HISTORY_STATES = {
    'all': 'All records',
    'accepted': 'Accepted for sending',
    'failed': 'Not sent / failed',
    'pending': 'Pending',
    'sending': 'Sending',
    'skipped': 'Skipped',
}

def register(app,db,Booking,Message,Notice,marketing,settings,admin_required,Enquiry,Account,Workflow):
    _,Campaign,Delivery=marketing
    def private(template,**values):
        response=app.make_response(render_template(template,**values))
        response.headers['Cache-Control']='private, no-store'
        return response
    @app.route('/admin/communications/templates',methods=['GET','POST'])
    @admin_required
    def communications_templates():
        return app.view_functions['admin_settings']()
    @app.get('/admin/communications/messages')
    @admin_required
    def communications_messages():
        mode=request.args.get('view','inbox')
        if mode not in ('inbox','sent','unread','all','enquiries'): abort(400)
        term=request.args.get('q','').strip()
        if len(term)>100: abort(400)
        query=db.session.query(Message,Booking).join(Booking,Message.booking_id==Booking.id)
        if mode in ('inbox','unread'): query=query.filter(Message.sender=='client')
        elif mode=='sent': query=query.filter(Message.sender=='admin')
        if mode=='unread': query=query.filter(Message.read_at.is_(None))
        if term:
            match='%'+term.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
            query=query.filter(or_(*[column.ilike(match,escape='\\') for column in
                (Booking.email,Booking.first_name+' '+Booking.last_name,Booking.event_type,Message.body)]))
        if mode=='enquiries':
            query=db.session.query(Enquiry,Account,Workflow).join(Account,Enquiry.client_id==Account.id).outerjoin(Workflow,Workflow.enquiry_id==Enquiry.id)
            if term: query=query.filter(or_(Account.email.ilike(match,escape='\\'),Enquiry.subject.ilike(match,escape='\\'),Enquiry.message.ilike(match,escape='\\')))
            query=query.order_by(Enquiry.created_at.desc(),Enquiry.id.desc())
        else: query=query.order_by(Message.created_at.desc(),Message.id.desc())
        pagination=query.paginate(page=max(1,request.args.get('page',1,type=int)),per_page=25,error_out=False)
        return private('admin_communications_messages.html',pagination=pagination,mode=mode,query=term,
                       client_csrf=session.setdefault('client_csrf',secrets.token_urlsafe(32)))
    @app.get('/admin/communications/history')
    @admin_required
    def communications_history():
        source = request.args.get('source', 'notifications')
        state = request.args.get('state', 'all')
        term = request.args.get('q', '').strip()
        recipient = request.args.get('recipient', '').strip()
        start = request.args.get('from', '')
        end = request.args.get('to', '')
        if source not in EMAIL_HISTORY_SOURCES or state not in EMAIL_HISTORY_STATES or len(term) > 100 or len(recipient) > 320:
            abort(400)
        if source == 'campaigns':
            records = db.session.query(Delivery, Campaign).join(Campaign, Delivery.campaign_id == Campaign.id)
            email = Delivery.email
            search_fields = (email, Campaign.subject, Campaign.body)
            timestamp = db.func.coalesce(Delivery.attempted_at, Campaign.started_at, Campaign.created_at)
            if state != 'all':
                records = records.filter(Delivery.status == state)
            records = records.order_by(Delivery.id.desc())
        else:
            records = Notice.query
            email = Notice.email
            search_fields = (email, Notice.reference, Notice.details)
            timestamp = Notice.created_at
            draw_reference = Notice.reference.startswith('Giveaway-') & ~Notice.reference.startswith('Giveaway-import-')
            if source == 'giveaway':
                records = records.filter(Notice.kind == 'reward', draw_reference)
            elif source == 'reward':
                records = records.filter(Notice.kind == 'reward', ~draw_reference)
            elif source == 'booking':
                records = records.filter(Notice.kind.in_(('booking', 'reminder')))
            elif source == 'enquiry':
                records = records.filter(Notice.kind.in_(('enquiry', 'portal_enquiry', 'website_enquiry')))
            if state in ('accepted', 'failed'):
                records = records.filter_by(email_sent=(state == 'accepted'))
            elif state != 'all':
                records = records.filter(db.false())
            records = records.order_by(Notice.created_at.desc(), Notice.id.desc())
        if recipient:
            records = records.filter(email.icontains(recipient, autoescape=True))
        if term:
            records = records.filter(or_(*(field.icontains(term, autoescape=True) for field in search_fields)))
        records = filter_email_dates(records, timestamp, start, end)
        pagination = records.paginate(
            page=max(1, request.args.get('page', 1, type=int)), per_page=25, error_out=False)
        filters = {'source': source, 'state': state, 'q': term, 'recipient': recipient, 'from': start, 'to': end}
        template = ('_email_history_results.html' if request.headers.get('X-Email-History-Results') == '1'
                    else 'admin_communications_history.html')
        return private(template, pagination=pagination, filters=filters, sources=EMAIL_HISTORY_SOURCES,
                       states=EMAIL_HISTORY_STATES, campaign_states=('pending', 'sending', 'skipped'))
    @app.get('/admin/communications/configuration')
    @admin_required
    def communications_configuration():
        session.setdefault('settings_csrf',secrets.token_urlsafe(32))
        session.setdefault('client_csrf',secrets.token_urlsafe(32))
        return private('admin_communications_configuration.html',is_admin=True,settings=settings(),
            csrf_token=session['settings_csrf'],client_csrf=session['client_csrf'])
