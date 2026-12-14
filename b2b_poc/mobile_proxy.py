"""Deny-by-default public gateway. Never forward admin, cookies or arbitrary URLs."""
import re,time
from collections import deque
import httpx
from fastapi import FastAPI,Request
from fastapi.responses import Response
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
GET=re.compile(r'(?:/\.well-known/(?:openid-credential-issuer|oauth-authorization-server|jwt-vc-issuer)/mobile|/mobile/jwks|/mobile/types/sca-test|/mobile/(?:offers|request)/[A-Za-z0-9_-]{20,100})\Z')
POST={'/mobile/token','/mobile/nonce','/mobile/credential','/mobile/response'}
recent=deque()
@app.middleware('http')
async def gateway(request:Request,call_next):
    path=request.url.path
    raw=request.scope.get('raw_path',b'')
    if b'%' in raw or b'\\' in raw or request.url.query:return Response(status_code=404)
    if not (request.method=='GET' and GET.fullmatch(path) or request.method=='POST' and path in POST):return Response(status_code=404)
    now=time.monotonic()
    while recent and recent[0]<now-60:recent.popleft()
    if len(recent)>=180:return Response(status_code=429,headers={'Retry-After':'60'})
    recent.append(now)
    body=bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body)>300000:return Response(status_code=413)
    headers={}
    for name in ('content-type',):
        if name in request.headers:headers[name]=request.headers[name]
    if path=='/mobile/credential' and 'authorization' in request.headers:headers['authorization']=request.headers['authorization']
    try:
        async with httpx.AsyncClient(timeout=10,follow_redirects=False) as client:
            result=await client.request(request.method,'http://127.0.0.1:5190'+path,headers=headers,content=bytes(body))
        return Response(result.content,status_code=result.status_code,headers={'Content-Type':result.headers.get('content-type','application/json'),'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
    except httpx.HTTPError:return Response(status_code=502)
