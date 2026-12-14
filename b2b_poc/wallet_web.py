import json,secrets,time
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI,Request,HTTPException
from fastapi.responses import FileResponse,JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,ConfigDict
from b2b_poc import wallet_core as core
from b2b_poc.wallet_client import service_secret
from b2b_poc.protocol import ROOT
from b2b_poc.merchant import IMAGES

@asynccontextmanager
async def lifespan(app):
    core.init()
    from b2b_poc import mobile_wallet
    mobile_wallet.init();yield
app=FastAPI(title='Delta Works Business Wallet',lifespan=lifespan)
STATIC=Path(__file__).parent/'wallet_static'
app.mount('/static',StaticFiles(directory=STATIC),name='static')
app.mount('/assets/products',StaticFiles(directory=IMAGES),name='products')
app.mount('/branding',StaticFiles(directory=ROOT/'branding'),name='branding')

@app.middleware('http')
async def boundary(request:Request,call_next):
    if request.method not in ('GET','HEAD','OPTIONS') and not request.url.path.startswith('/service') and request.url.path not in ('/mobile/token','/mobile/nonce','/mobile/credential','/mobile/response'):
        if request.headers.get('origin') not in ('http://localhost:5190','http://127.0.0.1:5190') or request.headers.get('x-wallet-action')!='1':
            return JSONResponse({'detail':'Wallet origin or action header rejected'},403)
    if request.url.path.startswith('/service'):
        if not secrets.compare_digest(request.headers.get('authorization',''),'Bearer '+service_secret()):return JSONResponse({'detail':'Service authentication required'},401)
        if request.headers.get('origin'):return JSONResponse({'detail':'Browser access to service API rejected'},403)
    response=await call_next(request)
    response.headers['Cache-Control']='no-store';response.headers['X-Frame-Options']='DENY'
    response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
    return response

@app.exception_handler(ValueError)
async def value_error(request,exc):return JSONResponse({'detail':str(exc)},400)

def user(request):
    token=request.cookies.get('wallet-demo-session','')
    with core.db() as c:row=c.execute('SELECT user_id FROM accounts WHERE token=? AND expires>?',(token,int(time.time()))).fetchone()
    if not row:raise HTTPException(401,'Select a demo user')
    account=next(u for u in core.USERS if u['id']==row['user_id'])
    if not account.get('wallet_access',True):raise HTTPException(403,'No access to the Business Wallet')
    return account

def admin(request):
    u=user(request)
    if not u['admin']:raise HTTPException(403,'Admin role required')
    return u

class Login(BaseModel):user_id:str
class Consent(BaseModel):
    review_hash:str
    stage:str
    confirmed:bool=False
    payment_mode:str="hosted"
class NewRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    session_id:str
    review:dict
    review_hash:str
    agent_public:dict

@app.get('/shared/request-terms.js')
async def shared_request_terms():
    return FileResponse(STATIC.parent/'static'/'request-terms.js',media_type='text/javascript')

@app.get('/')
async def index():return FileResponse(STATIC/'index.html')
@app.get('/health')
async def health():return {'status':'ok','wallet':'Delta Works','simulation':True}
@app.get('/api/personas')
async def personas():return core.USERS
@app.post('/api/login')
async def login(body:Login):
    if body.user_id not in {u['id'] for u in core.USERS}:raise ValueError('Unknown demo user')
    account=next(u for u in core.USERS if u['id']==body.user_id)
    if not account.get('wallet_access',True):raise HTTPException(403,'No access to the Business Wallet')
    token=secrets.token_urlsafe(32)
    with core.db() as c: c.execute('INSERT INTO accounts VALUES (?,?,?)',(token,body.user_id,int(time.time())+43200))
    response=JSONResponse({'ok':True});response.set_cookie('wallet-demo-session',token,httponly=True,samesite='strict',max_age=43200)
    return response
@app.get('/api/me')
async def me(request:Request):return user(request)
async def with_fulfillment(record, *, include_timeline=False):
    # Read current execution from the agent; approval history remains wallet-owned.
    record['fulfillment']={'status':'unknown'}
    if record['status'] not in ('approved','expired'):return record
    import httpx
    try:
        async with httpx.AsyncClient(timeout=2) as client:
            response=await client.get('http://127.0.0.1:5180/api/sessions/'+record['session_id'],headers={'Authorization':'Bearer '+service_secret()})
            response.raise_for_status();state=response.json()
        if state.get('wallet_request_id')!=record['id']:return record
        if include_timeline:
            record['timeline_mandates']=state.get('mandates',[])
            record['delivery_events']=(state.get('delivery') or {}).get('events',[])

        from b2b_poc.wallet_payment import order_for
        order=order_for(record)
        if order:
            record['fulfillment']={'status':('payment_pending' if order['status']=='payment_pending' else 'payment_failed' if order['status']=='payment_failed' else state.get('delivery',{}).get('status','confirmed')),'order_id':order['order_id'],'merchant':order.get('merchant'),'simulated':True}
            payment=order.get('payment_result',{})
            if payment.get('provider') in ('mollie','stripe'):
                record['fulfillment']['payment']={k:payment.get(k) for k in ('status','provider','mode','instrument_binding','hnp')}
                record['fulfillment']['payment'].update(amount=order.get('amount_due',order['amount_charged']),
                    merchant=order['merchant'], instrument_description=payment.get('instrument_description'),
                    can_checkout=order['status']=='payment_pending' and bool(payment.get('checkout_url')), paid_at=order.get('paid_at'))
            if payment.get('status')=='simulated_paid' and payment.get('amount')==order.get('amount_charged'):
                record['fulfillment']['payment']={'status':'simulated_paid','amount':payment['amount'],'paid_at':payment.get('created_at'),'payment_id':payment.get('payment_id')}
        elif state.get('status')=='authorized':
            execute_after=state.get('authorization',{}).get('execute_after',0)
            if execute_after>time.time():
                record['fulfillment']={'status':'scheduled','execute_after':execute_after}
            else:
                record['fulfillment']={'status':'watching' if state.get('scope',{}).get('purchase_mode')=='price_watch' else 'ready'}
    except (httpx.HTTPError,ValueError,KeyError):pass
    return record

