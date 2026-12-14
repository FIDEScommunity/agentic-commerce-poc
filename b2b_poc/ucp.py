"""Pinned UCP 2026-04-08 schemas and checkout/fulfillment representation.

Application Scope is UI/workflow state, not a wire schema. This module maps it
onto published UCP objects; it defines no custom AP2 constraint or UCP extension.
"""
import copy,json,time,uuid,os
from datetime import timedelta
from pathlib import Path
from urllib.parse import urljoin,urldefrag,urlsplit
import rfc8785
from jsonschema import Draft202012Validator,FormatChecker,ValidationError
from referencing import Registry,Resource
from jwcrypto import jws
from jwcrypto.common import base64url_encode,base64url_decode
from b2b_poc.protocol import ROOT,public_key,today,verify_jwt

VERSION='2026-04-08';BASE=f'https://ucp.dev/{VERSION}/'
SCHEMAS=Path(__file__).parent/'schemas/ucp'/VERSION
CHECKOUT='dev.ucp.shopping.checkout';FULFILLMENT='dev.ucp.shopping.fulfillment';AP2='dev.ucp.shopping.ap2_mandate'
PROFILE='http://localhost:5180/profiles/delta-works.json'
DOCS={json.loads(p.read_text())['$id']:json.loads(p.read_text()) for p in SCHEMAS.rglob('*.json') if p.name!='SOURCES.json'}
REGISTRY=Registry().with_resources((uri,Resource.from_contents(value)) for uri,value in DOCS.items())

def validate(name,value):
    uri=BASE+'schemas/'+name+'.json'
    try:Draft202012Validator(DOCS[uri],registry=REGISTRY,format_checker=FormatChecker()).validate(value)
    except ValidationError as exc:raise ValueError('Invalid UCP '+name+' at '+'.'.join(str(p) for p in exc.absolute_path)) from None

def request_schema(uri,operation,override=None):
    # Apply UCP's published ucp_request annotations. No inferred response fields.
    def project(value,base):
        if not isinstance(value,dict):return copy.deepcopy(value)
        if '$ref' in value:
            ref,fragment=urldefrag(urljoin(base,value['$ref']));target=override if override is not None and ref==uri else DOCS[ref]
            if fragment:
                for part in fragment.lstrip('/').split('/'):target=target[part.replace('~1','/').replace('~0','~')]
            return project(target,ref)
        result={k:copy.deepcopy(v) for k,v in value.items() if k not in ('$id','$defs','properties','required')}
        # Published Apr-08 AP2 patterns double-escape dots and do not describe
        # SDK delegation chains. Keep source schemas intact; signature/chain
        # verification is authoritative for these two opaque cryptographic values.
        if base.endswith('/ap2_mandate.json') and value.get('title') in ('Checkout Mandate','Merchant Authorization'):
            result.pop('pattern',None)
        if 'properties' in value:
            props={};required=[]
            for name,prop in value['properties'].items():
                mode=prop.get('ucp_request')
                if isinstance(mode,dict):mode=mode.get(operation,'omit')
                if mode=='omit':continue
                props[name]=project(prop,base)
                if mode=='required' or (mode is None and name in value.get('required',[])):required.append(name)
            result['properties']=props;result['required']=required
        if 'items' in value:result['items']=project(value['items'],base)
        for k in ('oneOf','anyOf','allOf'):
            if k in value:result[k]=[project(x,base) for x in value[k]]
        return result
    return project(override or DOCS[uri],uri)

def validate_request(operation,value):
    fields=request_schema(BASE+'schemas/shopping/checkout.json',operation)
    for name in ('fulfillment','ap2_mandate'):
        extra=DOCS[BASE+'schemas/shopping/'+name+'.json']['$defs'][CHECKOUT]['allOf'][1]['properties']
        for field,prop in extra.items():
            mode=prop.get('ucp_request')
            if isinstance(mode,dict):mode=mode.get(operation,'omit')
            if mode=='omit':continue
            # Referenced shared types have no operation-specific response fields.
            schema={'$schema':'https://json-schema.org/draft/2020-12/schema','type':'object','properties':{field:prop}}
            temp_uri=BASE+'schemas/shopping/'+name+'.json'
            # Resolve references including local $defs before annotation projection.
            original=DOCS[temp_uri]
            fields['properties'].update(request_schema(temp_uri,operation,{**original,**schema})['properties'])
    if set(value)-set(fields['properties']):raise ValueError('Unsupported UCP request fields')
    try:Draft202012Validator(fields,format_checker=FormatChecker()).validate(value)
    except ValidationError as exc:raise ValueError('Invalid UCP '+operation+' request at '+'.'.join(str(p) for p in exc.absolute_path)) from None

