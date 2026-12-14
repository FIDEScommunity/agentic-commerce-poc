from b2b_poc import tests as _storage
import copy,json,unittest
from b2b_poc.stripe_confirmation import network_reference
from b2b_poc.tests.stripe_charge_fixture import intent
from b2b_poc.ap2_receipts import seal_order
from b2b_poc.protocol import key,verify_jwt,ROOT
from ap2.sdk.generated.payment_receipt import PaymentReceipt

class StripeConfirmationTests(unittest.TestCase):
    def test_only_provider_reference_from_bound_paid_test_charge(self):
        self.assertEqual(network_reference(intent(12345),12345,'pm_fixture'),'stripe-test-network-fixture')
        self.assertIsNone(network_reference(intent(12345),12345,'pm_other'))
        for change in ({'payment_intent':'pi_other'},{'livemode':True},{'amount':1},{'amount_captured':1},{'paid':False},{'captured':False}):
            value=intent(12345);value['latest_charge'].update(change)
            self.assertIsNone(network_reference(value,12345),change)
    def test_missing_empty_invalid_and_non_card_reference_is_omitted(self):
        for reference in (None,'','   ','bad\nreference',123,{},'x'*257):
            value=intent(12345);value['latest_charge']['payment_method_details']['card']['network_transaction_id']=reference
            self.assertIsNone(network_reference(value,12345))
        value=intent(12345);value['latest_charge']='ch_not_expanded';self.assertIsNone(network_reference(value,12345))
        value=intent(12345);value['latest_charge']['payment_method_details']={'type':'card','card':'malformed'};self.assertIsNone(network_reference(value,12345))
    def order(self,provider='stripe'):
        return {'order_id':'order-fixture','merchant_id':'tulip_office_store','status':'completed','closed_checkout_reference':'checkout-leaf','closed_payment_reference':'payment-leaf','payment_result':{'provider':provider,'status':'paid','payment_id':'pi_fixture','network_confirmation_id':'stripe-test-network-fixture'}}
    def test_stripe_receipt_validates_with_official_success_model(self):
        order=self.order();seal_order(order,key('tulip_office_store'))
        receipt=verify_jwt(order['payment_receipt'],key('tulip_office_store'))
        PaymentReceipt.model_validate(receipt)
        from jsonschema import Draft202012Validator
        from referencing import Registry,Resource
        from referencing.jsonschema import DRAFT202012
        base=ROOT/'AP2/code/sdk/schemas/ap2'
        status=json.loads((base/'types/receipt_status.json').read_text())
        registry=Registry().with_resource('https://ap2-protocol.org/schemas/types/receipt_status.json',Resource.from_contents(status,default_specification=DRAFT202012))
        Draft202012Validator(json.loads((base/'payment_receipt.json').read_text()),registry=registry).validate(receipt)
        self.assertEqual(receipt['network_confirmation_id'],'stripe-test-network-fixture')
        token=order['payment_receipt'];order['payment_result']['network_confirmation_id']='different'
        seal_order(order,key('tulip_office_store'));self.assertEqual(order['payment_receipt'],token,'Existing signed evidence must not be rewritten')
    def test_mollie_behavior_and_missing_stripe_reference_remain_unchanged(self):
        for provider in ('mollie','stripe'):
            order=self.order(provider)
            if provider=='stripe':order['payment_result'].pop('network_confirmation_id')
            seal_order(order,key('tulip_office_store'))
            receipt=verify_jwt(order['payment_receipt'],key('tulip_office_store'))
            self.assertNotIn('network_confirmation_id',receipt)
