"""Persistent backend monitoring; independent of browser activity."""
import asyncio
import json
import os
import time
from b2b_poc import agent
from b2b_poc.merchant import db
from b2b_poc.protocol import public_key, verify_jwt

INTERVAL=max(1,int(os.environ.get('DELTA_MONITOR_INTERVAL','5')))


async def delivery_tick(session_id):
    s=agent.read(session_id)
    if s['status']!='completed' or not s.get('delivery') or s['delivery']['status']=='delivered':return
    from b2b_poc.ucp_catalog import validate
    resource=await agent.call(s['order']['merchant_id'],'get_order',{'meta':agent.ucp_meta(),'id':s['order']['order_id']})
    validate('order',None,resource)
    evidence=await agent.call(s['order']['merchant_id'],'get_order_evidence',{'meta':agent.ucp_meta(),'id':s['order']['order_id']})
    update=evidence['delivery']
    verified=verify_jwt(update['fulfillment_jwt'],public_key(s['order']['merchant_id']))
    if verified!={k:v for k,v in update.items() if k!='fulfillment_jwt'}:raise ValueError('Invalid delivery signature')
    if update['order_id']!=s['order']['order_id']:raise ValueError('Wrong delivery order')
    from b2b_poc.ucp_order import validate_against_evidence
    validate_against_evidence(resource,s['order'],update)
    previous=s['delivery']['status']
    s['delivery']={k:v for k,v in update.items() if k!='fulfillment_jwt'}
    if previous!=s['delivery']['status']:
        label={'confirmed':('bevestigd','confirmed'),'shipped':('verzonden','shipped'),'delivered':('bezorgd','delivered')}[s['delivery']['status']]
        agent.add_message(s,f"Demo-levering {label[0]}: bestelling {s['order']['order_id']}. Dit is een simulatie; er wordt geen fysiek product verstuurd.",
            f"Demo delivery {label[1]}: order {s['order']['order_id']}. This is simulated; no physical product is shipped.",'delivery',s['delivery'])
    agent.save(s)


async def tick():
    with db() as connection:
        sessions=[json.loads(row['data']) for row in connection.execute('SELECT data FROM sessions')]
    for snapshot in sessions:
        sid=snapshot['id']
        async with agent.LOCK:
            current=agent.read(sid)
            try:
                if current.get('wallet_request_id') and current['status']!='completed':
                    agent.sync_wallet(sid);current=agent.read(sid)
                if current['status']=='payment_pending':
                    await agent.execute(sid)
                elif current['status']=='authorized' and (current['scope'].get('purchase_mode')=='price_watch' or current.get('authorization',{}).get('source')=='business_wallet'):
                    if current.get('authorization',{}).get('expires_at',0)<=time.time():
                        current.setdefault('monitoring',{}).update(active=False,state='expired',last_checked_at=int(time.time()))
                        agent.save(current);continue
                    await agent.execute(sid)
                elif current['status']=='completed' and current.get('delivery'):
                    await delivery_tick(sid)
            except Exception as exc:
                current=agent.read(sid)
                if current['status']=='authorized':
                    current.setdefault('monitoring',{}).update(active=True,state='retrying',last_checked_at=int(time.time()),error=type(exc).__name__)
                    agent.save(current)


async def run():
    while True:
        await tick()
        from b2b_poc import storefront
        try:await asyncio.to_thread(storefront.tick)
        except Exception:storefront.logging_warning()
        await asyncio.sleep(INTERVAL)
