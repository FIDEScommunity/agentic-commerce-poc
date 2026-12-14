"""Local demo business wallet. Personal signatures and organization seals are simulations."""
import json, os, secrets, sqlite3, time, uuid
from pathlib import Path
from jwcrypto import jwk
from b2b_poc.certificates import create_mandate
from ap2.sdk.generated.open_checkout_mandate import AllowedMerchants, LineItems, LineItemRequirements, Item, OpenCheckoutMandate
from ap2.sdk.generated.open_payment_mandate import OpenPaymentMandate, AmountRange, AllowedPayees, PaymentReference, AllowedPaymentInstruments
from ap2.sdk.generated.types.merchant import Merchant
from ap2.sdk.generated.types.payment_instrument import PaymentInstrument
from b2b_poc.models import Scope, requirements
from b2b_poc.protocol import STATE, digest, sign, verify_jwt
from b2b_poc.ap2_receipts import open_reference

WALLET_STATE=Path(os.environ.get('DELTA_WALLET_STATE',STATE.parent/(STATE.name+'-wallet')))
USERS=[{'id':'employee','wallet_access':False,'name':'Sophie Bakker','role_nl':'Medewerker','role_en':'Employee','admin':False,'approve_limit':0},
       {'id':'buyer','name':'Emma de Vries','role_nl':'Inkoopmedewerker','role_en':'Procurement Officer','admin':False,'approve_limit':650000},
       {'id':'approver','name':'Mark van Dijk','role_nl':'Financieel directeur (CFO)','role_en':'Chief Financial Officer (CFO)','admin':False,'approve_limit':2500000},
       {'id':'admin','name':'Thomas Visser','role_nl':'Technisch beheerder','role_en':'Technical Administrator','admin':True,'approve_limit':0}]
INSTRUMENT=PaymentInstrument(type='card',id='delta-demo-card',description='Simulated corporate card •••• 4242')


def instrument_for_user(user_id):
    cards={'buyer':('canal-bank-emma-4242','Emma de Vries','4242','emma'),
           'approver':('canal-bank-delta-works-8080','Delta Works','8080','delta-works')}
    if user_id not in cards:raise ValueError('No payment instrument for this role')
    id,name,last_four,dpc_id=cards[user_id]
    return PaymentInstrument(type='card',id=id,description=f'Canal Bank Visa •••• {last_four} · {name}')

def db():
    WALLET_STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    c=sqlite3.connect(WALLET_STATE/'wallet.sqlite',timeout=30);c.row_factory=sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    c.executescript('''CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, session_id TEXT, hash TEXT, data TEXT);
    CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, at INTEGER, kind TEXT, request_id TEXT, actor TEXT, data TEXT);
    CREATE TABLE IF NOT EXISTS accounts(token TEXT PRIMARY KEY,user_id TEXT,expires INTEGER);
    CREATE TABLE IF NOT EXISTS agents(id TEXT PRIMARY KEY,data TEXT);''')
    return c

def private_key(name):
    path=WALLET_STATE/(name+'.jwk')
    if not path.exists():
        k=jwk.JWK.generate(kty='EC',crv='P-256');k.update(kid=name)
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f:f.write(k.export_private())
    value=jwk.JWK.from_json(path.read_text())
    if name=='delta-wallet':value.update(kid='delta-works-wallet-key-1')
    return value

def organization_identifier():
    from b2b_poc.certificates import issuer_identifier
    return issuer_identifier()


