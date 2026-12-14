"""Pinned standard checkout shapes, signatures and lifecycle regressions."""
from b2b_poc import tests as _storage
import copy,unittest,uuid
from fastmcp import Client
from b2b_poc import agent,ucp
from b2b_poc.models import Scope
from b2b_poc.protocol import public_key
from b2b_poc.tests import test_flow

class UCPTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_flow.FlowTests.asyncSetUp
    approved=test_flow.FlowTests.approved
    wallet_approve=test_flow.FlowTests.wallet_approve
    async def call(self,tool,**args):
        async with Client(self.servers['dutch_office_store']) as client:
            return (await client.call_tool(tool,args)).data
    def meta(self):return {'ucp-agent':{'profile':ucp.PROFILE},'idempotency-key':str(uuid.uuid4())}
    def cart(self):return {'line_items':[{'item':{'id':'CHR-F200-BK'},'quantity':2}],'fulfillment':ucp.shipping_request(Scope(**agent.read(self.sid)['scope']))}

    async def test_leeuwarden_service_area_and_address_update(self):
        for mid in ('dutch_office_store','tulip_office_store'):
            async with Client(self.servers[mid]) as client:
                cart=self.cart()
                if mid=='tulip_office_store':cart['line_items'][0]['item']['id']=next(iter(self.services[mid].products))
                cart['fulfillment']['methods'][0]['destinations'][0].update(address_locality='Leeuwarden',postal_code='8911AA')
                c=(await client.call_tool('create_checkout',{'meta':self.meta(),'checkout':cart})).data
                ucp.validate('shopping/checkout',c)
                self.assertEqual(c['status'],'ready_for_complete' if mid=='dutch_office_store' else 'incomplete')
                if mid=='tulip_office_store':
                    self.assertEqual(c['messages'][0]['code'],'address_undeliverable')
                    self.assertEqual(c['fulfillment']['methods'][0]['groups'][0]['options'],[])
                    cart['fulfillment']['methods'][0]['destinations'][0].update(address_locality='Utrecht',postal_code='3511AA',street_address='Teststraat 1')
                    cart['fulfillment']['methods'][0].update(id='shipping',line_item_ids=['li_0'])
                    updated=(await client.call_tool('update_checkout',{'meta':self.meta(),'id':c['id'],'checkout':cart})).data
                    self.assertEqual(updated['status'],'ready_for_complete')

    async def test_agent_excludes_unserviceable_store(self):
        agent.update_scope(self.sid,{'delivery_address':'Teststraat 1, 8911 AA Leeuwarden'})
        state=await agent.compare(self.sid)
        by_id={c['merchant_id']:c for c in state['comparisons']}
        self.assertEqual(by_id['tulip_office_store']['error'],'address_undeliverable')
        self.assertNotIn('error',by_id['dutch_office_store'])
        await self.approved()
        state=await agent.execute(self.sid)
        self.assertEqual(state['order']['merchant_id'],'dutch_office_store')
        self.assertEqual(state['order']['status'],'completed')

    async def test_execution_rechecks_delivery_and_keeps_other_store(self):
        from unittest.mock import patch
        await self.approved()
        with patch.object(ucp,'delivers_to',side_effect=lambda mid,d:mid=='dutch_office_store'):
            state=await agent.execute(self.sid)
        self.assertEqual(state['order']['merchant_id'],'dutch_office_store')
        self.assertEqual(agent.read(self.sid)['delivery_exclusions']['tulip_office_store']['code'],'address_undeliverable')

    async def test_no_deliverable_store_does_not_order(self):
        from unittest.mock import patch
        from b2b_poc.merchant import db
        await self.approved()
        with patch.object(ucp,'delivers_to',return_value=False):
            with self.assertRaisesRegex(ValueError,'No valid checkout'):await agent.execute(self.sid)
        with db() as c:self.assertEqual(c.execute('SELECT count(*) FROM orders').fetchone()[0],0)

    async def test_frankfurt_service_area_and_agent_order(self):
        destination={'street_address':'Teststrasse 1','address_locality':'Frankfurt am Main','postal_code':'60311','address_country':'DE'}
        for mid in ('dutch_office_store','tulip_office_store'):
            async with Client(self.servers[mid]) as client:
                cart=self.cart();cart['line_items'][0]['item']['id']=next(iter(self.services[mid].products))
                cart['fulfillment']['methods'][0]['destinations'][0].update(destination)
                c=(await client.call_tool('create_checkout',{'meta':self.meta(),'checkout':cart})).data
                ucp.validate('shopping/checkout',c)
                self.assertEqual(c['status'],'ready_for_complete' if mid=='dutch_office_store' else 'incomplete')
                if mid=='tulip_office_store':self.assertEqual(c['messages'][0]['code'],'address_undeliverable')
        self.assertFalse(ucp.delivers_to('dutch_office_store',{**destination,'address_locality':'Berlin','postal_code':'10115'}))
        self.assertFalse(ucp.delivers_to('dutch_office_store',{**destination,'address_locality':'Frankfurt (Oder)','postal_code':'15230'}))
        agent.update_scope(self.sid,{'delivery_address':'Teststrasse 1, 60311 Frankfurt am Main, Germany','delivery_country':'DE','shipping_address':destination})
        await self.approved()
        state=await agent.execute(self.sid)
        self.assertEqual(state['order']['merchant_id'],'dutch_office_store')
        self.assertEqual(ucp.selected_destination(state['order'])['address_country'],'DE')

    async def test_standard_checkout_and_signed_destination(self):
        c=await self.call('create_checkout',meta=self.meta(),checkout=self.cart())
        self.assertEqual(c['status'],'ready_for_complete')
        self.assertFalse({'office_policy','delivery_address','delivery_by','nonce'} & c.keys())
        ucp.validate('shopping/checkout',c);ucp.validate('shopping/types/fulfillment',c['fulfillment'])
        self.assertEqual(ucp.decode_checkout(ucp.checkout_jwt(c),public_key('dutch_office_store')),c)
        altered=copy.deepcopy(c);altered['fulfillment']['methods'][0]['destinations'][0]['street_address']='Another address'
        with self.assertRaises(Exception):ucp.decode_checkout(ucp.checkout_jwt(altered),public_key('dutch_office_store'))
        evidence=await self.call('get_checkout_evidence',id=c['id'])
        self.assertEqual(ucp.decode_checkout(evidence['checkout_jwt'],public_key('dutch_office_store')),c)
        from b2b_poc.protocol import verify_jwt
        self.assertIn('ap2',verify_jwt(evidence['checkout_jwt'],public_key('dutch_office_store')))
        self.assertEqual(await self.call('get_checkout',meta=self.meta(),id=c['id']),c)

    async def test_incomplete_update_and_cancel(self):
        cart=self.cart();cart.pop('fulfillment')
        c=await self.call('create_checkout',meta=self.meta(),checkout=cart)
        self.assertEqual(c['status'],'incomplete')
        updated=self.cart();updated['fulfillment']['methods'][0].update(id='shipping',line_item_ids=['li_0'])
        c=await self.call('update_checkout',meta=self.meta(),id=c['id'],checkout=updated)
        self.assertEqual(c['status'],'ready_for_complete')
        meta=self.meta()
        cancelled=await self.call('cancel_checkout',meta=meta,id=c['id'])
        self.assertEqual(cancelled['status'],'canceled')
        self.assertEqual((await self.call('cancel_checkout',meta=meta,id=c['id']))['status'],'canceled')
        with self.assertRaises(Exception):await self.call('update_checkout',meta=self.meta(),id=c['id'],checkout=self.cart())

    async def test_reject_unknown_profile_and_custom_fields(self):
        with self.assertRaises(Exception):await self.call('create_checkout',meta={'ucp-agent':{'profile':'https://unprovisioned.example/profile'}},checkout=self.cart())
        cart=self.cart();cart['office_policy']={}
        with self.assertRaises(Exception):await self.call('create_checkout',meta=self.meta(),checkout=cart)

    async def test_idempotency_key_bound_to_operation(self):
        a=await self.call('create_checkout',meta=self.meta(),checkout=self.cart())
        b=await self.call('create_checkout',meta=self.meta(),checkout=self.cart())
        meta=self.meta();await self.call('cancel_checkout',meta=meta,id=a['id'])
        with self.assertRaises(Exception):await self.call('cancel_checkout',meta=meta,id=b['id'])

    async def test_profile_publishes_only_implemented_capabilities(self):
        p=ucp.profile('dutch_office_store')
        self.assertEqual(set(p['ucp']['capabilities']),{ucp.CHECKOUT,ucp.FULFILLMENT,ucp.AP2,'dev.ucp.shopping.catalog.search','dev.ucp.shopping.catalog.lookup','dev.ucp.shopping.order'})
        self.assertEqual(p['signing_keys'][0]['kid'],public_key('dutch_office_store').key_id)
        for name in ('create_checkout','get_checkout','update_checkout','complete_checkout','cancel_checkout'):
            async with Client(self.servers['dutch_office_store']) as client:self.assertIn(name,[t.name for t in await client.list_tools()])

    async def test_older_grant_execution_requires_new_approval(self):
        review=await agent.review(self.sid)
        test_flow.FlowTests.wallet_approve(self,self.sid,review['review_hash'])
        state=agent.read(self.sid);state['mandate_id']='dw_historical_before_ucp'
        agent.save(state)
        with self.assertRaisesRegex(ValueError,'new approval'):await agent.execute(self.sid)
