"""Tulip/Emma sandbox enrollment and immutable off-session instrument bindings.

This is a local PoC mapping, not EMVCo provisioning or Stripe AP2 verification.
"""
import hashlib
import json
import re
import sqlite3
import time
import uuid
from urllib.parse import urlparse
import httpx
from b2b_poc import stripe_test
from b2b_poc.protocol import STATE

MERCHANT='tulip_office_store'
BASE_INSTRUMENT='canal-bank-emma-4242'
PREFIX=BASE_INSTRUMENT+':stripe-hnp:'
LEGACY_CONSENT='tulip-off-session-test-v1'
CONSENT='delta-works-off-session-test-v2'
HNP_MERCHANTS=frozenset({MERCHANT,'dutch_office_store'})
FIELDS=('id','object','livemode','mode','status','customer','setup_intent','payment_method',
        'payment_method_types','usage','metadata','client_reference_id','url','currency',
        'amount','amount_received','capture_method','confirmation_method')


def db():
    c=sqlite3.connect(STATE/'stripe-hnp.sqlite',timeout=30);c.row_factory=sqlite3.Row
    c.executescript('''CREATE TABLE IF NOT EXISTS bindings(id TEXT PRIMARY KEY,data TEXT);
    CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY,payload TEXT,created REAL,response TEXT);''')
    return c


def safe(value):
    return {k:value.get(k) for k in FIELDS if k in value}


def request(method,path,payload=None,idempotency=None):
    headers={'Authorization':'Bearer '+stripe_test.api_key(MERCHANT),'Stripe-Version':stripe_test.API_VERSION}
    if idempotency:headers['Idempotency-Key']=idempotency
    try:
        with httpx.Client(timeout=20,follow_redirects=False) as client:
            r=client.request(method,'https://api.stripe.com/v1/'+path,headers=headers,data=payload)
            data=r.json()
        if r.status_code==402 and isinstance(data.get('error',{}).get('payment_intent'),dict):
            return safe(data['error']['payment_intent'])
        if not 200<=r.status_code<300:raise ValueError()
        return data
    except (httpx.HTTPError,ValueError):
        raise ValueError('Stripe is niet bereikbaar of weigert dit verzoek. De bestaande betaalpoging blijft behouden; probeer later opnieuw.') from None


def operation(op,path,payload):
    serialized=json.dumps(payload,sort_keys=True)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT * FROM operations WHERE id=?',(op,)).fetchone()
        if row:
            if row['payload']!=serialized:raise ValueError('De betaalpoging is gewijzigd. Handmatige controle vereist.')
            if row['response']:return json.loads(row['response'])
            if time.time()-row['created']>23*3600:raise ValueError('Onzekere Stripe-poging buiten het veilige retryvenster. Controleer in Stripe.')
        else:c.execute('INSERT INTO operations VALUES (?,?,?,NULL)',(op,serialized,time.time()))
    result=safe(request('POST',path,payload,hashlib.sha256(('delta-hnp:'+op).encode()).hexdigest()))
    with db() as c:c.execute('UPDATE operations SET response=? WHERE id=?',(json.dumps(result),op))
    return result


def account():
    stripe_test.api_key(MERCHANT)
    if not stripe_test.enabled(MERCHANT):raise ValueError('Stripe voor Tulip is niet ingeschakeld.')
    value=request('GET','account')
    if not re.fullmatch(r'acct_[A-Za-z0-9]+',value.get('id','')):raise ValueError('Onbekend Stripe-account.')
    return value['id']


def load(binding_id):
    with db() as c:row=c.execute('SELECT data FROM bindings WHERE id=?',(binding_id,)).fetchone()
    if not row:raise ValueError('Betaalmiddel is niet gekoppeld.')
    return json.loads(row['data'])


def save(binding):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT data FROM bindings WHERE id=?',(binding['id'],)).fetchone()
        if row:
            previous=json.loads(row['data'])
            if previous['status']=='revoked' and binding['status']!='revoked':raise ValueError('Deze koppeling is inmiddels ingetrokken.')
            if previous['status']=='active' and binding['status']=='pending':raise ValueError('Deze koppeling is al geactiveerd.')
        c.execute('INSERT OR REPLACE INTO bindings VALUES (?,?)',(binding['id'],json.dumps(binding)))


def latest():
    with db() as c:rows=c.execute('SELECT data FROM bindings').fetchall()
    values=[json.loads(r['data']) for r in rows]
    return max(values,key=lambda b:b['created_at'],default=None)


def summary(binding):
    if not binding:return {'status':'not_linked','merchant':'Tulip Office Store','test_mode':True}
    merchant='Dutch Office Store · Tulip Office Store' if binding['consent_version']==CONSENT else 'Tulip Office Store'
    return {k:binding.get(k) for k in ('id','status','created_at','activated_at','brand','last4','consent_version')}|{'merchant':merchant,'test_mode':True}


