import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from b2b_poc import agent
from b2b_poc.models import Selection
from b2b_poc.protocol import ROOT
from b2b_poc.merchant import IMAGES

@asynccontextmanager
async def session_lock(session_id):
    # Recheck after waiting for the lock: a queued edit must not revive a draft
    # that was removed while another request was still running.
    from b2b_poc import requester
    async with agent.LOCK:
        if requester.is_deleted(session_id):raise HTTPException(410,'Draft removed')
        yield

@asynccontextmanager
async def lifespan(app):
    agent.init()
    from b2b_poc import monitor
    task=asyncio.create_task(monitor.run())
    try:
        yield
    finally:
        task.cancel()
        try:await task
        except asyncio.CancelledError:pass

app=FastAPI(title='Delta Works Shopping Agent',lifespan=lifespan)
from b2b_poc.a2a_discovery import router as a2a_router
app.include_router(a2a_router)
app.mount('/static',StaticFiles(directory=Path(__file__).parent/'static'),name='static')
app.mount('/assets/branding',StaticFiles(directory=ROOT/'branding'),name='branding')
app.mount('/assets/products',StaticFiles(directory=IMAGES),name='products')

@app.middleware('http')
async def local_browser_boundary(request: Request,call_next):
    origin=request.headers.get('origin')
    if request.method not in ('GET','HEAD','OPTIONS') and origin and origin not in ('http://127.0.0.1:5180','http://localhost:5180'):
        return JSONResponse({'detail':'Cross-origin mutation rejected'},status_code=403)
    from b2b_poc import requester
    from b2b_poc.wallet_client import service_secret
    import secrets
    trusted=secrets.compare_digest(request.headers.get('authorization',''),'Bearer '+service_secret()) and not origin
    request.state.shopping_service=trusted
    if trusted and request.url.path.startswith('/api/sessions/') and requester.is_deleted(request.url.path.split('/')[3]):
        return JSONResponse({'detail':'Draft removed'},410)
    if request.url.path.startswith(('/api/sessions','/api/my/','/api/mandates')) and not trusted:
        try:
            account=requester.user(request)
            parts=request.url.path.split('/')
            if len(parts)>3 and parts[2]=='sessions' and not requester.owns(parts[3],account['id']):
                if requester.deleted_by(parts[3],account['id']):return JSONResponse({'detail':'Draft removed'},410)
                return JSONResponse({'detail':'Workspace is not in My requests'},403)
        except HTTPException as exc:return JSONResponse({'detail':exc.detail},exc.status_code)
    response=await call_next(request)
    if request.url.path.startswith('/api/') or request.url.path=='/' or request.url.path.startswith('/static/'):
        response.headers['Cache-Control']='no-store'
    return response

@app.exception_handler(ValueError)
async def input_error(request,exc):
    return JSONResponse({'detail':str(exc)},status_code=400)

@app.get('/')
async def index():return FileResponse(Path(__file__).parent/'static/index.html')

@app.get('/orders/{order_id}')
async def order_permalink(order_id:str,request:Request):
    from b2b_poc import requester
    from b2b_poc.merchant import db
    account=requester.user(request)
    with db() as c:
        rows=c.execute('SELECT id,data FROM sessions').fetchall()
    import json
    for row in rows:
        state=json.loads(row['data'])
        if state.get('order',{}).get('order_id')==order_id and requester.owns(row['id'],account['id']):
            return RedirectResponse('/?session='+row['id'])
    raise HTTPException(404,'Order not found')

@app.get('/profiles/delta-works.json')
async def ucp_profile():
    from b2b_poc import ucp
    return ucp.profile()

@app.get('/health')
async def health():return {'status':'ok','buyer':'Delta Works','language_model_configured':bool(agent.os.environ.get('GOOGLE_API_KEY'))}

@app.get('/api/catalogs')
async def catalogs():return await agent.catalogs()

