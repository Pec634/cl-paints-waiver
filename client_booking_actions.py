"""Next action shared by the client dashboard and booking detail."""
from booking_on_behalf import pending_agreement
from payment_workflow import payments_allowed
from waiver_eligibility import uk_today


def client_booking_action(booking, payment, proposals=(), changes=(), followup=None, private=False):
    if pending_agreement(booking):
        return dict(kind='agreement', label='Review and sign your booking', anchor='client-booking-agreement', priority=0)
    if not private:
        pending = next((proposal for proposal in proposals if proposal.display_status == 'Pending'), None)
        if pending:
            return dict(kind='date', label='Review a proposed date change', anchor='date-proposals',
                        priority=1, proposal=pending, due=pending.expires_at.date())
        if payment and payment['outstanding'] > 0 and payments_allowed(booking):
            deposit = min(payment['outstanding'], max(0, min(payment['deposit'], payment['total']) - payment['paid']))
            due = payment['deposit_due'] if deposit else payment['balance_due']
            payment_name = 'Deposit' if deposit else 'Balance'
            label = f'{payment_name} due' if due and due <= uk_today() else f'{payment_name} payment'
            return dict(kind='payment', label=label, anchor='booking-payment-options',
                        priority=2, deposit=bool(deposit), amount=deposit or payment['outstanding'],
                        due=due)
    if changes:
        return dict(kind='changes', label='Review your booking updates', anchor='booking-updates', priority=3)
    if not private and followup and followup.requested_at and not followup.responded_at:
        return dict(kind='feedback', label='Tell us how your event went', priority=5)
    return None
