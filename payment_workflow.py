"""Shared booking review and payment eligibility rules."""
from decimal import Decimal, ROUND_HALF_UP
from flask import current_app

AWAITING_PAYMENT = 'Awaiting Payment'
ACTIVE_PAYMENT_STATUSES = ('Under Review', AWAITING_PAYMENT, 'Accepted')
NO_PAYMENT_REQUIRED = 'No payment required'
PAYMENT_PREFERENCES = ('Full payment', '50% deposit', NO_PAYMENT_REQUIRED)
BOOKING_RECEIPT_METHODS = ('SumUp', 'Cash', 'Bank transfer')
BOOKING_RECEIPT_REFERENCE_LIMIT = 255


def booking_receipt_reference(value):
    reference = value.strip()
    if len(reference) > BOOKING_RECEIPT_REFERENCE_LIMIT or (reference and len(reference.splitlines()) != 1):
        raise ValueError(f'Enter the receipt or transfer reference on one line using up to {BOOKING_RECEIPT_REFERENCE_LIMIT} characters.')
    return reference

def standard_deposit(total):
    return (total / 2).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def validate_payment_preference(preference, total, outstanding=0):
    if preference not in PAYMENT_PREFERENCES:
        raise ValueError('Choose a payment preference.')
    if preference == NO_PAYMENT_REQUIRED and total > 0:
        raise ValueError('Choose a payment arrangement when the booking total is above £0.')
    if preference == NO_PAYMENT_REQUIRED and outstanding > 0:
        raise ValueError('Choose a payment arrangement when there is an outstanding balance.')


def payments_allowed(booking):
    from booking_on_behalf import pending_agreement
    if booking.status not in (AWAITING_PAYMENT, 'Accepted') or pending_agreement(booking):
        return False
    FollowUp = current_app.extensions.get('booking_followup_model')
    if FollowUp is not None:
        from sqlalchemy.orm import object_session
        session = object_session(booking)
        if session and session.get(FollowUp, booking.id):
            return False
    return True


def confirmation_payment_remaining(payment):
    required = min(payment['deposit'], payment['total']) if payment['deposit'] > 0 else payment['total']
    return max(Decimal(0), required - payment['paid'])


def confirmation_ready(booking):
    return confirmation_payment_remaining(current_app.extensions['payment_summary'](booking)) == 0
