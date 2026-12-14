"""UCP profile resolution and server-selected capability negotiation.

Profiles describe compatibility, never authorization. Remote fetching is HTTPS
only, DNS/IP pinned, bounded and cached; no cookies or service credentials sent.
"""
import copy,http.client,ipaddress,json,re,socket,ssl,threading,time
from collections import OrderedDict
from contextvars import ContextVar
from datetime import date
from functools import wraps
from urllib.parse import urlsplit,urljoin
from jsonschema import Draft202012Validator,FormatChecker,ValidationError

ACTIVE=ContextVar('ucp_negotiation',default=None)
NEGOTIATED_TOOLS={'search_catalog','lookup_catalog','get_product','get_order','get_order_evidence','create_checkout','get_checkout','update_checkout','complete_checkout','cancel_checkout'}
MAX_BYTES=262144;MAX_CACHE=128;DEFAULT_TTL=60;MAX_TTL=300
CACHE=OrderedDict();CACHE_LOCK=threading.Lock()
class ProfileError(ValueError):
    def __init__(self,code,message):super().__init__(message);self.code=code
class Incompatible(ValueError):pass

def endpoint(url):
    try:
        p=urlsplit(url)
        if p.scheme!='https' or not p.hostname or p.username is not None or p.password is not None or p.fragment or p.port not in (None,443) or len(url)>2048 or any(c.isspace() for c in url):raise ValueError()
        host=p.hostname.encode('idna').decode('ascii')
        addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
        ips=list(dict.fromkeys(a[4][0] for a in addresses))
        if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):raise ValueError()
        return host,ips,p.path or '/',p.query
    except (ValueError,TypeError,UnicodeError,OSError):raise ProfileError('invalid_profile_url','A resolvable public HTTPS profile URL on port 443 is required') from None

class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,ips):super().__init__(host,timeout=5,context=ssl.create_default_context());self.ips=ips
    def connect(self):
        # DNS is not consulted again between validation and connect (rebinding).
        raw=socket.create_connection((self.ips[0],443),timeout=self.timeout)
        try:self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except Exception:raw.close();raise

def _duplicates(pairs):
    value={}
    for k,v in pairs:
        if k in value:raise ValueError('Duplicate JSON member')
        value[k]=v
    return value

