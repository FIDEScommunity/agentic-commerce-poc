from b2b_poc import tests as _isolated_test_storage
import unittest,copy
from datetime import timedelta
from b2b_poc import agent,discovery,reference_products,wallet_core
from b2b_poc.tests import test_flow
from b2b_poc.models import Scope, Line,ProductIdentity,Requirement,specification_matches
from b2b_poc.protocol import today,verify_open

class ReferenceProductTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):await test_flow.FlowTests.asyncSetUp(self)

    async def test_all_four_real_examples_reach_signed_mandate_and_simulated_payment(self):
        for record in reference_products.records():
            with self.subTest(product=record['id']):
                sid=agent.create_session()['id'];pid='reference:'+record['id']
                found=await discovery.search(sid,'free',record['brand'],reference_only=True)
                self.assertIn(pid,[p['id'] for p in found['history'][-1]['data']['live']['products']])
                opened=await discovery.configure(sid,0,pid,[])
                selected=[{'name':k,'label':v} for k,v in record['configuration'].items()]
                confirmed=await discovery.configure(sid,opened['revision'],pid,selected,variant_id=pid+':exact',confirm=True)
                brief=await discovery.reference_to_brief(sid,confirmed['revision'],pid)
                self.assertEqual(brief['scope']['requirements'][0]['product_identity']['identifiers'],record['identifiers'])
                self.assertTrue(brief['history'][-1]['data']['offer_simulation'])
                displayed=next(m for m in brief['history'] if m.get('kind')=='global_configuration')
                self.assertIn('live',displayed['data'])
                stored=next(m for m in agent.read(sid)['history'] if m.get('kind')=='global_configuration')
                self.assertNotIn('live',stored['data'])
                agent.update_scope(sid,{'allowed_merchant_ids':['dutch_office_store','tulip_office_store'],'budget_minor':1000000,
                    'delivery_address':'Delta Works demo office, Rotterdam, Netherlands','delivery_by':str(today()+timedelta(days=21))})
                review=await agent.review(sid);rid=review['wallet_request_id'];h=review['review_hash']
                wallet_core.approve(rid,'approver','checkout',h,True);wallet_core.approve(rid,'approver','payment',h,True)
                request=wallet_core.read(rid)
                opened,_=verify_open(request['open_checkout'],request['open_payment'])
                self.assertNotIn('office_policy',opened.model_dump())
                identity=Scope.model_validate(request['review']['scope']).requirements[0].product_identity
                self.assertEqual(identity.identifiers,record['identifiers']);self.assertEqual(identity.configuration,record['configuration'])
                agent.sync_wallet(sid);result=await agent.execute(sid)
                self.assertEqual(result['order']['status'],'completed')
                self.assertEqual(result['order']['payment_result']['status'],'simulated_paid')
                self.assertEqual(result['order']['line_items'][0]['quantity'],1)


    async def test_identity_cannot_match_another_configuration_or_invalid_gtin(self):
        r=reference_products.get('lenovo-t14-21ml005ege');product=self.services['dutch_office_store'].product('REF-'+r['id'])
        req=Requirement(id='laptop',category='laptops',name=r['name'],qty=1,product_identity=ProductIdentity.model_validate(reference_products.identity(r)))
        self.assertTrue(specification_matches(product,req))
        req.product_identity.configuration['Werkgeheugen']='32 GB'
        self.assertFalse(specification_matches(product,req))
        with self.assertRaises(ValueError):ProductIdentity.model_validate({**reference_products.identity(r),'identifiers':{'gtin':'0198153522683'}})

    async def test_examples_need_no_live_catalog_and_do_not_authorize_on_view(self):
        from unittest.mock import patch,AsyncMock
        sid=agent.create_session()['id']
        with patch.object(discovery.truewerk,'catalog_call',AsyncMock(side_effect=AssertionError('Unexpected network'))):
            result=await discovery.search(sid,'free','productvoorbeelden',reference_only=True)
        self.assertEqual(len(result['history'][-1]['data']['live']['products']),4)
        self.assertFalse(result.get('wallet_request_id'));self.assertEqual(result['scope']['requirements'],[])
        with self.assertRaises(ValueError):await discovery.reference_to_brief(sid,0,'reference:lenovo-t14-21ml005ege')
