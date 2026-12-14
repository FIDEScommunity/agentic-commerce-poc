"""Local Canal Bank test issuance with local fixture checks.

No bank/network connection. Holder keys are local demo keys, not hardware-bound.
Names and art are display metadata, not extra claims in the EMVCo payload.
"""
import hashlib
import json
import os
import secrets
import time
import uuid
from pathlib import Path
import jsonschema
from jwcrypto import jwt
from b2b_poc import wallet_core as core
from b2b_poc.mobile_wallet import encoded, hashed, decode, public_key

VCT='com.emvco.dpc.card'
ROOT=Path(__file__).parent
ISSUER='https://canal-bank.example'
CARDS=(('emma','Emma de Vries','4242','personal-canal-emma'),
       ('delta-works','Delta Works','8080','corporate-canal-delta-works'))

def validate(payload,display):
    """Check only the local fictional fixture. No EMVCo schema is distributed."""
    fields = {'vct','iss','cnf','iat','exp','credential_id','network','card_id'}
    if set(payload) != fields or payload['iss'] != ISSUER or payload['vct'] != VCT:
        raise ValueError('Unexpected demo credential')
    if payload['network'] != 'visa' or payload['exp'] <= payload['iat']:
        raise ValueError('Invalid demo card')
    digits = display['card']['last_four']
    if not isinstance(digits,str) or len(digits)!=4 or not digits.isascii() or not digits.isdigit():
        raise ValueError('Invalid demo digits')
    public_key(payload['cnf']['jwk'])

def issue_all():
    """Explicit, idempotent local issuance; never run automatically on page reads."""
    path=core.WALLET_STATE/'canal-bank-dpc.json'
    if path.exists():
        result=json.loads(path.read_text())
        for record in result:verify(record)
        return result
    issuer=core.private_key('canal-bank-issuer')
    now=int(time.time());records=[]
    for slug,name,last_four,holder_name in CARDS:
        holder=json.loads(core.private_key(holder_name).export_public())
        payload={'vct':VCT,'iss':ISSUER,'cnf':{'jwk':holder},'iat':now,'exp':now+90*86400,
                 'credential_id':str(uuid.uuid4()),'network':'visa','card_id':'canal-demo-'+str(uuid.uuid4())}
        display={'card':{'last_four':last_four,'alias':name,
            'card_art':[{'theme':'DEFAULT','image_url':'http://localhost:5190/static/canal-bank-preview.png'}],
            'issuer':{'branding':{'name':'Canal Bank · Fictional demo issuer'},'country':'NL'},
            'network_branding':[{'network':'visa','branding':{'name':'Visa · Demo'}}]}}
        validate(payload,display)
        claims=dict(payload);disclosures=[]
        for field in ('credential_id','network','card_id'):
            disclosures.append(encoded([secrets.token_urlsafe(32),field,claims.pop(field)]))
        claims.update(_sd_alg='sha-256',_sd=[hashed(d) for d in disclosures])
        token=jwt.JWT(header={'alg':'ES256','typ':'dc+sd-jwt','kid':issuer.key_id},claims=claims)
        token.make_signed_token(issuer)
        credential=token.serialize()+'~'+'~'.join(disclosures)+'~'
        records.append({'id':slug,'name':name,'simulation':True,'schema_version':'Local demo · 8 May 2026',
            'holder_binding':'local-demo-key','payload':payload,'display':display,'credential':credential})
    for record in records:verify(record)
    core.WALLET_STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as f:json.dump(records,f,indent=2)
    with core.db() as c:
        for r in records:core.event(c,'canal_bank_dpc_issued','','canal-bank-demo',{'credential_id':r['payload']['credential_id'],'card':r['id'],'simulation':True})
    return records

def verify(record):
    parts=record['credential'].split('~')
    if parts[-1]!='':raise ValueError('Expected SD-JWT issuance, not a presentation')
    header=decode(parts[0].split('.')[0])
    if header.get('alg')!='ES256' or header.get('typ')!='dc+sd-jwt':raise ValueError('Invalid DPC header')
    key=core.private_key('canal-bank-issuer')
    payload=json.loads(jwt.JWT(jwt=parts[0],key=key,algs=['ES256']).claims)
    if payload.pop('_sd_alg',None)!='sha-256':raise ValueError('Wrong disclosure hash algorithm')
    digests=payload.pop('_sd',[]);seen=set()
    for disclosure in parts[1:-1]:
        if hashed(disclosure) not in digests or disclosure in seen:raise ValueError('Invalid disclosure')
        salt,name,value=decode(disclosure)
        if name in payload:raise ValueError('Duplicate claim')
        payload[name]=value;seen.add(disclosure)
    if len(seen)!=len(digests) or payload!=record['payload']:raise ValueError('DPC payload mismatch')
    if payload['iss']!=ISSUER or payload['exp']<=time.time():raise ValueError('Wrong issuer or expired credential')
    validate(payload,record['display'])
    return payload

def summaries():
    path=core.WALLET_STATE/'canal-bank-dpc.json'
    if not path.exists():return []
    records=json.loads(path.read_text())
    for r in records:verify(r)
    return [{k:v for k,v in r.items() if k!='credential'} for r in records]

if __name__=='__main__':
    records=issue_all()
    print(f'{len(records)} Canal Bank DPC testcredentials issued and verified; tokens retained locally.')