def caps():return {name:[{'version':VERSION}] for name in (CHECKOUT,FULFILLMENT,AP2,'dev.ucp.shopping.catalog.search','dev.ucp.shopping.catalog.lookup','dev.ucp.shopping.order')}
def metadata(mid=None,discovery=False):
    from b2b_poc.ucp_profiles import ACTIVE
    if not discovery and ACTIVE.get():return ACTIVE.get().response(CHECKOUT)
    ids=[mid] if mid else ['dutch_office_store','tulip_office_store']
    return {'version':VERSION,'capabilities':(caps() if discovery else {name:value for name,value in caps().items() if name in (CHECKOUT,FULFILLMENT,AP2)}),'payment_handlers':{
        'dev.ucp.ap2_mandate_compatible_handlers':[{'id':m,'version':VERSION,
            'spec':BASE+'specification/overview/#scenario-c-autonomous-agent-ap2',
            'schema':BASE+'schemas/payment_handler.json#/$defs/base','available_instruments':[{'type':'card'}]} for m in ids]}}
def merchant_origin(mid):
    suffix='DUTCH' if mid=='dutch_office_store' else 'TULIP'
    configured=os.environ.get('DELTA_UCP_'+suffix+'_PUBLIC_ORIGIN')
    if not configured:return 'http://localhost:'+str(8091 if suffix=='DUTCH' else 8092)
    parsed=urlsplit(configured)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.path not in ('','/') or parsed.query or parsed.fragment:raise ValueError('UCP public origin must be an HTTPS origin')
    return configured.rstrip('/')

def profile(mid=None):
    from b2b_poc.protocol import key
    is_merchant=mid is not None
    value={'ucp':metadata(mid,True),'signing_keys':[json.loads(key(mid or 'delta-agent').export_public())]}
    value['ucp']['services']={}
    if is_merchant:
        value['ucp']['services']={'dev.ucp.shopping':[{'version':VERSION,'spec':BASE+'specification/overview','transport':'mcp','schema':BASE+'services/shopping/mcp.openrpc.json','endpoint':merchant_origin(mid)+'/mcp'}]}
    for name,entries in value['ucp']['capabilities'].items():
        short={CHECKOUT:'checkout',FULFILLMENT:'fulfillment',AP2:'ap2-mandates','dev.ucp.shopping.catalog.search':'catalog/search','dev.ucp.shopping.catalog.lookup':'catalog/lookup','dev.ucp.shopping.order':'order'}[name]
        schema={'catalog/search':'catalog_search','catalog/lookup':'catalog_lookup','ap2-mandates':'ap2_mandate'}.get(short,short)
        entries[0].update(spec=BASE+'specification/'+short,schema=BASE+'schemas/shopping/'+schema+'.json')
        if name in (FULFILLMENT,AP2):entries[0]['extends']=CHECKOUT
    return value

def negotiate(meta,mutation=False):
    from b2b_poc.ucp_profiles import ACTIVE
    active=ACTIVE.get()
    if active is None:raise ValueError('UCP negotiation context required')
    if mutation:
        try:uuid.UUID(meta['idempotency-key'])
        except (KeyError,ValueError,TypeError):raise ValueError('UCP idempotency-key UUID required') from None
    return active


def address(scope):
    value=copy.deepcopy(getattr(scope,'shipping_address',None)) or {'street_address':scope.delivery_address,'address_country':scope.delivery_country}
    validate('shopping/types/postal_address',value)
    if value.get('address_country') not in ('NL','DE') or not value.get('street_address','').strip():raise ValueError('A Netherlands or Germany shipping address is required')
    return value

def shipping_request(scope):
    return {'methods':[{'type':'shipping','destinations':[{'id':'office',**address(scope)}],'selected_destination_id':'office'}]}

