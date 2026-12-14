"""Separate credential-provider and processor services for simulated card settlement."""
import json,os,sqlite3,time,uuid
from pathlib import Path
import httpx
from fastapi import FastAPI,Request
from fastapi.responses import JSONResponse
from jwcrypto import jwk
from ap2.sdk.mandate import MandateClient
from ap2.sdk.generated.payment_mandate import PaymentMandate
from ap2.sdk.constraints import check_payment_constraints
from b2b_poc.protocol import STATE,mandate_issuer,verify_open,digest,sign,verify_jwt,public_key
from b2b_poc.wallet_client import service_secret
from b2b_poc.ap2_receipts import open_reference,closed_reference,create as create_receipt,verify as verify_ap2_receipt
PAY_STATE=Path(os.environ.get('DELTA_PAYMENT_STATE',STATE.parent/(STATE.name+'-payments')))

def db():
    PAY_STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    c=sqlite3.connect(PAY_STATE/'payments.sqlite',timeout=30);c.row_factory=sqlite3.Row
    c.executescript('''CREATE TABLE IF NOT EXISTS credentials(id TEXT PRIMARY KEY, data TEXT);
    CREATE TABLE IF NOT EXISTS payments(mandate_id TEXT PRIMARY KEY, transaction_id TEXT UNIQUE,data TEXT);''');return c

def key(name):
    db().close();path=PAY_STATE/(name+'.jwk')
    if not path.exists():
        k=jwk.JWK.generate(kty='EC',crv='P-256');k.update(kid=name)
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f:f.write(k.export_private())
    value=jwk.JWK.from_json(path.read_text());(STATE/(name+'.pub')).write_text(value.export_public());return value

def revoked(mid):
    with sqlite3.connect(STATE/'commerce.sqlite',timeout=5) as c:
        if c.execute('SELECT 1 FROM revoked WHERE mandate_id=?',(mid,)).fetchone():raise ValueError('Payment authorization revoked')

def issue(data):
    checkout,opened=verify_open(data['open_checkout'],data['open_payment'])
    mid=open_reference(data['open_checkout']);revoked(mid)
    # Forwarded presentation is addressed to the merchant; this provider acts on its behalf.
    issuer=mandate_issuer(data['open_payment'])
    chain=MandateClient().verify(token=data['payment_chain'],key_or_provider=lambda _:issuer,expected_aud=data['merchant_id'],expected_nonce=data['nonce'],clock_skew_seconds=0)
    if len(chain)!=2:raise ValueError('Invalid payment delegation')
    paid=PaymentMandate.model_validate(chain[1])
    if opened.model_validate(chain[0])!=opened:raise ValueError('Payment root mismatch')
    if check_payment_constraints(opened,paid,open_checkout_hash=open_reference(data['open_checkout'])):raise ValueError('Payment conditions fail')
    if paid.transaction_id!=data['transaction_id'] or paid.payee.id!=data['merchant_id'] or paid.payment_amount.amount!=data['amount'] or paid.payment_amount.currency!='EUR':raise ValueError('Payment transaction mismatch')
    payload={'id':str(uuid.uuid4()),'mandate_id':mid,'transaction_id':data['transaction_id'],'merchant_id':data['merchant_id'],'amount':data['amount'],'currency':'EUR','exp':min(int(time.time())+120,opened.exp),'simulation':True,'instrument_id':paid.payment_instrument.id,'instrument_description':paid.payment_instrument.description,'closed_payment_reference':closed_reference(data['payment_chain'])}
    token=sign(payload,key('delta-credential-provider'))
    with db() as c:c.execute('INSERT INTO credentials VALUES (?,?)',(payload['id'],json.dumps(payload)))
    return {'payment_credential':token,'credential_id':payload['id']}

def pay(data):
    p=verify_jwt(data['payment_credential'],public_key('delta-credential-provider'));revoked(p['mandate_id'])
    if p['exp']<=time.time():raise ValueError('Payment credential expired')
    if any(p[k]!=data[k] for k in ('merchant_id','transaction_id','amount')):raise ValueError('Credential transaction mismatch')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        existing=c.execute('SELECT data FROM payments WHERE mandate_id=?',(p['mandate_id'],)).fetchone()
        if existing:
            prior=json.loads(existing['data'])
            if any(prior[k]!=p[k] for k in ('merchant_id','transaction_id','amount','instrument_id')):raise ValueError('Authorization already consumed for another payment')
            return prior
        result={'payment_id':str(uuid.uuid4()),'mandate_id':p['mandate_id'],'transaction_id':p['transaction_id'],'merchant_id':p['merchant_id'],'amount':p['amount'],'currency':'EUR','status':'simulated_paid','credential_id':p['id'],'created_at':int(time.time()),'simulation':True,'instrument_id':p['instrument_id'],'instrument_description':p.get('instrument_description','')}
        # Create key outside the payments transaction to avoid schema locks.
        signing_key=jwk.JWK.from_json((PAY_STATE/'delta-payment-processor.jwk').read_text())
        result['payment_receipt']=create_receipt('payment',signing_key,'urn:delta-works:demo:payment-processor',p['closed_payment_reference'],success=True,identifier=result['payment_id'],psp_id='simulated-psp',network_id='simulated-network')
        result['receipt_jwt']=sign(result.copy(),signing_key)
        c.execute('INSERT INTO payments VALUES (?,?,?)',(p['mandate_id'],p['transaction_id'],json.dumps(result)))
    return result