def init():
    with db() as c:
        if not c.execute('SELECT 1 FROM agents WHERE id=?',('delta-works-shopping-agent',)).fetchone():
            public=json.loads((STATE/'delta-agent.pub').read_text())
            c.execute('INSERT INTO agents VALUES (?,?)',('delta-works-shopping-agent',json.dumps({'id':'delta-works-shopping-agent','name':'Shopping Agent','key':public,'status':'active','owner':'Emma de Vries'})))
    with db() as c:
        agent=active_agent(c)
        public=json.loads((STATE/'delta-agent.pub').read_text())
        if {k:v for k,v in agent['key'].items() if k!='kid'} == {k:v for k,v in public.items() if k!='kid'}:
            agent['key']=public
            c.execute('UPDATE agents SET data=? WHERE id=?',(json.dumps(agent),agent['id']))
    (STATE/'delta-wallet.pub').write_text(private_key('delta-wallet').export_public())
    from b2b_poc.certificates import ensure
    ensure()

def event(c,kind,rid,actor,data=None):
    c.execute('INSERT INTO events VALUES (?,?,?,?,?,?)',(str(uuid.uuid4()),int(time.time()),kind,rid,actor,json.dumps(data or {})))

def read(rid,c=None):
    if c is None:
        with db() as conn:return read(rid,conn)
    row=c.execute('SELECT data FROM requests WHERE id=?',(rid,)).fetchone()
    if not row:raise ValueError('Unknown wallet request')
    return json.loads(row['data'])

def save(c,r):c.execute('UPDATE requests SET data=? WHERE id=?',(json.dumps(r),r['id']))

def active_agent(c):
    row=c.execute('SELECT data FROM agents WHERE id=?',('delta-works-shopping-agent',)).fetchone()
    a=json.loads(row['data'])
    if a['status']!='active':raise ValueError('Agent is disabled')
    return a

def create(session_id,review,review_hash,agent_public):
    if digest(review)!=review_hash:raise ValueError('Review hash mismatch')
    scope=Scope.model_validate(review['scope'])
    if not scope.budget_minor or not requirements(scope):raise ValueError('Incomplete request')
    if review['valid_until']<=time.time():raise ValueError('Request expired')
    with db() as c:
        agent=active_agent(c)
        if agent_public!=agent['key']:raise ValueError('Unregistered agent key')
        row=c.execute('SELECT data FROM requests WHERE session_id=? AND hash=?',(session_id,review_hash)).fetchone()
        if row:return public(json.loads(row['data']))
        rid=str(uuid.uuid4());r={'id':rid,'session_id':session_id,'review_hash':review_hash,'review':review,
            'agent_id':agent['id'],'agent_public':agent_public,'status':'pending','stage':'checkout','created_at':int(time.time()),
            'mandate_id':'dw_'+str(uuid.uuid4()),'approvals':[],'simulation':True}
        c.execute('INSERT INTO requests VALUES (?,?,?,?)',(rid,session_id,review_hash,json.dumps(r)));event(c,'request_received',rid,agent['id'])
    return public(r)

def mandate_merchants(r):
    from b2b_poc.merchant import MERCHANT_IDS
    from b2b_poc.protocol import ROOT

    if r.get('checkout_payload'):
        for constraint in r['checkout_payload'].get('constraints', []):
            if constraint.get('type') == 'checkout.allowed_merchants':
                return AllowedMerchants.model_validate(constraint).allowed
        return [Merchant.model_validate(o['merchant']) for o in r['review']['options']]

    ids = r['review']['scope'].get('allowed_merchant_ids') or [o['merchant']['id'] for o in r['review']['options']]
    if any(mid not in MERCHANT_IDS for mid in ids):
        raise ValueError('Unknown allowed merchant')
    return [
        Merchant.model_validate(json.loads((ROOT / 'b2b_poc/catalogs' / (mid + '.json')).read_text())['merchant'])
        for mid in dict.fromkeys(ids)
    ]


def public(r):
    import copy
    result=copy.deepcopy({k:v for k,v in r.items() if k not in ('open_checkout','open_payment')})
    def omit_receipts(value):
        if isinstance(value,dict):
            for field in ('checkout_receipt','payment_receipt'):
                if isinstance(value.get(field),str):value.pop(field)
            for child in value.values():omit_receipts(child)
        elif isinstance(value,list):
            for child in value:omit_receipts(child)
    omit_receipts(result)
    result['mandate_merchants']=[merchant.model_dump(mode='json') for merchant in mandate_merchants(r)]
    if r['status'] in ('pending','partially_approved','approved') and r['review']['valid_until']<=time.time():result['status']='expired'
    result['approvals']=[{k:v for k,v in a.items() if k!='proof_jwt'} for a in r['approvals']]
    return result

