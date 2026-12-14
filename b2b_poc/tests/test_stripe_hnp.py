from b2b_poc import tests as _isolated_test_storage
import copy
import json
import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from b2b_poc import agent, stripe_hnp as hnp, wallet_core, monitor
from b2b_poc.merchant import db
from b2b_poc.tests import test_flow


class StripeHNPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await test_flow.FlowTests.asyncSetUp(self)
        with hnp.db() as c:
            c.execute('DELETE FROM bindings');c.execute('DELETE FROM operations')
        self.addCleanup(self.clear_bindings)
        env=patch.dict(os.environ,{'DELTA_STRIPE_MERCHANTS':'tulip_office_store','DELTA_MOLLIE_MERCHANTS':'','STRIPE_TEST_SECRET_KEY':'sk_test_fixture'})
        env.start();self.addCleanup(env.stop)
        self.calls=[];self.objects={};self.pi_status='succeeded';self.complete_setup=False;self.lost=False
        self.network=patch.object(hnp,'request',side_effect=self.request);self.network.start();self.addCleanup(self.network.stop)
        scope=agent.read(self.sid)['scope'];scope.update(allowed_merchant_ids=['tulip_office_store'],budget_minor=600000)
        scope['requirements']=[{**r,'qty':1} for r in scope['requirements']]
        agent.update_scope(self.sid,scope)

    def clear_bindings(self):
        with hnp.db() as c:c.execute('DELETE FROM bindings');c.execute('DELETE FROM operations')

    def request(self,method,path,payload=None,idempotency=None):
        self.calls.append((method,path,copy.deepcopy(payload),idempotency))
        if path=='account':return {'id':'acct_fixture'}
        if method=='POST' and path=='customers':return {'object':'customer','id':'cus_fixture','livemode':False,'metadata':{'binding_id':payload['metadata[binding_id]']}}
        if method=='POST' and path=='checkout/sessions':
            value={'object':'checkout.session','id':'cs_test_hnp','livemode':False,'mode':'setup','status':'open',
                'customer':payload['customer'],'metadata':{'binding_id':payload['metadata[binding_id]']},
                'client_reference_id':payload['client_reference_id'],'payment_method_types':['card'],
                'url':'https://checkout.stripe.com/c/pay/cs_test_hnp','setup_intent':None}
            self.objects['session']=value;return copy.deepcopy(value)
        if path=='checkout/sessions/cs_test_hnp':
            value=copy.deepcopy(self.objects['session'])
            if self.complete_setup:value.update(status='complete',setup_intent='seti_fixture')
            return value
        if path=='setup_intents/seti_fixture':
            return {'object':'setup_intent','id':'seti_fixture','livemode':False,'status':'succeeded','usage':'off_session',
                'customer':'cus_fixture','payment_method':'pm_fixture','metadata':{'binding_id':hnp.latest()['id'],'consent_version':hnp.CONSENT}}
        if path=='payment_methods/pm_fixture':return {'id':'pm_fixture','object':'payment_method','type':'card','livemode':False,'customer':'cus_fixture','card':{'brand':'visa','last4':'4242'}}
        if path=='payment_intents' and method=='POST':
            # A write on the merchant database must succeed: no network under its write lock.
            with db() as c:c.execute('UPDATE stock SET qty=qty WHERE merchant=?',(hnp.MERCHANT,))
            if idempotency not in self.objects:
                self.objects[idempotency]={'id':'pi_fixture','object':'payment_intent','livemode':False,'status':self.pi_status,
                    'currency':'eur','amount':int(payload['amount']),'amount_received':int(payload['amount']) if self.pi_status=='succeeded' else 0,
                    'customer':payload['customer'],'payment_method':payload['payment_method'],'payment_method_types':['card'],
                    'capture_method':'automatic','confirmation_method':'automatic',
                    'metadata':{'demo_order_id':payload['metadata[demo_order_id]'],'merchant_id':payload['metadata[merchant_id]'],'binding_id':payload['metadata[binding_id]']},
                    'client_secret':'DO_NOT_PERSIST'}
                self.objects['pi']=self.objects[idempotency]
            if self.lost:self.lost=False;raise ValueError('lost response')
            return copy.deepcopy(self.objects[idempotency])
        if path.split('?')[0]=='payment_intents/pi_fixture':
            value=copy.deepcopy(self.objects['pi']);value.update(status=self.pi_status,amount_received=value['amount'] if self.pi_status=='succeeded' else 0)
            if self.pi_status=='succeeded':
                from b2b_poc.tests.stripe_charge_fixture import charge
                value['latest_charge']=charge(value)
            return value
        raise AssertionError((method,path))

    def link(self):
        result=hnp.start('buyer',True)
        self.assertIn('setup_url',result)
        self.complete_setup=True
        self.assertEqual(hnp.status('buyer')['status'],'active')
        return hnp.latest()

    async def approved(self):
        r=await agent.review(self.sid)
        wallet_core.approve(r['wallet_request_id'],'buyer','checkout',r['review_hash'],True)
        wallet_core.approve(r['wallet_request_id'],'buyer','payment',r['review_hash'],True,payment_mode='hnp')
        agent.sync_wallet(self.sid)
        return agent.read(self.sid)

    async def test_registration_requires_consent_owner_and_verified_setup(self):
        for user,consent in [('buyer',False),('admin',True),('approver',True)]:
            with self.assertRaises(ValueError):hnp.start(user,consent)
        self.assertFalse(self.calls)
        hnp.start('buyer',True)
        self.assertEqual(hnp.status('buyer')['status'],'pending')
        self.assertIsNone(hnp.candidate('buyer',[hnp.MERCHANT]))
        self.complete_setup=True
        b=hnp.latest();original=self.request
        def wrong(method,path,*args):
            value=original(method,path,*args)
            if path=='payment_methods/pm_fixture':value['customer']='cus_wrong'
            return value
        with patch.object(hnp,'request',side_effect=wrong):
            with self.assertRaises(ValueError):hnp.status('buyer')
        self.assertEqual(hnp.latest()['status'],'pending')
        self.assertEqual(hnp.status('buyer')['status'],'active')
        self.assertFalse(any(c[1]=='payment_intents' for c in self.calls))

    async def test_network_reference_lookup_failure_does_not_repeat_payment(self):
        self.link();await self.approved();original=self.request
        def unavailable(method,path,*args):
            if '?expand' in path:raise ValueError('Reference lookup unavailable')
            return original(method,path,*args)
        with patch.object(hnp,'request',side_effect=unavailable):
            result=await agent.execute(self.sid)
        self.assertEqual(result['status'],'completed')
        self.assertNotIn('network_confirmation_id',agent.read(self.sid)['order']['payment_result'])
        await agent.execute(self.sid)
        self.assertEqual(len([c for c in self.calls if c[:2]==('POST','payment_intents')]),1)

    async def test_backend_tick_pays_exact_bound_instrument_without_browser(self):
        b=self.link();s=await self.approved()
        self.assertEqual(wallet_core.read(s['wallet_request_id'])['payment_instrument']['id'],b['instrument_id'])
        await monitor.tick()
        paid=agent.read(self.sid);self.assertEqual(paid['status'],'completed')
        o=paid['order'];self.assertEqual(o['payment_method'],'stripe_hnp_test_creditcard')
        from b2b_poc.protocol import verify_jwt,public_key
        from ap2.sdk.generated.payment_receipt import PaymentReceipt
        receipt=verify_jwt(o['payment_receipt'],public_key(hnp.MERCHANT))
        self.assertEqual(receipt['network_confirmation_id'],'stripe-test-network-fixture')
        PaymentReceipt.model_validate(receipt)
        self.assertEqual(o['payment_result']['instrument_binding'],'verified_local_mapping')
        posts=[c for c in self.calls if c[:2]==('POST','payment_intents')];self.assertEqual(len(posts),1)
        payload=posts[0][2]
        self.assertEqual(payload['payment_method'],b['payment_method']);self.assertEqual(payload['customer'],b['customer'])
        self.assertEqual(payload['amount'],str(o['amount_charged']));self.assertEqual(payload['off_session'],'true')
        self.assertEqual(payload['confirm'],'true')
        await monitor.tick();await agent.execute(self.sid)
        self.assertEqual(len([c for c in self.calls if c[:2]==('POST','payment_intents')]),1)
        with hnp.db() as c:stored=''.join(r['response'] or '' for r in c.execute('SELECT response FROM operations'))
        self.assertNotIn('DO_NOT_PERSIST',stored)

    async def test_requires_action_pauses_and_never_opens_new_checkout(self):
        self.link();await self.approved();self.pi_status='requires_action'
        s=await agent.execute(self.sid)
        self.assertEqual(s['status'],'payment_pending');self.assertEqual(s['order']['payment_status'],'requires_action')
        self.assertIsNone(s['order']['payment_result'].get('checkout_url'))
        with self.assertRaisesRegex(ValueError,'not paid'):self.services[hnp.MERCHANT].fulfillment(s['order']['order_id'])
        await monitor.tick()
        self.assertEqual(len([c for c in self.calls if c[:2]==('POST','payment_intents')]),1)

    async def test_decline_releases_reservation_once(self):
        self.link();await self.approved();self.pi_status='requires_payment_method'
        with db() as c:before={r['sku']:r['qty'] for r in c.execute('SELECT sku,qty FROM stock WHERE merchant=?',(hnp.MERCHANT,))}
        s=await agent.execute(self.sid);self.assertEqual(s['status'],'payment_failed');self.assertEqual(s['order']['amount_charged'],0)
        await agent.execute(self.sid)
        with db() as c:after={r['sku']:r['qty'] for r in c.execute('SELECT sku,qty FROM stock WHERE merchant=?',(hnp.MERCHANT,))}
        self.assertEqual(before,after)

    async def test_lost_response_retries_same_intent_and_key(self):
        self.link();await self.approved();self.lost=True
        first=await agent.execute(self.sid);self.assertEqual(first['status'],'payment_pending')
        second=await agent.execute(self.sid);self.assertEqual(second['status'],'completed')
        posts=[c for c in self.calls if c[:2]==('POST','payment_intents')]
        self.assertEqual(len(posts),2);self.assertEqual(posts[0],posts[1])
        self.assertEqual(second['order']['payment_result']['payment_id'],'pi_fixture')

    async def test_binding_revocation_blocks_spend_and_no_hosted_fallback(self):
        self.link();await self.approved();hnp.revoke('buyer')
        with self.assertRaises(Exception):await agent.execute(self.sid)
        self.assertFalse(any(c[1]=='payment_intents' for c in self.calls))
        self.assertEqual(len([c for c in self.calls if c[:2]==('POST','checkout/sessions')]),1) # setup only

    async def test_hnp_binding_covers_both_demo_merchants(self):
        binding=self.link()
        dutch='dutch_office_store'
        self.assertEqual(hnp.candidate('buyer',[dutch,hnp.MERCHANT])['id'],binding['id'])
        result=hnp.create(dutch,'dutch-demo-order',100,binding['instrument_id'])
        self.assertTrue(result['hnp'])
        binding['consent_version']=hnp.LEGACY_CONSENT
        hnp.save(binding)
        self.assertIsNone(hnp.candidate('buyer',[dutch,hnp.MERCHANT]))
        self.assertIsNotNone(hnp.candidate('buyer',[hnp.MERCHANT]))
        with self.assertRaises(ValueError):hnp.binding_for(dutch,binding['instrument_id'])

    async def test_dutch_order_completes_through_hnp(self):
        agent.update_scope(self.sid,{'allowed_merchant_ids':['dutch_office_store']})
        self.link()
        await self.approved()
        await monitor.tick()
        result=agent.read(self.sid)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['order']['merchant_id'],'dutch_office_store')
        self.assertEqual(result['order']['payment_method'],'stripe_hnp_test_creditcard')

    async def test_wrong_merchant_instrument_account_and_provider_amount_rejected(self):
        b=self.link()
        with self.assertRaises(ValueError):hnp.binding_for('unknown_store',b['instrument_id'])
        with self.assertRaises(ValueError):hnp.binding_for(hnp.MERCHANT,hnp.PREFIX+'00000000-0000-0000-0000-000000000000')
        with patch.object(hnp,'account',return_value='acct_other'):
            with self.assertRaises(ValueError):hnp.create(hnp.MERCHANT,'order',100,b['instrument_id'])
        self.assertFalse(any(c[1]=='payment_intents' for c in self.calls))
        await self.approved()
        original=self.request
        def wrong(method,path,*args):
            value=original(method,path,*args)
            if path=='payment_intents' or path.startswith('payment_intents/'):value['amount']+=1
            return value
        with patch.object(hnp,'request',side_effect=wrong):s=await agent.execute(self.sid)
        self.assertEqual(s['status'],'payment_pending');self.assertEqual(s['order']['amount_charged'],0)

    async def test_wallet_endpoints_auth_roles_origin_and_test_only(self):
        from b2b_poc.wallet_web import app
        headers={'Origin':'http://localhost:5190','X-Wallet-Action':'1'}
        with TestClient(app) as client:
            self.assertEqual(client.get('/api/payment-instruments/stripe-hnp').status_code,401)
            base='/api/payment-instruments/stripe-hnp'
            for role in ('buyer','approver'):
                client.post('/api/login',json={'user_id':role},headers=headers)
                self.assertEqual(client.get(base).status_code,403)
                self.assertEqual(client.post(base+'/setup',json={'confirmed':True},headers=headers).status_code,403)
                self.assertEqual(client.post(base+'/revoke',json={},headers=headers).status_code,403)
            client.post('/api/login',json={'user_id':'admin'},headers=headers)
            self.assertEqual(client.get(base).status_code,200)
            self.assertEqual(client.post(base+'/setup',json={'confirmed':True}).status_code,403)
            self.assertEqual(client.post(base+'/setup',json={'confirmed':False},headers=headers).status_code,400)
            response=client.post(base+'/setup',json={'confirmed':True},headers=headers)
            self.assertEqual(response.status_code,200)
            self.assertNotIn('customer',response.json()['binding'])
            self.assertEqual(hnp.latest()['actor'],'buyer')
            self.assertEqual(hnp.latest()['consented_by'],'admin')
            self.assertEqual(client.post(base+'/revoke',json={},headers=headers).status_code,200)
        with patch.dict(os.environ,{'STRIPE_TEST_SECRET_KEY':'sk_live_rejected'}):
            with self.assertRaises(ValueError):hnp.account()

    async def test_price_watch_waits_then_backend_pays_after_trigger(self):
        self.link()
        agent.update_scope(self.sid,{'purchase_mode':'price_watch','trigger_total_minor':100000})
        await self.approved()
        await monitor.tick()
        self.assertFalse(any(c[1]=='payment_intents' for c in self.calls))
        with db() as c:c.execute('UPDATE stock SET price=1000 WHERE merchant=?',(hnp.MERCHANT,))
        await monitor.tick()
        self.assertEqual(agent.read(self.sid)['status'],'completed')
        self.assertEqual(len([c for c in self.calls if c[:2]==('POST','payment_intents')]),1)

    async def test_revoked_mandate_prevents_psp_request(self):
        self.link();s=await self.approved()
        wallet_core.invalidate(s['wallet_request_id'],'revoked','buyer')
        await monitor.tick()
        self.assertFalse(any(c[1]=='payment_intents' for c in self.calls))

    async def test_signed_wrong_audience_nonce_hash_and_replay(self):
        from ap2.sdk.mandate import MandateClient
        from ap2.sdk.generated.checkout_mandate import CheckoutMandate
        from ap2.sdk.generated.payment_mandate import PaymentMandate
        from ap2.sdk.generated.open_payment_mandate import OpenPaymentMandate,AllowedPaymentInstruments
        from ap2.sdk.generated.types.amount import Amount
        from ap2.sdk.generated.types.merchant import Merchant
        from b2b_poc.models import Line,Scope,Selection,requirements,selection_items
        from b2b_poc.protocol import key
        self.link();s=await self.approved();service=self.services[hnp.MERCHANT]
        picks=selection_items(Selection(**s['selections'][0]))
        lines=[Line(item_id=picks[r.id],qty=r.qty) for r in requirements(Scope(**s['scope']))]
        from b2b_poc import ucp
        q=service.prepare(lines,s['open_checkout'],s['open_payment'],ucp.shipping_request(Scope(**s['scope'])))
        instrument=next(c.allowed[0] for c in OpenPaymentMandate.model_validate(s['authorization']['open_payment']).constraints if isinstance(c,AllowedPaymentInstruments))
        amount=next(x['amount'] for x in q['checkout']['totals'] if x['type']=='total')
        client=MandateClient()
        def chains(aud,nonce,transaction):
            checkout=client.present(holder_key=key('delta-agent'),mandate_token=s['open_checkout'],payloads=[CheckoutMandate(checkout_jwt=q['checkout_jwt'],checkout_hash=q['checkout_hash'])],nonce=nonce,aud=aud)
            pm=PaymentMandate(transaction_id=transaction,payee=Merchant(**service.info),payment_amount=Amount(amount=amount,currency='EUR'),payment_instrument=instrument)
            payment=client.present(holder_key=key('delta-agent'),mandate_token=s['open_payment'],payloads=[pm],nonce=nonce,aud=aud)
            return checkout,payment
        for aud,nonce,transaction in [('wrong',q['nonce'],q['checkout_hash']),(hnp.MERCHANT,'wrong',q['checkout_hash']),(hnp.MERCHANT,q['nonce'],'wrong')]:
            with self.assertRaises(Exception):service.complete(q['quote_id'],*chains(aud,nonce,transaction))
        self.assertFalse(any(c[1]=='payment_intents' for c in self.calls))
        valid=chains(hnp.MERCHANT,q['nonce'],q['checkout_hash'])
        first=service.complete(q['quote_id'],*valid);second=service.complete(q['quote_id'],*valid)
        self.assertEqual(first['order_id'],second['order_id'])
        self.assertEqual(len([c for c in self.calls if c[:2]==('POST','payment_intents')]),1)

    async def test_known_payment_reconciles_after_revocation_without_new_post(self):
        self.link();await self.approved()
        original=hnp.checked
        with patch.object(hnp,'checked',side_effect=ValueError('local response lost')):
            pending=await agent.execute(self.sid)
        self.assertEqual(pending['status'],'payment_pending')
        hnp.revoke('buyer')
        paid=await agent.execute(self.sid)
        self.assertEqual(paid['status'],'completed')
        self.assertEqual(len([c for c in self.calls if c[:2]==('POST','payment_intents')]),1)

    async def test_uncertain_expired_attempt_holds_stock_without_new_post(self):
        import time
        self.link();await self.approved();self.lost=True
        s=await agent.execute(self.sid)
        with hnp.db() as c:c.execute('UPDATE operations SET created=? WHERE id=?',(time.time()-25*3600,'payment:'+s['order']['order_id']))
        again=await agent.execute(self.sid)
        self.assertEqual(again['order']['payment_status'],'reconciliation_required')
        self.assertTrue(again['order']['stock_reserved'])
        self.assertEqual(len([c for c in self.calls if c[:2]==('POST','payment_intents')]),1)

    async def test_stale_setup_response_cannot_undo_revocation(self):
        hnp.start('buyer',True)
        pending=hnp.latest();hnp.revoke('buyer');self.complete_setup=True
        with self.assertRaises(ValueError):hnp.reconcile(pending)
        self.assertEqual(hnp.latest()['status'],'revoked')