@app.post('/api/sessions')
async def create(request:Request):
    from b2b_poc import requester
    async with agent.LOCK:
        created=agent.create_session()
        return created if request.state.shopping_service else requester.assign(created['id'])

@app.get('/api/sessions/{session_id}')
async def state(session_id: str):return await agent.hydrate_live_catalog(agent.public(agent.read(session_id)))

@app.patch('/api/sessions/{session_id}/scope')
async def scope(session_id: str,patch: dict[str,Any]):
    async with session_lock(session_id):return agent.update_scope(session_id,patch)

class Picks(BaseModel):
    model_config=ConfigDict(extra='forbid')
    selections:list[Selection]

@app.post('/api/sessions/{session_id}/selections')
async def selections(session_id:str,body:Picks):
    async with session_lock(session_id):return await agent.set_selections(session_id,body.selections)

@app.post('/api/sessions/{session_id}/compare')
async def compare(session_id:str):
    async with session_lock(session_id):
        result=await agent.compare(session_id)
        if result.get('live_only'):return await agent.hydrate_live_catalog(result)
        return agent.conversation_event(session_id,'comparison',{'comparisons':result['comparisons']})

class QuickBriefSubmission(BaseModel):
    revision:int

@app.post('/api/sessions/{session_id}/quick-chairs')
async def quick_chairs(session_id:str):
    async with session_lock(session_id):return await agent.quick_chairs(session_id)

@app.post('/api/sessions/{session_id}/quick-submit')
async def quick_submit(session_id:str,body:QuickBriefSubmission):
    async with session_lock(session_id):return await agent.submit_quick_brief(session_id,body.revision)

class PurchasePreferences(BaseModel):
    revision:int
    budget_minor:int | None = None
    allowed_merchant_ids:list[str] | None = None
    choice: str | None = None
    search_until: str | None = None
    delivery_address: str | None = None
    delivery_by: str | None = None

@app.post('/api/sessions/{session_id}/preferences')
async def preferences(session_id:str,body:PurchasePreferences):
    async with session_lock(session_id):return await agent.purchase_preferences(session_id,**body.model_dump())

class ChairTypeChoice(BaseModel):
    revision:int
    requirement_id:str
    chair_use:str

@app.post('/api/sessions/{session_id}/chair-type')
async def chair_type(session_id:str,body:ChairTypeChoice):
    from b2b_poc import guided_purchase
    async with session_lock(session_id):return await guided_purchase.choose_type(session_id,**body.model_dump())

class TableTypeChoice(BaseModel):
    revision:int
    requirement_id:str
    table_use:str

@app.post('/api/sessions/{session_id}/table-type')
async def table_type(session_id:str,body:TableTypeChoice):
    from b2b_poc import guided_purchase
    async with session_lock(session_id):return await guided_purchase.choose_table_type(session_id,**body.model_dump())

@app.post('/api/sessions/{session_id}/review')
async def review(session_id:str):
    async with session_lock(session_id):
        result=await agent.review(session_id)
        return agent.conversation_event(session_id,'review',{'review':result['review'],'review_hash':result['review_hash']})

class Approval(BaseModel):
    review_hash:str
    confirmed:bool

@app.post('/api/sessions/{session_id}/authorize')
async def authorize(session_id:str,body:Approval):
    async with session_lock(session_id):
        result=agent.authorize(session_id,body.review_hash,body.confirmed)
        return agent.conversation_event(session_id,'authorization',{'mandate_id':result['mandate_id']})

@app.post('/api/sessions/{session_id}/execute')
async def execute(session_id:str):
    async with session_lock(session_id):return await agent.execute(session_id)

class Message(BaseModel):
    text:str

@app.post('/api/sessions/{session_id}/chat')
async def chat(session_id:str,body:Message):
    async with session_lock(session_id):return await agent.hydrate_live_catalog(await agent.chat(session_id,body.text))


class Language(BaseModel):
    language: str