def approve(rid,user_id,stage,expected_hash,confirmed,mobile_response=None,payment_mode="hosted"):
    user=next((u for u in USERS if u['id']==user_id),None)
    if not user or not confirmed:raise ValueError('Explicit simulated personal signature required')
    with db() as c:
        c.execute('BEGIN IMMEDIATE');r=read(rid,c);active_agent(c)
        if user['approve_limit']<r['review']['scope']['budget_minor']:raise ValueError('You are not authorized for this amount')
        if expected_hash!=r['review_hash'] or digest(r['review'])!=expected_hash:raise ValueError('Request content changed')
        if r['review']['valid_until']<=time.time():raise ValueError('Request expired')
        if r['status'] in ('revoked','rejected','cancelled'):raise ValueError('Request is no longer valid')
        if stage not in ('checkout','payment'):raise ValueError('Unknown approval stage')
        if stage=='payment' and 'office_policy' in r.get('checkout_payload',{}):raise ValueError('Historical extended mandate: create a new request for standard AP2 approval')
        mobile_proof=None
        if mobile_response is not None:
            from b2b_poc.mobile_wallet import verify_in_transaction
            mobile_proof=verify_in_transaction(c,mobile_response['id'],mobile_response['vp_token'],r,user_id)
        if any(a['stage']==stage for a in r['approvals']):return public(r)
        if r['stage']!=stage:raise ValueError('Approve purchase before payment')
        instrument=instrument_for_user(user_id) if stage=='payment' else None
        if payment_mode not in ('hosted','hnp'):raise ValueError('Unknown payment mode')
        if payment_mode=='hnp':
            if stage!='payment' or mobile_response is not None:raise ValueError('Gebruik voor deze HNP-test de betaalgoedkeuring in de Business Wallet.')
            from b2b_poc import stripe_hnp
            binding=stripe_hnp.candidate(user_id,[merchant.id for merchant in mandate_merchants(r)])
            if not binding:raise ValueError('Koppel eerst Emma’s testkaart voor de toegestane winkels.')
            instrument=instrument.model_copy(update={'id':binding['instrument_id']})
        now=int(time.time());proof={'request_id':rid,'review_hash':expected_hash,'stage':stage,'subject':user_id,
            'organization':'Delta Works','signed_at':now,'nonce':secrets.token_urlsafe(24),'simulation':True,'type':'demo-personal-signature'}
        if stage=='payment':proof['payment_instrument']=instrument.model_dump(mode='json');proof['payment_mode']=payment_mode
        if mobile_proof is not None:
            proof=mobile_proof;proof_token=json.dumps(mobile_response['vp_token'],sort_keys=True)
        else:
            proof_token=sign(proof,private_key('personal-'+user_id))
            if verify_jwt(proof_token,private_key('personal-'+user_id))!=proof:raise ValueError('Signature verification failed')
        r['approvals'].append({'stage':stage,'user_id':user_id,'name':user['name'],'signed_at':now,'proof_hash':digest(proof_token),'proof':proof,'proof_jwt':proof_token,'simulation':mobile_proof is None,'test':True,'method':'oid4vp_transaction_data' if mobile_proof else 'simulation'})
        scope=Scope.model_validate(r['review']['scope']);merchants=mandate_merchants(r)
        cnf={'jwk':r['agent_public']};exp=r['review']['valid_until']
        if stage=='checkout':
            payload=OpenCheckoutMandate(constraints=[AllowedMerchants(allowed=merchants),LineItems(items=[LineItemRequirements(id=req.id,quantity=req.qty,acceptable_items=[Item(id=next(l['product']['item_id'] for l in o['lines'] if l['requirement_id']==req.id),title=next(l['product']['name'] for l in o['lines'] if l['requirement_id']==req.id)) for o in r['review']['options']]) for req in requirements(scope)])],cnf=cnf,iat=now,exp=exp)
            r['open_checkout']=create_mandate(payload)
            r['mandate_id']=open_reference(r['open_checkout'])
            r['checkout_payload']=payload.model_dump(mode='json');r.update(status='partially_approved',stage='payment')
        else:
            payload=OpenPaymentMandate(constraints=[AmountRange(currency='EUR',min=0,max=(scope.trigger_total_minor or scope.budget_minor) if scope.purchase_mode=='price_watch' else scope.budget_minor),AllowedPayees(allowed=merchants),PaymentReference(conditional_transaction_id=open_reference(r['open_checkout'])),AllowedPaymentInstruments(allowed=[instrument])],cnf=cnf,iat=now,exp=exp)
            r['open_payment']=create_mandate(payload)
            r['payment_instrument']=instrument.model_dump(mode='json');r['payment_mode']=payment_mode
            r['payment_payload']=payload.model_dump(mode='json');r.update(status='approved',stage='done')
        event(c,'mobile_approval_verified' if mobile_proof else 'personal_signature_simulated',rid,user_id,{'stage':stage,'proof_hash':digest(proof_token),'review_hash':expected_hash,**({'dcql_query':mobile_proof['dcql_query']} if mobile_proof else {})})
        event(c,'organization_mandate_issued',rid,'Delta Works',{'stage':stage,'mandate_id':r['mandate_id'],'simulation':True})
        save(c,r)
    return public(r)

