from b2b_poc import tests as _isolated_test_storage
import copy
import json
import os
import time
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from b2b_poc import agent, mollie_test
from b2b_poc.merchant import db
from b2b_poc.tests import test_flow


class MollieTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await test_flow.FlowTests.asyncSetUp(self)
        self.env = patch.dict(os.environ, {'MOLLIE_TEST_API_KEY': 'test_localfixture', 'DELTA_MOLLIE_RETURN_URL':'http://localhost:5180/',
            'DELTA_MOLLIE_MERCHANTS': 'dutch_office_store,tulip_office_store', 'DELTA_AGENT_SIMULATE_MOLLIE': '0'})
        self.env.start();self.addCleanup(self.env.stop)
        self.fixture_sid = self.sid
        self.requests = []
        self.status = 'open'
        self.payments = {}
        def request(mid, method, path, payload=None, idempotency=None):
            self.requests.append((mid, method, path, copy.deepcopy(payload), idempotency))
            if method == 'POST':
                pid = 'tr_' + str(len(self.payments)+1)
                self.payments[pid] = {'id': pid, 'mode': 'test', 'method': 'creditcard',
                    'status': 'open', 'amount': payload['amount'], 'metadata': payload['metadata'],
                    '_links': {'checkout': {'href': 'https://www.mollie.com/checkout/test'}}}
                return copy.deepcopy(self.payments[pid])
            result = copy.deepcopy(self.payments[path.split('/')[-1]])
            result['status'] = self.status
            return result
        self.real_request = mollie_test.request
        self.request_patch = patch.object(mollie_test, 'request', side_effect=request)
        self.request_patch.start();self.addCleanup(self.request_patch.stop)

    async def approved(self):
        return await test_flow.FlowTests.approved(self)

    def wallet_approve(self, *args):
        return test_flow.FlowTests.wallet_approve(self, *args)

    async def pending(self):
        await self.approved()
        return await agent.execute(self.sid)

    async def test_agent_demo_settles_without_mollie_and_starts_delivery(self):
        from b2b_poc import monitor, payment_psp
        with patch.dict(os.environ, {'DELTA_AGENT_SIMULATE_MOLLIE': '1'}):
            await self.approved()
            await monitor.tick()
            completed = agent.read(self.sid)
            self.assertEqual(completed['status'], 'completed')
            self.assertEqual(completed['order']['payment_result']['status'], 'simulated_paid')
            self.assertTrue(completed['delivery']['simulated'])
            with patch('b2b_poc.merchant.time.time', return_value=completed['order']['created_at']+31):
                await monitor.tick()
            self.assertEqual(agent.read(self.sid)['delivery']['status'], 'delivered')
            self.assertIs(payment_psp.adapter(completed['order']['merchant_id']), mollie_test)
            self.assertEqual(self.requests, [])

    async def test_paid_requires_provider_confirmation_and_is_idempotent(self):
        pending = await self.pending()
        self.assertEqual(pending['status'], 'payment_pending')
        order = pending['order'];mid = order['merchant_id']
        self.assertEqual(order['amount_charged'], 0)
        self.assertNotIn('delivery', pending)
        from b2b_poc import wallet_core
        self.assertNotIn('execution', wallet_core.read(pending['wallet_request_id']))
        with self.assertRaisesRegex(ValueError, 'not paid'):
            self.services[mid].fulfillment(order['order_id'])
        again = await agent.execute(self.sid)
        self.assertEqual(again['order']['order_id'], order['order_id'])
        self.assertEqual(sum(r[1]=='POST' for r in self.requests), 1)
        post = self.requests[0]
        self.assertEqual(post[3]['redirectUrl'],'http://localhost:5190/?request='+pending['wallet_request_id'])
        self.assertEqual(post[3]['method'], 'creditcard')
        self.assertNotIn('open_payment', post[3])
        self.assertNotIn('instrument_id', post[3])
        self.assertEqual(post[3]['amount'], mollie_test.amount(order['amount_due']))
        with self.assertRaisesRegex(ValueError, 'already submitted'):
            agent.update_scope(self.sid, {'budget_minor': 900000})
        self.status = 'authorized'
        self.assertEqual((await agent.execute(self.sid))['status'], 'payment_pending')
        self.status = 'paid'
        complete = await agent.execute(self.sid)
        self.assertEqual(complete['status'], 'completed')
        self.assertEqual(complete['order']['amount_charged'], order['amount_due'])
        self.assertEqual(complete['order']['payment_result']['instrument_binding'], 'not_verified_by_psp')
        self.assertEqual((await agent.execute(self.sid))['order'], complete['order'])

    async def test_failed_canceled_expired_release_stock_once_without_new_payment(self):
        for final in ('failed', 'canceled', 'expired'):
            self.sid = agent.create_session()['id']
            # Restore the explicitly specified source fixture into a fresh session.
            source = agent.read(self.fixture_sid)['scope']
            agent.update_scope(self.sid, source)
            pending = await self.pending();order = pending['order'];mid = order['merchant_id']
            sku = order['line_items'][0]['item']['id']
            reserved = self.services[mid].product(sku)['stock']
            self.status = final
            result = await agent.execute(self.sid)
            self.assertEqual(result['status'], 'payment_failed')
            self.assertEqual(result['order']['amount_charged'], 0)
            self.assertEqual(self.services[mid].product(sku)['stock'], reserved + order['line_items'][0]['quantity'])
            await agent.execute(self.sid)
            self.assertEqual(self.services[mid].product(sku)['stock'], reserved + order['line_items'][0]['quantity'])
            self.assertEqual(agent.reset_session(self.sid)['status'],'draft')
            self.status = 'open'

    async def test_recover_submitted_order_before_expired_approval(self):
        from b2b_poc import wallet_core
        pending=await self.pending()
        local=agent.read(self.sid);local['status']='authorized';agent.save(local)
        with wallet_core.db() as c:
            r=wallet_core.read(pending['wallet_request_id'],c)
            r['review']['valid_until']=0;wallet_core.save(c,r)
        self.status='paid'
        recovered=await agent.execute(self.sid)
        self.assertEqual(recovered['status'],'completed')
        self.assertEqual(recovered['order']['order_id'],pending['order']['order_id'])
        self.assertEqual(sum(r[1]=='POST' for r in self.requests),1)

    async def test_wrong_amount_or_mode_cannot_complete_order(self):
        pending = await self.pending();pid = pending['order']['payment_result']['payment_id']
        self.status = 'paid'
        for key, value in [('amount', {'currency': 'EUR', 'value': '0.01'}), ('mode', 'live'),
                           ('metadata', {}), ('method', 'ideal')]:
            old = self.payments[pid][key];self.payments[pid][key] = value
            with self.assertRaises(Exception):await agent.execute(self.sid)
            self.assertEqual(agent.read(self.sid)['status'], 'payment_pending')
            self.payments[pid][key] = old

    async def test_unknown_webhook_is_inert_and_known_webhook_refetches(self):
        from b2b_poc.web import app
        pending = await self.pending();pid = pending['order']['payment_result']['payment_id']
        client = TestClient(app)
        before = len(self.requests)
        self.assertEqual(client.post('/api/payments/mollie/webhook', data={'id':'tr_unknown'}).status_code, 200)
        self.assertEqual(len(self.requests), before)
        self.status='paid'
        self.assertEqual(client.post('/api/payments/mollie/webhook', data={'id':pid, 'status':'failed'}).status_code, 200)
        client.close()
        with db() as c:
            order=json.loads(c.execute('SELECT data FROM orders WHERE mandate_id=?',(pending['mandate_id'],)).fetchone()[0])
        self.assertEqual(order['payment_status'], 'paid')

    async def test_keys_and_uncertain_attempt_retry(self):
        with patch.dict(os.environ, {'MOLLIE_TEST_API_KEY':'live_invalid'}):
            with self.assertRaisesRegex(ValueError, 'live keys'):
                mollie_test.api_key('dutch_office_store')
        order_id='uncertain-fixture'
        with patch.object(mollie_test, 'request', side_effect=ValueError('network unavailable')):
            with self.assertRaises(ValueError):mollie_test.create('dutch_office_store',order_id,12345,return_url='http://localhost:5180/')
        result=mollie_test.create('dutch_office_store',order_id,12345,return_url='http://localhost:5190/')
        self.assertEqual(self.requests[-1][3]['redirectUrl'],'http://localhost:5180/')
        count=len(self.requests)
        self.assertEqual(mollie_test.create('dutch_office_store',order_id,12345),result)
        self.assertEqual(len(self.requests),count)
        with self.assertRaisesRegex(ValueError,'changed'):
            mollie_test.create('dutch_office_store',order_id,12346)

    async def test_uncertain_attempt_expires_without_second_post(self):
        import sqlite3
        from b2b_poc.protocol import STATE
        order_id='expired-attempt-fixture'
        with patch.object(mollie_test, 'request', side_effect=ValueError('timeout')):
            with self.assertRaises(ValueError):mollie_test.create('dutch_office_store',order_id,100)
        with sqlite3.connect(STATE/'mollie-attempts.sqlite') as c:
            c.execute('UPDATE attempts SET created=? WHERE id=?',(time.time()-3601,order_id))
        before=len(self.requests)
        with self.assertRaisesRegex(ValueError,'reconcile'):
            mollie_test.create('dutch_office_store',order_id,100)
        self.assertEqual(len(self.requests),before)

    async def test_http_adapter_uses_fixed_host_test_key_and_sanitizes_error(self):
        import httpx
        # Bypass the fixture's high-level mock to inspect actual HTTP requests.
        self.request_patch.stop()
        with patch.dict(os.environ, {'MOLLIE_TEST_API_KEY':'test_localfixture'}):
            seen=[]
            def transport(req):
                seen.append(req)
                return httpx.Response(401,json={'detail':'must-not-escape'},request=req)
            real_client=httpx.Client
            with patch.object(httpx,'Client',side_effect=lambda **kw:real_client(transport=httpx.MockTransport(transport),**kw)):
                with self.assertRaises(ValueError) as caught:
                    mollie_test.request('dutch_office_store','POST','payments',{'method':'creditcard'},'stable-id')
            self.assertNotIn('must-not-escape',str(caught.exception))
            self.assertEqual(str(seen[0].url),'https://api.mollie.com/v2/payments')
            self.assertEqual(seen[0].headers['Idempotency-Key'],'stable-id')
            self.assertEqual(seen[0].headers['Authorization'],'Bearer test_localfixture')