@app.post('/api/sessions/{session_id}/language')
async def language(session_id: str, body: Language):
    async with session_lock(session_id):return await agent.hydrate_live_catalog(agent.set_language(session_id,body.language))

@app.post('/api/sessions/{session_id}/reset')
async def reset(session_id: str, body: Language, request:Request):
    from b2b_poc import requester
    async with session_lock(session_id):
        result=agent.reset_session(session_id,body.language)
        return result if request.state.shopping_service else requester.assign(result['id'])

@app.post('/api/sessions/{session_id}/discover')
async def discover(session_id: str, all_models: bool=False):
    async with session_lock(session_id):return await agent.hydrate_live_catalog(await agent.discover(session_id,all_models))

class ModelChoice(BaseModel):
    requirement_id: str
    merchant_id: str
    item_id: str

@app.post('/api/sessions/{session_id}/model')
async def model_choice(session_id: str, body: ModelChoice):
    async with session_lock(session_id):return await agent.choose_model(session_id,body.requirement_id,body.merchant_id,body.item_id)


class CatalogQuery(BaseModel):
    query: str = 'workwear'
    product_id: str | None = None

@app.post('/api/sessions/{session_id}/truewerk')
async def truewerk_search(session_id: str, body: CatalogQuery):
    async with session_lock(session_id):
        return await agent.hydrate_live_catalog(agent.search_clothing(session_id,body.query,body.product_id))


class ClothingConfiguration(BaseModel):
    revision:int
    product_id:str
    selected:list[dict[str,str]]
    quantity:int | None = None
    confirm:bool = False

@app.post('/api/sessions/{session_id}/truewerk-configure')
async def truewerk_configure(session_id:str,body:ClothingConfiguration):
    async with session_lock(session_id):return await agent.configure_clothing(session_id,**body.model_dump())

@app.get('/api/sessions/{session_id}/mandates')
async def mandates(session_id: str):
    session=agent.read(session_id)
    return {'status':session['status'],'mandates':agent.mandate_audit(session)}


@app.post('/api/sessions/{session_id}/assistant-message')
async def assistant_message(session_id: str, body: Message):
    async with session_lock(session_id):
        return await agent.hydrate_live_catalog(await agent.chat(session_id,body.text,allow_approval=False))


@app.get('/api/sessions/{session_id}/updates')
async def updates(session_id: str):
    return agent.public(agent.read(session_id))

@app.get('/api/demo/catalog')
async def demo_catalog():
    from b2b_poc import demo
    return demo.catalog()

class DemoPrice(BaseModel):
    merchant_id: str
    item_id: str
    price_minor: int
    stock: int | None = None

@app.post('/api/demo/price')
async def demo_price(body: DemoPrice):
    from b2b_poc import demo
    async with agent.LOCK:
        return demo.set_price(body.merchant_id,body.item_id,body.price_minor,body.stock)


@app.get('/api/mandates')
async def audit_search(request:Request,q:str='',session_id:str='',kind:str='',status:str='',merchant:str='',sort:str='newest',page:int=1,page_size:int=25,date_from:str='',date_to:str=''):
    from b2b_poc import audit
    from b2b_poc import requester
    allowed=None
    if not request.state.shopping_service:allowed=[r['id'] for r in requester.orders(requester.user(request)['id'])]
    return audit.search(q,session_id,kind,status,merchant,sort,page,page_size,date_from,date_to,allowed_sessions=allowed)

@app.get('/api/mandates/{event_id}')
async def audit_detail(event_id:str,request:Request):
    from b2b_poc import audit,requester
    result=audit.detail(event_id)
    if not request.state.shopping_service and not requester.owns(result['session_id'],requester.user(request)['id']):raise HTTPException(404,'Unknown audit record')
    return result

@app.get('/api/sessions/{session_id}/demo-scenarios')
async def demo_scenarios(session_id:str):
    from b2b_poc import demo
    async with session_lock(session_id):return demo.scenarios(agent.read(session_id))

