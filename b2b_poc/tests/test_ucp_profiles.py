"""External profiles: intersection, isolation, safe fetching, cache and MCP errors."""
from b2b_poc import tests as _storage
import asyncio,copy,os,socket,unittest
from unittest.mock import patch,Mock
from fastmcp import Client
from mcp.shared.exceptions import McpError
from b2b_poc import agent,ucp,ucp_profiles as profiles
from b2b_poc.merchant import MERCHANT_IDS,db
from b2b_poc.models import Scope
from b2b_poc.tests import test_flow

URL='https://platform.example/ucp-profile.json'
class ProfileTests(unittest.IsolatedAsyncioTestCase):
    approved=test_flow.FlowTests.approved
    wallet_approve=test_flow.FlowTests.wallet_approve
    async def asyncSetUp(self):
        await test_flow.FlowTests.asyncSetUp(self)
        profiles.CACHE.clear();self.remote=ucp.profile();self.fetch=patch.object(profiles,'fetch_json',side_effect=lambda *a:(copy.deepcopy(self.remote),'no-store',None)).start()
        self.addCleanup(patch.stopall)
    async def call(self,mid,tool,meta=None,**args):
        async with Client(self.servers[mid]) as client:return (await client.call_tool(tool,{'meta':meta or {'ucp-agent':{'profile':URL}},**args})).data
    def cart(self):return {'line_items':[{'item':{'id':'CHR-F200-BK'},'quantity':2}],'fulfillment':ucp.shipping_request(Scope(**agent.read(self.sid)['scope']))}

    async def test_unknown_external_agent_works_for_both_without_registration(self):
        for mid in MERCHANT_IDS:
            result=await self.call(mid,'search_catalog',catalog={})
            self.assertTrue(result['products']);self.assertEqual(set(result['ucp']['capabilities']),{'dev.ucp.shopping.catalog.search'})
            self.assertNotIn('payment_handlers',result['ucp'])
            checkout=await self.call(mid,'create_checkout',checkout=self.cart())
            self.assertEqual(checkout['status'],'ready_for_complete')
            self.assertEqual(set(checkout['ucp']['capabilities']),{ucp.CHECKOUT,ucp.AP2,ucp.FULFILLMENT})
            advertised=checkout['ucp']['payment_handlers']['dev.ucp.ap2_mandate_compatible_handlers']
            self.assertEqual([h['id'] for h in advertised],[mid])
            self.assertEqual((await self.call(mid,'get_checkout',id=checkout['id']))['id'],checkout['id'])
        self.assertTrue(self.fetch.called)
        with patch.dict(os.environ,{'DELTA_UCP_DUTCH_PUBLIC_ORIGIN':'https://dutch.example','DELTA_UCP_TULIP_PUBLIC_ORIGIN':'https://tulip.example'}):
            for mid,host in zip(MERCHANT_IDS,('dutch','tulip')):
                self.assertEqual(ucp.profile(mid)['ucp']['services']['dev.ucp.shopping'][0]['endpoint'],'https://'+host+'.example/mcp')

    async def test_external_profile_can_complete_only_with_existing_ap2_authorization(self):
        original=agent.call
        async def external(mid,tool,args):
            args=copy.deepcopy(args)
            if 'meta' in args:args['meta']['ucp-agent']['profile']=URL
            return await original(mid,tool,args)
        with patch.object(agent,'call',side_effect=external):
            await self.approved()
            result=await agent.execute(self.sid)
        self.assertEqual(result['status'],'completed')
        self.assertTrue({'open_checkout','open_payment','closed_checkout','closed_payment'} <= {m['kind'] for m in result['mandates']})

    async def test_catalog_only_agent_has_no_purchase_capability(self):
        self.remote['ucp']['capabilities']={k:v for k,v in self.remote['ucp']['capabilities'].items() if k.startswith('dev.ucp.shopping.catalog')}
        self.remote['ucp']['payment_handlers']={}
        for mid in MERCHANT_IDS:
            result=await self.call(mid,'search_catalog',catalog={});self.assertTrue(result['products'])
            rejected=await self.call(mid,'create_checkout',checkout=self.cart())
            self.assertEqual(rejected['messages'][0]['code'],'capabilities_incompatible')
        with db() as c:self.assertEqual(c.execute('SELECT count(*) FROM quotes').fetchone()[0],0)
        readonly=copy.deepcopy(self.remote);full=ucp.profile()
        with patch.object(profiles,'fetch_json',side_effect=lambda url,*args:(copy.deepcopy(readonly if url.endswith('/read-only') else full),'no-store',None)):
            for mid in MERCHANT_IDS:
                read,write=await asyncio.gather(
                    self.call(mid,'create_checkout',meta={'ucp-agent':{'profile':URL+'/read-only'}},checkout=self.cart()),
                    self.call(mid,'create_checkout',checkout=self.cart()))
                self.assertEqual(read['messages'][0]['code'],'capabilities_incompatible')
                self.assertEqual(write['status'],'ready_for_complete')

    async def test_handler_ids_are_business_owned_and_no_common_instrument_blocks_purchase(self):
        name='dev.ucp.ap2_mandate_compatible_handlers'
        self.remote['ucp']['payment_handlers'][name]=[self.remote['ucp']['payment_handlers'][name][0]]
        self.remote['ucp']['payment_handlers'][name][0]['id']='external-platform-handler'
        for mid in MERCHANT_IDS:
            result=await self.call(mid,'create_checkout',checkout=self.cart())
            self.assertEqual(result['ucp']['payment_handlers'][name][0]['id'],mid)
        self.remote['ucp']['payment_handlers'][name][0]['available_instruments']=[{'type':'gift_card'}]
        result=await self.call(MERCHANT_IDS[0],'create_checkout',checkout=self.cart())
        self.assertEqual(result['messages'][0]['code'],'capabilities_incompatible')
        self.remote['ucp']['payment_handlers'][name][0]['available_instruments']=[{'type':'card','constraints':{'unknown_rule':'restricted'}}]
        result=await self.call(MERCHANT_IDS[0],'create_checkout',checkout=self.cart())
        self.assertEqual(result['messages'][0]['code'],'capabilities_incompatible')

    async def test_versions_and_malformed_profiles_are_discovery_errors(self):
        for mid in MERCHANT_IDS:
            self.remote['ucp']['version']='2026-08-25'
            with self.assertRaises(McpError) as error:await self.call(mid,'search_catalog',catalog={})
            self.assertEqual(error.exception.error.code,-32001)
            self.assertEqual(error.exception.error.data['code'],'version_unsupported')
            self.remote=ucp.profile();self.remote['ucp'].pop('services')
            with self.assertRaises(McpError) as error:await self.call(mid,'search_catalog',catalog={})
            self.assertEqual(error.exception.error.data['code'],'profile_malformed')
            self.remote=ucp.profile()

    async def test_http_discovery_status_and_json_rpc_code(self):
        from starlette.testclient import TestClient
        from starlette.middleware import Middleware
        for mid in MERCHANT_IDS:
            app=self.servers[mid].http_app(middleware=[Middleware(profiles.ProfileHTTPMiddleware,mid=mid)])
            self.remote['ucp']['version']='2026-08-25'
            with TestClient(app) as client:
                response=client.post('/mcp',json={'jsonrpc':'2.0','id':7,'method':'tools/call','params':{'name':'search_catalog','arguments':{'meta':{'ucp-agent':{'profile':URL}},'catalog':{}}}})
            self.assertEqual(response.status_code,422)
            self.assertEqual(response.json()['error']['code'],-32001)
            self.assertEqual(response.json()['error']['data']['code'],'version_unsupported')
            self.remote=ucp.profile()

    async def test_no_cross_profile_checkout_reuse(self):
        checkout=await self.call(MERCHANT_IDS[0],'create_checkout',checkout=self.cart())
        result=await self.call(MERCHANT_IDS[0],'get_checkout',meta={'ucp-agent':{'profile':'https://other.example/profile'}},id=checkout['id'])
        self.assertEqual(result['messages'][0]['code'],'capabilities_incompatible')

    async def test_cache_expiry_etag_and_no_store(self):
        clock=[100.0]
        with patch.object(profiles.time,'monotonic',side_effect=lambda:clock[0]),patch.object(profiles,'fetch_json',return_value=(self.remote,'max-age=2','"v1"')) as fetch:
            profiles.resolve(URL);profiles.resolve(URL);self.assertEqual(fetch.call_count,1)
            clock[0]+=3;fetch.return_value=(None,'',None)
            profiles.resolve(URL);self.assertEqual(fetch.call_args.args,(URL,'"v1"'))
            clock[0]+=3;profiles.resolve(URL);self.assertEqual(fetch.call_count,3)
        profiles.CACHE.clear()
        with patch.object(profiles,'fetch_json',return_value=(self.remote,'no-store',None)) as fetch:
            profiles.resolve(URL);profiles.resolve(URL);self.assertEqual(fetch.call_count,2)

    async def test_bad_namespace_and_private_signing_material_rejected(self):
        self.remote['ucp']['capabilities'][ucp.CHECKOUT][0]['spec']='https://attacker.example/spec'
        with self.assertRaises(profiles.ProfileError):profiles.validate_profile(self.remote)
        self.remote=ucp.profile();self.remote['signing_keys'][0]['d']='not-public'
        with self.assertRaises(profiles.ProfileError):profiles.validate_profile(self.remote)
        self.remote=ucp.profile();self.remote['signing_keys']=[{'kid':'missing-key-material'}]
        with self.assertRaises(profiles.ProfileError):profiles.validate_profile(self.remote)