def delivers_to(merchant_id,destination):
    """Fictitious merchant service area, not a UCP profile or mandate field."""
    import re
    country=destination.get('address_country','').upper()
    locality=destination.get('address_locality','').strip().casefold()
    text=' '.join(str(destination.get(k,'')) for k in ('street_address','address_locality'))
    postcode=re.sub(r'\s+','',destination.get('postal_code','')).upper()
    if country=='DE':
        frankfurt=locality in ('frankfurt','frankfurt am main','frankfurt (main)') or bool(re.search(r'\bfrankfurt(?: am main| \(main\))?\b',text,re.I))
        postcode_match=bool(re.fullmatch(r'60[3-5][0-9]{2}',postcode)) or bool(re.search(r'\b60[3-5][0-9]{2}\b',text))
        return merchant_id=='dutch_office_store' and (frankfurt or postcode_match) and not re.search(r'\boder\b',text,re.I)
    if country!='NL':return False
    leeuwarden=locality=='leeuwarden' or bool(re.search(r'\bleeuwarden\b',text,re.I)) or bool(re.fullmatch(r'89[0-4][0-9][A-Z]{2}',postcode)) or bool(re.search(r'\b89[0-4][0-9]\s*[A-Z]{2}\b',text,re.I))
    return merchant_id!='tulip_office_store' or not leeuwarden

def fulfillment(request,line_ids,days):
    try:Draft202012Validator(request_schema(BASE+'schemas/shopping/types/fulfillment.json','create')).validate(request)
    except ValidationError:raise ValueError('Invalid UCP fulfillment request') from None
    methods=request.get('methods',[])
    if len(methods)!=1 or methods[0].get('type')!='shipping':raise ValueError('This demo supports one shipping destination')
    method=methods[0];destinations=method.get('destinations',[])
    selected=method.get('selected_destination_id')
    matches=[d for d in destinations if d['id']==selected]
    if len(matches)!=1:raise ValueError('Select exactly one shipping destination')
    destination=copy.deepcopy(matches[0]);validate('shopping/types/postal_address',{k:v for k,v in destination.items() if k!='id'})
    if destination.get('address_country') not in ('NL','DE') or not destination.get('street_address','').strip():raise ValueError('A Netherlands or Germany shipping address is required')
    expected=(today()+timedelta(days=days)).isoformat()+'T17:00:00Z'
    result={'methods':[{'id':'shipping','type':'shipping','line_item_ids':line_ids,'destinations':[destination],'selected_destination_id':selected,
        'groups':[{'id':'all-items','line_item_ids':line_ids,'selected_option_id':'standard','options':[{'id':'standard','title':'Standard delivery','earliest_fulfillment_time':expected,'latest_fulfillment_time':expected,'totals':[{'type':'total','amount':0}]}]}]}]}
    validate('shopping/types/fulfillment',result);return result

def selected_destination(checkout):
    method=checkout['fulfillment']['methods'][0]
    return next(d for d in method['destinations'] if d['id']==method['selected_destination_id'])
def delivery_date(checkout):
    group=checkout['fulfillment']['methods'][0]['groups'][0]
    return next(o for o in group['options'] if o['id']==group['selected_option_id'])['latest_fulfillment_time'][:10]

def sign_checkout(checkout,key):
    payload={k:v for k,v in checkout.items() if k!='ap2'}
    obj=jws.JWS(rfc8785.dumps(payload));obj.add_signature(key,protected=json.dumps({'alg':'ES256','kid':key.key_id}))
    compact=obj.serialize(compact=True);header,_,signature=compact.split('.')
    checkout['ap2']={'merchant_authorization':header+'..'+signature}
    validate('shopping/checkout',checkout)
    return checkout

def checkout_jwt(checkout):
    detached=checkout['ap2']['merchant_authorization'];header,empty,signature=detached.split('.')
    if empty:raise ValueError('Expected detached UCP merchant authorization')
    return header+'.'+base64url_encode(rfc8785.dumps({k:v for k,v in checkout.items() if k!='ap2'}))+'.'+signature

def decode_checkout(token,key):
    header,_,signature=token.split('.')
    protected=json.loads(base64url_decode(header))
    if protected.get('alg')!='ES256' or protected.get('kid')!=key.key_id:raise ValueError('Unrecognized UCP signing key')
    value=verify_jwt(token,key)
    if 'ap2' in value:
        # AP2 SDK envelope carries the FULL UCP object, including its detached
        # merchant authorization. Verify both layers, not merely the outer JWT.
        inner=decode_checkout(checkout_jwt(value),key)
        if inner!=value:raise ValueError('UCP/AP2 checkout mismatch')
        return value
    value['ap2']={'merchant_authorization':header+'..'+signature}
    validate('shopping/checkout',value)
    if checkout_jwt(value)!=token:raise ValueError('UCP checkout is not canonical')
    return value
