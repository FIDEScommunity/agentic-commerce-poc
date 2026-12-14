"""Catalog and order wire contracts against unchanged published UCP schemas."""
from b2b_poc import tests as _storage
import unittest,copy
from unittest.mock import patch
from fastmcp import Client
from b2b_poc import agent,ucp,ucp_catalog,ucp_order,monitor
from b2b_poc.tests import test_flow
from b2b_poc.merchant import MERCHANT_IDS,db

class CatalogTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_flow.FlowTests.asyncSetUp
    approved=test_flow.FlowTests.approved
    wallet_approve=test_flow.FlowTests.wallet_approve
    async def call(self,mid,tool,catalog=None,**kwargs):
        async with Client(self.servers[mid]) as client:
            return (await client.call_tool(tool,{'meta':agent.ucp_meta(),**({'catalog':catalog} if catalog is not None else {}),**kwargs})).data

    async def test_both_catalogs_pagination_and_native_tools(self):
        for mid in MERCHANT_IDS:
            seen=[];request={'pagination':{'limit':7}}
            while True:
                value=await self.call(mid,'search_catalog',request)
                ucp_catalog.validate('catalog_search','search_response',value)
                seen += [p['id'] for p in value['products']]
                if not value['pagination']['has_next_page']:break
                request['pagination']['cursor']=value['pagination']['cursor']
            self.assertEqual(len(seen),len(self.services[mid].products));self.assertEqual(len(set(seen)),len(seen))
            async with Client(self.servers[mid]) as client:
                tools={t.name for t in await client.list_tools()}
            self.assertTrue({'search_catalog','lookup_catalog','get_product','get_order'} <= tools)
            missing=await self.call(mid,'get_order',id='not-an-order')
            ucp.validate('shopping/types/error_response',missing)
            self.assertFalse({'search_inventory','check_product','get_payment_status','get_fulfillment','get_merchant_info'} & tools)

    async def test_category_and_price_filters_are_combined(self):
        for mid in MERCHANT_IDS:
            value=await self.call(mid,'search_catalog',{'context':{'currency':'EUR'},'filters':{'categories':['chairs'],'price':{'min':20000,'max':50000}},'pagination':{'limit':100}})
            self.assertTrue(value['products'])
            for p in value['products']:
                self.assertEqual(p['categories'][0]['value'],'chairs')
                self.assertTrue(20000 <= p['variants'][0]['price']['amount'] <= 50000)
            with self.assertRaises(Exception):await self.call(mid,'search_catalog',{'filters':{'invented_constraint':True}})

    async def test_lookup_correlation_missing_and_single_detail(self):
        for mid in MERCHANT_IDS:
            sku=next(iter(self.services[mid].products));pid='product:'+sku
            result=await self.call(mid,'lookup_catalog',{'ids':[pid,sku,'not-a-product']})
            ucp_catalog.validate('catalog_lookup','lookup_response',result)
            self.assertEqual(len(result['products']),1)
            self.assertEqual(result['products'][0]['variants'][0]['inputs'],[{'id':pid,'match':'featured'},{'id':sku,'match':'exact'}])
            self.assertEqual(result['messages'][0]['code'],'not_found')
            result=await self.call(mid,'get_product',{'id':pid})
            fixed=await self.call(mid,'get_product',{'id':sku,'selected':[{'name':'Color','label':'Impossible'}]})
            self.assertEqual(fixed['product']['selected'],[])
            self.assertEqual(fixed['product']['variants'][0]['id'],sku)
            local=ucp_catalog.local_product(result['product'],mid);old=self.services[mid].product(sku)
            for key in ('item_id','name','stock','specifications','unit_price_minor','category','currency'):
                self.assertEqual(local[key],old[key],key)
            missing=await self.call(mid,'get_product',{'id':'missing'})
            ucp.validate('shopping/types/error_response',missing)

    async def test_live_price_stock_and_cursor_binding(self):
        for mid in MERCHANT_IDS:
            sku=next(iter(self.services[mid].products))
            first=await self.call(mid,'search_catalog',{'pagination':{'limit':1}})
            with self.assertRaises(Exception):await self.call(mid,'search_catalog',{'query':'different','pagination':{'cursor':first['pagination']['cursor']}})
            with db() as c:c.execute('UPDATE stock SET price=12345,qty=0 WHERE merchant=? AND sku=?',(mid,sku))
            result=await self.call(mid,'get_product',{'id':sku})
            variant=result['product']['variants'][0]
            self.assertEqual(variant['price']['amount'],12345);self.assertFalse(variant['availability']['available'])
            self.assertEqual(ucp_catalog.local_product(result['product'],mid)['stock'],0)

    async def test_order_schema_and_delivery_keep_working(self):
        await self.approved();await agent.execute(self.sid)
        state=agent.read(self.sid);mid=state['order']['merchant_id'];oid=state['order']['order_id']
        with patch('b2b_poc.merchant.time.time',return_value=state['order']['created_at']+100):
            resource=await self.call(mid,'get_order',id=oid)
            ucp_catalog.validate('order',None,resource)
            self.assertEqual(resource['id'],oid);self.assertEqual(resource['fulfillment']['events'][-1]['type'],'delivered')
            self.assertTrue(all(l['status']=='fulfilled' for l in resource['line_items']))
            evidence=await self.call(mid,'get_order_evidence',id=oid)
            ucp_order.validate_against_evidence(resource,evidence['order'],evidence['delivery'])
            altered=copy.deepcopy(resource);altered['totals'][-1]['amount']+=1
            with self.assertRaisesRegex(ValueError,'amount mismatch'):ucp_order.validate_against_evidence(altered,evidence['order'])
            await monitor.delivery_tick(self.sid)
        self.assertEqual(agent.read(self.sid)['delivery']['status'],'delivered')

    async def test_end_to_end_order_at_each_merchant(self):
        initial=copy.deepcopy(agent.read(self.sid)['scope'])
        for index,mid in enumerate(MERCHANT_IDS):
            if index:self.sid=agent.create_session()['id']
            agent.update_scope(self.sid,{**initial,'allowed_merchant_ids':[mid]})
            await self.approved();result=await agent.execute(self.sid)
            self.assertEqual(result['status'],'completed')
            self.assertEqual(result['order']['merchant_id'],mid)
            order=await self.call(mid,'get_order',id=result['order']['order_id'])
            ucp_catalog.validate('order',None,order)
            self.assertEqual(sum(l['quantity']['total'] for l in order['line_items']),10)
            self.assertGreater(order['totals'][-1]['amount'],0)
            self.assertIn('checkout_receipt',{m['kind'] for m in result['mandates']})
        with db() as c:self.assertEqual(c.execute('SELECT count(*) FROM orders').fetchone()[0],2)
