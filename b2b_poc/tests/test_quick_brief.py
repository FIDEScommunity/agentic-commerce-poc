from b2b_poc import tests as _isolated_test_storage
import unittest
from b2b_poc import agent,wallet_core
from b2b_poc.tests import test_flow

class QuickBriefTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):await test_flow.FlowTests.asyncSetUp(self)

    async def chosen(self,sid):
        result=await agent.quick_chairs(sid)
        cards=next(m['data']['products'] for m in result['history'] if m['kind']=='products')
        self.assertGreater(len(cards),1)
        self.assertEqual(len({p['item_id'] for p in cards}),len(cards))
        self.assertTrue(all('merchant_name' not in p and 'unit_price_minor' not in p for p in cards))
        p=next(p for p in cards if p['item_id']=='CHR-E100-BK')
        return await agent.choose_model(sid,'chairs',p['merchant_id'],p['item_id'])

    async def test_explicit_model_budget_stores_and_execution(self):
        sid=agent.create_session()['id'];result=await self.chosen(sid)
        self.assertIsNone(result['scope']['budget_minor'])
        self.assertIsNone(result['scope']['allowed_merchant_ids'])
        with self.assertRaises(ValueError):await agent.review(sid)
        result=await agent.purchase_preferences(sid,result['revision'],budget_minor=150000)
        with self.assertRaises(ValueError):await agent.purchase_preferences(sid,result['revision'],allowed_merchant_ids=[])
        result=await agent.purchase_preferences(sid,result['revision'],allowed_merchant_ids=['tulip_office_store'])
        self.assertEqual(result['scope']['requirements'][0]['acceptable_item_ids'],['CHR-E100-BK'])
        self.assertEqual(wallet_core.records(),[])
        revision=result['revision'];submitted=await agent.submit_quick_brief(sid,revision)
        self.assertEqual([o['merchant_id'] for o in submitted['review']['options']],['tulip_office_store'])
        repeated=await agent.submit_quick_brief(sid,revision)
        self.assertEqual(repeated['wallet_request_id'],submitted['wallet_request_id'])
        test_flow.FlowTests.wallet_approve(self,sid,submitted['review_hash'])
        order=await agent.execute(sid)
        self.assertEqual(order['status'],'completed')
        self.assertEqual(order['order']['merchant_id'],'tulip_office_store')
        self.assertEqual(order['order']['line_items'][0]['item']['id'],'CHR-E100-BK')

    async def test_existing_brief_and_stale_choices_rejected(self):
        with self.assertRaises(ValueError):await agent.quick_chairs(self.sid)
        sid=agent.create_session()['id'];result=await self.chosen(sid)
        agent.update_scope(sid,{'budget_minor':160000})
        with self.assertRaises(ValueError):await agent.purchase_preferences(sid,result['revision'],budget_minor=150000)
        with self.assertRaises(ValueError):await agent.submit_quick_brief(sid,result['revision'])

    async def test_below_budget_waiting_deadline_and_price_drop(self):
        from datetime import timedelta
        from b2b_poc.protocol import today
        from b2b_poc import monitor,demo
        sid=agent.create_session()['id'];result=await self.chosen(sid)
        result=await agent.purchase_preferences(sid,result['revision'],budget_minor=40000)
        result=await agent.purchase_preferences(sid,result['revision'],allowed_merchant_ids=['dutch_office_store'])
        self.assertEqual(result['history'][-1]['kind'],'price_decision')
        self.assertFalse(result.get('wallet_request_id'))
        again=await agent.submit_quick_brief(sid,result['revision'])
        self.assertEqual(again['history'][-1]['kind'],'price_decision')
        for deadline in [None,str(today()-timedelta(days=1)),str(today()+timedelta(days=30))]:
            with self.assertRaises(ValueError):await agent.purchase_preferences(sid,result['revision'],choice='wait',search_until=deadline)
        deadline=str(today()+timedelta(days=2))
        result=await agent.purchase_preferences(sid,result['revision'],choice='wait',search_until=deadline)
        self.assertEqual(result['history'][-1]['kind'],'quick_brief')
        self.assertEqual(result['scope']['budget_minor'],40000)
        submitted=await agent.submit_quick_brief(sid,result['revision'])
        self.assertEqual(submitted['review']['scope']['search_until'],deadline)
        self.assertGreater(submitted['review']['valid_until'],__import__('time').time()+2*86400)
        test_flow.FlowTests.wallet_approve(self,sid,submitted['review_hash'])
        await monitor.tick()
        self.assertNotIn('order',agent.read(sid))
        demo.set_price('dutch_office_store','CHR-E100-BK',19000)
        await monitor.tick()
        order=agent.read(sid)['order']
        self.assertEqual(order['amount_charged'],38000)
        self.assertEqual(order['merchant_id'],'dutch_office_store')

    async def test_price_alternatives_keep_explicit_choice(self):
        sid=agent.create_session()['id'];result=await self.chosen(sid)
        result=await agent.purchase_preferences(sid,result['revision'],budget_minor=40000)
        result=await agent.purchase_preferences(sid,result['revision'],allowed_merchant_ids=['dutch_office_store'])
        budget=await agent.purchase_preferences(sid,result['revision'],choice='budget')
        self.assertEqual(budget['history'][-1]['data']['stage'],'budget')
        result=await agent.purchase_preferences(sid,result['revision'],budget_minor=150000)
        self.assertEqual(result['history'][-1]['kind'],'quick_brief')
        models=await agent.purchase_preferences(sid,result['revision'],choice='model')
        self.assertEqual(models['history'][-1]['kind'],'products')
        self.assertEqual(models['scope']['requirements'][0]['acceptable_item_ids'],[])
