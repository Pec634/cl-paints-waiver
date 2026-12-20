"""Map committed CL Paints records to non-sensitive email workflow events."""
from dataclasses import dataclass
from datetime import timezone
from email_validator import validate_email, EmailNotValidError
from sqlalchemy import inspect

from email_delivery_queue import now
from workflow_rule_policy import UK


@dataclass(frozen=True)
class Source:
    event: str
    source_id: int
    record_id: int


@dataclass(frozen=True)
class Recipient:
    name: str
    email: str
    reference: str
    facts: frozenset
    cancelled: bool = False


INSERT = {
    'WebsiteEnquiry': ('website', 'id'),
    'ClientEnquiry': ('portal', 'id'),
    'ClientAccount': ('account-created','id'),
    'BookingFollowUp': ('completed','booking_id'),
    'BookingInvoice': ('invoice','booking_id'),
    'BookingMessage': ('booking-message','booking_id'),
    'PaymentEntry': ('booking-payment','booking_id'),
    'Waiver': ('waiver','id'),
    'NativeSubmission': ('form','id'),
    'GiveawayVoucher': ('voucher','form_id'),
    'LoyaltyVisit': ('loyalty','id'),
    'BookingRewardHistory': ('reward','id'),
    'CreatesOrder': ('order','id'),
}
CHANGE = {
    'Booking': ('status', 'id', {'Accepted':'confirmed','Cancelled':'cancelled','Awaiting Payment':'deposit'}),
    'BookingDateProposal': ('status','booking_id', {'Pending':'date-proposed','Accepted':'date-accepted','Declined':'date-declined'}),
    'PosSale': ('status','id', {'Paid':'sale'}),
    'PosRefund': ('status','sale_id', {'Refunded':'sale-refund'}),
    'CreatesOrder': ('status','id', {'Paid':'order-paid','Shipped':'order-shipped','Ready for collection':'order-collection'}),
}


def event_specs(record, is_new):
    """Run before flush so that SQLAlchemy attribute histories are still available."""
    kind = type(record).__name__
    if is_new and kind in INSERT:
        emit, parent = INSERT[kind]
        if not (kind=='BookingMessage' and record.sender!='client' or kind=='PaymentEntry' and record.kind!='payment'
                or kind=='BookingRewardHistory' and not record.applied_at):
            yield emit,parent
            if kind=='NativeSubmission' and record.giveaway_key:
                yield 'giveaway-entry','id'
    if kind in CHANGE:
        field,parent,values = CHANGE[kind]
        entered = getattr(record,field)
        if kind=='BookingDateProposal' and is_new and entered is None:
            entered = 'Pending'
        if entered in values and (is_new or inspect(record).attrs[field].history.has_changes()):
            # Imports of historical bookings must not generate confirmations.
            if not (is_new and kind=='Booking'):
                yield values[entered],parent


