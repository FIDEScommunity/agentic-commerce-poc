"""Contract checks against AP2 v0.2, independent from extra application wishes."""
from b2b_poc import tests as _isolated
import unittest
from unittest.mock import patch
from ap2.sdk.generated.checkout_receipt import CheckoutReceipt
from ap2.sdk.generated.payment_receipt import PaymentReceipt
from b2b_poc.tests import test_flow
from b2b_poc import agent,wallet_core
from b2b_poc.protocol import verify_open,verify_jwt,public_key,digest
from b2b_poc.ap2_receipts import closed_reference,open_reference,verify as verify_receipt
from b2b_poc.models import OfficeOpenCheckoutMandate,Policy
from b2b_poc.certificates import create_mandate

class AP2ConformanceTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_flow.FlowTests.asyncSetUp
    approved=test_flow.FlowTests.approved
    wallet_approve=test_flow.FlowTests.wallet_approve

    async def test_standard_roots_and_price_watch_constraint(self):
        agent.update_scope(self.sid,{'purchase_mode':'price_watch','trigger_total_minor':100000})
        await self.approved();s=agent.read(self.sid)
        checkout,payment=verify_open(s['open_checkout'],s['open_payment'])
        self.assertEqual(set(checkout.model_dump()),{'vct','constraints','cnf','iat','exp'})
        self.assertEqual({c.type for c in checkout.constraints},{'checkout.allowed_merchants','checkout.line_items'})
        cap=next(c for c in payment.constraints if c.type=='payment.amount_range')
        self.assertEqual(cap.max,100000)
        self.assertEqual(next(c for c in payment.constraints if c.type=='payment.reference').conditional_transaction_id,open_reference(s['open_checkout']))
        self.assertNotIn('delivery_address',str(checkout.model_dump()))
        self.assertEqual(wallet_core.read(s['wallet_request_id'])['review']['scope']['delivery_address'],s['scope']['delivery_address'])

    async def test_success_receipts_validate_and_bind_to_leaf_not_checkout_hash(self):
        await self.approved();result=await agent.execute(self.sid);s=agent.read(self.sid);o=s['order']
        checkout=verify_jwt(o['checkout_receipt'],public_key(o['merchant_id']))
        payment=verify_jwt(o['payment_receipt'],public_key('delta-payment-processor'))
        CheckoutReceipt.model_validate(checkout);PaymentReceipt.model_validate(payment)
        self.assertEqual(checkout['reference'],closed_reference(s['ap2_evidence'][s['mandate_id']]['checkout_chain']))
        self.assertEqual(payment['reference'],closed_reference(s['ap2_evidence'][s['mandate_id']]['payment_chain']))
        self.assertNotEqual(checkout['reference'],o['checkout_hash'])
        self.assertEqual(checkout['status'],'Success');self.assertEqual(payment['status'],'Success')
        self.assertNotIn('ap2_evidence',result)
        self.assertNotIn('checkout_receipt',result['order'])
        self.assertNotIn('payment_receipt',result['order'])
        self.assertEqual(s['ap2_evidence'][s['mandate_id']]['payment_receipt'],o['payment_receipt'])
        with self.assertRaisesRegex(ValueError,'binding'):
            verify_receipt(o['checkout_receipt'],public_key(o['merchant_id']),'checkout','wrong',o['merchant_id'])

    async def test_legacy_extension_cannot_authorize_new_standard_purchase(self):
        await self.approved();s=agent.read(self.sid);checkout,_=verify_open(s['open_checkout'],s['open_payment'])
        from b2b_poc.models import Scope,Selection
        legacy=OfficeOpenCheckoutMandate(**checkout.model_dump(),office_policy=Policy(mandate_id=s['mandate_id'],scope=Scope.model_validate(s['scope']),selections=[Selection(**p) for p in s['selections']]))
        token=create_mandate(legacy)
        with self.assertRaises(Exception):verify_open(token,s['open_payment'])

    async def test_rejection_returns_signed_ap2_receipt_and_no_order(self):
        await self.approved()
        # Rejected transaction still produces a receipt bound to the submitted leaf.
        from b2b_poc import payment_demo
        real=payment_demo.pay
        with patch.object(payment_demo,'pay',lambda data:real({**data,'amount':data['amount']+1})):
            with self.assertRaisesRegex(ValueError,'invalid_mandate'):await agent.execute(self.sid)
        s=agent.read(self.sid)
        self.assertNotIn('order',s)
        evidence=next(e for e in s['mandate_events'] if e['kind']=='checkout_receipt')
        CheckoutReceipt.model_validate(evidence['payload'])
        self.assertEqual(evidence['payload']['status'],'Error')
        raw=s['ap2_evidence'][s['mandate_id']]['rejections'][0]['checkout_receipt']
        self.assertEqual(verify_jwt(raw,public_key(s['pending_checkout']['merchant_id'])),evidence['payload'])

    async def test_application_agreement_tampering_is_not_silently_accepted(self):
        await self.approved();s=agent.read(self.sid)
        with wallet_core.db() as c:
            r=wallet_core.read(s['wallet_request_id'],c);r['review']['scope']['delivery_address']='Changed destination';wallet_core.save(c,r)
        with self.assertRaisesRegex(ValueError,'changed'):agent.sync_wallet(self.sid)

    async def test_unknown_constraint_fails_closed(self):
        from ap2.sdk.generated.open_payment_mandate import OpenPaymentMandate
        await self.approved();s=agent.read(self.sid);_,payment=verify_open(s['open_checkout'],s['open_payment'])
        class Unsupported(OpenPaymentMandate):
            constraints:list[dict]
        unknown=Unsupported(**{**payment.model_dump(mode='json'),'constraints':[{'type':'example.unknown','limit':1}]})
        with self.assertRaisesRegex(ValueError,'unsupported'):
            verify_open(s['open_checkout'],create_mandate(unknown))

    async def test_external_receipt_does_not_invent_network_confirmation(self):
        import json
        from b2b_poc.protocol import key,ROOT
        from b2b_poc.ap2_receipts import create
        token=create('payment',key('delta-agent'),'urn:delta-works:psp-adapter:test','leaf',success=True,identifier='test-payment',psp_id='test-payment')
        content=verify_jwt(token,public_key('delta-agent'))
        self.assertNotIn('network_confirmation_id',content)
        # Explicit upstream discrepancy, not a claim of JSON-schema conformance.
        schema=json.loads((ROOT/'AP2/code/sdk/schemas/ap2/payment_receipt.json').read_text())
        self.assertIn('network_confirmation_id',schema['oneOf'][0]['required'])
