from b2b_poc import tests as _isolated_test_storage
import unittest,httpx
from unittest.mock import patch
from fastapi.testclient import TestClient
from b2b_poc.mobile_proxy import app,recent
class ProxyTests(unittest.TestCase):
    def setUp(self):recent.clear()
    def test_denies_admin_service_encoded_paths_and_unwanted_methods(self):
        with TestClient(app) as c:
            for path in ['/','/api/me','/api/admin/team','/service/requests/x','/static/app.js','/docs','/mobile/../api/me','/mobile/%2e%2e/api/me','/mobile/jwks?x=y']:
                self.assertEqual(c.get(path).status_code,404,path)
            self.assertEqual(c.post('/mobile/jwks').status_code,404)
            self.assertEqual(c.get('/mobile/response').status_code,404)
    def test_forwards_only_protocol_and_strips_browser_authority(self):
        async def fake(self,method,url,**kw):
            self_test.assertEqual(url,'http://127.0.0.1:5190/mobile/jwks')
            self_test.assertNotIn('cookie',kw['headers']);self_test.assertNotIn('authorization',kw['headers'])
            return httpx.Response(200,json={'keys':[]},headers={'Set-Cookie':'evil=1'})
        self_test=self
        with patch.object(httpx.AsyncClient,'request',fake),TestClient(app) as c:
            r=c.get('/mobile/jwks',headers={'Cookie':'wallet-demo-session=secret','Authorization':'Bearer unrelated'})
            self.assertEqual(r.status_code,200);self.assertNotIn('set-cookie',r.headers)
            self.assertEqual(r.headers['cache-control'],'no-store')
    def test_limits_body_size(self):
        with TestClient(app) as c:self.assertEqual(c.post('/mobile/response',content=b'x'*300001).status_code,413)