def sanitized(r):
    result=public(r)
    result['approvals']=[{k:v for k,v in a.items() if k!='proof_jwt'} for a in r['approvals']]
    return result

def invalidate(rid,status,actor):
    if status not in ('rejected','revoked','cancelled'):raise ValueError('Invalid status')
    with db() as c:
        c.execute('BEGIN IMMEDIATE');r=read(rid,c)
        if r['status'] in ('rejected','revoked','cancelled'):return sanitized(r)
        r['status']=status;r['status_action']={'user_id':actor,'at':int(time.time())};save(c,r);event(c,status,rid,actor,{'mandate_id':r['mandate_id']})
    # The existing local ledger is the common revocation boundary for demo merchants.
    from b2b_poc.merchant import db as commerce_db
    with commerce_db() as c:c.execute('INSERT OR IGNORE INTO revoked VALUES (?)',(r['mandate_id'],))
    return sanitized(r)

def records():
    with db() as c:return [sanitized(json.loads(row['data'])) for row in c.execute('SELECT data FROM requests ORDER BY rowid DESC')]


def verify_closed_mandate(stage, chain, request, order, merchant_id, merchant_key):
    from ap2.sdk.constraints import check_checkout_constraints, check_payment_constraints
    from ap2.sdk.generated.checkout_mandate import CheckoutMandate
    from ap2.sdk.generated.payment_mandate import PaymentMandate
    from ap2.sdk.generated.types.checkout import Checkout
    from ap2.sdk.mandate import MandateClient
    from b2b_poc import ucp
    from b2b_poc.ap2_receipts import closed_reference
    from b2b_poc.protocol import mandate_issuer

    opened = request['open_'+stage]
    if chain.split('~',1)[0] != opened.split('~',1)[0]:
        raise ValueError('Different open mandate')
    if closed_reference(chain) != order['closed_'+stage+'_reference']:
        raise ValueError('Different closed mandate')
    # Use the signed order creation time so delayed settlement does not expire
    # evidence for a checkout that was authorized when the order was placed.
    issuer = mandate_issuer(opened)
    hops = MandateClient().verify(token=chain,key_or_provider=lambda _:issuer,
        expected_aud=merchant_id,expected_nonce=order['checkout_id'],
        current_time=order['created_at'],clock_skew_seconds=0)
    if len(hops)!=2:
        raise ValueError('Expected an open and a closed mandate')
    merchant = Merchant.model_validate(next(o['merchant'] for o in request['review']['options'] if o['merchant']['id']==merchant_id))
    if stage=='checkout':
        closed = CheckoutMandate.model_validate(hops[1])
        checkout = ucp.decode_checkout(closed.checkout_jwt,merchant_key)
        total = next((t['amount'] for t in checkout['totals'] if t['type']=='total'),None)
        if (digest(closed.checkout_jwt)!=closed.checkout_hash or closed.checkout_hash!=order['checkout_hash']
                or checkout['id']!=order['checkout_id'] or total!=order['amount_charged']
                or Merchant.model_validate(checkout['merchant'])!=merchant):
            raise ValueError('Checkout does not match signed order')
        violations = check_checkout_constraints(OpenCheckoutMandate.model_validate(request['checkout_payload']),Checkout.model_validate(checkout))
    else:
        paid = PaymentMandate.model_validate(hops[1])
        if (paid.transaction_id!=order['checkout_hash'] or paid.payment_amount.amount!=order['amount_charged']
                or paid.payment_amount.currency!=order['currency']
                or paid.payment_instrument.id!=order['payment_result']['instrument_id']
                or paid.payee!=merchant):
            raise ValueError('Payment does not match signed order')
        violations = check_payment_constraints(OpenPaymentMandate.model_validate(request['payment_payload']),paid,
            open_checkout_hash=open_reference(request['open_checkout']))
    if violations:
        raise ValueError('Mandate constraints failed')