class Resolver:
    def __init__(self, db, app, registry):
        self.db,self.app,self.models = db,app,registry

    def get(self, model, identity):
        return self.db.session.get(self.models[model],identity) if identity is not None else None

    def propose(self, event, identity, parent):
        if not identity or not parent:
            return None
        return Source(event,int(identity),int(parent))

    def resolve(self, event, identity, parent):
        facts={'recordCurrent'}
        cancelled=False
        if event=='website':
            item=self.get('WebsiteEnquiry',identity)
            if not item: return None
            name,email,reference=item.name,item.email,f'Enquiry #{item.id}'
            if item.status=='new' and not item.booking_id: facts.add('awaiting')
        elif event=='portal':
            item=self.get('ClientEnquiry',identity)
            account=self.get('ClientAccount',item.client_id) if item else None
            if not account: return None
            flow=self.models['EnquiryWorkflow'].query.filter_by(enquiry_id=identity).first()
            if not flow or flow.status=='new': facts.add('awaiting')
            name,email,reference=account.first_name,account.email,f'Enquiry #{identity}'
        elif event in {'booking','confirmed','cancelled','deposit','completed','date-proposed','date-accepted',
                       'date-declined','booking-payment','booking-message','booking-alteration','invoice'}:
            booking=self.get('Booking',parent)
            if not booking: return None
            name,email,reference=booking.first_name,booking.email,booking.public_reference
            cancelled=booking.status in ('Cancelled','Declined') and event!='cancelled'
            if booking.status not in ('Cancelled','Declined'): facts.add('open')
            if booking.status=='Accepted': facts.add('confirmed')
            today=now().replace(tzinfo=timezone.utc).astimezone(UK).date()
            if booking.status=='Under Review' and booking.event_date>=today: facts.add('review')
            if self.get('BookingFollowUp',parent): facts.add('complete')
            if event in ('booking','confirmed','deposit'):
                payment=self.app.extensions['payment_summary'](booking)
                if payment['deposit']>payment['paid'] and payment['outstanding']>0: facts.add('unpaid')
            if event=='cancelled' and booking.status!='Cancelled':
                facts.discard('recordCurrent')
            if event=='booking-alteration':
                change=self.get('BookingChange',identity)
                if change and change.booking_id==parent and change.acknowledged_at is None:
                    facts.add('alterationPending')
            sources={'date-proposed':('BookingDateProposal','Pending'),'date-accepted':('BookingDateProposal','Accepted'),
                     'date-declined':('BookingDateProposal','Declined'),'booking-payment':('PaymentEntry','payment'),
                     'booking-message':('BookingMessage','client'),'invoice':('BookingInvoice',None)}
            if event in sources:
                model,state=sources[event]
                source=self.get(model,identity)
                if not source or (state and state not in (getattr(source,'display_status',None),getattr(source,'kind',None),getattr(source,'sender',None))):
                    facts.discard('recordCurrent')
        elif event in ('sale','sale-refund'):
            sale=self.get('PosSale',parent)
            refund=self.get('PosRefund',identity) if event=='sale-refund' else None
            if not sale or sale.status!='Paid' or (event=='sale-refund' and (not refund or refund.status!='Refunded')):
                return None
            # A linked child or waiver does not grant permission to use that person's address.
            # Only the address explicitly supplied at checkout or for the refund is eligible.
            name='there'; email=refund.receipt_email if refund else sale.receipt_email
            reference=f'Sale #{sale.id}'
            if not sale.refunded_total: facts.add('saleValid')
        elif event in ('order','order-paid','order-shipped','order-collection'):
            order=self.get('CreatesOrder',identity)
            if not order or order.archived_at: return None
            name,email,reference=order.first_name,order.email,order.number
            if (event=='order-paid' and (order.paid or 0)<order.total
                    or event=='order-shipped' and order.status!='Shipped'
                    or event=='order-collection' and order.status!='Ready for collection'):
                facts.discard('recordCurrent')
        elif event=='waiver':
            row=self.get('Waiver',identity)
            if not row or row.is_archived: return None
            name,email,reference=row.responsible_first_name,row.responsible_email,row.public_reference
        elif event in ('form','giveaway-entry'):
            row=self.get('NativeSubmission',identity)
            if not row or (event=='giveaway-entry' and not row.giveaway_key): return None
            # Never read answers, files, special-category fields or child details.
            name,email,reference=row.name,row.email,f'Form #{row.id}'
        elif event in ('account-created','voucher','loyalty','reward'):
            model,ref= {'account-created':('ClientAccount','Account'),'voucher':('GiveawayVoucher','Voucher'),
                       'loyalty':('LoyaltyVisit','Visit'),'reward':('BookingRewardHistory','Reward')}[event]
            row=self.get(model,identity)
            if not row or (event=='reward' and row.returned_at): return None
            account=row if event=='account-created' else self.get('ClientAccount',row.client_id)
            if not account: return None
            name,email,reference=account.first_name,account.email,f'{ref} #{identity}'
        else:
            return None
        try:
            email=validate_email(email or '',check_deliverability=False).normalized
        except EmailNotValidError:
            email=''
        return Recipient(' '.join((name or 'there').split()),email,reference,frozenset(facts),cancelled)