class PaymentRejected(ValueError):
    def __init__(self,receipt,issuer):
        super().__init__('Payment authorization rejected')
        self.receipt=receipt;self.issuer=issuer

def rejection(response,data,role):
    body=response.json();token=body.get('payment_receipt')
    if not token:raise ValueError('Payment service rejected without an AP2 receipt')
    issuer='urn:delta-works:demo:credential-provider' if role=='provider' else 'urn:delta-works:demo:payment-processor'
    content=verify_ap2_receipt(token,public_key('delta-credential-provider' if role=='provider' else 'delta-payment-processor'),'payment',closed_reference(data['payment_chain']),issuer)
    if content['status']!='Error':raise ValueError('Unexpected rejection receipt')
    raise PaymentRejected(token,issuer)

def settle(data):
    with httpx.Client(timeout=15,headers={'Authorization':'Bearer '+service_secret()}) as client:
        r=client.post('http://127.0.0.1:8093/credential',json=data)
        if r.is_error:rejection(r,data,'provider')
        credential=r.json();r=client.post('http://127.0.0.1:8094/pay',json={**{k:data[k] for k in ('merchant_id','transaction_id','amount')},'payment_credential':credential['payment_credential']})
        if r.is_error:rejection(r,data,'processor')
        result=r.json()
    verify_receipt(result,data)
    return {k:v for k,v in result.items() if k!='receipt_jwt'}

def verify_receipt(result,data):
    if verify_jwt(result['receipt_jwt'],public_key('delta-payment-processor'))!={k:v for k,v in result.items() if k!='receipt_jwt'}:raise ValueError('Processor signature mismatch')
    if any(result[k]!=data[k] for k in ('merchant_id','transaction_id','amount')):raise ValueError('Processor amount mismatch')
    verify_ap2_receipt(result['payment_receipt'],public_key('delta-payment-processor'),'payment',closed_reference(data['payment_chain']),'urn:delta-works:demo:payment-processor')

app=FastAPI(title='AP2 Demo Payment Service')
@app.on_event('startup')
def startup():
    key('delta-credential-provider') if os.environ.get('DELTA_PAYMENT_ROLE')=='provider' else key('delta-payment-processor')
@app.middleware('http')
async def access(request:Request,call_next):
    import secrets
    if request.url.path!='/health' and (request.headers.get('origin') or not secrets.compare_digest(request.headers.get('authorization',''),'Bearer '+service_secret())):return JSONResponse({'detail':'Service authentication required'},401)
    return await call_next(request)
@app.exception_handler(ValueError)
async def error(request,exc):
    body={'detail':'Payment authorization or conditions rejected'}
    try:
        data=await request.json();reference=closed_reference(data['payment_chain']) if data.get('payment_chain') else verify_jwt(data['payment_credential'],public_key('delta-credential-provider'))['closed_payment_reference']
        role=os.environ.get('DELTA_PAYMENT_ROLE','provider');issuer='urn:delta-works:demo:credential-provider' if role=='provider' else 'urn:delta-works:demo:payment-processor'
        body['payment_receipt']=create_receipt('payment',key('delta-credential-provider' if role=='provider' else 'delta-payment-processor'),issuer,reference,success=False,identifier=str(uuid.uuid4()),description=body['detail'])
    except (ValueError,KeyError,TypeError):pass
    return JSONResponse(body,400)
@app.get('/health')
def health():return {'status':'ok','role':os.environ.get('DELTA_PAYMENT_ROLE'),'simulation':True}
@app.post('/credential')
def credentials(data:dict):
    if os.environ.get('DELTA_PAYMENT_ROLE')!='provider':raise ValueError('Wrong service role')
    return issue(data)
@app.post('/pay')
def payment(data:dict):
    if os.environ.get('DELTA_PAYMENT_ROLE')!='processor':raise ValueError('Wrong service role')
    return pay(data)
