from b2b_poc import tests as _isolated_test_storage
import unittest
from unittest.mock import patch
from datetime import timedelta
from b2b_poc import agent,guided_purchase as guided,wallet_core
from b2b_poc.protocol import today
from b2b_poc.tests import test_flow

class GuidedPurchaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):await test_flow.FlowTests.asyncSetUp(self)

    async def test_normal_chair_request_through_complete_purchase(self):
        sid=agent.create_session()['id']
        with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':''}):r=await agent.chat(sid,'ik wil 1 stoel kopen')
        self.assertEqual(r['scope']['requirements'][0]['qty'],1)
        self.assertNotIn('chair_use',r['scope']['requirements'][0]['specifications'])
        self.assertEqual(r['history'][-1]['kind'],'chair_type')
        self.assertEqual(r['scope']['delivery_address'],agent.DEMO_DELIVERY_ADDRESS)
        r=await guided.choose_type(sid,r['revision'],'chairs','office_task')
        self.assertEqual(r['history'][-1]['kind'],'products')
        self.assertTrue(all('unit_price_minor' not in p and 'merchant_name' not in p for p in r['history'][-1]['data']['products']))
        r=await agent.choose_model(sid,'chairs','dutch_office_store','CHR-E100-BK')
        self.assertEqual(r['history'][-1]['data']['stage'],'budget')
        with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':''}):r=await agent.chat(sid,'500 euro')
        self.assertEqual(r['scope']['budget_minor'],50000)
        r=await agent.purchase_preferences(sid,r['revision'],allowed_merchant_ids=['tulip_office_store'])
        self.assertEqual(r['history'][-1]['data']['stage'],'delivery')
        self.assertFalse(r.get('wallet_request_id'))
        r=await agent.purchase_preferences(sid,r['revision'],delivery_by=str(today()+timedelta(days=21)))
        self.assertEqual(r['history'][-1]['kind'],'quick_brief')
        submitted=await agent.submit_quick_brief(sid,r['revision'])
        rid=submitted['wallet_request_id'];h=submitted['review_hash']
        wallet_core.approve(rid,'buyer','checkout',h,True);wallet_core.approve(rid,'buyer','payment',h,True)
        agent.sync_wallet(sid);order=await agent.execute(sid)
        self.assertEqual(order['order']['line_items'][0]['quantity'],1)
        self.assertEqual(order['order']['merchant_id'],'tulip_office_store')
        self.assertEqual(order['order']['payment_result']['instrument_id'],'canal-bank-emma-4242')

    async def test_explicit_type_and_unknown_quantity(self):
        sid=agent.create_session()['id']
        r=await agent.chat(sid,'ik zoek stoelen')
        self.assertEqual(r['history'][-1]['kind'],'chair_quantity')
        self.assertEqual(r['scope']['requirements'],[])
        r=await agent.chat(sid,'3')
        self.assertEqual(r['scope']['requirements'][0]['qty'],3)
        self.assertEqual(r['history'][-1]['kind'],'chair_type')
        r=await agent.chat(sid,'vergaderstoel')
        self.assertEqual(r['history'][-1]['kind'],'products')
        self.assertTrue(all(p['specifications']['chair_use']=='meeting' for p in r['history'][-1]['data']['products']))
        other=agent.create_session()['id'];r=await agent.chat(other,'I want 1 office chair')
        self.assertEqual(r['history'][-1]['kind'],'products')
        self.assertIsNone(r['scope']['budget_minor'])

    async def test_tables_use_same_guided_flow(self):
        sid=agent.create_session()['id']
        with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':''}):r=await agent.chat(sid,'ik wil 2 tafels kopen')
        self.assertEqual(r['history'][-1]['data']['subject'],'table')
        self.assertEqual(r['scope']['requirements'][0]['qty'],2)
        r=await guided.choose_table_type(sid,r['revision'],'tables','meeting')
        self.assertEqual(r['history'][-1]['kind'],'products')
        self.assertTrue(all(p['specifications']['table_use']=='meeting' for p in r['history'][-1]['data']['products']))
        r=await agent.choose_model(sid,'tables','dutch_office_store','DSK-M200-WH')
        self.assertEqual(r['history'][-1]['data']['stage'],'budget')
        r=await agent.purchase_preferences(sid,r['revision'],budget_minor=300000)
        r=await agent.purchase_preferences(sid,r['revision'],allowed_merchant_ids=['dutch_office_store'])
        self.assertEqual(r['history'][-1]['data']['stage'],'delivery')
        r=await agent.purchase_preferences(sid,r['revision'],delivery_address='Delta Works test office, Rotterdam, Netherlands',delivery_by=str(today()+timedelta(days=21)))
        self.assertEqual(r['history'][-1]['kind'],'quick_brief')
        submitted=await agent.submit_quick_brief(sid,r['revision'])
        self.assertEqual(submitted['review']['scope']['requirements'][0]['acceptable_item_ids'],['DSK-M200-WH'])
        self.assertFalse(submitted.get('open_payment'))

    async def test_capability_questions_start_guidance_without_quantity(self):
        for text,kind in [('kan ik tafels bestellen?','table_quantity'),('kan ik ook stoelen bestellen?','chair_quantity'),('can I order tables?','table_quantity')]:
            sid=agent.create_session()['id']
            with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':''}):r=await agent.chat(sid,text)
            self.assertEqual(r['history'][-1]['kind'],kind)
            self.assertEqual(r['scope']['requirements'],[])
            self.assertFalse(r.get('wallet_request_id'))
            r=await agent.chat(sid,'2')
            self.assertEqual(r['scope']['requirements'][0]['qty'],2)
            self.assertEqual(r['history'][-1]['kind'],'chair_type')

    async def test_new_product_discovery_preserves_purchase_brief(self):
        for product in ['fietsen','oliebollen','koffiemachines']:
            sid=agent.create_session()['id'];before=agent.read(sid)['scope']
            with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':''}):r=await agent.chat(sid,f'kan ik ook {product} bestellen?')
            self.assertEqual(r['scope'],before)
            self.assertEqual(r['history'][-1]['kind'],'global_search')
            self.assertFalse(r.get('wallet_request_id'))

    async def test_disappointment_and_thanks_do_not_change_order(self):
        sid=agent.create_session()['id']
        await agent.chat(sid,'kan ik oliebollen bestellen?')
        before=agent.read(sid)
        with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':''}):
            for text in ['ok jammer','ok, jammer ; )','bedankt']:
                r=await agent.chat(sid,text)
                self.assertEqual(r['scope'],before['scope'])
                self.assertEqual(r['revision'],before['revision'])
                self.assertNotIn('niet verwerken',r['history'][-1]['texts']['nl'])
                self.assertFalse(r.get('wallet_request_id'))

    async def test_natural_switch_stop_and_restart_without_language_service(self):
        sid=agent.create_session()['id']
        with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':''}):
            await agent.chat(sid,'kan ik oliebollen bestellen?')
            r=await agent.chat(sid,'doe dan maar een tafel')
            self.assertEqual(r['scope']['requirements'][0]['category'],'desks')
            self.assertEqual(r['scope']['requirements'][0]['qty'],1)
            self.assertEqual(r['history'][-1]['data']['subject'],'table')
            r=await agent.chat(sid,'geeft niet. stop maar')
            self.assertEqual(r['status'],'stopped')
            self.assertFalse(r.get('wallet_request_id'))
            self.assertIn('stop',r['history'][-1]['texts']['nl'])
            r=await agent.chat(sid,'ik wil 1 stoel kopen')
            self.assertEqual(r['status'],'draft')
            self.assertEqual(r['scope']['requirements'][0]['category'],'chairs')
            self.assertIsNone(r['scope']['budget_minor'])

    async def test_stop_revokes_authorization_and_monitoring(self):
        from b2b_poc import monitor
        review=await agent.review(self.sid)
        test_flow.FlowTests.wallet_approve(self,self.sid,review['review_hash'])
        rid=agent.read(self.sid)['wallet_request_id']
        r=await agent.chat(self.sid,'stop maar')
        self.assertEqual(r['status'],'stopped')
        self.assertEqual(wallet_core.read(rid)['status'],'cancelled')
        self.assertNotIn('open_payment',agent.read(self.sid))
        await monitor.tick()
        self.assertNotIn('order',agent.read(self.sid))
