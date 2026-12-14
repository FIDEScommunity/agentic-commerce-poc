from b2b_poc import tests as _isolated_test_storage
import unittest
from b2b_poc import agent,demo
from b2b_poc.merchant import MerchantService,db

class DemoTests(unittest.TestCase):
    def setUp(self):
        agent.init()
        with db() as conn:conn.execute('DELETE FROM stock')
        self.s=agent.read(agent.create_session()['id'])

    def test_seven_previews_do_not_mutate_catalog_or_authorize(self):
        before=demo.catalog()
        scenarios=demo.scenarios(self.s)
        self.assertEqual(len(scenarios),7)
        self.assertEqual(sum(s['change']=='price' for s in scenarios),5)
        self.assertEqual(sum(s['change']=='stock' for s in scenarios),2)
        self.assertEqual(before,demo.catalog())
        for s in scenarios:
            self.assertTrue(s['item_id'] and s['merchant_name'] and s['name'])
            if s['change']=='price':self.assertLess(s['after_price'],s['before_price'])
            else:self.assertEqual(s['after_price'],s['before_price'])
        self.assertFalse(agent.read(self.s['id']).get('authorization'))

    def test_apply_price_only_and_reject_stale_click(self):
        s=demo.scenarios(self.s)[0]
        result=demo.apply_scenario(self.s,s['id'],s['version'])
        self.assertEqual(result['product']['unit_price_minor'],s['after_price'])
        self.assertEqual(result['product']['stock'],s['before_stock'])
        with self.assertRaisesRegex(ValueError,'changed'):demo.apply_scenario(self.s,s['id'],s['version'])
        self.assertFalse(agent.read(self.s['id']).get('mandate_id'))

    def test_stock_only_and_current_exclusive_article(self):
        p=MerchantService('tulip_office_store').product('T-DSK-R180-OAK')
        self.s['scope']['requirements']=[{'id':'desk','category':'desks','name':'Bureau','qty':5,'specifications':p['specifications']}]
        self.s['selections']=[{'merchant_id':'tulip_office_store','items':{'desk':'T-DSK-R180-OAK'}}]
        s=next(s for s in demo.scenarios(self.s) if s['id']=='out_of_stock')
        self.assertEqual(s['item_id'],'T-DSK-R180-OAK')
        result=demo.apply_scenario(self.s,s['id'],s['version'])
        self.assertEqual(result['product']['stock'],0)
        self.assertEqual(result['product']['unit_price_minor'],s['before_price'])
        back=next(s for s in demo.scenarios(self.s) if s['id']=='back_in_stock')
        result=demo.apply_scenario(self.s,back['id'],back['version'])
        self.assertGreaterEqual(result['product']['stock'],5)
        self.assertEqual(result['product']['unit_price_minor'],p['unit_price_minor'])
