from b2b_poc import tests as _isolated_test_storage
import copy
import json
import os
import sqlite3
import time
import unittest
from unittest.mock import patch
import httpx
from b2b_poc import agent, stripe_test, payment_psp
from b2b_poc.protocol import STATE
from b2b_poc.tests import test_flow


class StripeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await test_flow.FlowTests.asyncSetUp(self)
        env=patch.dict(os.environ, {'DELTA_STRIPE_MERCHANTS':'tulip_office_store',
            'STRIPE_TEST_SECRET_KEY':'sk_test_localfixture', 'DELTA_STRIPE_RETURN_URL':'http://localhost:5180/', 'DELTA_MOLLIE_MERCHANTS':''})
        env.start();self.addCleanup(env.stop)
        self.requests=[];self.sessions={};self.status='open';self.payment_status='unpaid'
        def request(mid,method,path,payload=None,idempotency=None):
            self.requests.append((mid,method,path,copy.deepcopy(payload),idempotency))
            if method=='POST':
                sid='cs_test_fixture'+str(len(self.sessions)+1)
                value={'id':sid,'object':'checkout.session','livemode':False,'mode':'payment',
                    'currency':'eur','amount_total':int(payload['line_items[0][price_data][unit_amount]']),
                    'metadata':{'demo_order_id':payload['metadata[demo_order_id]'],'merchant_id':payload['metadata[merchant_id]']},
                    'client_reference_id':payload['client_reference_id'],'payment_method_types':['card'],
                    'status':'open','payment_status':'unpaid','url':'https://checkout.stripe.com/c/pay/'+sid}
                self.sessions[sid]=value
                return copy.deepcopy(value)
            value=copy.deepcopy(self.sessions[path.split('?')[0].split('/')[-1]])
            value.update(status=self.status,payment_status=self.payment_status)
            if self.payment_status=='paid':
                from b2b_poc.tests.stripe_charge_fixture import intent
                value['payment_intent']=intent(value['amount_total'])
            return value
        self.request_patch=patch.object(stripe_test,'request',side_effect=request)
        self.request_patch.start();self.addCleanup(self.request_patch.stop)
        agent.update_scope(self.sid,{'allowed_merchant_ids':['tulip_office_store']})

    def wallet_approve(self,*args):return test_flow.FlowTests.wallet_approve(self,*args)

    async def pending(self):
        await test_flow.FlowTests.approved(self)
        return await agent.execute(self.sid)

    async def test_tulip_stripe_paid_order_and_repeated_execution(self):
        s=await self.pending();o=s['order']
        self.assertEqual(s['status'],'payment_pending')
        self.assertEqual(o['merchant_id'],'tulip_office_store')
        self.assertEqual(o['payment_method'],'stripe_test_creditcard')
        self.assertEqual(o['amount_charged'],0)
        self.assertEqual(s['history'][-1]['kind'],'psp_payment')
        self.assertIn('Business Wallet',s['history'][-1]['texts']['nl'])
        self.assertNotIn('delivery',s)
        post=self.requests[0]
        self.assertEqual(post[3]['success_url'],'http://localhost:5190/?request='+s['wallet_request_id'])
        self.assertEqual(post[3]['cancel_url'],post[3]['success_url'])
        self.assertEqual(post[3]['allowed_payment_method_types[0]'],'card')
        self.assertNotIn('payment_method_types[0]',post[3])
        self.assertEqual(post[3]['line_items[0][price_data][unit_amount]'],str(o['amount_due']))
        self.assertNotIn('payment_instrument',post[3]);self.assertNotIn('open_payment',post[3])
        await agent.execute(self.sid)
        self.assertEqual(sum(r[1]=='POST' for r in self.requests),1)
        self.status='complete' # Even completion must not count as paid when unpaid.
        self.assertEqual((await agent.execute(self.sid))['status'],'payment_pending')
        self.payment_status='paid'
        paid=await agent.execute(self.sid)
        self.assertEqual(paid['status'],'completed')
        from b2b_poc.protocol import verify_jwt,public_key
        from ap2.sdk.generated.payment_receipt import PaymentReceipt
        receipt=verify_jwt(agent.read(self.sid)['order']['payment_receipt'],public_key('tulip_office_store'))
        self.assertEqual(receipt['network_confirmation_id'],'stripe-test-network-fixture')
        PaymentReceipt.model_validate(receipt)
        self.assertEqual(paid['order']['amount_charged'],o['amount_due'])
        self.assertIn('Stripe',paid['history'][-1]['texts']['nl'])
        self.assertEqual((await agent.execute(self.sid))['order'],paid['order'])

    async def test_expired_session_releases_stock_once(self):
        s=await self.pending();o=s['order'];service=self.services[o['merchant_id']]
        sku=o['line_items'][0]['item']['id'];reserved=service.product(sku)['stock']
        self.status='expired'
        failed=await agent.execute(self.sid)
        self.assertEqual(failed['status'],'payment_failed')
        self.assertEqual(failed['order']['payment_status'],'expired')
        self.assertEqual(failed['order']['amount_charged'],0)
        self.assertEqual(service.product(sku)['stock'],reserved+o['line_items'][0]['quantity'])
        await agent.execute(self.sid)
        self.assertEqual(service.product(sku)['stock'],reserved+o['line_items'][0]['quantity'])
        with self.assertRaisesRegex(ValueError,'not paid'):service.fulfillment(o['order_id'])

    async def test_mismatched_provider_response_cannot_complete(self):
        s=await self.pending();o=s['order'];sid=o['payment_result']['payment_id']
        self.status='complete';self.payment_status='paid'
        for field,value in [('livemode',True),('amount_total',1),('metadata',{}),
                            ('client_reference_id','other-order'),('payment_method_types',['ideal']),
                            ('url','https://evil.example/checkout')]:
            old=self.sessions[sid][field];self.sessions[sid][field]=value
            with self.assertRaisesRegex(ValueError,'mismatch|Untrusted'):
                self.services[o['merchant_id']].payment_status(o['order_id'])
            self.sessions[sid][field]=old
            self.assertEqual(agent.read(self.sid)['status'],'payment_pending')

    async def test_uncertain_attempt_retries_same_key_then_blocks_after_window(self):
        order='stripe-uncertain-fixture';mid='tulip_office_store'
        with patch.object(stripe_test,'request',side_effect=ValueError('timeout')):
            with self.assertRaises(ValueError):stripe_test.create(mid,order,12345,return_url='http://localhost:5180/')
        result=stripe_test.create(mid,order,12345,return_url='http://localhost:5190/');count=len(self.requests)
        self.assertEqual(self.requests[-1][3]['success_url'],'http://localhost:5180/')
        self.assertEqual(stripe_test.create(mid,order,12345),result)
        self.assertEqual(len(self.requests),count)
        with self.assertRaisesRegex(ValueError,'changed'):stripe_test.create(mid,order,12346)
        order='stripe-expired-uncertain-fixture'
        with patch.object(stripe_test,'request',side_effect=ValueError('timeout')):
            with self.assertRaises(ValueError):stripe_test.create(mid,order,100)
        with sqlite3.connect(STATE/'stripe-attempts.sqlite') as c:
            c.execute('UPDATE attempts SET created=? WHERE id=?',(time.time()-24*3600,order))
        with self.assertRaisesRegex(ValueError,'reconcile'):stripe_test.create(mid,order,100)
        self.assertEqual(len(self.requests),count)

    async def test_dutch_mollie_and_tulip_stripe_route_and_conflicts(self):
        from b2b_poc import mollie_test
        with patch.dict(os.environ,{'DELTA_MOLLIE_MERCHANTS':'dutch_office_store','MOLLIE_TEST_API_KEY':'test_fixture'}):
            payment_psp.validate_config()
            self.assertIs(payment_psp.adapter('dutch_office_store'),mollie_test)
            self.assertIs(payment_psp.adapter('tulip_office_store'),stripe_test)
        with patch.dict(os.environ,{'DELTA_MOLLIE_MERCHANTS':'tulip_office_store','MOLLIE_TEST_API_KEY':'test_fixture'}):
            with self.assertRaisesRegex(ValueError,'simultaneously'):payment_psp.validate_config()
            with self.assertRaisesRegex(ValueError,'Conflicting'):payment_psp.adapter('tulip_office_store')
        for key in ('sk_live_invalid','pk_test_invalid',''):
            with patch.dict(os.environ,{'STRIPE_TEST_SECRET_KEY':key}):
                with self.assertRaisesRegex(ValueError,'test secret'):stripe_test.api_key('tulip_office_store')

    async def test_http_transport_is_form_encoded_pinned_and_errors_sanitized(self):
        self.request_patch.stop();seen=[]
        def transport(req):
            seen.append(req);return httpx.Response(401,json={'error':'must-not-escape'},request=req)
        real_client=httpx.Client
        with patch.object(httpx,'Client',side_effect=lambda **kw:real_client(transport=httpx.MockTransport(transport),**kw)):
            with self.assertRaises(ValueError) as caught:
                stripe_test.request('tulip_office_store','POST','checkout/sessions',{'mode':'payment'},'stable-key')
        self.assertNotIn('must-not-escape',str(caught.exception))
        req=seen[0]
        self.assertEqual(str(req.url),'https://api.stripe.com/v1/checkout/sessions')
        self.assertIn('application/x-www-form-urlencoded',req.headers['content-type'])
        self.assertEqual(req.headers['Stripe-Version'],stripe_test.API_VERSION)
        self.assertEqual(req.headers['Idempotency-Key'],'stable-key')

    async def test_provider_switch_cannot_create_second_payment_after_uncertain_attempt(self):
        order='cross-provider-fixture'
        with sqlite3.connect(STATE/'mollie-attempts.sqlite') as c:
            c.execute('CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY,data TEXT,created REAL,response TEXT)')
            c.execute('INSERT INTO attempts VALUES (?,?,?,NULL)',(order,'{}',time.time()))
        before=len(self.requests)
        with self.assertRaisesRegex(ValueError,'another PSP'):
            payment_psp.create('tulip_office_store',order,100)
        self.assertEqual(len(self.requests),before)

    async def test_checkout_only_available_to_payment_approver_in_wallet(self):
        from fastapi.testclient import TestClient
        from b2b_poc import wallet_web,wallet_core
        pending=await self.pending();rid=pending['wallet_request_id']
        self.assertNotIn('checkout_url',json.dumps(pending))
        internal=agent.read(self.sid)
        self.assertTrue(internal['order']['payment_result']['checkout_url'])
        wallet_record=wallet_core.read(rid)
        # Wallet status enriches from merchant-signed evidence, not redirect input.
        real=httpx.AsyncClient
        state_response=httpx.Response(200,json=pending,request=httpx.Request('GET','http://localhost/'))
        with patch.object(httpx,'AsyncClient',side_effect=lambda **kw:real(transport=httpx.MockTransport(lambda req:state_response),**kw)):
            shown=await wallet_web.with_fulfillment(wallet_core.sanitized(wallet_record))
        self.assertEqual(shown['fulfillment']['status'],'payment_pending')
        self.assertEqual(shown['fulfillment']['payment']['provider'],'stripe')
        self.assertTrue(shown['fulfillment']['payment']['can_checkout'])
        self.assertNotIn('checkout_url',json.dumps(shown))
        client=TestClient(wallet_web.app)
        path='/api/requests/'+rid+'/checkout'
        self.assertEqual(client.get(path,follow_redirects=False).status_code,401)
        for who in ('admin','buyer','approver'):
            client.post('/api/login',json={'user_id':who},headers={'origin':'http://localhost:5190','x-wallet-action':'1'})
            response=client.get(path,follow_redirects=False)
            self.assertEqual(response.status_code,303 if who=='approver' else 403)
            if who=='approver':self.assertTrue(response.headers['location'].startswith('https://checkout.stripe.com/'))
        self.status='complete';self.payment_status='paid'
        await agent.execute(self.sid)
        self.assertEqual(client.get(path,follow_redirects=False).status_code,400)
        client.close()