class ResolverPolicyTests(unittest.TestCase):
    def test_private_addresses_credentials_fragments_and_http_are_blocked(self):
        for ip in ('127.0.0.1','10.0.0.1','169.254.169.254','::1','::ffff:127.0.0.1'):
            with patch.object(socket,'getaddrinfo',return_value=[(socket.AF_INET,socket.SOCK_STREAM,6,'',(ip,443))]):
                with self.assertRaises(profiles.ProfileError):profiles.endpoint(URL)
        for url in ('http://public.example/profile','https://user:password@public.example/profile','https://public.example:8080/profile','https://public.example/profile#fragment'):
            with self.assertRaises(profiles.ProfileError):profiles.endpoint(url)
    def test_public_dns_and_connection_are_pinned_with_tls_hostname(self):
        with patch.object(socket,'getaddrinfo',return_value=[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))]):
            host,ips,_,_=profiles.endpoint(URL)
        connection=profiles.PinnedHTTPS(host,ips);context=Mock();connection._context=context
        with patch.object(socket,'create_connection',return_value=Mock()) as connect:
            connection.connect();self.assertEqual(connect.call_args.args[0],('93.184.216.34',443))
        self.assertEqual(context.wrap_socket.call_args.kwargs['server_hostname'],'platform.example')
    def test_version_selection_and_transitive_extension_pruning(self):
        b={'ucp':{'capabilities':{'base':[{'version':'2026-01-01'},{'version':ucp.VERSION}],'child':[{'version':ucp.VERSION,'extends':'base'}],'grandchild':[{'version':ucp.VERSION,'extends':['child','missing']}]}}}
        p=copy.deepcopy(b)
        self.assertEqual(profiles.intersection(b,p)['base']['version'],ucp.VERSION)
        p['ucp']['capabilities'].pop('base')
        self.assertEqual(profiles.intersection(b,p),{})
