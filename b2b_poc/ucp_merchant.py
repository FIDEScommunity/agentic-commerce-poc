"""UCP checkout MCP binding; AP2 mandate content stays unextended.

Payment execution is the existing local PSP adapter. The evidence retrieval tool
is an application API (AP2 does not specify receipt retrieval transport).
"""
import copy,json,time,uuid,threading
from functools import wraps
from b2b_poc import ucp,ucp_profiles
from b2b_poc.models import Line
from b2b_poc.protocol import digest
from b2b_poc.ap2_receipts import closed_reference,create as create_receipt

def root(chain):return chain.split('~~',1)[0].rstrip('~')+'~'

def install(mcp,service,db):
    mutex=threading.RLock()
    def serialized(fn):
        @wraps(fn)
        def run(*args,**kwargs):
            with mutex:return fn(*args,**kwargs)
        return run
    from fastapi.responses import JSONResponse
    @mcp.custom_route('/.well-known/ucp',methods=['GET'])
    async def discovery(request):return JSONResponse(ucp.profile(service.id),headers={'Cache-Control':'public, max-age=60'})

    def read(id):
        with db() as c:row=c.execute('SELECT data FROM quotes WHERE id=? AND merchant=?',(id,service.id)).fetchone()
        if not row:raise ValueError('Unknown UCP checkout')
        return json.loads(row['data'])
    def bound(q):
        n=ucp_profiles.ACTIVE.get()
        if q.get('platform_profile',ucp.PROFILE)!=n.url:raise ucp_profiles.Incompatible('Checkout belongs to another platform profile')
        if q['checkout']['ucp']['payment_handlers']!=n.response(ucp.CHECKOUT)['payment_handlers']:raise ucp_profiles.Incompatible('Checkout payment compatibility changed; start a new checkout')
        for name,entries in q['checkout']['ucp']['capabilities'].items():
            if name not in n.response(ucp.CHECKOUT)['capabilities'] or n.capabilities[name]['version']!=entries[0]['version']:raise ucp_profiles.Incompatible('Checkout capabilities changed; start a new checkout')
    def order_for(id):
        with db() as c:row=c.execute("SELECT data FROM orders WHERE merchant=? AND json_extract(data,'$.checkout_id')=?",(service.id,id)).fetchone()
        return json.loads(row['data']) if row else None
    def response(id):
        q=read(id);bound(q);value=copy.deepcopy(q['checkout']);order=order_for(id)
        if order:
            value['status']={'completed':'completed','payment_pending':'complete_in_progress','payment_failed':'requires_escalation'}[order['status']]
            value['order']={'id':order['order_id'],'permalink_url':'http://localhost:5180/orders/'+order['order_id']}
        return ucp.sign_checkout(value,service.signing_key) if order else value
    def operation(meta,id,kind,payload):
        ucp.negotiate(meta,True);fingerprint=digest({'id':id,'operation':kind,'checkout':payload})
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('CREATE TABLE IF NOT EXISTS ucp_operations(merchant TEXT,key TEXT,fingerprint TEXT,PRIMARY KEY(merchant,key))')
            old=c.execute('SELECT fingerprint FROM ucp_operations WHERE merchant=? AND key=?',(service.id,meta['idempotency-key'])).fetchone()
            if old and old['fingerprint']!=fingerprint:raise ValueError('UCP idempotency-key reused for different request')
            c.execute('INSERT OR IGNORE INTO ucp_operations VALUES (?,?,?)',(service.id,meta['idempotency-key'],fingerprint))
    def build(checkout,id=None):
        n=ucp_profiles.ACTIVE.get();n.require(ucp.AP2)
        if not n.handlers:raise ucp_profiles.Incompatible('No compatible payment handler')
        if checkout.get('fulfillment'):n.require(ucp.FULFILLMENT)
        lines=[Line(item_id=l['item']['id'],qty=l['quantity']) for l in checkout['line_items']]
        value=service.prepare(lines,None,None,checkout.get('fulfillment'),checkout_id=id,allow_incomplete=True)['checkout']
        q=read(value['id']);q['platform_profile']=n.url
        with db() as c:c.execute('UPDATE quotes SET data=? WHERE id=? AND merchant=?',(json.dumps(q),value['id'],service.id))
        return value

    @mcp.tool()
    @ucp_profiles.operation(service.id,ucp.CHECKOUT)
    def create_checkout(meta:dict,checkout:dict)->dict:
        """UCP 2026-04-08 Create Checkout with standard Fulfillment."""
        ucp.negotiate(meta);ucp.validate_request('create',checkout)
        return build(checkout)
    @mcp.tool()
    @ucp_profiles.operation(service.id,ucp.CHECKOUT)
    def get_checkout(meta:dict,id:str)->dict:
        ucp.negotiate(meta);return response(id)
    @mcp.tool()
    @serialized
    @ucp_profiles.operation(service.id,ucp.CHECKOUT)
    def update_checkout(meta:dict,id:str,checkout:dict)->dict:
        ucp.negotiate(meta);ucp.validate_request('update',checkout);q=read(id);bound(q)
        if q['checkout']['status']=='canceled' or order_for(id):raise ValueError('Checkout can no longer be updated')
        if time.time()>=q['expires']:raise ValueError('Checkout expired')
        data=copy.deepcopy(checkout)
        if 'line_items' not in data:data['line_items']=q['checkout']['line_items']
        if 'fulfillment' not in data and q['checkout'].get('fulfillment'):data['fulfillment']=q['checkout']['fulfillment']
        return build(data,id)
    @mcp.tool()
    @serialized
    @ucp_profiles.operation(service.id,ucp.CHECKOUT)
    def complete_checkout(meta:dict,id:str,checkout:dict)->dict:
        """UCP completion with ap2.checkout_mandate and payment credential token."""
        n=ucp_profiles.ACTIVE.get();n.require(ucp.AP2)
        if not n.handlers:raise ucp_profiles.Incompatible('No compatible payment handler')
        ucp.validate_request('complete',checkout);operation(meta,id,'complete',checkout);q=read(id);bound(q)
        if q['checkout']['status']!='ready_for_complete':raise ValueError('Checkout is not ready')
        try:
            chain=checkout['ap2']['checkout_mandate'];instruments=checkout['payment']['instruments']
            handlers=ucp_profiles.ACTIVE.get().handlers
            allowed={h['id'] for group in handlers.values() for h in group}
            if len(instruments)!=1 or instruments[0]['handler_id'] not in allowed:raise ValueError('Unsupported payment handler')
            payment=instruments[0]['credential']['token']
            service.complete(id,chain,payment)
            return response(id)
        except (ValueError,KeyError,TypeError) as exc:
            token=create_receipt('checkout',service.signing_key,service.id,closed_reference(checkout.get('ap2',{}).get('checkout_mandate','')),success=False,description='Checkout authorization or conditions rejected')
            evidence={'error':'invalid_mandate','checkout_receipt':token}
            from b2b_poc.payment_demo import PaymentRejected
            if isinstance(exc,PaymentRejected):evidence.update(payment_receipt=exc.receipt,payment_receipt_issuer=exc.issuer)
            q['rejection']=evidence
            with db() as c:c.execute('UPDATE quotes SET data=? WHERE id=? AND merchant=?',(json.dumps(q),id,service.id))
            value=copy.deepcopy(q['checkout']);value['messages']=[{'type':'error','code':'mandate_scope_mismatch','severity':'recoverable','content':'Checkout authorization or payment conditions rejected'}]
            return ucp.sign_checkout(value,service.signing_key)
    @mcp.tool()
    @serialized
    @ucp_profiles.operation(service.id,ucp.CHECKOUT)
    def cancel_checkout(meta:dict,id:str)->dict:
        operation(meta,id,'cancel',{});q=read(id);bound(q)
        if order_for(id):raise ValueError('An order exists; reconcile payment instead of cancelling checkout')
        q['checkout']['status']='canceled';ucp.sign_checkout(q['checkout'],service.signing_key)
        with db() as c:c.execute('UPDATE quotes SET data=? WHERE id=? AND merchant=?',(json.dumps(q),id,service.id))
        return q['checkout']
    @mcp.tool()
    def get_checkout_evidence(id:str)->dict:
        """Application receipt retrieval; returns standard AP2 artifacts."""
        q=read(id)
        return q.get('rejection') or order_for(id) or {'status':'not_executed','checkout_jwt':q['checkout_jwt']}
