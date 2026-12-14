from b2b_poc import tests as _isolated_test_storage
import unittest
from b2b_poc import agent
from b2b_poc.tests import test_flow
class StorefrontTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):await test_flow.FlowTests.asyncSetUp(self)
    async def test_storefront_uses_current_mcp_inventory_prices_and_stock(self):
        from b2b_poc.web import shop_catalog
        for slug,mid in [('dutch-office-store','dutch_office_store'),('tulip-office-store','tulip_office_store')]:
            result=await shop_catalog(slug)
            self.assertEqual(len(result['products']),24)
            self.assertEqual(sum(p['category']=='desks' for p in result['products']),11)
            self.assertEqual(sum(p['category']=='chairs' for p in result['products']),11)
            sku=result['products'][0]['item_id']
            service=self.services[mid]
            from b2b_poc.merchant import db
            with db() as c:c.execute('UPDATE stock SET price=?,qty=? WHERE merchant=? AND sku=?',(12345,2,mid,sku))
            updated=await shop_catalog(slug)
            p=next(p for p in updated['products'] if p['item_id']==sku)
            self.assertEqual(p['unit_price_minor'],12345);self.assertEqual(p['stock'],2)
            self.assertTrue(p['image_url'].startswith('/assets/products/'))
            self.assertIn('delivery_fee_minor',updated)
