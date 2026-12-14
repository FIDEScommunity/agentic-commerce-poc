"""Deliberately narrow OID4VCI/VP demo profile; no QES or public exposure by default."""
import base64,hashlib,json,os,secrets,time,uuid
from urllib.parse import urlencode,urlparse
from jwcrypto import jwk,jwt
from b2b_poc import wallet_core as core

PID='urn:delta-works:demo:pid:1'
AUTH='eu.we-build:authorisedsignatories:1'
TRANSACTION='urn:delta-works:ap2-approval:1'
CREDENTIAL_LIFETIME_SECONDS=90*24*60*60
EUID='DEMO-NL-DELTA-WORKS'
KINDS={'demo_pid':PID,'authorised_signatories':AUTH}

def base_url():
    value=os.environ.get('DELTA_MOBILE_BASE_URL','http://localhost:5190').rstrip('/')
    p=urlparse(value)
    if p.query or p.fragment or p.path or p.username or (p.scheme!='https' and value not in ('http://localhost:5190','http://127.0.0.1:5190')):
        raise ValueError('Mobile base URL must be an HTTPS origin (loopback allowed for tests)')
    return value

KINDS['sca_test']=base_url()+'/mobile/types/sca-test'

def init():
    with core.db() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS mobile_objects(id TEXT PRIMARY KEY,kind TEXT,data TEXT);
        CREATE TABLE IF NOT EXISTS mobile_credentials(id TEXT PRIMARY KEY,user_id TEXT,vct TEXT,revoked INTEGER,expires INTEGER);''')
    core.private_key('delta-wallet')
    with core.db() as c:put(c,hashed(base_url()+'/mobile'),'trusted_demo_issuer',{'issuer':base_url()+'/mobile'})

def put(c,id,kind,data):
    c.execute('INSERT OR REPLACE INTO mobile_objects VALUES (?,?,?)',(id,kind,json.dumps(data)))
def get(c,id,kind):
    row=c.execute('SELECT data FROM mobile_objects WHERE id=? AND kind=?',(id,kind)).fetchone()
    if not row:raise ValueError('Unknown or expired wallet session')
    d=json.loads(row['data'])
    if d['expires']<=time.time():raise ValueError('Wallet session expired')
    return d

def b64(data):return base64.urlsafe_b64encode(data).rstrip(b'=').decode()
def encoded(data):return b64(json.dumps(data,separators=(',',':'),ensure_ascii=False).encode())
def hashed(data):return b64(hashlib.sha256(data.encode()).digest())
def decode(segment):
    try:return json.loads(base64.urlsafe_b64decode(segment+'='*(-len(segment)%4)))
    except Exception:raise ValueError('Malformed wallet token') from None

def public_key(data):
    if not isinstance(data,dict) or set(data)&{'d','p','q','dp','dq','qi','k'}:raise ValueError('Public holder key required')
    if data.get('kty')!='EC' or data.get('crv')!='P-256':raise ValueError('This demo supports ES256 / P-256 only')
    return jwk.JWK(**data)
def sign(claims,key,typ,extra=None):
    token=jwt.JWT(header={'alg':'ES256','typ':typ,'kid':key.key_id,**(extra or {})},claims=claims)
    token.make_signed_token(key);return token.serialize()
def verified(token,key,typ):
    if not isinstance(token,str) or len(token)>200000:raise ValueError('Invalid wallet token size')
    header=decode(token.split('.')[0])
    if header.get('alg')!='ES256' or header.get('typ')!=typ:raise ValueError('Unsupported wallet token header')
    try:return json.loads(jwt.JWT(jwt=token,key=key,algs=['ES256']).claims)
    except Exception:raise ValueError('Wallet signature or validity check failed') from None

def issuer_key(kind):
    if kind not in KINDS:raise ValueError('Unknown test credential type')
    return core.private_key('delta-wallet')
def issuer_identifier(kind):
    if kind not in KINDS:raise ValueError('Unknown test credential type')
    return core.organization_identifier()

def credential_issuer_key(token,kind):
    from b2b_poc.certificates import verification_key
    header=decode(token.split('.')[0]);claims=decode(token.split('.')[1])
    return verification_key(header,claims.get('iss',''))


def holder_proof_key(header):
    if header.get('jwk') is not None:return public_key(header['jwk'])
    kid=header.get('kid','')
    if kid.startswith('did:jwk:'):
        did,sep,fragment=kid.partition('#')
        if sep and fragment!='0':raise ValueError('Unsupported DID verification method')
        return public_key(decode(did[len('did:jwk:'):]))
    if kid.startswith('did:key:z'):
        did,sep,fragment=kid.partition('#');identifier=did[len('did:key:'):]
        if sep and fragment!=identifier:raise ValueError('Wrong did:key verification method')
        alphabet='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';number=0
        for char in identifier[1:]:
            if char not in alphabet:raise ValueError('Invalid did:key encoding')
            number=number*58+alphabet.index(char)
        data=number.to_bytes((number.bit_length()+7)//8,'big')
        if data[:2]!=bytes([0x80,0x24]) or len(data)!=35:raise ValueError('Only P-256 did:key supported')
        from cryptography.hazmat.primitives.asymmetric import ec
        point=ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(),data[2:]).public_numbers()
        return public_key({'kty':'EC','crv':'P-256','x':b64(point.x.to_bytes(32,'big')),'y':b64(point.y.to_bytes(32,'big'))})
    raise ValueError('Public JWK or supported DID holder proof required')

def metadata():
    issuer=base_url()+'/mobile'
    return {'credential_issuer':issuer,'authorization_servers':[issuer],'display':[{'name':'Delta Works · Demo issuer','locale':'en'}],
      'credential_endpoint':issuer+'/credential','nonce_endpoint':issuer+'/nonce',
      'credential_configurations_supported':{kind:{'format':'dc+sd-jwt','vct':vct,
        'cryptographic_binding_methods_supported':['jwk'],'credential_signing_alg_values_supported':['ES256'],
        'proof_types_supported':{'jwt':{'proof_signing_alg_values_supported':['ES256']}},
        'display':[{'name':'TEST · '+('Demo PID' if kind=='demo_pid' else 'Delta Works TS12 SCA' if kind=='sca_test' else 'Delta Works Authorised Signatories'),'locale':'en'}]}
        for kind,vct in KINDS.items()}}

def offer(user_id,kind):
    if user_id not in ('buyer','approver') or kind not in KINDS:raise ValueError('Unknown demo person or credential type')
    code=secrets.token_urlsafe(32);id=secrets.token_urlsafe(24)
    value={'credential_issuer':base_url()+'/mobile','credential_configuration_ids':[kind],
        'grants':{'urn:ietf:params:oauth:grant-type:pre-authorized_code':{'pre-authorized_code':code}}}
    with core.db() as c:
        put(c,id,'offer',{'expires':int(time.time())+600,'value':value})
        put(c,code,'grant',{'expires':int(time.time())+600,'user_id':user_id,'kind':kind,'used':False})
        core.event(c,'demo_credential_offer_created','','admin',{'user_id':user_id,'kind':kind,'test':True})
    url=base_url()+'/mobile/offers/'+id
    return {'offer_uri':'openid-credential-offer://?'+urlencode({'credential_offer_uri':url}),'expires_in':600}

def token(code,grant_type):
    if grant_type!='urn:ietf:params:oauth:grant-type:pre-authorized_code':raise ValueError('Unsupported grant type')
    with core.db() as c:
        c.execute('BEGIN IMMEDIATE');grant=get(c,code,'grant')
        if grant['used']:raise ValueError('Code already redeemed')
        grant['used']=True;put(c,code,'grant',grant)
        access=secrets.token_urlsafe(32);put(c,access,'access',{**grant,'expires':int(time.time())+600,'issued':False})
    return {'access_token':access,'token_type':'Bearer','expires_in':600}

def nonce():
    value=secrets.token_urlsafe(32)
    with core.db() as c:put(c,value,'nonce',{'expires':int(time.time())+300,'used':False})
    return {'c_nonce':value}

def credential(access,body):
    allowed={'credential_configuration_id','proofs','proof','format','vct','client_id_scheme','client_id'}
    if not isinstance(body,dict) or set(body)-allowed:raise ValueError('Unsupported credential request')
    if body.get('format') not in (None,'dc+sd-jwt','vc+sd-jwt'):raise ValueError('Unsupported credential format')
    proofs=body.get('proofs') or {}
    if not isinstance(proofs,dict):raise ValueError('Invalid proof collection')
    proof_list=proofs.get('jwt',[])
    if body.get('proof'):
        legacy=body['proof']
        if proof_list or not isinstance(legacy,dict) or legacy.get('proof_type')!='jwt':raise ValueError('Ambiguous or unsupported holder proof')
        proof_list=[legacy.get('jwt')]
    if not isinstance(proof_list,list) or len(proof_list)!=1 or not isinstance(proof_list[0],str):raise ValueError('One JWT holder proof required')
    proof=proof_list[0];holder=holder_proof_key(decode(proof.split('.')[0]))
    claims=verified(proof,holder,'openid4vci-proof+jwt');now=int(time.time())
    if claims.get('aud')!=base_url()+'/mobile' or not now-300<=claims.get('iat',0)<=now+60:raise ValueError('Wrong credential proof audience or time')
    with core.db() as c:
        c.execute('BEGIN IMMEDIATE');a=get(c,access,'access');n=get(c,claims.get('nonce',''),'nonce')
        if a['issued'] or n['used'] or body.get('credential_configuration_id',a['kind'])!=a['kind'] or body.get('vct',KINDS[a['kind']])!=KINDS[a['kind']]:raise ValueError('Credential request already used or wrong type')
        payload=credential_claims(a['user_id'],a['kind'],json.loads(holder.export_public()),now)
        packed=pack(payload,issuer_key(a['kind']))
        c.execute('INSERT INTO mobile_credentials VALUES (?,?,?,?,?)',(payload['jti'],a['user_id'],payload['vct'],0,payload['exp']))
        a['issued']=True;n['used']=True;put(c,access,'access',a);put(c,claims['nonce'],'nonce',n)
        core.event(c,'demo_credential_issued','','demo-issuer',{'user_id':a['user_id'],'credential_id':payload['jti'],'vct':payload['vct'],'test':True})
    return {'credentials':[{'credential':packed}]}

def credential_claims(user_id,kind,holder,now):
    # Fictional identities only; common signed demo_subject binds the two credentials.
    name='Inkoper' if user_id=='buyer' else 'Fiatteur'
    claims={'iss':issuer_identifier(kind),'vct':KINDS[kind],'iat':now,'exp':now+CREDENTIAL_LIFETIME_SECONDS,'jti':str(uuid.uuid4()),
        'cnf':{'jwk':holder},'demo_subject':'urn:delta-works:test-person:'+user_id,'test_credential':True}
    if kind=='demo_pid':claims.update(given_name='Demo',family_name=name,birthdate='1990-01-01')
    elif kind=='sca_test':
        claims.update(sub=claims['demo_subject'],pan_last_four='0000',scheme='TEST ONLY - no payment instrument')
    else:
        claims.update(attestation_legal_category='EAA',schema_version='0.1.0',
          legal_entity={'legal_person':{'legal_person_name':'Delta Works','legal_form_type':'BV'},'identifier':{'euid':EUID}},
          authorised_persons=[{'natural_person':{'first_name':'Demo','surname':name,'date_of_birth':'1990-01-01'},
            'birth_place':{'locality':'Demo City','country':'NLD'},'citizenship':['NLD'],
            'person_role':{'representation_type':'SOLE','role':'Demo purchasing approver'}}])
        import jsonschema
        schema=json.loads((core.Path(__file__).parent/'schemas/authorised-signatories.json').read_text())
        jsonschema.validate(claims,schema)
    return claims

def pack(claims,key):
    claims=dict(claims);disclosures=[];hashes=[]
    for field in ('demo_subject','given_name','family_name','birthdate','legal_entity','authorised_persons'):
        if field in claims:
            disclosure=encoded([secrets.token_urlsafe(16),field,claims.pop(field)])
            disclosures.append(disclosure);hashes.append(hashed(disclosure))
    claims.update(_sd_alg='sha-256',_sd=hashes)
    from b2b_poc.certificates import signing_header
    extra=signing_header()
    return sign(claims,key,'dc+sd-jwt',extra)+'~'+'~'.join(disclosures)+'~'

def unpack(presentation,kind,session,c,require_transaction=True):
    parts=presentation.split('~')
    if len(parts)<3 or not parts[-1]:raise ValueError('Cryptographic holder binding required')
    issuer,disclosures,kb=parts[0],parts[1:-1],parts[-1]
    verification_key=credential_issuer_key(issuer,kind)
    payload=verified(issuer,verification_key,'dc+sd-jwt');now=int(time.time())
    trusted=c.execute('SELECT 1 FROM mobile_objects WHERE id=? AND kind=?',(hashed(str(payload.get('iss'))),'trusted_demo_issuer')).fetchone()
    if not trusted or payload.get('vct')!=KINDS[kind] or payload.get('test_credential') is not True:raise ValueError('Untrusted credential issuer or type')
    if payload.get('exp',0)<=now or payload.get('iat',now+100)>now+60 or payload.get('_sd_alg')!='sha-256':raise ValueError('Invalid credential lifetime or digest algorithm')
    row=c.execute('SELECT * FROM mobile_credentials WHERE id=?',(payload.get('jti'),)).fetchone()
    if not row or row['revoked'] or row['expires']<=now or row['vct']!=KINDS[kind]:raise ValueError('Unknown, revoked or expired test credential')
    seen=set()
    for value in disclosures:
        if hashed(value) not in payload.get('_sd',[]) or value in seen:raise ValueError('Invalid or duplicate disclosure')
        d=decode(value)
        if not isinstance(d,list) or len(d)!=3 or not isinstance(d[1],str) or d[1] in payload:raise ValueError('Invalid disclosed claim')
        payload[d[1]]=d[2];seen.add(value)
    holder=public_key(payload.get('cnf',{}).get('jwk'))
    proof=verified(kb,holder,'kb+jwt')
    if proof.get('aud')!=session['request']['client_id'] or proof.get('nonce')!=session['request']['nonce'] or not session['created_at']<=proof.get('iat',0)<=now+60:raise ValueError('Presentation audience, nonce or time mismatch')
    if proof.get('sd_hash')!=hashed('~'.join(parts[:-1])+'~'):raise ValueError('Presentation hash mismatch')
    if (require_transaction and kind=='authorised_signatories') or proof.get('transaction_data_hashes'):
        if proof.get('transaction_data_hashes')!=[hashed(session['request']['transaction_data'][0])] or proof.get('transaction_data_hashes_alg','sha-256')!='sha-256':raise ValueError('Approval is not bound to exact transaction data')
    return payload

def start(rid,user_id):
    with core.db() as c:
        r=core.read(rid,c);u=next(u for u in core.USERS if u['id']==user_id)
        if r['status'] not in ('pending','partially_approved') or r['review']['valid_until']<=time.time():raise ValueError('No valid approval step pending')
        if u['approve_limit']<r['review']['scope']['budget_minor']:raise ValueError('Insufficient approval authority')
        id=secrets.token_urlsafe(32);state=secrets.token_urlsafe(32);now=int(time.time());response_uri=base_url()+'/mobile/response'
        transaction=encoded({'type':TRANSACTION,'credential_ids':['authority'],'request_id':rid,'review_hash':r['review_hash'],'stage':r['stage'],
            'organization':'Delta Works','conditions':r['review'],**({'payment_instrument':core.instrument_for_user(user_id).model_dump(mode='json')} if r['stage']=='payment' else {}),'test_approval':True})
        request={'client_id':'x509_san_dns:'+urlparse(base_url()).hostname,'response_type':'vp_token','response_mode':'direct_post','response_uri':response_uri,
            'nonce':secrets.token_urlsafe(32),'state':state,'transaction_data':[transaction],
            'dcql_query':{'credentials':[{'id':id_,'format':'dc+sd-jwt','meta':{'vct_values':[vct]},'claims':[{'path':[claim]} for claim in fields]}
              for id_,vct,fields in [('pid',PID,['demo_subject','given_name','family_name','birthdate']),('authority',AUTH,['demo_subject','legal_entity','authorised_persons'])]]},
            'client_metadata':{'vp_formats_supported':{'dc+sd-jwt':{'sd-jwt_alg_values':['ES256'],'kb-jwt_alg_values':['ES256']}}}}
        session={'request':request,'request_id':rid,'user_id':user_id,'review_hash':r['review_hash'],'stage':r['stage'],'expires':min(now+300,r['review']['valid_until']),'created_at':now,'status':'pending'}
        put(c,id,'presentation',session);put(c,state,'response',{'expires':session['expires'],'id':id})
        core.event(c,'mobile_approval_requested',rid,user_id,{'stage':r['stage'],'test':True})
    url='openid4vp://?'+urlencode({'client_id':request['client_id'],'request_uri':base_url()+'/mobile/request/'+id})
    return {'id':id,'authorization_uri':url,'expires_at':session['expires'],'test':True,'profile':TRANSACTION}

def authorization_request(id):
    from b2b_poc.certificates import signing_header
    with core.db() as c:s=get(c,id,'presentation')
    if s['status']!='pending':raise ValueError('Approval already processed')
    client_id=s['request']['client_id']
    if client_id!='x509_san_dns:'+urlparse(base_url()).hostname:
        raise ValueError('Request profile changed; create a new approval QR')
    payload={**s['request'],'iss':client_id,'aud':'https://self-issued.me/v2','iat':s['created_at'],'exp':s['expires']}
    return sign(payload,core.private_key('delta-wallet'),'oauth-authz-req+jwt',signing_header())


def verify_in_transaction(c,id,vp_token,r,user_id):
    session=get(c,id,'presentation')
    if session.get('purpose') in ('presentation_test','ts12_test','ts12_mandate_test'):raise ValueError('Presentation-only test cannot authorize a mandate')
    if session['status']!='pending' or session['request_id']!=r['id'] or session['user_id']!=user_id or session['review_hash']!=r['review_hash'] or session['stage']!=r['stage']:raise ValueError('Approval session used or conditions changed')
    if not isinstance(vp_token,dict) or set(vp_token)!={'pid','authority'}:raise ValueError('PID and authority presentations required')
    values={}
    for name,kind in [('pid','demo_pid'),('authority','authorised_signatories')]:
        tokens=vp_token[name]
        if not isinstance(tokens,list) or len(tokens)!=1 or not isinstance(tokens[0],str):raise ValueError('One presentation per credential required')
        values[name]=unpack(tokens[0],kind,session,c)
    subject='urn:delta-works:test-person:'+user_id
    if values['pid'].get('demo_subject')!=subject or values['authority'].get('demo_subject')!=subject:raise ValueError('Credentials belong to different or unexpected people')
    authority=values['authority']
    if authority.get('legal_entity',{}).get('identifier',{}).get('euid')!=EUID:raise ValueError('Wrong organization')
    people=authority.get('authorised_persons',[])
    pid=values['pid']
    expected={'first_name':pid.get('given_name'),'surname':pid.get('family_name'),'date_of_birth':pid.get('birthdate')}
    if len(people)!=1 or people[0].get('natural_person')!=expected or people[0].get('person_role',{}).get('representation_type')!='SOLE':raise ValueError('Invalid signatory or joint approval not supported')
    session['status']='approved';put(c,id,'presentation',session)
    return {'type':'oid4vp-transaction-approval','request_id':r['id'],'review_hash':r['review_hash'],'stage':r['stage'],'subject':user_id,
        'signed_at':int(time.time()),'test':True,'qes':False,'presentation_session':id,'transaction_data_hash':hashed(session['request']['transaction_data'][0]),
        'dcql_query':session['request']['dcql_query'],'credential_ids':[values['pid']['jti'],authority['jti']],'verification':'issuer-signatures+holder-binding+transaction-data+authority-policy'}

def start_presentation_test(rid,user_id):
    result=start(rid,user_id)
    with core.db() as c:
        s=get(c,result['id'],'presentation')
        s['purpose']='presentation_test'
        s['request'].pop('transaction_data',None)
        put(c,result['id'],'presentation',s)
    return result


def complete_presentation_test(id,vp_token):
    # This path validates a presentation but can never call approve or issue mandates.
    with core.db() as c:
        c.execute('BEGIN IMMEDIATE');s=get(c,id,'presentation')
        if s.get('purpose')!='presentation_test' or s['status']!='pending':raise ValueError('Invalid presentation test')
        if not isinstance(vp_token,dict) or set(vp_token)!={'pid','authority'}:raise ValueError('PID and authority presentations required')
        values={}
        for name,kind in [('pid','demo_pid'),('authority','authorised_signatories')]:
            tokens=vp_token[name]
            if not isinstance(tokens,list) or len(tokens)!=1 or not isinstance(tokens[0],str):raise ValueError('One presentation per credential required')
            values[name]=unpack(tokens[0],kind,s,c,require_transaction=False)
        expected='urn:delta-works:test-person:'+s['user_id']
        if any(v.get('demo_subject')!=expected for v in values.values()):raise ValueError('Unexpected credential subject')
        s['status']='presentation_verified';put(c,id,'presentation',s)
        core.event(c,'mobile_presentation_test_verified',s['request_id'],s['user_id'],{'mandate_approved':False,'credential_count':2,'dcql_query':s['request']['dcql_query']})
    import logging
    logging.getLogger('uvicorn.error').info('Mobile presentation-only test verified: credentials=2; mandate_approved=False')
    return {'status':'presentation_verified'}


def complete(state,vp_token):
    with core.db() as c:
        id=get(c,state,'response')['id'];s=get(c,id,'presentation')
    try:
        if s.get('purpose') in ('ts12_test','ts12_mandate_test'):
            from b2b_poc import ts12
            return ts12.complete(id,vp_token)
        if s.get('purpose')=='presentation_test':return complete_presentation_test(id,vp_token)
        return core.approve(s['request_id'],s['user_id'],s['stage'],s['review_hash'],True,mobile_response={'id':id,'vp_token':vp_token})
    except (ValueError, KeyError, TypeError):
        with core.db() as c:
            core.event(c,'mobile_presentation_rejected',s.get('request_id',''),s['user_id'],{
                'reason':'presentation_or_approval_validation_failed','dcql_query':s['request']['dcql_query']})
        raise