@app.get('/api/requests')
async def requests(request:Request):
    u=user(request)
    import asyncio
    return await asyncio.gather(*(with_fulfillment(r) for r in core.records() if u['admin'] or u['approve_limit']>0))
@app.get('/api/requests/{rid}')
async def detail(rid:str,request:Request):
    u=user(request)
    record=core.sanitized(core.read(rid))
    from b2b_poc import stripe_hnp
    record['hnp_available']=bool(stripe_hnp.candidate(u['id'],[merchant['id'] for merchant in record['mandate_merchants']]))
    return await with_fulfillment(record, include_timeline=True)
@app.get('/api/requests/{rid}/checkout')
async def checkout(rid:str,request:Request):
    from fastapi.responses import RedirectResponse
    from b2b_poc.wallet_payment import checkout_for
    u=user(request)
    try:url=checkout_for(core.read(rid),u)
    except PermissionError as exc:raise HTTPException(403,str(exc)) from None
    return RedirectResponse(url,status_code=303)

@app.post('/api/requests/{rid}/approve')
async def approve(rid:str,body:Consent,request:Request):
    u=user(request);return core.approve(rid,u['id'],body.stage,body.review_hash,body.confirmed,payment_mode=body.payment_mode)
@app.post('/api/requests/{rid}/reject')
async def reject(rid:str,request:Request):
    u=user(request)
    if not u['approve_limit']:raise HTTPException(403,'Approval authority required')
    return core.invalidate(rid,'rejected',u['id'])
@app.post('/api/requests/{rid}/revoke')
async def revoke(rid:str,request:Request):
    u=user(request)
    if not u['admin'] and not any(a['user_id']==u['id'] for a in core.read(rid)['approvals']):raise HTTPException(403,'Only approver or admin may revoke')
    return core.invalidate(rid,'revoked',u['id'])
@app.get('/api/admin/team')
async def team(request:Request):
    admin(request)
    with core.db() as c:agents=[json.loads(row['data']) for row in c.execute('SELECT data FROM agents')]
    return {'users':core.USERS,'agents':agents}
@app.get('/api/admin/audit')
async def audit(request:Request,q:str='',page:int=1):
    admin(request)
    with core.db() as c:
        args=[q.casefold()];where=" WHERE instr(lower(kind||' '||request_id||' '||actor||' '||data),?)>0"
        total=c.execute('SELECT count(*) FROM events'+where,args).fetchone()[0]
        rows=[dict(r) for r in c.execute('SELECT * FROM events'+where+' ORDER BY at DESC,rowid DESC LIMIT 25 OFFSET ?',args+[max(0,page-1)*25])]
    return {'total':total,'items':rows,'page':page}
@app.get('/api/admin/verifications')
async def verifications(request:Request,q:str='',page:int=1):
    admin(request)
    page=max(1,page)
    kinds=('mobile_approval_verified','mobile_presentation_test_verified',
        'ts12_test_verified','ts12_mandate_test_verified','mobile_presentation_rejected',
        'closed_mandate_verified','closed_mandate_rejected')
    with core.db() as c:
        where=" WHERE kind IN (?,?,?,?,?,?,?) AND instr(lower(kind||' '||request_id||' '||actor||' '||data),?)>0"
        args=[*kinds,q.casefold()]
        total=c.execute('SELECT count(*) FROM events'+where,args).fetchone()[0]
        rows=c.execute('SELECT * FROM events'+where+' ORDER BY at DESC,rowid DESC LIMIT 25 OFFSET ?',args+[(page-1)*25])
        items=[]
        for row in rows:
            data=json.loads(row['data'])
            items.append({**dict(row),'data':{key:data[key] for key in (
                'stage','dcql_query','reason','limitations','proof_hash','order_id','merchant_id') if key in data}})
    return {'total':total,'items':items,'page':page}