def start(user_id,confirmed,*,consented_by=None):
    if user_id!='buyer' or confirmed is not True:raise ValueError('Voor Emma’s testkaart is expliciete toestemming nodig.')
    binding=latest()
    if binding and binding['status']=='active':return {'binding':summary(binding)}
    acct=account()
    if not binding or binding['status'] in ('revoked','expired'):
        binding={'id':str(uuid.uuid4()),'status':'pending','actor':'buyer','organization':'Delta Works',
            'merchant_id':MERCHANT,'account':acct,'mode':'test','base_instrument':BASE_INSTRUMENT,
            'consent_version':CONSENT,'consented_by':consented_by or user_id,'consented_at':int(time.time()),'created_at':time.time()}
        binding['instrument_id']=PREFIX+binding['id'];save(binding)
    if binding['account']!=acct:raise ValueError('Het Stripe-account is gewijzigd. Trek de oude koppeling eerst in.')
    customer=operation('customer:'+binding['id'],'customers',{'name':'Delta Works · Emma · HNP test',
        'metadata[binding_id]':binding['id']})
    if customer.get('object')!='customer' or customer.get('livemode') is not False or customer.get('metadata')!={'binding_id':binding['id']} or not re.fullmatch(r'cus_[A-Za-z0-9]+',customer.get('id','')):
        raise ValueError('Stripe Customer komt niet overeen met testmodus.')
    binding['customer']=customer['id'];save(binding)
    session=operation('setup:'+binding['id'],'checkout/sessions',{'mode':'setup','customer':binding['customer'],
        'currency':'eur','allowed_payment_method_types[0]':'card','client_reference_id':binding['id'],
        'metadata[binding_id]':binding['id'],'setup_intent_data[metadata][binding_id]':binding['id'],
        'setup_intent_data[metadata][consent_version]':binding['consent_version'],
        'success_url':'http://localhost:5190/?payment-setup='+binding['id'],
        'cancel_url':'http://localhost:5190/?payment-setup='+binding['id']})
    check_session(session,binding)
    binding['session']=session['id'];save(binding)
    if session.get('status')!='open':return {'binding':summary(reconcile(binding))}
    url=urlparse(session.get('url') or '')
    if url.scheme!='https' or url.hostname!='checkout.stripe.com' or url.username or url.password or url.port not in (None,443):raise ValueError('Ongeldige Stripe-registratielink.')
    return {'binding':summary(binding),'setup_url':session['url']}


def check_session(s,b):
    if (s.get('object')!='checkout.session' or s.get('livemode') is not False or s.get('mode')!='setup'
        or s.get('customer')!=b['customer'] or s.get('client_reference_id')!=b['id']
        or s.get('metadata')!={'binding_id':b['id']} or s.get('payment_method_types')!=['card']
        or not re.fullmatch(r'cs_test_[A-Za-z0-9]+',s.get('id',''))):raise ValueError('Stripe-registratie past niet bij deze kaartkoppeling.')


def reconcile(b):
    if b['status']!='pending' or not b.get('session'):return b
    if account()!=b['account']:raise ValueError('Stripe-account komt niet overeen.')
    s=request('GET','checkout/sessions/'+b['session']);check_session(s,b)
    if s['id']!=b['session']:raise ValueError('Verkeerde registratiesessie.')
    if s.get('status')=='expired':b['status']='expired';save(b);return b
    if s.get('status')!='complete':return b
    sid=s.get('setup_intent')
    if not isinstance(sid,str) or not re.fullmatch(r'seti_[A-Za-z0-9]+',sid):raise ValueError('Geen geldige SetupIntent.')
    setup=request('GET','setup_intents/'+sid)
    if (setup.get('id')!=sid or setup.get('object')!='setup_intent' or setup.get('livemode') is not False
        or setup.get('status')!='succeeded' or setup.get('usage')!='off_session'
        or setup.get('customer')!=b['customer'] or setup.get('metadata')!={'binding_id':b['id'],'consent_version':b['consent_version']}):
        raise ValueError('Stripe heeft de kaartregistratie nog niet correct bevestigd.')
    pm=setup.get('payment_method')
    if not isinstance(pm,str) or not re.fullmatch(r'pm_[A-Za-z0-9]+',pm):raise ValueError('Geen opgeslagen betaalmethode.')
    method=request('GET','payment_methods/'+pm)
    if method.get('id')!=pm or method.get('type')!='card' or method.get('customer')!=b['customer'] or method.get('livemode') is not False:
        raise ValueError('Opgeslagen kaart hoort niet bij deze klant.')
    b.update(status='active',payment_method=pm,setup_intent=sid,activated_at=int(time.time()),
        brand=method.get('card',{}).get('brand'),last4=method.get('card',{}).get('last4'))
    save(b);return b


