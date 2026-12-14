from b2b_poc import tests as _isolated_test_storage
import unittest
from unittest.mock import AsyncMock, patch
from b2b_poc import agent, truewerk

class TruewerkTests(unittest.IsolatedAsyncioTestCase):
    async def test_mutating_tools_are_blocked_before_network(self):
        for tool in ('create_cart','update_cart','create_checkout','complete_checkout','place_order'):
            with self.assertRaisesRegex(ValueError,'read-only'):
                await truewerk.catalog_call(tool,{})

    async def test_queries_do_not_forward_buyer_context(self):
        result=truewerk.safe_query('work pants for Jane Smith jane@example.org at PrivateStreet 12345 secret-token')
        self.assertEqual(result,'work pants')
        self.assertIsNone(truewerk.safe_url('javascript:alert(1)'))
        self.assertIsNone(truewerk.safe_url('https://truewerk.com/cart/1'))
        self.assertEqual(truewerk.safe_url('https://truewerk.com/products/example'),'https://truewerk.com/products/example')

    async def test_only_query_is_saved_results_refresh_each_time(self):
        agent.init()
        session=agent.create_session()
        result=agent.search_clothing(session['id'],'work pants')
        first={'query':'work pants','products':[{'id':'example','price':{'amount':1200,'currency':'USD'}}],'read_only':True}
        second={'query':'work pants','products':[{'id':'example','price':{'amount':1300,'currency':'USD'}}],'read_only':True}
        with patch.object(truewerk,'search',AsyncMock(side_effect=[first,second])) as search:
            a=await agent.hydrate_live_catalog(result)
            b=await agent.hydrate_live_catalog(agent.public(agent.read(session['id'])))
        self.assertEqual(search.await_count,2)
        self.assertEqual(a['history'][-1]['data']['live']['products'][0]['price']['amount'],1200)
        self.assertEqual(b['history'][-1]['data']['live']['products'][0]['price']['amount'],1300)
        stored=agent.read(session['id'])['history'][-1]['data']
        self.assertEqual(stored,{'query':'work pants'})

    async def test_workwear_cannot_enter_purchase_authorization(self):
        agent.init()
        session=agent.create_session()
        agent.update_scope(session['id'],{'requirements':[{'id':'clothing','category':'workwear','name':'Werkbroeken','qty':5}]})
        with patch.object(agent,'catalogs',AsyncMock(return_value=[])):
            with self.assertRaisesRegex(ValueError,'TRUEWERK'):
                await agent.review(session['id'])
        with self.assertRaises(ValueError):await agent.execute(session['id'])

    async def test_live_failure_is_explicit_and_not_persisted(self):
        agent.init();session=agent.create_session()
        result=agent.search_clothing(session['id'])
        with patch.object(truewerk,'search',AsyncMock(side_effect=ValueError('offline'))):
            result=await agent.hydrate_live_catalog(result)
        self.assertTrue(result['history'][-1]['data']['live_error'])
        self.assertNotIn('live_error',agent.read(session['id'])['history'][-1]['data'])


    async def test_dynamic_options_never_accept_merchant_defaults_as_consent(self):
        product={'id':'gid://shopify/Product/1','options':[{'name':'Color','values':[{'label':'Black'},{'label':'Olive'}]},{'name':'Waist','values':[{'label':'32'}]}],
            'selected':[{'name':'Color','label':'Black'},{'name':'Waist','label':'32'}],
            'variants':[{'id':'variant-1','sku':'P-32-BK','available':True,'options':[{'name':'Color','label':'Black'},{'name':'Waist','label':'32'}]}]}
        empty=truewerk.selection_state(product,[])
        self.assertFalse(empty['complete']);self.assertEqual(empty['missing'],['Color','Waist'])
        chosen=[{'name':'Color','label':'Black'},{'name':'Waist','label':'32'}]
        self.assertTrue(truewerk.selection_state(product,chosen)['complete'])
        self.assertIsNone(truewerk.selection_state(product,[{'name':'Color','label':'Olive'},{'name':'Waist','label':'32'}])['variant'])
        with self.assertRaises(ValueError):truewerk.selection_state(product,[{'name':'Color','label':'secret-user-input'}])
        # No clothing-specific names required: a supplier can introduce new axes.
        product['options']=[{'name':'Voltage','values':[{'label':'230V'}]}]
        product['variants'][0]['options']=[{'name':'Voltage','label':'230V'}]
        self.assertTrue(truewerk.selection_state(product,[{'name':'Voltage','label':'230V'}])['complete'])

    async def test_configuration_revalidates_and_stores_only_buyer_choices(self):
        import copy
        agent.init();sid=agent.create_session()['id']
        product={'id':'gid://shopify/Product/1','name':'Example','options':[{'name':'Size','values':[{'label':'M'},{'label':'L'}]}],
            'variants':[{'id':'gid://shopify/ProductVariant/11','sku':'EX-M','available':True,'price':{'amount':1000,'currency':'USD'},'options':[{'name':'Size','label':'M'}]}]}
        with patch.object(truewerk,'details',AsyncMock(return_value=product)):
            opened=await agent.configure_clothing(sid,0,product['id'],[])
            with self.assertRaises(ValueError):await agent.configure_clothing(sid,opened['revision'],product['id'],[],quantity=1,confirm=True)
            with self.assertRaises(ValueError):await agent.configure_clothing(sid,opened['revision'],product['id'],[{'name':'Size','label':'L'}],quantity=1,confirm=True)
            confirmed=await agent.configure_clothing(sid,opened['revision'],product['id'],[{'name':'Size','label':'M'}],quantity=2,confirm=True)
            self.assertTrue(confirmed['history'][-1]['data']['confirmed'])
            self.assertFalse(confirmed.get('wallet_request_id'))
            stored=agent.read(sid)['history'][-1]['data']
            self.assertNotIn('live',stored);self.assertNotIn('price',stored)
            self.assertEqual(stored['quantity'],2)
            self.assertEqual(stored['variant_id'],'gid://shopify/ProductVariant/11')
            with self.assertRaises(ValueError):await agent.configure_clothing(sid,0,product['id'],[])
        unavailable=copy.deepcopy(product);unavailable['variants'][0]['available']=False
        with patch.object(truewerk,'details',AsyncMock(return_value=unavailable)):
            with self.assertRaises(ValueError):await agent.configure_clothing(sid,confirmed['revision'],product['id'],[{'name':'Size','label':'M'}],quantity=2,confirm=True)


    async def test_product_intake_precedes_supplier_and_catalog(self):
        from b2b_poc import clothing_guidance
        agent.init();sid=agent.create_session()['id']
        with patch.object(truewerk,'search',AsyncMock()) as search:
            broad=await clothing_guidance.handle(sid,'kan ik ook kleding bestellen?')
            self.assertEqual(broad['history'][-1]['kind'],'clothing_guidance')
            self.assertNotIn('TRUEWERK',str(broad['history'][-1]))
            self.assertFalse(any(m.get('kind')=='live_catalog' for m in broad['history']))
            category=await clothing_guidance.handle(sid,'werkbroeken')
            self.assertEqual(category['history'][-1]['data']['stage'],'use')
            self.assertNotIn('TRUEWERK',str(category['history'][-1]))
            search.assert_not_awaited()
            narrowed=await clothing_guidance.handle(sid,'voor buitenwerk in koud en nat weer')
            self.assertEqual(narrowed['history'][-1]['kind'],'live_catalog')
            query=narrowed['history'][-1]['data']['query']
            for term in ('pants','outdoor','cold','rain'):self.assertIn(term,query)
            self.assertNotIn('TRUEWERK',str(narrowed['history'][-1]))
            self.assertEqual(sum(m['role']=='user' for m in narrowed['history']),3)