@app.get('/api/admin/issued')
async def issued(request:Request):admin(request);return core.records()
@app.get('/api/admin/issued-archive')
async def issued_archive(request:Request,page:int=1):
    admin(request)
    from b2b_poc.merchant import db as commerce_db
    page=max(1,page)
    with commerce_db() as c:
        where="kind IN ('open_checkout','open_payment')"
        total=c.execute('SELECT count(*) FROM mandate_audit WHERE '+where).fetchone()[0]
        rows=c.execute('SELECT id,kind,status,created_at,summary,mandate_id FROM mandate_audit WHERE '+where+' ORDER BY created_at DESC,rowid DESC LIMIT 25 OFFSET ?',((page-1)*25,)).fetchall()
    return {'items':[dict(row) for row in rows],'total':total,'page':page}

@app.get('/api/admin/issued-archive/{event_id}')
async def issued_archive_detail(request:Request,event_id:str):
    admin(request)
    from b2b_poc import audit
    result=audit.detail(event_id)
    if result['kind'] not in ('open_checkout','open_payment'):raise HTTPException(404,'Not an open mandate')
    return result

@app.get('/api/admin/organization')
async def organization(request:Request):
    admin(request)
    from b2b_poc.certificates import info
    organization={'name':'Delta Works','identifier':core.organization_identifier(),'key':json.loads(core.private_key('delta-wallet').export_public()),'simulation':True,'credentials':[]}
    from b2b_poc.dpc import summaries
    organization['credentials']=summaries()
    organization['identifiers']=[{'name':'Delta Works','identifier':organization['identifier'],'key':organization['key'],'purpose':'organization','method':'x5c (X.509)','verification_method':organization['key']['kid'],'certificate':info()}]
    return organization
@app.get('/service/requests/{rid}')
async def result(rid:str):
    r=core.read(rid)
    r['approvals']=[{k:v for k,v in a.items() if k!='proof_jwt'} for a in r['approvals']]
    return r
@app.post('/service/requests')
async def create(body:NewRequest):return core.create(**body.model_dump())
@app.post('/service/requests/{rid}/cancel')
async def cancel(rid:str):return core.invalidate(rid,'cancelled','shopping-agent')

@app.get('/api/admin/agent-mandates')
async def agent_mandates(request:Request,page:int=1,q:str=''):
    admin(request)
    import httpx
    async with httpx.AsyncClient(timeout=10) as client:
        response=await client.get('http://127.0.0.1:5180/api/mandates',params={'page_size':25,'page':page,'q':q})
        response.raise_for_status();return response.json()

@app.get('/api/admin/agent-mandates/{event_id}')
async def agent_mandate_detail(event_id:str,request:Request):
    admin(request)
    import httpx
    async with httpx.AsyncClient(timeout=10) as client:
        response=await client.get('http://127.0.0.1:5180/api/mandates/'+event_id)
        response.raise_for_status();return response.json()

@app.get('/api/admin/types')
async def types(request:Request):
    admin(request)
    from ap2.sdk.generated.open_checkout_mandate import OpenCheckoutMandate
    from ap2.sdk.generated.open_payment_mandate import OpenPaymentMandate
    from ap2.sdk.generated.checkout_mandate import CheckoutMandate
    from ap2.sdk.generated.payment_mandate import PaymentMandate
    from b2b_poc import mobile_wallet
    result={c.model_fields['vct'].default:c.model_json_schema() for c in (OpenCheckoutMandate,OpenPaymentMandate,CheckoutMandate,PaymentMandate)}
    for vct,name in [(mobile_wallet.PID,'demo-pid.json'),(mobile_wallet.AUTH,'authorised-signatories.json')]:
        result[vct]=json.loads((Path(__file__).parent/'schemas'/name).read_text())
    from b2b_poc.ts12 import vct
    result[vct()]={'type':'object','description':'TEST ONLY: TS12 SCA credential; no payment authority','required':['vct','cnf','demo_subject','pan_last_four','scheme']}
    from b2b_poc import dpc
    result[dpc.VCT]={'title':'Local demo card','type':'object','description':'Fictional fixture only'}
    return result

class Execution(BaseModel):
    receipt_jwt:str
    merchant_id:str
    checkout_chain:str|None=None
    payment_chain:str|None=None
@app.post('/service/requests/{rid}/execution')
async def execution(rid:str,body:Execution):return core.execution(rid,**body.model_dump())

from b2b_poc.mobile_routes import install as install_mobile
install_mobile(app,user,admin)


class SetupConsent(BaseModel):
    confirmed:bool=False

@app.get('/api/payment-instruments/stripe-hnp')
async def hnp_status(request:Request):
    import asyncio
    from b2b_poc import stripe_hnp
    admin(request)
    return await asyncio.to_thread(stripe_hnp.status,'buyer')

@app.post('/api/payment-instruments/stripe-hnp/setup')
async def hnp_setup(body:SetupConsent,request:Request):
    import asyncio
    from b2b_poc import stripe_hnp
    operator=admin(request)
    return await asyncio.to_thread(stripe_hnp.start,'buyer',body.confirmed,consented_by=operator['id'])

@app.post('/api/payment-instruments/stripe-hnp/revoke')
async def hnp_revoke(request:Request):
    from b2b_poc import stripe_hnp
    admin(request)
    return stripe_hnp.revoke('buyer')