def status(user_id):
    if user_id!='buyer':return {'status':'unavailable','test_mode':True}
    b=latest()
    return summary(reconcile(b) if b else None)


def revoke(user_id):
    if user_id!='buyer':raise ValueError('Alleen Emma kan haar koppeling intrekken.')
    b=latest()
    if b:b['status']='revoked';b['revoked_at']=int(time.time());save(b)
    return summary(b)


def candidate(user_id,merchant_ids):
    ids=set(merchant_ids)
    if user_id!='buyer' or not ids or not ids<=HNP_MERCHANTS:return None
    b=latest()
    if b and b['status']=='active' and ids<=binding_merchants(b):return b
    return None


def binding_merchants(binding):
    if binding['consent_version']==CONSENT:return HNP_MERCHANTS
    if binding['consent_version']==LEGACY_CONSENT:return {MERCHANT}
    return set()


def binding_for(mid,instrument_id,require_active=True):
    if not instrument_id.startswith(PREFIX):raise ValueError('Ongeldig HNP-instrument.')
    b=load(str(uuid.UUID(instrument_id[len(PREFIX):])))
    if (b['instrument_id']!=instrument_id or b['merchant_id']!=MERCHANT or mid not in binding_merchants(b) or b['actor']!='buyer'
        or b['organization']!='Delta Works' or b['mode']!='test'
        or (require_active and b['status']!='active')):raise ValueError('Betaalkoppeling is niet actief of komt niet overeen.')
    return b


def checked(pi,b,order_id,minor,mid):
    if (pi.get('object')!='payment_intent' or pi.get('livemode') is not False
        or not re.fullmatch(r'pi_[A-Za-z0-9]+',pi.get('id','')) or pi.get('currency')!='eur'
        or type(pi.get('amount')) is not int or pi['amount']!=minor or pi.get('customer')!=b['customer']
        or pi.get('payment_method')!=b['payment_method'] or pi.get('payment_method_types')!=['card']
        or pi.get('capture_method')!='automatic' or pi.get('confirmation_method')!='automatic'
        or pi.get('metadata')!={'demo_order_id':order_id,'merchant_id':mid,'binding_id':b['id']}):
        raise ValueError('Stripe-betaling wijkt af van de goedgekeurde betaalbinding.')
    names={'succeeded':'paid','processing':'processing','requires_action':'requires_action',
        'requires_payment_method':'failed','canceled':'canceled','requires_confirmation':'requires_action'}
    if pi.get('status') not in names:raise ValueError('Onverwachte Stripe-betaalstatus.')
    if pi['status']=='succeeded' and (type(pi.get('amount_received')) is not int or pi['amount_received']!=minor):raise ValueError('Stripe heeft het volledige bedrag niet ontvangen.')
    from b2b_poc.stripe_confirmation import network_reference
    network=network_reference(pi,minor,b['payment_method'])
    return {**({'network_confirmation_id':network} if network else {}),'payment_id':pi['id'],'status':names[pi['status']],'provider':'stripe','mode':'test',
        'simulation':True,'amount':minor,'currency':'EUR','instrument_binding':'verified_local_mapping',
        'binding_version':b['id'],'hnp':True,'checkout_url':None}


def create(mid,order_id,minor,instrument_id):
    b=binding_for(mid,instrument_id)
    if type(minor) is not int or minor<=0:raise ValueError('Invalid amount')
    if account()!=b['account']:raise ValueError('Stripe-account is gewijzigd.')
    pi=operation('payment:'+order_id,'payment_intents',{'amount':str(minor),'currency':'eur',
        'customer':b['customer'],'payment_method':b['payment_method'],'off_session':'true','confirm':'true',
        'capture_method':'automatic','confirmation_method':'automatic','allowed_payment_method_types[0]':'card',
        'metadata[demo_order_id]':order_id,'metadata[merchant_id]':mid,'metadata[binding_id]':b['id']})
    result=checked(pi,b,order_id,minor,mid)
    if result['status']=='paid':
        try:
            expanded=request('GET','payment_intents/'+pi['id']+'?expand%5B%5D=latest_charge')
            if expanded.get('id')==pi['id']:result=checked(expanded,b,order_id,minor,mid)
        except ValueError:pass  # Confirmation lookup cannot undo an already known payment.
    return result



def refresh(mid,order_id,minor,payment_id,instrument_id):
    b=binding_for(mid,instrument_id,require_active=False)
    if account()!=b['account']:raise ValueError('Stripe-account is gewijzigd.')
    if not re.fullmatch(r'pi_[A-Za-z0-9]+',payment_id):raise ValueError('Ongeldig PaymentIntent-ID.')
    pi=request('GET','payment_intents/'+payment_id+'?expand%5B%5D=latest_charge')
    if pi.get('id')!=payment_id:raise ValueError('Verkeerde Stripe-betaling.')
    return checked(pi,b,order_id,minor,mid)