class ScenarioChoice(BaseModel):
    version:str

@app.post('/api/sessions/{session_id}/demo-scenarios/{scenario_id}')
async def apply_demo_scenario(session_id:str,scenario_id:str,body:ScenarioChoice):
    from b2b_poc import demo
    async with session_lock(session_id):return demo.apply_scenario(agent.read(session_id),scenario_id,body.version)

@app.post('/api/sessions/{session_id}/wallet')
async def wallet_request(session_id:str):
    async with session_lock(session_id):
        s=agent.read(session_id)
        if not s.get('review'):await agent.review(session_id);s=agent.read(session_id)
        return agent.request_wallet(session_id,s['review_hash'])

# Read-only storefronts backed by the same merchant MCP inventory as the agent.
SHOP_IDS={'dutch-office-store':'dutch_office_store','tulip-office-store':'tulip_office_store'}
app.mount('/shop-static',StaticFiles(directory=Path(__file__).parent/'shop_static'),name='shop-static')

@app.get('/api/shops/{slug}')
async def shop_catalog(slug:str):
    if slug not in SHOP_IDS:raise HTTPException(404,'Unknown shop')
    try:
        mid=SHOP_IDS[slug]
        inventory=await agent.catalog(mid)
        from b2b_poc.merchant import MerchantService
        info={k:v for k,v in MerchantService(mid).catalog.items() if k!='products'}
        from b2b_poc import payment_psp
        adapter=payment_psp.adapter(mid)
        return {**info,**inventory,'checkout_provider':('stripe' if adapter is payment_psp.stripe_test else 'mollie') if adapter else None,'payment_mode':'test'}
    except Exception:raise HTTPException(503,'Merchant catalog temporarily unavailable') from None

@app.get('/shops/{slug}/cart')
@app.get('/shops/{slug}/orders/{order_id}')
@app.get('/shops/{slug}')
@app.get('/shops/{slug}/products/{sku}')
async def shop_page(slug:str,sku:str|None=None,order_id:str|None=None):
    if slug not in SHOP_IDS:raise HTTPException(404,'Unknown shop')
    return FileResponse(Path(__file__).parent/'shop_static/index.html')


@app.post('/api/sessions/{session_id}/global-start')
async def global_start(session_id:str):
    from b2b_poc import discovery
    async with session_lock(session_id):return discovery.open_search(session_id)

class GlobalSearch(BaseModel):
    mode:str
    query:str
    brand:str=''
    size:str=''
    budget:float | None=None
    shops:str=''

@app.post('/api/sessions/{session_id}/global-search')
async def global_search(session_id:str,body:GlobalSearch):
    from b2b_poc import discovery
    async with session_lock(session_id):return await discovery.search(session_id,**body.model_dump())


class GlobalConfiguration(BaseModel):
    revision:int
    product_id:str
    selected:list[dict[str,str]]
    variant_id:str | None=None
    quantity:int=1
    confirm:bool=False

@app.post('/api/sessions/{session_id}/global-configure')
async def global_configure(session_id:str,body:GlobalConfiguration):
    from b2b_poc import discovery
    async with session_lock(session_id):return await discovery.configure(session_id,**body.model_dump())

@app.get('/api/catalog-products/details')
async def catalog_product_details(product_id:str):
    from b2b_poc import discovery
    # Read-only inspection: no session mutation, selection or revision change.
    return await discovery.product_details(product_id)


@app.post('/api/sessions/{session_id}/reference-products')
async def reference_products(session_id:str):
    from b2b_poc import discovery
    async with session_lock(session_id):return await discovery.search(session_id,'free','productvoorbeelden',reference_only=True)

class ReferenceBrief(BaseModel):
    revision:int
    product_id:str

