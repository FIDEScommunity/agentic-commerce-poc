"""AP2 v0.2 receipts, separate from the application's signed order envelope.

Network IDs are never invented. Stripe supplies the standard field when a bound
Charge contains it. Missing provider references remain an explicit success-schema
limitation, including the unchanged Mollie path; see AP2-CONFORMANCE.
"""
import time,uuid
from ap2.sdk.mandate import MandateClient
from ap2.sdk.generated.checkout_receipt import CheckoutReceipt
from ap2.sdk.sdjwt import compute_sd_hash,parse_token
from b2b_poc.protocol import digest,sign,verify_jwt

def open_reference(token):return compute_sd_hash(parse_token(token))
def closed_reference(chain):return digest(MandateClient().get_closed_mandate_jwt(chain))
def create(kind,key,issuer,reference,*,success,identifier=None,error='invalid_mandate',description='Authorization rejected',psp_id=None,network_id=None):
    content={'status':'Success' if success else 'Error','iss':issuer,'iat':int(time.time()),'reference':reference}
    if kind=='payment':content['payment_id']=identifier or str(uuid.uuid4())
    elif success:content['order_id']=identifier
    if not success:content.update(error=error,error_description=description)
    if success and kind=='payment':
        if psp_id:content['psp_confirmation_id']=psp_id
        if network_id:content['network_confirmation_id']=network_id
    validate(kind,content)
    if kind=='payment' and success and network_id:
        from ap2.sdk.generated.payment_receipt import PaymentReceipt
        PaymentReceipt.model_validate(content)
    return sign(content,key)
def validate(kind,content):
    if kind=='checkout':CheckoutReceipt.model_validate(content)
    for field in ('iss','reference','iat','status'):
        if field not in content:raise ValueError('AP2 receipt missing '+field)
    if content['status'] not in ('Success','Error') or not content['iss'] or not content['reference'] or type(content['iat']) is not int:raise ValueError('Invalid AP2 receipt')
    if kind=='payment' and not content.get('payment_id'):raise ValueError('Payment receipt ID missing')
    if content['status']=='Error' and not all(content.get(k) for k in ('error','error_description')):raise ValueError('Receipt error missing')
    if content['status']=='Success' and any(k in content for k in ('error','error_description')):raise ValueError('Unexpected receipt error')
def verify(token,key,kind,reference,issuer):
    content=verify_jwt(token,key);validate(kind,content)
    if content['reference']!=reference or content['iss']!=issuer:raise ValueError('AP2 receipt binding mismatch')
    return content

def seal_order(order,key):
    # Historic orders without leaf references remain untouched legacy evidence.
    reference=order.get('closed_checkout_reference')
    if reference and order['status'] in ('completed','payment_failed'):
        success=order['status']=='completed'
        order.setdefault('checkout_receipt',create('checkout',key,order['merchant_id'],reference,success=success,identifier=order['order_id'],description='Checkout payment failed'))
        p=order['payment_result']
        if 'payment_receipt' not in order and p.get('status') in ('paid','simulated_paid','failed','canceled','expired'):
            simulated=p['status']=='simulated_paid'
            issuer='urn:delta-works:demo:payment-processor' if simulated else 'urn:delta-works:psp-adapter:'+order['merchant_id']
            order['payment_receipt']=p.get('payment_receipt') or create('payment',key,issuer,order['closed_payment_reference'],success=success,identifier=p.get('payment_id'),psp_id=p.get('payment_id') if not simulated else 'simulated-psp',network_id='simulated-network' if simulated else (p.get('network_confirmation_id') if p.get('provider')=='stripe' else None),description='Payment failed')
    order.pop('receipt_jwt',None)
    order['receipt_jwt']=sign(order,key)
    return order
