from b2b_poc import tests as _isolated_test_storage
import unittest,json
from unittest.mock import patch
from fastapi.testclient import TestClient
from fastmcp.exceptions import ToolError
from b2b_poc.tests import test_flow
from b2b_poc import agent,wallet_core as wallet
from b2b_poc.protocol import verify_jwt,digest

class WalletBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):await test_flow.FlowTests.asyncSetUp(self)

    async def test_roles_stages_content_and_signed_evidence(self):
        review=await agent.review(self.sid);rid=review['wallet_request_id'];h=review['review_hash']
        for u,stage,hash_,confirmed in [('employee','checkout',h,True),('admin','checkout',h,True),('buyer','checkout',h,True),('approver','payment',h,True),('approver','checkout','wrong',True),('approver','checkout',h,False)]:
            with self.assertRaises(ValueError):wallet.approve(rid,u,stage,hash_,confirmed)
        first=wallet.approve(rid,'approver','checkout',h,True)
        self.assertEqual(first['status'],'partially_approved');self.assertNotIn('open_checkout',first)
        self.assertNotIn('proof_jwt',first['approvals'][0])
        wallet.approve(rid,'approver','checkout',h,True)
        stored=wallet.read(rid);self.assertEqual(len(stored['approvals']),1)
        a=stored['approvals'][0]
        self.assertEqual(verify_jwt(a['proof_jwt'],wallet.private_key('personal-approver')),a['proof'])
        self.assertEqual(digest(a['proof_jwt']),a['proof_hash'])
        wallet.approve(rid,'approver','payment',h,True);signed=agent.sync_wallet(self.sid)
        self.assertEqual(signed['authorization']['source'],'business_wallet')
        self.assertEqual(len(signed['mandates']),2)
        wallet.invalidate(rid,'revoked','approver');agent.sync_wallet(self.sid)
        with self.assertRaises(ValueError):await agent.execute(self.sid)
        self.assertTrue(all(m['status']=='revoked' for m in agent.public(agent.read(self.sid))['mandates']))

    async def test_automatic_cards_follow_payment_approver(self):
        from ap2.sdk.generated.open_payment_mandate import OpenPaymentMandate,AllowedPaymentInstruments
        from ap2.sdk.generated.payment_mandate import PaymentMandate
        from ap2.sdk.generated.types.payment_instrument import PaymentInstrument
        from ap2.sdk.constraints import check_payment_constraints
        for user,expected in [('buyer','canal-bank-emma-4242'),('approver','canal-bank-delta-works-8080')]:
            with self.subTest(user=user):
                sid=agent.create_session()['id']
                scope=agent.read(self.sid)['scope'].copy()
                scope['budget_minor']=600000
                scope['requirements']=[{**r,'qty':1} for r in scope['requirements']]
                agent.update_scope(sid,scope)
                review=await agent.review(sid);rid=review['wallet_request_id'];h=review['review_hash']
                wallet.approve(rid,user,'checkout',h,True)
                wallet.approve(rid,user,'payment',h,True)
                stored=wallet.read(rid)
                self.assertEqual(stored['payment_instrument']['id'],expected)
                self.assertEqual(stored['approvals'][-1]['proof']['payment_instrument']['id'],expected)
                agent.sync_wallet(sid)
                order=await agent.execute(sid)
                self.assertEqual(order['order']['payment_result']['instrument_id'],expected)
                opened=OpenPaymentMandate.model_validate(stored['payment_payload'])
                self.assertEqual(next(c.allowed[0].id for c in opened.constraints if isinstance(c,AllowedPaymentInstruments)),expected)

    async def test_both_allowed_stores_are_signed_when_only_one_has_an_offer(self):
        from ap2.sdk.generated.open_checkout_mandate import AllowedMerchants, OpenCheckoutMandate
        from ap2.sdk.generated.open_payment_mandate import AllowedPayees, OpenPaymentMandate

        submitted = await agent.review(self.sid)
        original = submitted['review']
        review = {**original, 'options': original['options'][:1],
                  'scope': {**original['scope'], 'budget_minor': 35000, 'allowed_merchant_ids': ['dutch_office_store', 'tulip_office_store']}}
        review_hash = digest(review)
        request = wallet.create(self.sid, review, review_hash, wallet.read(submitted['wallet_request_id'])['agent_public'])
        rid = request['id']
        wallet.approve(rid, 'buyer', 'checkout', review_hash, True)
        wallet.approve(rid, 'buyer', 'payment', review_hash, True)
        record = wallet.read(rid)
        expected = ['dutch_office_store', 'tulip_office_store']
        checkout = OpenCheckoutMandate.model_validate(record['checkout_payload'])
        payment = OpenPaymentMandate.model_validate(record['payment_payload'])
        self.assertEqual(next([m.id for m in c.allowed] for c in checkout.constraints if isinstance(c, AllowedMerchants)), expected)
        self.assertEqual(next([m.id for m in c.allowed] for c in payment.constraints if isinstance(c, AllowedPayees)), expected)

    async def test_wallet_http_boundary(self):
        from b2b_poc.wallet_web import app
        review=await agent.review(self.sid);rid=review['wallet_request_id']
        with TestClient(app) as client:
            self.assertEqual(client.get('/api/requests').status_code,401)
            self.assertEqual(client.get('/service/requests/'+rid).status_code,401)
            self.assertEqual(client.post('/api/login',json={'user_id':'admin'}).status_code,403)
            headers={'Origin':'http://localhost:5190','X-Wallet-Action':'1'}
            client.post('/api/login',json={'user_id':'buyer'},headers=headers)
            self.assertEqual(client.get('/api/admin/team').status_code,403)
            self.assertEqual(client.post('/api/requests/'+rid+'/approve',json={'stage':'checkout','review_hash':review['review_hash'],'confirmed':True},headers=headers).status_code,400)
            client.post('/api/login',json={'user_id':'admin'},headers=headers)
            self.assertEqual(client.get('/api/admin/team').status_code,200)
            types=client.get('/api/admin/types').json()
            self.assertEqual(len(types),8)
            self.assertIn('com.emvco.dpc.card',types)
            self.assertIn('urn:delta-works:demo:pid:1',types)
            self.assertIn('eu.we-build:authorisedsignatories:1',types)
            organization=client.get('/api/admin/organization').json()
            self.assertNotIn('d',organization['key'])
            self.assertEqual(len(organization['identifiers']),1)
            from b2b_poc import mobile_wallet
            identifier=organization['identifiers'][0]
            self.assertEqual(identifier['identifier'],mobile_wallet.issuer_identifier('demo_pid'))
            self.assertEqual(identifier['identifier'],mobile_wallet.issuer_identifier('authorised_signatories'))
            self.assertEqual(identifier['verification_method'],'delta-works-wallet-key-1')
            self.assertEqual(identifier['method'],'x5c (X.509)')
            self.assertTrue(identifier['certificate']['test'])
            self.assertNotIn('d',identifier['key'])
            self.assertEqual(client.post('/api/requests/'+rid+'/approve',json={'stage':'checkout','review_hash':review['review_hash'],'confirmed':True},headers=headers).status_code,400)
            self.assertEqual(client.get('/').headers['x-frame-options'],'DENY')

    async def test_processor_has_real_simulated_receipt_and_consumes_once(self):
        review=await agent.review(self.sid);test_flow.FlowTests.wallet_approve(self,self.sid,review['review_hash'])
        result=await agent.execute(self.sid)
        self.assertEqual(result['order']['payment_result']['status'],'simulated_paid')
        from b2b_poc import payment_demo
        with payment_demo.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM payments').fetchone()[0],1)
        await agent.execute(self.sid)
        with payment_demo.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM payments').fetchone()[0],1)

    async def test_expired_or_rejected_request_cannot_issue(self):
        review=await agent.review(self.sid);rid=review['wallet_request_id']
        wallet.invalidate(rid,'rejected','approver')
        with self.assertRaises(ValueError):wallet.approve(rid,'approver','checkout',review['review_hash'],True)
        r=wallet.read(rid)
        with patch('b2b_poc.wallet_core.time.time',return_value=r['review']['valid_until']+1):
            with self.assertRaises(ValueError):wallet.approve(rid,'approver','checkout',review['review_hash'],True)

    async def test_processor_rejects_changed_amount(self):
        from b2b_poc import payment_demo
        review=await agent.review(self.sid);test_flow.FlowTests.wallet_approve(self,self.sid,review['review_hash'])
        real_pay=payment_demo.pay
        def changed(data):return real_pay({**data,'amount':data['amount']+1})
        with patch.object(payment_demo,'pay',changed):
            with self.assertRaisesRegex(ValueError,'invalid_mandate'):await agent.execute(self.sid)
        with payment_demo.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM payments').fetchone()[0],0)

    async def test_lost_processor_response_recovers_without_second_payment(self):
        from b2b_poc import payment_demo
        review=await agent.review(self.sid);test_flow.FlowTests.wallet_approve(self,self.sid,review['review_hash'])
        settle=payment_demo.settle
        def lost(data):
            settle(data)
            raise ConnectionError('Simulated lost response')
        with patch.object(payment_demo,'settle',lost):
            with self.assertRaisesRegex(ToolError,'lost response'):await agent.execute(self.sid)
        self.assertEqual(agent.read(self.sid)['status'],'authorized')
        result=await agent.execute(self.sid)
        self.assertEqual(result['status'],'completed')
        with payment_demo.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM payments').fetchone()[0],1)
