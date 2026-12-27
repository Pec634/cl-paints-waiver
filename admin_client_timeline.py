"""A private, read-only timeline of records linked to a client."""
from datetime import datetime, timezone
from math import ceil
from zoneinfo import ZoneInfo
from flask import abort, render_template, request, session, url_for
from client_email_change import waiver_owner_filter
from outgoing_emails import category


def register(app, db, Account, Booking, Message, Enquiry, Invoice, Payment, Order, OrderMessage, admin_required,
             *, Waiver=None, Sale=None, Refund=None, OutgoingEmail=None):
    @app.get('/admin/clients/<int:client_id>/timeline')
    @admin_required
    def admin_client_timeline(client_id):
        account = db.get_or_404(Account, client_id)
        email = account.email.strip().casefold()
        booking_ids = Booking.query.filter(db.func.lower(db.func.trim(Booking.email)) == email).with_entities(Booking.id)
        orders = Order.query.filter(db.func.lower(db.func.trim(Order.email)) == email)
        entries = []
        access = app.extensions.get('pos_access')
        def allowed(endpoint):
            return not session.get('pos_staff_id') or bool(access and access.allowed(endpoint))

        filters = {'all':'All activity','account':'Account','booking':'Bookings','message':'Messages & enquiries',
                   'payment':'Invoices & payments','order':'CL Creates'}
        if Waiver is not None and allowed('admin_waiver_detail'):
            filters['waiver']='Waivers'
        if Waiver is not None and Sale is not None and allowed('pos_sale'):
            filters['till']='Till sales & refunds'
        if OutgoingEmail is not None and allowed('communications_outgoing'):
            filters['email']='Outgoing emails'
        kind = request.args.get('kind','all')
        query = request.args.get('q','').strip()
        if kind not in filters or len(query)>150:
            abort(400)
        def add(at, title, detail, link, group):
            if not at:
                return
            if at.tzinfo is None:
                at=at.replace(tzinfo=timezone.utc)
            entries.append(dict(at=at, local_at=at.astimezone(ZoneInfo('Europe/London')),
                                title=title, detail=detail, link=link, group=group))

        add(account.created_at, 'Account created', account.account_number,
            url_for('admin_client_profile', client_id=account.id),'account')
        for booking in Booking.query.filter(Booking.id.in_(booking_ids)).order_by(Booking.submitted_at.desc()).limit(100):
            add(booking.submitted_at, 'Booking requested', f'{booking.public_reference} · {booking.event_type} · Current status: {booking.status}',
                url_for('admin_booking_activity', booking_id=booking.id),'booking')
        for message in Message.query.filter(Message.booking_id.in_(booking_ids)).order_by(Message.created_at.desc()).limit(100):
            add(message.created_at, 'Client message' if message.sender == 'client' else 'Admin message', message.body,
                url_for('admin_booking_messages', booking_id=message.booking_id),'message')
        for enquiry in Enquiry.query.filter_by(client_id=account.id).order_by(Enquiry.created_at.desc()).limit(100):
            add(enquiry.created_at, 'Enquiry received', enquiry.subject,
                url_for('communications_messages', view='enquiries', q=account.email),'message')
        for invoice in Invoice.query.filter(Invoice.booking_id.in_(booking_ids)).order_by(Invoice.created_at.desc()).limit(100):
            add(invoice.created_at, 'Invoice created', f'{invoice.reference} · £{invoice.amount:.2f}',
                url_for('admin_booking_invoices', booking_id=invoice.booking_id),'payment')
        for payment in Payment.query.filter(Payment.booking_id.in_(booking_ids)).order_by(Payment.recorded_at.desc()).limit(100):
            add(payment.recorded_at, 'Payment ledger entry', f'{payment.kind} · £{payment.amount:.2f} · {payment.method}',
                url_for('admin_payments', booking_id=payment.booking_id),'payment')
        for order in orders.order_by(Order.created_at.desc()).limit(100):
            add(order.created_at, 'CL Creates order placed', f'{order.number} · £{order.total:.2f} · Current status: {order.status}',
                url_for('creates_order', order_id=order.id),'order')
        order_messages = []
        for message in OrderMessage.query.filter(OrderMessage.order_id.in_(orders.with_entities(Order.id))).order_by(OrderMessage.created_at.desc()).limit(100):
            add(message.created_at, 'CL Creates email', f'{message.subject} · {message.result}',
                url_for('creates_order', order_id=message.order_id),'order')
            order_messages.append((message.subject, message.created_at))
        if Waiver is not None:
            owned = Waiver.query.filter(waiver_owner_filter(db, Waiver, account))
            if 'waiver' in filters:
                for waiver in owned.order_by(Waiver.signed_date.desc(),Waiver.id.desc()).limit(100):
                    # Summary only: no signatures, participant health data or full consent.
                    add(waiver.signed_date,'Waiver signed',
                        f'{waiver.public_reference} · {waiver.event_name} · {waiver.current_status}',
                        url_for('admin_waiver_detail',waiver_id=waiver.id),'waiver')
            if 'till' in filters:
                # A trading-event booking ID identifies the organiser, NOT the payer.
                # Only sales linked to this client's own waiver are client activity.
                sales=Sale.query.filter(Sale.waiver_id.in_(owned.with_entities(Waiver.id)),Sale.status!='Ready')
                for sale in sales.order_by(Sale.created_at.desc(),Sale.id.desc()).limit(100):
                    status={'Awaiting verification':'Awaiting confirmation','Cancellation review':'Order cancelled · payment check outstanding'}.get(sale.status,sale.status)
                    add(sale.paid_at if sale.status=='Paid' and sale.paid_at else sale.created_at,'Till sale',
                        f'{sale.reference} · £{sale.amount:.2f} · {sale.method} · {status}',
                        url_for('pos_sale',sale_id=sale.id,review=1),'till')
                if Refund is not None:
                    for refund in Refund.query.filter(Refund.sale_id.in_(sales.with_entities(Sale.id)),Refund.status=='Refunded').order_by(
                            Refund.completed_at.desc(),Refund.id.desc()).limit(100):
                        add(refund.completed_at or refund.created_at,'Till refund',f'REF-{refund.id} · £{refund.amount:.2f} · {refund.method}',
                            url_for('pos_sale',sale_id=refund.sale_id,review=1,_anchor=f'refund-{refund.id}'),'till')
        if 'email' in filters:
            records=OutgoingEmail.query.filter(db.func.lower(db.func.trim(OutgoingEmail.recipient))==email,OutgoingEmail.kind!='security')
            for mail in records.order_by(OutgoingEmail.created_at.desc(),OutgoingEmail.id.desc()).limit(100):
                if category(mail.subject,mail.endpoint)=='security':
                    continue
                # CL Creates message already represents the same recorded email.
                if any(mail.subject==subject and at and abs((mail.created_at-at).total_seconds())<=120 for subject,at in order_messages):
                    continue
                status={'accepted':'Accepted for sending','failed':'Failed / not sent','pending':'Outcome not recorded'}.get(mail.status,mail.status)
                add(mail.created_at,'Outgoing email',f'{mail.subject} · {status}',
                    url_for('communications_outgoing',email_id=mail.id),'email')
        entries.sort(key=lambda item: item['at'],reverse=True)
        counts={key:sum(row['group']==key for row in entries) for key in filters if key!='all'}
        counts['all']=len(entries)
        if kind!='all':
            entries=[row for row in entries if row['group']==kind]
        if query:
            term=query.casefold()
            entries=[row for row in entries if term in f"{row['title']} {row['detail']}".casefold()]
        pages=max(1,ceil(len(entries)/25))
        page=min(pages,max(1,request.args.get('page',1,type=int)))
        response=app.make_response(render_template('admin_client_timeline.html',account=account,
            entries=entries[(page-1)*25:page*25],page=page,pages=pages,filters=filters,counts=counts,kind=kind,q=query,total=len(entries)))
        response.headers['Cache-Control']='private, no-store'
        return response