def fetch_json(url,etag=None):
    target=url
    for _ in range(4):
        host,ips,path,query=endpoint(target);conn=PinnedHTTPS(host,ips)
        headers={'Accept':'application/json','Accept-Encoding':'identity','User-Agent':'DeltaWorks-UCP/2026-04-08'}
        if etag and target==url and len(etag)<256 and '\r' not in etag and '\n' not in etag:headers['If-None-Match']=etag
        try:
            conn.request('GET',path+('?' +query if query else ''),headers=headers);response=conn.getresponse()
            if response.status in (301,302,303,307,308):
                location=response.getheader('Location')
                if not location:raise ProfileError('profile_unreachable','Profile redirect has no destination')
                target=urljoin(target,location);continue
            cache_control=response.getheader('Cache-Control','');tag=response.getheader('ETag')
            if response.status==304:return None,cache_control,tag
            if response.status!=200:raise ProfileError('profile_unreachable','Profile server did not return HTTP 200')
            media=response.getheader('Content-Type','').split(';')[0].strip().lower()
            if media!='application/json' and not media.endswith('+json'):raise ProfileError('profile_malformed','Profile must be JSON')
            length=response.getheader('Content-Length')
            if length and int(length)>MAX_BYTES:raise ProfileError('profile_malformed','Profile exceeds size limit')
            deadline=time.monotonic()+10;body=bytearray()
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise ProfileError('profile_unreachable','Profile fetch timed out')
                if conn.sock:conn.sock.settimeout(min(remaining,5))
                chunk=response.read1(min(65536,MAX_BYTES+1-len(body)))
                if not chunk:break
                body.extend(chunk)
                if len(body)>MAX_BYTES:raise ProfileError('profile_malformed','Profile exceeds size limit')
            try:value=json.loads(body,object_pairs_hook=_duplicates,parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
            except (ValueError,UnicodeError,RecursionError):raise ProfileError('profile_malformed','Profile is not valid JSON') from None
            return value,cache_control,tag
        except ProfileError:raise
        except (OSError,http.client.HTTPException,ValueError):raise ProfileError('profile_unreachable','Could not retrieve profile') from None
        finally:conn.close()
    raise ProfileError('profile_unreachable','Too many profile redirects')

def validate_profile(value,kind='platform_schema'):
    from b2b_poc import ucp
    try:
        if not isinstance(value,dict):raise ValueError()
        metadata=value['ucp'];date.fromisoformat(metadata['version'])
        Draft202012Validator({'$ref':ucp.BASE+'schemas/ucp.json#/$defs/'+kind},registry=ucp.REGISTRY,format_checker=FormatChecker()).validate(metadata)
        for registry in ('services','capabilities','payment_handlers'):
            for namespace,entries in metadata.get(registry,{}).items():
                if not entries:raise ValueError()
                versions=set()
                for entry in entries:
                    date.fromisoformat(entry['version'])
                    if entry['version'] in versions and registry!='payment_handlers':raise ValueError()
                    versions.add(entry['version'])
                    if 'spec' in entry:
                        spec=urlsplit(entry['spec']);authority='.'.join(reversed((spec.hostname or '').split('.')))
                        if spec.scheme!='https' or spec.username or spec.password or not namespace.startswith(authority+'.'):raise ValueError()
                    if 'schema' in entry and urlsplit(entry['schema']).scheme!='https':raise ValueError()
        if not isinstance(value.get('signing_keys',[]),list):raise ValueError()
        key_ids=set()
        for key in value.get('signing_keys',[]):
            if not isinstance(key,dict) or any(k in key for k in ('d','k','p','q','dp','dq','qi')):raise ValueError()
            if 'kid' in key:
                if not isinstance(key['kid'],str) or not key['kid'] or key['kid'] in key_ids:raise ValueError()
                key_ids.add(key['kid'])
            try:
                from jwcrypto.jwk import JWK
                JWK(**key).get_op_key('verify')
            except Exception:raise ValueError('Invalid public signing key') from None
        return value
    except (KeyError,TypeError,ValueError,ValidationError,RecursionError):raise ProfileError('profile_malformed','Profile violates the UCP discovery schema or namespace rules') from None

def resolve(url):
    from b2b_poc import ucp
    # Exact provisioned local URL is the sole HTTP exception. It resolves to the
    # same public document our web endpoint serves, not arbitrary local HTTP.
    if url==ucp.PROFILE:return validate_profile(ucp.profile())
    if not isinstance(url,str):raise ProfileError('invalid_profile_url','Platform profile URL is required')
    now=time.monotonic()
    with CACHE_LOCK:
        old=CACHE.get(url)
        if old and old['until']>now:CACHE.move_to_end(url);return copy.deepcopy(old['value'])
    value,control,etag=fetch_json(url,old.get('etag') if old else None)
    if value is None:
        if not old:raise ProfileError('profile_malformed','Unexpected HTTP 304 without cached profile')
        value=copy.deepcopy(old['value'])
        if not control:control=old.get('control','')
    validate_profile(value)
    match=re.search(r'(?:^|,)\s*max-age\s*=\s*"?(\d+)',control,re.I)
    ttl=min(int(match.group(1)),MAX_TTL) if match else DEFAULT_TTL
    if re.search(r'(?:^|,)\s*(no-store|no-cache)\b',control,re.I):ttl=0
    with CACHE_LOCK:
        CACHE.pop(url,None)
        if ttl:
            CACHE[url]={'value':copy.deepcopy(value),'until':now+ttl,'etag':etag or (old.get('etag') if old else None),'control':control}
            while len(CACHE)>MAX_CACHE:CACHE.popitem(last=False)
    return value

def parents(entry):
    value=entry.get('extends',[]);return [value] if isinstance(value,str) else value

def intersection(business,platform):
    result={}
    remote=platform['ucp'].get('capabilities',{})
    for name,entries in business['ucp'].get('capabilities',{}).items():
        mutual={e['version'] for e in entries}&{e['version'] for e in remote.get(name,[])}
        if mutual:
            version=max(mutual);entry=copy.deepcopy(next(e for e in entries if e['version']==version))
            result[name]=entry
    while True:
        remove=[name for name,entry in result.items() if parents(entry) and not any(p in result for p in parents(entry))]
        if not remove:break
        for name in remove:result.pop(name)
    return result

def payment_intersection(business,platform):
    result={}
    for name,entries in business['ucp']['payment_handlers'].items():
        for entry in entries:
            candidates=[e for e in platform['ucp']['payment_handlers'].get(name,[]) if e['version']==entry['version']]
            for candidate in candidates:
                chosen=copy.deepcopy(entry);left=entry.get('available_instruments');right=candidate.get('available_instruments')
                if left and right:
                    common=[]
                    for a in left:
                        for b in right:
                            if a['type']==b['type'] and (not b.get('constraints') or a.get('constraints')==b['constraints']):
                                common.append(copy.deepcopy(a))
                    if not common:continue
                    chosen['available_instruments']=common
                elif right:
                    known=[copy.deepcopy(b) for b in right if not b.get('constraints')]
                    if not known:continue
                    chosen['available_instruments']=known
                result.setdefault(name,[]).append(chosen);break
    return result

class Negotiation:
    def __init__(self,url,mid,business,platform):
        from b2b_poc import ucp
        self.url=url;self.mid=mid
        if platform['ucp']['version']!=ucp.VERSION:raise ProfileError('version_unsupported','This business supports UCP '+ucp.VERSION)
        self.capabilities=intersection(business,platform);self.handlers=payment_intersection(business,platform)
    def response(self,root):
        from b2b_poc import ucp
        relevant={root}
        while True:
            extra={name for name,entry in self.capabilities.items() if parents(entry) and any(p in relevant for p in parents(entry))}
            if extra<=relevant:break
            relevant|=extra
        result={'version':ucp.VERSION,'capabilities':{name:[{'version':entry['version']}] for name,entry in self.capabilities.items() if name in relevant}}
        if root==ucp.CHECKOUT:result['payment_handlers']=copy.deepcopy(self.handlers)
        return result
    def require(self,root):
        if root not in self.capabilities:raise Incompatible('Requested capability has no mutually supported version')

def negotiate(meta,mid):
    from b2b_poc import ucp
    url=meta.get('ucp-agent',{}).get('profile') if isinstance(meta,dict) and isinstance(meta.get('ucp-agent',{}),dict) else None
    active=ACTIVE.get()
    if active and active.mid==mid and active.url==url:return active
    return Negotiation(url,mid,ucp.profile(mid),resolve(url))

def operation(mid,root):
    """Request-scoped context; no capability leakage across concurrent clients."""
    def decorate(fn):
        @wraps(fn)
        def run(*args,**kwargs):
            import inspect
            arguments=inspect.signature(fn).bind(*args,**kwargs).arguments
            n=negotiate(arguments['meta'],mid);token=ACTIVE.set(n)
            try:
                n.require(root)
                return fn(*args,**kwargs)
            except Incompatible as exc:
                return {'ucp':{**n.response(root),'status':'error'},'messages':[{'type':'error','code':'capabilities_incompatible','content':str(exc),'severity':'unrecoverable'}]}
            finally:ACTIVE.reset(token)
        return run
    return decorate

def install_transport(mcp,mid):
    """Discovery errors belong outside the MCP tool-result envelope (-32001)."""
    import asyncio
    from mcp import types
    from mcp.shared.exceptions import McpError
    original=mcp._mcp_server.request_handlers[types.CallToolRequest]
    tools=NEGOTIATED_TOOLS
    async def handler(request):
        if request.params.name not in tools:return await original(request)
        try:n=await asyncio.to_thread(negotiate,(request.params.arguments or {}).get('meta'),mid)
        except ProfileError as exc:
            raise McpError(types.ErrorData(code=-32001,message='UCP discovery failed',data={'code':exc.code,'content':str(exc)})) from None
        token=ACTIVE.set(n)
        try:return await original(request)
        finally:ACTIVE.reset(token)
    mcp._mcp_server.request_handlers[types.CallToolRequest]=handler

class ProfileHTTPMiddleware:
    """Preserve UCP discovery HTTP status alongside the MCP JSON-RPC error."""
    def __init__(self,app,mid):self.app=app;self.mid=mid
    async def __call__(self,scope,receive,send):
        if scope['type']!='http' or scope['method']!='POST' or scope['path'].rstrip('/')!='/mcp':
            return await self.app(scope,receive,send)
        import asyncio
        from starlette.responses import JSONResponse
        body=bytearray()
        while True:
            event=await receive()
            if event['type']=='http.disconnect':return
            body.extend(event.get('body',b''))
            if len(body)>2097152:return await JSONResponse({'detail':'Request too large'},status_code=413)(scope,receive,send)
            if not event.get('more_body'):break
        request=None;n=None
        try:
            request=json.loads(body)
            if isinstance(request,dict) and request.get('jsonrpc')=='2.0' and request.get('method')=='tools/call' and 'id' in request:
                params=request.get('params',{})
                if isinstance(params,dict) and params.get('name') in NEGOTIATED_TOOLS and isinstance(params.get('arguments'),dict):
                    n=await asyncio.to_thread(negotiate,params['arguments'].get('meta'),self.mid)
        except ProfileError as exc:
            status={'invalid_profile_url':400,'profile_unreachable':424,'profile_malformed':422,'version_unsupported':422}[exc.code]
            value={'jsonrpc':'2.0','id':request['id'],'error':{'code':-32001,'message':'UCP discovery failed','data':{'code':exc.code,'content':str(exc)}}}
            return await JSONResponse(value,status_code=status)(scope,receive,send)
        except (ValueError,TypeError):pass  # Let MCP handle malformed protocol input.
        sent=False
        async def replay():
            nonlocal sent
            if not sent:sent=True;return {'type':'http.request','body':bytes(body),'more_body':False}
            return await receive()
        token=ACTIVE.set(n)
        try:return await self.app(scope,replay,send)
        finally:ACTIVE.reset(token)
