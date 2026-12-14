"""Protocol-facing routes. Only these routes may later be exposed through HTTPS."""
import json
from fastapi import APIRouter,Request,HTTPException
from fastapi.responses import Response,JSONResponse
from pydantic import BaseModel,ConfigDict
from b2b_poc import mobile_wallet as m,wallet_core as core
router=APIRouter()
class Offer(BaseModel):
    model_config=ConfigDict(extra='forbid')
    user_id:str
    kind:str

def install(app,user,admin):
    @router.get('/api/mobile/config')
    async def config(request:Request):
        user(request)
        return {'base_url':m.base_url(),'phone_ready':m.base_url().startswith('https://'),'test':True,'pid_vct':m.PID,'authority_vct':m.AUTH}
    @router.post('/api/admin/mobile/offers')
    async def create_offer(body:Offer,request:Request):
        admin(request);return m.offer(body.user_id,body.kind)
    @router.get('/api/admin/mobile/credentials')
    async def credentials(request:Request):
        admin(request)
        with core.db() as c:return [dict(r) for r in c.execute('SELECT * FROM mobile_credentials ORDER BY expires DESC')]
    @router.post('/api/admin/mobile/credentials/{id}/revoke')
    async def revoke(id:str,request:Request):
        admin(request)
        with core.db() as c:
            if not c.execute('SELECT 1 FROM mobile_credentials WHERE id=?',(id,)).fetchone():raise ValueError('Unknown test credential')
            c.execute('UPDATE mobile_credentials SET revoked=1 WHERE id=?',(id,));core.event(c,'demo_credential_revoked','','admin',{'credential_id':id})
        return {'revoked':True}
    @router.post('/api/requests/{rid}/mobile')
    async def start(rid:str,request:Request):return m.start(rid,user(request)['id'])
    @router.get('/api/mobile/sessions/{id}')
    async def status(id:str,request:Request):
        u=user(request)
        with core.db() as c:s=m.get(c,id,'presentation')
        if u['id']!=s['user_id']:raise HTTPException(403,'Different approval user')
        return {'status':s['status'],'request_id':s['request_id'],'stage':s['stage']}
    @router.get('/api/mobile/qr')
    async def qr(request:Request,value:str):
        user(request)
        if len(value)>3000 or not value.startswith(('openid4vp://?','openid-credential-offer://?')):raise ValueError('Invalid wallet QR')
        import qrcode,qrcode.image.svg,io
        buffer=io.BytesIO();qrcode.make(value,image_factory=qrcode.image.svg.SvgPathImage,border=4).save(buffer)
        return Response(buffer.getvalue(),media_type='image/svg+xml')
    @router.get('/.well-known/openid-credential-issuer/mobile')
    @router.get('/mobile/.well-known/openid-credential-issuer')
    async def issuer_metadata():return m.metadata()
    @router.get('/.well-known/oauth-authorization-server/mobile')
    @router.get('/mobile/.well-known/oauth-authorization-server')
    async def authorization_metadata():
        return {'issuer':m.base_url()+'/mobile','token_endpoint':m.base_url()+'/mobile/token',
          'grant_types_supported':['urn:ietf:params:oauth:grant-type:pre-authorized_code'],'token_endpoint_auth_methods_supported':['none'],
          'pre-authorized_grant_anonymous_access_supported':True}
    @router.get('/.well-known/jwt-vc-issuer/mobile')
    async def sdjwt_issuer_metadata():return {'issuer':m.base_url()+'/mobile','jwks_uri':m.base_url()+'/mobile/jwks'}
    @router.get('/mobile/types/sca-test')
    async def sca_metadata():
        from b2b_poc.ts12 import metadata
        return metadata()
    @router.post('/api/mobile/ts12-test')
    async def ts12_test(request:Request):
        from b2b_poc.ts12 import start
        return start(user(request)['id'])
    @router.post('/api/mobile/ts12-mandate-test')
    async def ts12_mandate_test(request:Request):
        from b2b_poc.ts12 import start
        return start(user(request)['id'],mode='mandate')
    @router.get('/mobile/jwks')
    async def keys():return {'keys':[json.loads(m.issuer_key('demo_pid').export_public())]}
    @router.get('/mobile/offers/{id}')
    async def offer(id:str):
        with core.db() as c:return m.get(c,id,'offer')['value']
    @router.post('/mobile/token')
    async def token(request:Request):
        form=await bounded_form(request)
        try:return m.token(str(form.get('pre-authorized_code','')),str(form.get('grant_type','')))
        except ValueError:return JSONResponse({'error':'invalid_grant'},400)
    @router.post('/mobile/nonce')
    async def nonce():return m.nonce()
    @router.post('/mobile/credential')
    async def credential(request:Request):
        body=await bounded_body(request)
        if not request.headers.get('authorization','').startswith('Bearer '):raise HTTPException(401,'Access token required')
        payload=None
        try:
            payload=json.loads(body)
            return m.credential(request.headers['authorization'][7:],payload)
        except (ValueError,KeyError,TypeError,IndexError) as exc:
            # Diagnostics contain structure and controlled validation messages only, never tokens or JWK coordinates.
            import logging
            shape={'fields':list(payload) if isinstance(payload,dict) else [],'proof_fields':list(payload.get('proofs',{})) if isinstance(payload,dict) and isinstance(payload.get('proofs',{}),dict) else []}
            if isinstance(payload,dict):
                proof=payload.get('proofs',{}).get('jwt',[]) if isinstance(payload.get('proofs',{}),dict) else []
                if isinstance(proof,list) and proof:
                    try:
                        header=m.decode(proof[0].split('.')[0]);claims=m.decode(proof[0].split('.')[1])
                        shape.update(alg=header.get('alg'),typ=header.get('typ'),key_type=header.get('jwk',{}).get('kty'),curve=header.get('jwk',{}).get('crv'),audience_matches=claims.get('aud')==m.base_url()+'/mobile',proof_age=int(__import__('time').time())-claims.get('iat',0))
                    except (ValueError,TypeError,IndexError,AttributeError):pass
            logging.getLogger('uvicorn.error').warning('Mobile issuance rejected: %s; shape=%s',type(exc).__name__+': '+str(exc)[:180],shape)
            return JSONResponse({'error':'invalid_credential_request','error_description':'Issuer could not validate the credential request; use a new offer and check issuer diagnostics.'},400)
    @router.get('/mobile/request/{id}')
    async def auth_request(id:str):
        return Response(m.authorization_request(id),media_type='application/oauth-authz-req+jwt')
    @router.post('/mobile/response')
    async def response(request:Request):
        try:
            form=await bounded_form(request)
            if form.get('error'):
                # Log only bounded OAuth error codes, never descriptions, tokens or URLs.
                import logging,re
                code=str(form['error'])
                safe_code=code if re.fullmatch(r'[a-z_]{1,80}',code) else 'unrecognized_error_code'
                description=str(form.get('error_description','')).lower()
                categories=[name for name,words in {
                    'transaction_data':('transaction_data','transaction data','transaction type'),
                    'certificate_trust':('certificate','trust chain','x509','x.509'),
                    'request_signature':('signature','signed request','request object','jwt'),
                    'credential_match':('credential','dcql','presentation definition'),
                    'unsupported':('not supported','unsupported'),
                    'user_cancelled':('cancel','denied by user'),
                }.items() if any(word in description for word in words)]
                logging.getLogger('uvicorn.error').warning('Mobile wallet returned OAuth error: code=%s; categories=%s; description_present=%s; presentation_present=%s',safe_code,categories,bool(description),bool(form.get('vp_token')))
                return JSONResponse({'error':'access_denied'},400)
            result=m.complete(str(form.get('state','')),json.loads(str(form.get('vp_token','null'))))
            return {'accepted':True,'test':True,'status':result['status']}
        except (ValueError,KeyError,TypeError) as exc:
            import logging
            shape={}
            try:
                tokens=json.loads(str(form.get('vp_token','null')))
                shape['response_type']=type(tokens).__name__
                if isinstance(tokens,dict):
                    shape['credential_counts']={k:len(v) if isinstance(v,list) else type(v).__name__ for k,v in tokens.items() if k in ('pid','authority','sca')}
                    for name in ('pid','authority','sca'):
                        values=tokens.get(name,[])
                        if isinstance(values,list) and values and isinstance(values[0],str):
                            parts=values[0].split('~');kb=m.decode(parts[-1].split('.')[1]) if parts[-1] else {}
                            shape[name]={'holder_binding':bool(parts[-1]),'transaction_hashes_present':bool(kb.get('transaction_data_hashes')),'kb_fields':list(kb)}
            except (ValueError,TypeError,KeyError,IndexError,UnboundLocalError):pass
            logging.getLogger('uvicorn.error').warning('Mobile presentation rejected: %s; shape=%s',type(exc).__name__+': '+str(exc)[:180],shape)
            return JSONResponse({'error':'invalid_request','error_description':'Presentation or approval validation failed'},400)
    app.include_router(router)

async def bounded_body(request):
    total=bytearray()
    async for chunk in request.stream():
        total.extend(chunk)
        if len(total)>300000:raise HTTPException(413,'Wallet response too large')
    return bytes(total)
async def bounded_form(request):
    from urllib.parse import parse_qs
    if not request.headers.get('content-type','').startswith('application/x-www-form-urlencoded'):raise HTTPException(415,'Form-encoded response required')
    values=parse_qs((await bounded_body(request)).decode(),strict_parsing=True)
    if any(len(v)!=1 for v in values.values()):raise ValueError('Duplicate form parameter')
    return {k:v[0] for k,v in values.items()}
