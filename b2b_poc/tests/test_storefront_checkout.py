from b2b_poc import tests as _isolated_test_storage
import copy,json,os,time,unittest,uuid
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from b2b_poc import storefront as shop,mollie_test,stripe_test
from b2b_poc.tests import test_flow

class CheckoutTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await test_flow.FlowTests.asyncSetUp(self)
        shop.init()
        with shop.db() as c:
            c.execute('DELETE FROM storefront_orders');c.execute('DELETE FROM storefront_quotes')
        self.env=patch.dict(os.environ,{'DELTA_MOLLIE_MERCHANTS':'dutch_office_store','MOLLIE_TEST_API_KEY':'test_fixture','DELTA_STRIPE_MERCHANTS':'tulip_office_store','STRIPE_TEST_SECRET_KEY':'sk_test_fixture'})
        self.env.start();self.addCleanup(self.env.stop)
        self.posts=[];self.payments={};self.status='open';self.bad_amount=False
        def request(mid,method,path,payload=None,idempotency=None):
            stripe=mid=='tulip_office_store'
            if method=='POST':
                self.posts.append((mid,copy.deepcopy(payload),idempotency))
                id=('cs_test_' if stripe else 'tr_')+str(uuid.uuid4()).replace('-','')
                p=({'id':id,'object':'checkout.session','livemode':False,'mode':'payment','currency':'eur','amount_total':int(payload['line_items[0][price_data][unit_amount]']),
                    'metadata':{'demo_order_id':payload['metadata[demo_order_id]'],'merchant_id':mid},'client_reference_id':payload['client_reference_id'],'payment_method_types':['card'],'status':'open','payment_status':'unpaid','url':'https://checkout.stripe.com/c/pay/'+id} if stripe else
                    {'id':id,'mode':'test','method':'creditcard','amount':payload['amount'],'metadata':payload['metadata'],'status':'open','_links':{'checkout':{'href':'https://www.mollie.com/checkout/test'}}})
                self.payments[id]=p;return copy.deepcopy(p)
            p=copy.deepcopy(self.payments[path.split('?')[0].split('/')[-1]])
            if stripe:
                p.update(status='complete' if self.status=='paid' else self.status,payment_status='paid' if self.status=='paid' else 'unpaid')
                if self.bad_amount:p['amount_total']+=1
            else:
                p['status']=self.status
                if self.bad_amount:p['amount']['value']='0.01'
            return p
        for module in (mollie_test,stripe_test):
            patcher=patch.object(module,'request',side_effect=request);patcher.start();self.addCleanup(patcher.stop)
        self.who=shop.owner('a'*40);self.customer={'name':'Test inkoper','company':'Delta Works','address':'Demo Havenstraat 10, Rotterdam','country':'NL'}
    async def asyncTearDown(self):
        with shop.db() as c:
            c.execute('DELETE FROM storefront_orders');c.execute('DELETE FROM storefront_quotes')
    def quote(self,slug='dutch-office-store',qty=1):
        s=shop.service(slug);p=next(p for p in s.inventory()['products'] if p['stock']>=3)
        return shop.quote(slug,self.who,[{'item_id':p['item_id'],'qty':qty}])
    def create(self,slug,q,attempt=None):return shop.create(slug,self.who,q['id'],attempt or str(uuid.uuid4()),self.customer,'http://localhost:5180')
    def fresh(self,id,mid):
        with shop.db() as c:
            row=c.execute('SELECT data FROM storefront_orders WHERE id=?',(id,)).fetchone();o=json.loads(row['data']);o['last_checked_at']=0;shop.save(c,o)
        return shop.refresh(id,mid,self.who)
    async def test_leeuwarden_blocked_before_stock_or_payment(self):
        self.customer['address']='Teststraat 1, 8911 AA Leeuwarden'
        q=self.quote('tulip-office-store');service=shop.service('tulip-office-store')
        before=service.product(q['lines'][0]['item_id'])['stock']
        with self.assertRaisesRegex(ValueError,'address_undeliverable'):self.create('tulip-office-store',q)
        self.assertEqual(self.posts,[])
        self.assertEqual(service.product(q['lines'][0]['item_id'])['stock'],before)
        q=self.quote('dutch-office-store')
        self.assertEqual(self.create('dutch-office-store',q)['status'],'payment_pending')

    async def test_frankfurt_country_is_preserved_and_tulip_rejects(self):
        self.customer.update(address='Teststrasse 1, 60311 Frankfurt am Main',country='DE')
        q=self.quote('tulip-office-store')
        with self.assertRaisesRegex(ValueError,'address_undeliverable'):self.create('tulip-office-store',q)
        q=self.quote('dutch-office-store');o=self.create('dutch-office-store',q)
        self.assertEqual(o['customer']['country'],'DE')

    async def test_both_psps_return_to_webshop_and_only_paid_confirms(self):
        for slug,mid,provider in [('dutch-office-store','dutch_office_store','mollie'),('tulip-office-store','tulip_office_store','stripe')]:
            self.status='open';q=self.quote(slug,2);attempt=str(uuid.uuid4());s=shop.service(slug);before=s.product(q['lines'][0]['item_id'])['stock']
            order=self.create(slug,q,attempt)
            self.assertEqual(order['status'],'payment_pending');self.assertEqual(order['provider'],provider)
            self.assertEqual(order['total_minor'],2*q['lines'][0]['unit_price_minor']+q['delivery_fee_minor'])
            self.assertNotIn('checkout_url',order);self.assertEqual(order['source'],'webshop')
            self.assertEqual(self.create(slug,q,attempt)['id'],order['id'])
            self.assertEqual(s.product(q['lines'][0]['item_id'])['stock'],before-2)
            payload=self.posts[-1][1];return_url=payload['success_url'] if provider=='stripe' else payload['redirectUrl']
            self.assertEqual(return_url,'http://localhost:5180/shops/'+slug+'/orders/'+order['id'])
            self.assertNotIn('mandate',json.dumps(payload));self.assertNotIn('wallet',return_url)
            self.assertEqual(self.fresh(order['id'],mid)['status'],'payment_pending')
            self.status='paid';paid=self.fresh(order['id'],mid)
            self.assertEqual(paid['status'],'paid');self.assertEqual(paid['fulfillment'],'confirmed')
            self.assertEqual(len([p for p in self.posts if p[0]==mid]),1)
        with shop.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM orders').fetchone()[0],0)
    async def test_failed_payment_releases_stock_once_and_owner_scoped(self):
        for final in ('failed','canceled','expired'):
            q=self.quote();s=shop.service('dutch-office-store');sku=q['lines'][0]['item_id'];before=s.product(sku)['stock'];o=self.create('dutch-office-store',q)
            with self.assertRaises(ValueError):shop.read(o['id'],s.id,shop.owner('other'))
            with self.assertRaises(ValueError):shop.read(o['id'],'tulip_office_store',self.who)
            self.status=final
            self.assertEqual(self.fresh(o['id'],s.id)['status'],'payment_failed')
            shop.refresh(o['id'],s.id,self.who)
            self.assertEqual(s.product(sku)['stock'],before)
    async def test_stock_price_and_quote_expiry_rechecked_before_psp_call(self):
        s=shop.service('dutch-office-store')
        for mode in ('price','stock','expiry'):
            q=self.quote();sku=q['lines'][0]['item_id']
            with shop.db() as c:
                if mode=='price':c.execute('UPDATE stock SET price=price+1 WHERE merchant=? AND sku=?',(s.id,sku))
                elif mode=='stock':c.execute('UPDATE stock SET qty=0 WHERE merchant=? AND sku=?',(s.id,sku))
                else:q['expires_at']=0;c.execute('UPDATE storefront_quotes SET data=? WHERE id=?',(json.dumps(q),q['id']))
            with self.assertRaises(ValueError):self.create('dutch-office-store',q)
        self.assertEqual(self.posts,[])
    async def test_psp_binding_mismatch_never_marks_paid_and_uncertainty_keeps_order(self):
        q=self.quote();o=self.create('dutch-office-store',q);self.status='paid';self.bad_amount=True
        result=self.fresh(o['id'],'dutch_office_store');self.assertEqual(result['status'],'payment_pending');self.assertIn('temporarily',result['message'])
        q=self.quote();attempt=str(uuid.uuid4())
        with patch.object(mollie_test,'request',side_effect=ValueError('timeout')):o=self.create('dutch-office-store',q,attempt)
        self.assertEqual(o['status'],'payment_error');self.assertTrue(o['can_retry'])
        self.assertEqual(self.create('dutch-office-store',q,attempt)['id'],o['id'])
        self.assertEqual(shop.read(o['id'],'dutch_office_store',self.who)['status'],'payment_pending')
    async def test_double_click_uses_one_order_and_one_payment(self):
        q=self.quote();attempt=str(uuid.uuid4())
        with ThreadPoolExecutor(2) as executor:
            results=list(executor.map(lambda _:self.create('dutch-office-store',q,attempt),range(2)))
        self.assertEqual(results[0]['id'],results[1]['id']);self.assertEqual(len(self.posts),1)
    async def test_browser_boundary_recovery_and_no_cross_guest_access(self):
        from b2b_poc.web import app
        h={'Origin':'http://localhost:5180','X-Shop-Action':'1'}
        with TestClient(app) as c:
            self.assertEqual(c.post('/api/shops/dutch-office-store/session').status_code,403)
            self.assertEqual(c.post('/api/shops/dutch-office-store/session',headers={**h,'Origin':'https://evil.example'}).status_code,403)
            c.post('/api/shops/dutch-office-store/session',headers=h).raise_for_status()
            sku=next(p for p in shop.service('dutch-office-store').inventory()['products'] if p['stock']>2)['item_id']
            r=c.post('/api/shops/dutch-office-store/quote',json={'lines':[{'item_id':sku,'qty':True}]},headers=h);self.assertEqual(r.status_code,422)
            q=c.post('/api/shops/dutch-office-store/quote',json={'lines':[{'item_id':sku,'qty':1}]},headers=h).json();attempt=str(uuid.uuid4())
            body={'quote_id':q['id'],'attempt':attempt,'customer':self.customer,'confirmed':True}
            self.assertEqual(c.post('/api/shops/dutch-office-store/orders',json={**body,'confirmed':False},headers=h).status_code,400)
            r=c.post('/api/shops/dutch-office-store/orders',json=body,headers=h);r.raise_for_status();o=r.json()
            self.assertEqual(c.get('/api/shops/dutch-office-store/checkout-attempts/'+attempt).json()['id'],o['id'])
            response=c.get(o['checkout_path'],follow_redirects=False);self.assertEqual(response.status_code,303);self.assertTrue(response.headers['location'].startswith('https://www.mollie.com/'))
            c.cookies.clear()
            self.assertEqual(c.get('/api/shops/dutch-office-store/orders/'+o['id']).status_code,401)
            c.post('/api/shops/dutch-office-store/session',headers=h)
            self.assertEqual(c.get('/api/shops/dutch-office-store/orders/'+o['id']).status_code,404)