@app.post('/api/sessions/{session_id}/reference-to-brief')
async def reference_to_brief(session_id:str,body:ReferenceBrief):
    from b2b_poc import discovery
    async with session_lock(session_id):return await discovery.reference_to_brief(session_id,**body.model_dump())

@app.post('/api/payments/mollie/webhook')
async def mollie_webhook(request: Request):
    # The callback supplies only an ID, never trusted payment status.
    # Only known local orders can cause an authenticated status lookup.
    from urllib.parse import parse_qs
    from b2b_poc.merchant import db
    import json, re
    body = await request.body()
    if len(body) > 1024:raise HTTPException(413, 'Webhook too large')
    payment_id = parse_qs(body.decode('utf-8', errors='replace')).get('id', [''])[0]
    if not re.fullmatch(r'tr_[A-Za-z0-9]+', payment_id):raise HTTPException(400, 'Invalid payment ID')
    with db() as conn:
        rows = conn.execute("SELECT data FROM orders WHERE json_extract(data,'$.payment_method')='mollie_test_creditcard' AND json_extract(data,'$.payment_result.payment_id')=?", (payment_id,)).fetchall()
    async with agent.LOCK:
        for row in rows:
            order = json.loads(row['data'])
            try:
                await agent.call(order['merchant_id'], 'get_order', {'meta':agent.ucp_meta(),'id':order['order_id']})
            except Exception:
                raise HTTPException(503, 'Payment status temporarily unavailable') from None
    return {'ok': True}


@app.post('/api/demo-login')
async def shopping_login():
    from b2b_poc import requester
    token=requester.login()
    response=JSONResponse(requester.PERSON)
    response.set_cookie('shopping-demo-session',token,httponly=True,samesite='strict',max_age=43200)
    return response

@app.post('/api/logout')
async def shopping_logout(request:Request):
    from b2b_poc import requester
    from b2b_poc.merchant import db
    with db() as c:
        requester.schema(c)
        c.execute('DELETE FROM requester_accounts WHERE token=?',(request.cookies.get('shopping-demo-session',''),))
    response=JSONResponse({'ok':True});response.delete_cookie('shopping-demo-session');return response

@app.get('/api/me')
async def shopping_me(request:Request):
    from b2b_poc import requester
    return requester.user(request)

@app.get('/api/my/orders')
async def my_orders(request:Request):
    from b2b_poc import requester
    return requester.orders(requester.user(request)['id'])

@app.get('/api/my/orders/{sid}')
async def my_order(sid:str,request:Request):
    from b2b_poc import requester
    u=requester.user(request)
    if not requester.owns(sid,u['id']):raise HTTPException(404,'Unknown request')
    return agent.public(agent.read(sid))

@app.get('/api/my/notifications')
async def my_notifications(request:Request):
    from b2b_poc import requester
    return requester.notifications(requester.user(request)['id'])

@app.post('/api/my/notifications/{eid}/read')
async def read_notification(eid:str,request:Request):
    from b2b_poc import requester
    requester.mark_read(eid,requester.user(request)['id']);return {'ok':True}


class ImportDemo(BaseModel):
    session_id:str
    confirmed:bool=False

@app.post('/api/my/import')
async def import_demo(body:ImportDemo,request:Request):
    from b2b_poc import requester
    from b2b_poc.merchant import db
    u=requester.user(request)
    if not body.confirmed:raise HTTPException(400,'Explicit demo attribution required')
    async with agent.LOCK:
        result=requester.assign(body.session_id,u['id'])
        with db() as c:
            c.execute('UPDATE requester_events SET read_at=? WHERE session_id=? AND user_id=?',(__import__('time').time(),body.session_id,u['id']))
    return result


@app.delete('/api/my/orders/{sid}')
async def remove_draft(sid:str,request:Request):
    from b2b_poc import requester
    u=requester.user(request)
    async with agent.LOCK:return requester.delete_draft(sid,u['id'])

from b2b_poc.storefront_routes import install as install_storefront
install_storefront(app)
