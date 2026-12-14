"""Read merchant-signed payment state for the wallet's exact authorization."""
import json
from urllib.parse import urlparse
from b2b_poc.merchant import db
from b2b_poc.protocol import verify_jwt, public_key


def order_for(record):
    with db() as c:
        row=c.execute('SELECT data FROM orders WHERE mandate_id=?',(record['mandate_id'],)).fetchone()
    if not row:return None
    order=json.loads(row['data'])
    if order['merchant_id'] not in {o['merchant']['id'] for o in record['review']['options']}:
        raise ValueError('Payment merchant differs from wallet authorization')
    verified=verify_jwt(order['receipt_jwt'],public_key(order['merchant_id']))
    if verified!={k:v for k,v in order.items() if k!='receipt_jwt'}:
        raise ValueError('Invalid merchant payment evidence')
    amount=order.get('amount_due',order['amount_charged'])
    if (order['mandate_id']!=record['mandate_id'] or order.get('currency')!='EUR'
        or type(amount) is not int or amount<=0 or amount>record['review']['scope']['budget_minor']
        or order['payment_result'].get('instrument_id')!=record.get('payment_instrument',{}).get('id')):
        raise ValueError('Payment differs from wallet authorization')
    return order


def checkout_for(record, user):
    if record['status']!='approved':raise ValueError('Payment authorization is not approved')
    approver=next((a['user_id'] for a in record['approvals'] if a['stage']=='payment'),None)
    if user['id']!=approver:raise PermissionError('Only the payment approver can open this checkout')
    order=order_for(record)
    if not order or order['status']!='payment_pending':raise ValueError('No pending test payment')
    p=order['payment_result'];url=p.get('checkout_url') or ''
    parsed=urlparse(url)
    hosts={'mollie':{'www.mollie.com','mollie.com','checkout.mollie.com'},'stripe':{'checkout.stripe.com'}}
    if (p.get('mode')!='test' or parsed.scheme!='https' or parsed.hostname not in hosts.get(p.get('provider'),set())
        or parsed.username or parsed.password or parsed.port not in (None,443)):
        raise ValueError('No trusted test checkout available')
    return url
