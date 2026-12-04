"""Attach receipt details to an existing, verified booking payment."""
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from sqlalchemy.exc import SQLAlchemyError

from sumup_invoice_sync import provider_get


def attach_receipt(app, db, Entry, token, merchant, transaction_id):
    if not isinstance(transaction_id, str) or not transaction_id or len(transaction_id) > 100:
        return False
    Proof = app.extensions['booking_payment_proof_model']
    try:
        entry = Entry.query.filter_by(token=token, kind='payment', method='SumUp').first()
        if entry is None:
            return False
        entry_id, amount, paid_date = entry.id, entry.amount, entry.paid_date
        if db.session.get(Proof, entry_id) is not None:
            return True
        path = '/v1.1/receipts/' + quote(transaction_id, safe='') + '?mid=' + quote(merchant, safe='')
        receipt = provider_get(path, timeout=4)
        transaction = receipt.get('transaction_data')
        if not isinstance(transaction, dict) or (
            transaction_id not in (transaction.get('transaction_id'), transaction.get('transaction_code'))
            or transaction.get('merchant_code') != merchant
            or transaction.get('currency') != 'GBP'
            or transaction.get('status') != 'SUCCESSFUL'
            or Decimal(str(transaction.get('amount'))) != amount
        ):
            return False
        content = '\n'.join((
            'SumUp receipt details',
            f'Receipt number: {transaction.get("receipt_no") or receipt.get("receipt_no") or receipt.get("receipt_number") or "Unavailable"}',
            f'Transaction: {transaction.get("transaction_code") or transaction_id}',
            f'Paid on: {paid_date:%d %b %Y}',
            f'Amount paid: GBP {amount:.2f}',
        ))
        db.session.add(Proof(entry_id=entry_id, filename='sumup-receipt.txt',
                             mime='text/plain', content=content.encode('utf-8')))
        db.session.commit()
        return True
    except (ValueError, InvalidOperation, SQLAlchemyError):
        db.session.rollback()
        return False
