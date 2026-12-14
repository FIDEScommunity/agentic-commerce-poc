"""Extract only a Stripe-provided, transaction-bound sandbox network reference."""
import re

def network_reference(intent,minor,expected_payment_method=None):
    if not isinstance(intent,dict):return None
    charge=intent.get('latest_charge')
    if not isinstance(charge,dict):return None
    if (intent.get('object')!='payment_intent' or intent.get('livemode') is not False
        or not isinstance(intent.get('id'),str) or not re.fullmatch(r'pi_[A-Za-z0-9]+',intent['id']) or intent.get('status')!='succeeded'
        or intent.get('currency')!='eur' or type(intent.get('amount')) is not int or intent['amount']!=minor
        or type(intent.get('amount_received')) is not int or intent['amount_received']!=minor
        or charge.get('object')!='charge' or charge.get('livemode') is not False
        or not isinstance(charge.get('id'),str) or not re.fullmatch(r'ch_[A-Za-z0-9]+',charge['id'])
        or charge.get('payment_intent')!=intent['id'] or charge.get('currency')!='eur'
        or type(charge.get('amount')) is not int or charge['amount']!=minor
        or type(charge.get('amount_captured')) is not int or charge['amount_captured']!=minor
        or charge.get('status')!='succeeded' or charge.get('paid') is not True or charge.get('captured') is not True):return None
    if expected_payment_method and (intent.get('payment_method')!=expected_payment_method or charge.get('payment_method')!=expected_payment_method):return None
    details=charge.get('payment_method_details') or {}
    if not isinstance(details,dict) or details.get('type')!='card' or not isinstance(details.get('card'),dict):return None
    value=details['card'].get('network_transaction_id')
    if not isinstance(value,str) or not value.strip() or len(value)>256 or any(ord(c)<32 or ord(c)==127 for c in value):return None
    return value
