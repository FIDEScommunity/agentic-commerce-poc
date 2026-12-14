from b2b_poc import tests as _isolated_test_storage
import unittest
from b2b_poc import product_identity as identity
class ProductIdentityTests(unittest.TestCase):
    def test_sku_never_automatically_becomes_mpn(self):
        self.assertEqual(identity.identifiers({'sku':'SHOP-123'}),{})
        self.assertIsNone(identity.manufacturer_reference('MXP93LL/A^A','AirPods 4 with ANC'))
        self.assertIsNone(identity.manufacturer_reference('MXP93LL/A','AirPods 4'))
        self.assertEqual(identity.manufacturer_reference('MXP93LL/A','AirPods 4 with ANC')['brand'],'Apple')
    def test_exact_jsonld_variant_binding_and_conflicts(self):
        import json
        def html(data):return '<script type="application/ld+json">'+json.dumps(data)+'</script>'
        p={'@type':'Product','sku':'SHOP-45','brand':{'name':'Brand'},'gtin13':'4006381333931','mpn':'MODEL-45'}
        self.assertEqual(identity.structured_identifiers(html(p),'gid://shopify/ProductVariant/1','SHOP-45')[0]['mpn'],'MODEL-45')
        self.assertEqual(identity.structured_identifiers(html(p),'gid://shopify/ProductVariant/1','OTHER'),({},''))
        p2={**p,'mpn':'DIFFERENT'}
        self.assertEqual(identity.structured_identifiers(html([p,p2]),'gid://shopify/ProductVariant/1','SHOP-45'),({},''))
    def test_source_and_brand_required_for_mpn(self):
        self.assertEqual(identity.state({'identifiers':{'mpn':'X'}})['status'],'incomplete')
        self.assertEqual(identity.state({'identifiers':{'mpn':'X'},'brand':'Brand','identity_sources':[{'url':'https://example.org'}]})['status'],'identified')

    def test_isbn_and_exact_single_edition_page(self):
        import json
        self.assertEqual(identity.valid_isbn('978-0-306-40615-7'),'9780306406157')
        self.assertEqual(identity.valid_isbn('0-306-40615-2'),'0306406152')
        self.assertIsNone(identity.valid_isbn('9780306406158'))
        p={'@type':'Book','url':'https://books.example/products/book','isbn':'9780306406157'}
        html='<script type="application/ld+json">'+json.dumps(p)+'</script>'
        self.assertEqual(identity.structured_identifiers(html,'gid://shopify/ProductVariant/1',''),({},''))
        ids,_=identity.structured_identifiers(html,'gid://shopify/ProductVariant/1','',p['url'])
        self.assertEqual(ids['isbn'],'9780306406157')
        self.assertEqual(identity.state({'identifiers':ids,'identity_sources':[{'url':p['url']}]})['status'],'identified')

    def test_rate_limited_and_conflicting_sources_never_complete_identity(self):
        result=identity.state({'identity_lookup_status':'rate_limited'})
        self.assertEqual(result['status'],'incomplete')
        self.assertIn('beperkt',result['reason'])
        result=identity.state({'identifiers':{'gtin':'4006381333931'},'identity_sources':[{'url':'https://example.org'}],'identity_conflict':True})
        self.assertEqual(result['status'],'incomplete')

    def test_explicit_identifier_labels_across_product_groups(self):
        ids,conflict=identity.labelled_identifiers('Manufacturer part number 21WN0065SP EAN / GTIN 0199275697951 SKU 904842153',True)
        self.assertEqual(ids['mpn'],'21WN0065SP');self.assertIn('gtin',ids);self.assertFalse(conflict)
        ids,conflict=identity.labelled_identifiers('ISBN-13: 978-0-306-40615-7',True)
        self.assertEqual(ids['isbn'],'9780306406157')
        self.assertEqual(identity.labelled_identifiers('SKU 123456, order 7788')[0],{})
        self.assertEqual(identity.labelled_identifiers('EAN: 4006381333931',False)[0],{})
        self.assertTrue(identity.labelled_identifiers('MPN: MODEL-1 MPN: MODEL-2')[1])
        self.assertEqual(identity.source_brand({'title':'Bosch GSB 12V-15 Drill'}),'Bosch')