def execution(rid,receipt_jwt,merchant_id,checkout_chain=None,payment_chain=None):
    from b2b_poc.protocol import public_key
    if merchant_id not in ('dutch_office_store','tulip_office_store'):raise ValueError('Unknown merchant')
    merchant_key=public_key(merchant_id)
    order=verify_jwt(receipt_jwt,merchant_key)
    if order['merchant_id']!=merchant_id:raise ValueError('Wrong receipt merchant')
    with db() as c:
        c.execute('BEGIN IMMEDIATE');r=read(rid,c)
        if order['mandate_id']!=r['mandate_id']:raise ValueError('Wrong order authorization')
        if order['status']=='completed':
            for stage,chain in (('checkout',checkout_chain),('payment',payment_chain)):
                if chain is None:
                    continue
                evidence_hash=digest(chain)
                if c.execute("""SELECT 1 FROM events WHERE request_id=?
                    AND kind IN ('closed_mandate_verified','closed_mandate_rejected')
                    AND json_extract(data,'$.stage')=? AND json_extract(data,'$.proof_hash')=?
                    AND json_extract(data,'$.order_id')=?""",(rid,stage,evidence_hash,order['order_id'])).fetchone():
                    continue
                evidence={'stage':stage,'proof_hash':evidence_hash,'order_id':order['order_id'],'merchant_id':merchant_id}
                try:
                    verify_closed_mandate(stage,chain,r,order,merchant_id,merchant_key)
                except Exception:
                    # Audit a rejected proof without exposing tokens or changing the completed order.
                    event(c,'closed_mandate_rejected',rid,'shopping-agent',{**evidence,'reason':'ap2_verification_failed'})
                else:
                    event(c,'closed_mandate_verified',rid,'shopping-agent',evidence)
        if r.get('execution',{}).get('order_id')==order['order_id']:return {'ok':True}
        r['execution']=order;save(c,r)
        event(c,'order_completed',rid,'shopping-agent',{'order_id':order['order_id'],'merchant_id':merchant_id,'amount':order['amount_charged'],'receipt_hash':digest(receipt_jwt),'processor_payment_id':order.get('payment_result',{}).get('payment_id'),'simulation':True})
    return {'ok':True}
