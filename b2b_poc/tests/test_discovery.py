from b2b_poc import tests as _isolated_test_storage
import unittest
from unittest.mock import AsyncMock,patch
from b2b_poc import agent,discovery,truewerk

class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        agent.init();self.sid=agent.create_session()['id']

    async def test_early_choice_needs_no_category_or_store(self):
        result=await agent.chat(self.sid,'Koop hardloopschoenen, maat 45, voor maximaal €150')
        data=result['history'][-1]['data']
        self.assertEqual(result['history'][-1]['kind'],'global_search')
        self.assertEqual(data['mode'],'');self.assertEqual(data['size'],'45');self.assertEqual(data['budget'],'150')
        self.assertEqual(data['shops'],'');self.assertNotIn('category',data)

    async def test_open_modes_search_global_without_merchants_and_do_not_authorize(self):
        raw={'products':[{'id':'x','title':'Runner','variants':[{'url':'https://new-store.example/products/runner','seller':{'name':'New store'},'price':{'amount':9900,'currency':'EUR'},'options':[{'name':'Size','label':'UK 7'}]}]}]}
        for mode,query in [('free','running shoes'),('product','Nike Pegasus 41')]:
            with patch.object(discovery,'identified_candidate',AsyncMock(return_value={'identity':{'status':'identified','identifiers':{'gtin':'4006381333931'}},'selected':[]})), patch.object(truewerk,'catalog_call',AsyncMock(return_value=raw)) as call:
                result=await discovery.search(self.sid,mode,query,size='45',budget=150,shops='ignored.example')
                args=call.call_args
                self.assertEqual(args.kwargs['endpoint'],discovery.ENDPOINT)
                self.assertNotIn('merchant',str(args.args[1]))
                self.assertEqual(args.args[1]['context']['currency'],'EUR')
                data=result['history'][-1]['data']
                self.assertEqual(data['live']['products'][0]['offers'][0]['seller'],'New store')
                self.assertNotIn('live',agent.read(self.sid)['history'][-1]['data'])
                self.assertFalse(result.get('wallet_request_id'));self.assertEqual(result['status'],'draft')

    async def test_specific_stores_filter_without_substring_bypass(self):
        raw={'products':[{'title':'Runner','variants':[{'url':'https://nike.com.evil.example/products/x'},{'url':'https://www.nike.com/products/x','seller':{'name':'Nike'}}]}]}
        with patch.object(discovery,'identified_candidate',AsyncMock(return_value={'identity':{'status':'identified','identifiers':{'gtin':'4006381333931'}},'selected':[]})), patch.object(truewerk,'catalog_call',AsyncMock(return_value=raw)):
            result=await discovery.search(self.sid,'specific','running shoes',shops='nike.com')
        offers=result['history'][-1]['data']['live']['products'][0]['offers']
        self.assertEqual(len(offers),1);self.assertEqual(offers[0]['seller'],'Nike')
        with self.assertRaises(ValueError):await discovery.search(self.sid,'specific','running shoes')

    async def test_failure_does_not_invent_candidates(self):
        with patch.object(truewerk,'catalog_call',AsyncMock(side_effect=ValueError('offline'))):
            result=await discovery.search(self.sid,'free','rain jacket')
        data=result['history'][-1]['data'];self.assertTrue(data['error']);self.assertNotIn('live',data)
        self.assertIsNone(discovery.safe_link('javascript:alert(1)'))

    async def test_exact_configuration_requires_all_explicit_options_and_reference(self):
        product={'id':'gid://shopify/p/example1','name':'Runner','options':[
            {'name':'Color','values':[{'label':'White'}]}, {'name':'Size','values':[{'label':'UK 7'},{'label':'UK 8'}]}],
            'variants':[{'id':'gid://shopify/ProductVariant/1','sku':'REAL-7-W','identifiers':{'gtin':'4006381333931'},'identity_sources':[{'url':'https://example.org/product','method':'storefront_variant'}],'available':True,'options':[{'name':'Color','label':'White'},{'name':'Size','label':'UK 7'}],'seller':{'name':'Example'}}]}
        with patch.object(truewerk,'catalog_call',AsyncMock(return_value={'products':[]})):
            await discovery.search(self.sid,'free','running shoes',size='45')
        selected=[{'name':'Color','label':'White'},{'name':'Size','label':'UK 7'}]
        with patch.object(discovery,'product_details',AsyncMock(return_value=product)):
            opened=await discovery.configure(self.sid,0,product['id'],[])
            self.assertEqual(opened['history'][-1]['data']['selected'],[])
            with self.assertRaises(ValueError):await discovery.configure(self.sid,1,product['id'],[],confirm=True)
            with self.assertRaises(ValueError):await discovery.configure(self.sid,1,product['id'],selected,variant_id='unknown',confirm=True)
            chosen=await discovery.configure(self.sid,1,product['id'],selected,variant_id=product['variants'][0]['id'],confirm=True)
            self.assertTrue(chosen['history'][-1]['data']['confirmed'])
            self.assertEqual(chosen['history'][-1]['data']['live']['variants'][0]['sku'],'REAL-7-W')
            stored=agent.read(self.sid)['discovery_selection']
            self.assertEqual(stored['selected'],selected);self.assertNotIn('live',stored)
            self.assertFalse(chosen.get('wallet_request_id'))
            with self.assertRaises(ValueError):await discovery.configure(self.sid,1,product['id'],selected)

    async def test_no_metadata_or_incomplete_axes_cannot_be_exact(self):
        p={'options':[],'variants':[{'id':'1','options':[]}]}
        self.assertEqual(discovery.matching_variants(p,[]),[])
        p['options']=[{'name':'Color','values':[{'label':'White'}]}]
        self.assertEqual(discovery.matching_variants(p,[]),[])
        with self.assertRaises(ValueError):discovery.matching_variants(p,[{'name':'Color','label':'Invented'}])

    async def test_product_sheet_keeps_universal_identifiers_separate_from_sku(self):
        p=discovery.normalize_detail({'id':'gid://shopify/p/example1','title':'Runner',
            'media':[{'type':'image','url':'https://cdn.shopify.com/front.jpg'},{'type':'image','url':'https://cdn.shopify.com/back.jpg'}],
            'metadata':{'tech_specs':['Weight: 240 g']},'variants':[{'id':'v1','sku':'SHOP-123','barcode':'4006381333931','mpn':'MFR-45-WHITE'}]})
        self.assertEqual(len(p['images']),2)
        self.assertEqual(p['specifications'],['Weight: 240 g'])
        self.assertEqual(p['variants'][0]['identifiers'],{'gtin':'4006381333931','mpn':'MFR-45-WHITE'})
        self.assertEqual(discovery.article_identifiers({'sku':'SHOP-123','barcode':'4006381333932'}),{})

    async def test_multiple_matching_references_remain_selectable(self):
        p={'options':[{'name':'Cosmetic condition','values':[{'label':'Good'}]}],
           'variants':[{'id':'a','options':[{'name':'Cosmetic condition','label':'Good'}]},
                       {'id':'b','options':[{'name':'Cosmetic condition','label':'Good'}]}]}
        self.assertEqual(len(discovery.matching_variants(p,[{'name':'Cosmetic condition','label':'Good'}])),2)

    async def test_confirmation_blocked_without_source_backed_identity(self):
        product={'id':'gid://shopify/p/unidentified','name':'Book','options':[{'name':'Format','values':[{'label':'Paperback'}]}],
            'variants':[{'id':'v1','available':True,'options':[{'name':'Format','label':'Paperback'}]}]}
        with patch.object(truewerk,'catalog_call',AsyncMock(return_value={'products':[]})):
            await discovery.search(self.sid,'free','book')
        with patch.object(discovery,'product_details',AsyncMock(return_value=product)):
            with self.assertRaisesRegex(ValueError,'Identificatie nog niet compleet'):
                await discovery.configure(self.sid,0,product['id'],[{'name':'Format','label':'Paperback'}],variant_id='v1',confirm=True)
        self.assertEqual(agent.read(self.sid)['revision'],0)

    async def test_unidentified_products_remain_browsable_before_confirmation(self):
        raw={'products':[{'id':'known','title':'Identified','variants':[]},{'id':'unknown','title':'Unknown','variants':[]}]}
        supported={'identity':{'status':'identified','identifiers':{'isbn':'9780306406157'},'sources':[{'url':'https://books.example/edition'}]},'selected':[{'name':'Format','label':'Paperback'}]}
        with patch.object(truewerk,'catalog_call',AsyncMock(return_value=raw)),patch.object(discovery,'identified_candidate',AsyncMock(side_effect=[supported,None])):
            result=await discovery.search(self.sid,'free','book')
        live=result['history'][-1]['data']['live']
        self.assertEqual([p['id'] for p in live['products']],['known','unknown'])
        self.assertFalse(live['identity_required'])
        self.assertEqual(live['identity_stage'],'confirmation')
        with patch.object(truewerk,'catalog_call',AsyncMock(return_value=raw)),patch.object(discovery,'identified_candidate',AsyncMock(return_value=None)):
            result=await discovery.search(self.sid,'free','book')
        self.assertEqual(len(result['history'][-1]['data']['live']['products']),2)
        self.assertNotIn('live',agent.read(self.sid)['history'][-1]['data'])
