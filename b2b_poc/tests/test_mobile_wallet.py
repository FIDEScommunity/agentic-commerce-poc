from b2b_poc import tests as _isolated_test_storage
import json,unittest,time
from urllib.parse import urlparse,parse_qs
from jwcrypto import jwk
from fastapi.testclient import TestClient
from b2b_poc import agent,wallet_core as core,mobile_wallet as mobile
from b2b_poc.tests import test_flow

class MobileWalletTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await test_flow.FlowTests.asyncSetUp(self)
        mobile.init();self.review=await agent.review(self.sid);self.rid=self.review['wallet_request_id']
        self.holder=jwk.JWK.generate(kty='EC',crv='P-256');self.holder.update(kid='test-phone')
        self.credentials={kind:self.issue(kind) for kind in mobile.KINDS}

    def issue(self,kind,user='approver',holder=None):
        holder=holder or self.holder
        offer=mobile.offer(user,kind)
        id=parse_qs(urlparse(offer['offer_uri']).query)['credential_offer_uri'][0].rsplit('/',1)[1]
        with core.db() as c:value=mobile.get(c,id,'offer')['value']
        access=mobile.token(value['grants']['urn:ietf:params:oauth:grant-type:pre-authorized_code']['pre-authorized_code'],'urn:ietf:params:oauth:grant-type:pre-authorized_code')['access_token']
        nonce=mobile.nonce()['c_nonce']
        proof=mobile.sign({'aud':mobile.base_url()+'/mobile','iat':int(time.time()),'nonce':nonce},holder,'openid4vci-proof+jwt',{'jwk':json.loads(holder.export_public())})
        return mobile.credential(access,{'credential_configuration_id':kind,'proofs':{'jwt':[proof]}})['credentials'][0]['credential']

    def presentations(self,session,credentials=None,holder=None,overrides=None):
        holder=holder or self.holder;credentials=credentials or self.credentials
        with core.db() as c:s=mobile.get(c,session['id'],'presentation')
        result={}
        for name,kind in [('pid','demo_pid'),('authority','authorised_signatories')]:
            token=credentials[kind]
            claims={'aud':s['request']['client_id'],'nonce':s['request']['nonce'],'iat':int(time.time()),
                'sd_hash':mobile.hashed(token),'transaction_data_hashes':[mobile.hashed(s['request']['transaction_data'][0])],'transaction_data_hashes_alg':'sha-256',**(overrides or {})}
            result[name]=[token+mobile.sign(claims,holder,'kb+jwt')]
        return s['request']['state'],result

    async def test_separate_approvals_issue_ap2_and_preserve_verifiable_evidence(self):
        first=mobile.start(self.rid,'approver');state,vp=self.presentations(first)
        approved=mobile.complete(state,vp)
        self.assertEqual(approved['status'],'partially_approved')
        with self.assertRaises(ValueError):mobile.complete(state,vp)
        second=mobile.start(self.rid,'approver');state,vp=self.presentations(second)
        self.assertEqual(mobile.complete(state,vp)['status'],'approved')
        stored=core.read(self.rid)
        self.assertEqual(stored['approvals'][0]['method'],'oid4vp_transaction_data')
        self.assertFalse(stored['approvals'][0]['simulation'])
        self.assertFalse(stored['approvals'][0]['proof']['qes'])
        self.assertNotIn('proof_jwt',core.sanitized(stored)['approvals'][0])
        self.assertEqual(agent.sync_wallet(self.sid)['authorization']['source'],'business_wallet')
        # Stored evidence is the actual wallet presentations, not a server-generated substitute signature.
        self.assertEqual(set(json.loads(stored['approvals'][0]['proof_jwt'])),{'pid','authority'})
        result=await agent.execute(self.sid)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['order']['payment_result']['status'],'simulated_paid')

    async def test_tamper_nonce_audience_transaction_and_holder_fail_without_approval(self):
        for changes in [{'nonce':'wrong'},{'aud':'evil'},{'transaction_data_hashes':['wrong']},{'sd_hash':'wrong'},{'iat':0}]:
            session=mobile.start(self.rid,'approver');state,vp=self.presentations(session,overrides=changes)
            with self.assertRaises(ValueError):mobile.complete(state,vp)
        session=mobile.start(self.rid,'approver');wrong=jwk.JWK.generate(kty='EC',crv='P-256')
        state,vp=self.presentations(session,holder=wrong)
        with self.assertRaises(ValueError):mobile.complete(state,vp)
        self.assertEqual(core.read(self.rid)['approvals'],[])

    async def test_person_mismatch_revocation_expiry_and_scope_changes_rejected(self):
        other={**self.credentials,'demo_pid':self.issue('demo_pid','buyer')}
        session=mobile.start(self.rid,'approver');state,vp=self.presentations(session,credentials=other)
        with self.assertRaises(ValueError):mobile.complete(state,vp)
        session=mobile.start(self.rid,'approver');state,vp=self.presentations(session)
        with core.db() as c:c.execute('UPDATE mobile_credentials SET revoked=1')
        with self.assertRaises(ValueError):mobile.complete(state,vp)
        with core.db() as c:c.execute('UPDATE mobile_credentials SET revoked=0')
        r=core.read(self.rid);r['stage']='payment'
        with core.db() as c:core.save(c,r)
        with self.assertRaises(ValueError):mobile.complete(state,vp)
        self.assertEqual(core.read(self.rid)['approvals'],[])

    async def test_http_protocol_and_browser_boundaries(self):
        from b2b_poc.wallet_web import app
        with TestClient(app) as client:
            self.assertEqual(client.get('/.well-known/openid-credential-issuer/mobile').json()['credential_issuer'],mobile.base_url()+'/mobile')
            self.assertEqual(client.get('/mobile/jwks').status_code,200)
            for key in client.get('/mobile/jwks').json()['keys']:self.assertNotIn('d',key)
            self.assertEqual(client.post('/api/admin/mobile/offers',json={'user_id':'buyer','kind':'demo_pid'}).status_code,403)
            self.assertEqual(client.post('/mobile/response',data={'state':'bad','vp_token':'{}'}).status_code,400)
            self.assertEqual(client.post('/mobile/response',json={}).status_code,415)
            session=mobile.start(self.rid,'approver');state,vp=self.presentations(session)
            response=client.post('/mobile/response',data={'state':state,'vp_token':json.dumps(vp)})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['status'],'partially_approved')

    async def test_issuance_over_http_and_single_use_proof(self):
        from b2b_poc.wallet_web import app
        with TestClient(app) as client:
            headers={'Origin':'http://localhost:5190','X-Wallet-Action':'1'}
            client.post('/api/login',headers=headers,json={'user_id':'admin'})
            response=client.post('/api/admin/mobile/offers',headers=headers,json={'user_id':'approver','kind':'demo_pid'})
            self.assertEqual(response.status_code,200)
            uri=response.json()['offer_uri'];offer_uri=parse_qs(urlparse(uri).query)['credential_offer_uri'][0]
            self.assertEqual(client.get('/api/mobile/qr',params={'value':uri}).headers['content-type'],'image/svg+xml')
            offer=client.get(urlparse(offer_uri).path).json()
            code=offer['grants']['urn:ietf:params:oauth:grant-type:pre-authorized_code']['pre-authorized_code']
            form={'grant_type':'urn:ietf:params:oauth:grant-type:pre-authorized_code','pre-authorized_code':code}
            token=client.post('/mobile/token',data=form).json()['access_token']
            self.assertEqual(client.post('/mobile/token',data=form).status_code,400)
            nonce=client.post('/mobile/nonce').json()['c_nonce']
            proof=mobile.sign({'aud':mobile.base_url()+'/mobile','iat':int(time.time()),'nonce':nonce},self.holder,'openid4vci-proof+jwt',{'jwk':json.loads(self.holder.export_public())})
            body={'credential_configuration_id':'demo_pid','proofs':{'jwt':[proof]}}
            auth={'Authorization':'Bearer '+token}
            issued=client.post('/mobile/credential',headers=auth,json=body)
            self.assertEqual(issued.status_code,200,issued.text)
            self.assertTrue(issued.json()['credentials'][0]['credential'].endswith('~'))
            self.assertEqual(client.post('/mobile/credential',headers=auth,json=body).status_code,400)
            rows=client.get('/api/admin/mobile/credentials').json()
            row=rows[-1]
            self.assertEqual(client.post('/api/admin/mobile/credentials/'+row['id']+'/revoke',headers=headers).status_code,200)

    async def test_both_test_credentials_valid_for_ninety_days(self):
        for credential in self.credentials.values():
            payload=mobile.decode(credential.split('~')[0].split('.')[1])
            self.assertEqual(payload['exp']-payload['iat'],90*24*60*60)

    async def test_certificate_issuer_verifies_credential(self):
        for kind,credential in self.credentials.items():
            token=credential.split('~')[0];header=mobile.decode(token.split('.')[0]);claims=mobile.decode(token.split('.')[1])
            self.assertEqual(claims['iss'],mobile.issuer_identifier(kind))
            self.assertEqual(header['kid'],'delta-works-wallet-key-1')
            resolved=mobile.credential_issuer_key(token,kind)
            self.assertEqual(mobile.verified(token,resolved,'dc+sd-jwt')['vct'],mobile.KINDS[kind])

    async def test_legacy_wallet_request_with_did_holder_key(self):
        offer=mobile.offer('approver','demo_pid');id=parse_qs(urlparse(offer['offer_uri']).query)['credential_offer_uri'][0].rsplit('/',1)[1]
        with core.db() as c:code=mobile.get(c,id,'offer')['value']['grants']['urn:ietf:params:oauth:grant-type:pre-authorized_code']['pre-authorized_code']
        access=mobile.token(code,'urn:ietf:params:oauth:grant-type:pre-authorized_code')['access_token']
        nonce=mobile.nonce()['c_nonce'];public=json.loads(self.holder.export_public());public={k:public[k] for k in ('kty','crv','x','y')}
        did='did:jwk:'+mobile.encoded(public)
        proof=mobile.sign({'aud':mobile.base_url()+'/mobile','iat':int(time.time()),'nonce':nonce},self.holder,'openid4vci-proof+jwt',{'kid':did+'#0'})
        result=mobile.credential(access,{'format':'dc+sd-jwt','proof':{'proof_type':'jwt','jwt':proof},'proofs':None,'credential_configuration_id':'demo_pid','client_id_scheme':'did','client_id':did})
        self.assertIn('credentials',result)

    async def test_transaction_authorized_by_authority_credential_only(self):
        session=mobile.start(self.rid,'approver');state,vp=self.presentations(session)
        with core.db() as c:s=mobile.get(c,session['id'],'presentation')
        transaction=mobile.decode(s['request']['transaction_data'][0])
        self.assertEqual(transaction['credential_ids'],['authority'])
        # OID4VP authorizes with one referenced credential; PID remains holder-bound identity proof.
        token=self.credentials['demo_pid']
        kb=mobile.sign({'aud':s['request']['client_id'],'nonce':s['request']['nonce'],'iat':int(time.time()),'sd_hash':mobile.hashed(token)},self.holder,'kb+jwt')
        vp['pid']=[token+kb]
        self.assertEqual(mobile.complete(state,vp)['status'],'partially_approved')

    async def test_x5c_issuance_and_organization_mandates(self):
        from b2b_poc.certificates import verification_key
        for token in self.credentials.values():
            header=mobile.decode(token.split('.')[0]);claims=mobile.decode(token.split('.')[1])
            self.assertEqual(len(header['x5c']),2)
            self.assertEqual(claims['iss'],core.organization_identifier())
            self.assertFalse(claims['iss'].startswith('did:'))
            self.assertEqual(verification_key(header,claims['iss']).thumbprint(),core.private_key('delta-wallet').thumbprint())
            with self.assertRaises(ValueError):verification_key(header,'https://wrong.example/mobile')
            with self.assertRaises(ValueError):verification_key({**header,'x5c':list(reversed(header['x5c']))},claims['iss'])
        session=mobile.start(self.rid,'approver');state,vp=self.presentations(session)
        self.assertEqual(mobile.complete(state,vp)['status'],'partially_approved')
        header=mobile.decode(core.read(self.rid)['open_checkout'].split('.')[0])
        self.assertEqual(len(header['x5c']),2)
        self.assertEqual(mobile.issuer_identifier('demo_pid'),mobile.issuer_identifier('authorised_signatories'))

    async def test_legacy_mobile_credentials_are_rejected(self):
        token=self.credentials['demo_pid'];claims=mobile.decode(token.split('.')[1])
        legacy=mobile.sign(claims,core.private_key('delta-wallet'),'dc+sd-jwt')
        with self.assertRaises(ValueError):mobile.credential_issuer_key(legacy,'demo_pid')

    async def test_historical_ap2_key_ids_remain_available_for_audit(self):
        from b2b_poc.protocol import mandate_issuer,public_key,did_jwk
        for kid in ('delta-wallet','delta-works-wallet-key-1',did_jwk(public_key('delta-wallet'))+'#0'):
            header=mobile.encoded({'alg':'ES256','kid':kid})
            self.assertEqual(mandate_issuer(header+'.placeholder.signature').thumbprint(),public_key('delta-wallet').thumbprint())

    async def test_authorization_request_is_signed_and_bound_to_dns(self):
        from b2b_poc.certificates import verification_key
        session=mobile.start(self.rid,'approver')
        token=mobile.authorization_request(session['id'])
        header=mobile.decode(token.split('.')[0]);payload=mobile.decode(token.split('.')[1])
        key=verification_key(header)
        claims=mobile.verified(token,key,'oauth-authz-req+jwt')
        self.assertEqual(header['alg'],'ES256')
        self.assertEqual(claims['iss'],claims['client_id'])
        self.assertEqual(claims['aud'],'https://self-issued.me/v2')
        self.assertEqual(claims['client_id'],'x509_san_dns:'+urlparse(mobile.base_url()).hostname)
        self.assertEqual(claims['transaction_data'],payload['transaction_data'])
        with self.assertRaises(ValueError):mobile.verified(token[:-4]+'AAAA',key,'oauth-authz-req+jwt')

    async def test_presentation_only_cannot_approve_mandates(self):
        session=mobile.start_presentation_test(self.rid,'approver')
        with core.db() as c:s=mobile.get(c,session['id'],'presentation')
        self.assertNotIn('transaction_data',s['request'])
        result={}
        for name,kind in [('pid','demo_pid'),('authority','authorised_signatories')]:
            token=self.credentials[kind]
            claims={'aud':s['request']['client_id'],'nonce':s['request']['nonce'],'iat':int(time.time()),'sd_hash':mobile.hashed(token)}
            result[name]=[token+mobile.sign(claims,self.holder,'kb+jwt')]
        before=core.read(self.rid)
        with self.assertRaises(ValueError):
            core.approve(self.rid,'approver','checkout',before['review_hash'],True,mobile_response={'id':session['id'],'vp_token':result})
        self.assertEqual(mobile.complete(s['request']['state'],result)['status'],'presentation_verified')
        after=core.read(self.rid)
        self.assertEqual(after['approvals'],before['approvals'])
        self.assertEqual(after.get('open_checkout'),before.get('open_checkout'))
        with self.assertRaises(ValueError):mobile.complete(s['request']['state'],result)
        from b2b_poc.wallet_web import app
        headers={'Origin':'http://localhost:5190','X-Wallet-Action':'1'}
        with TestClient(app) as client:
            path='/api/admin/verifications'
            self.assertEqual(client.get(path).status_code,401)
            client.post('/api/login',json={'user_id':'approver'},headers=headers)
            self.assertEqual(client.get(path).status_code,403)
            client.post('/api/login',json={'user_id':'admin'},headers=headers)
            items=client.get(path,params={'q':self.rid}).json()['items']
            self.assertEqual([e['kind'] for e in items],[
                'mobile_presentation_rejected','mobile_presentation_test_verified'])
            self.assertEqual(items[1]['data']['dcql_query'],s['request']['dcql_query'])
            self.assertNotIn(result['pid'][0],json.dumps(items))
