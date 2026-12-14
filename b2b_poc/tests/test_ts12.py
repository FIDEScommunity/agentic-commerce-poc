from b2b_poc import tests as _isolated_test_storage
import unittest,time,json,secrets
from fastapi.testclient import TestClient
from b2b_poc import ts12,mobile_wallet as m,wallet_core as core
from b2b_poc.tests import test_mobile_wallet as fixtures
class TS12Tests(unittest.IsolatedAsyncioTestCase):
    issue=fixtures.MobileWalletTests.issue
    async def asyncSetUp(self):
        await fixtures.MobileWalletTests.asyncSetUp(self)
    def presentation(self,session,overrides=None):
        with core.db() as c:s=m.get(c,session['id'],'presentation')
        token=self.credentials['sca_test']
        proof={'aud':s['request']['client_id'],'nonce':s['request']['nonce'],'iat':int(time.time()),'sd_hash':m.hashed(token),
            'transaction_data_hashes':[m.hashed(s['request']['transaction_data'][0])],'transaction_data_hashes_alg':'sha-256',
            'response_mode':'direct_post','jti':secrets.token_urlsafe(32),'amr':[{'possession':'key_in_local_internal_wscd'},{'inherence':'face_device'}],**(overrides or {})}
        return s['request']['state'],{'sca':[token+m.sign(proof,self.holder,'kb+jwt')]}
    async def test_metadata_and_safe_end_to_end(self):
        import jsonschema
        session=ts12.start('approver')
        with core.db() as c:s=m.get(c,session['id'],'presentation')
        transaction=m.decode(s['request']['transaction_data'][0]);jsonschema.validate(transaction['payload'],ts12.schema())
        metadata=ts12.metadata()
        self.assertEqual(metadata['category'],'urn:eu:europa:ec:eudi:sua:sca')
        self.assertIn(transaction['type'],metadata['transaction_data_types'])
        self.assertEqual(transaction['payload']['amount'],1.23)
        before=core.read(self.rid)
        state,vp=self.presentation(session)
        with self.assertRaises(ValueError):m.verify_in_transaction(core.db(),session['id'],vp,before,'approver')
        self.assertEqual(m.complete(state,vp)['status'],'ts12_test_verified')
        self.assertEqual(core.read(self.rid)['approvals'],before['approvals'])
        with self.assertRaises(ValueError):m.complete(state,vp)
        from b2b_poc.wallet_web import app
        with TestClient(app) as client:
            self.assertEqual(client.get('/mobile/types/sca-test').json()['vct'],ts12.vct())
            self.assertEqual(client.post('/api/mobile/ts12-test').status_code,403)
    async def test_missing_binding_wrong_nonce_amr_and_response_mode_rejected(self):
        for overrides in [{'transaction_data_hashes':[]},{'transaction_data_hashes':['incorrect']},{'nonce':'wrong'},{'response_mode':'fragment'},{'amr':[]},{'amr':[{'possession':'other'}]},{'jti':''}]:
            session=ts12.start('approver');state,vp=self.presentation(session,overrides)
            with self.assertRaises(ValueError):m.complete(state,vp)
            with core.db() as c:self.assertEqual(m.get(c,session['id'],'presentation')['status'],'pending')
    async def test_wrong_person_rejected(self):
        session=ts12.start('buyer');state,vp=self.presentation(session)
        with self.assertRaises(ValueError):m.complete(state,vp)
    async def test_lissi_missing_optional_poc_fields_recorded_without_approval(self):
        session=ts12.start('approver');state,vp=self.presentation(session)
        token=self.credentials['sca_test'];proof=m.decode(vp['sca'][0].split('~')[-1].split('.')[1])
        for field in ('response_mode','jti','amr'):proof.pop(field)
        vp={'sca':[token+m.sign(proof,self.holder,'kb+jwt')]}
        self.assertEqual(m.complete(state,vp)['status'],'ts12_test_verified')
        with core.db() as c:s=m.get(c,session['id'],'presentation')
        self.assertEqual(set(s['result']['limitations']),{'missing_response_mode','missing_jti','missing_amr'})
        self.assertFalse(s['result']['ts12_response_fields_complete'])
        self.assertFalse(s['result']['payment_executed'])
        self.assertEqual(core.read(self.rid)['approvals'],[])
        with self.assertRaises(ValueError):m.complete(state,vp)
    async def test_bounded_mandate_isolated_and_exact_text_bound(self):
        import jsonschema
        session=ts12.start('approver',mode='mandate')
        with core.db() as c:s=m.get(c,session['id'],'presentation')
        tx=m.decode(s['request']['transaction_data'][0])
        self.assertEqual(tx['type'],'urn:eudi:sca:emandate:1')
        jsonschema.validate(tx['payload'],ts12.mandate_schema())
        self.assertIn('EUR 1.500',tx['payload']['purpose'])
        self.assertIn('Betaling vereist afzonderlijke toestemming',tx['payload']['purpose'])
        self.assertLessEqual(len(tx['payload']['purpose']),1000)
        state,vp=self.presentation(session)
        with self.assertRaises(ValueError):
            core.approve(self.rid,'approver','checkout',core.read(self.rid)['review_hash'],True,mobile_response={'id':session['id'],'vp_token':vp})
        self.assertEqual(m.complete(state,vp)['status'],'ts12_mandate_test_verified')
        self.assertEqual(core.read(self.rid)['approvals'],[])
        with core.db() as c:s=m.get(c,session['id'],'presentation')
        self.assertFalse(s['result']['order_executed'])
        other=ts12.start('approver',mode='mandate');state,vp=self.presentation(other)
        with core.db() as c:
            s=m.get(c,other['id'],'presentation');tx=m.decode(s['request']['transaction_data'][0]);tx['payload']['purpose']=tx['payload']['purpose'].replace('EUR 1.500','EUR 9.999');s['request']['transaction_data']=[m.encoded(tx)];m.put(c,other['id'],'presentation',s)
        with self.assertRaises(ValueError):m.complete(state,vp)

    async def test_minimal_mandate_removes_optional_date_not_transaction_binding(self):
        import jsonschema
        session=ts12.start('approver',mode='mandate_minimal')
        with core.db() as c:s=m.get(c,session['id'],'presentation')
        tx=m.decode(s['request']['transaction_data'][0])
        self.assertEqual(tx['type'],ts12.MANDATE_TYPE)
        self.assertEqual(set(tx['payload']),{'transaction_id','purpose'})
        jsonschema.validate(tx['payload'],ts12.mandate_schema())
        self.assertLess(len(tx['payload']['purpose']),300)
        state,vp=self.presentation(session,{'transaction_data_hashes':['wrong']})
        with self.assertRaises(ValueError):m.complete(state,vp)
        state,vp=self.presentation(session)
        self.assertEqual(m.complete(state,vp)['status'],'ts12_mandate_test_verified')
        self.assertEqual(core.read(self.rid)['approvals'],[])
