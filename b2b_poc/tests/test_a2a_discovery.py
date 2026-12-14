from b2b_poc import tests as _storage
import unittest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from a2a.types import AgentCard, Message
from b2b_poc.a2a_discovery import router


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def test_card_and_advertised_transport(self):
        card = AgentCard.model_validate(self.client.get('/.well-known/agent-card.json').json())
        self.assertEqual(card.url, 'http://localhost:5180/a2a')
        self.assertFalse(card.capabilities.streaming)
        reply = self.client.post('/a2a', json={
            'jsonrpc': '2.0', 'id': 1, 'method': 'message/send',
            'params': {'message': {'kind': 'message', 'role': 'user',
                       'messageId': 'test', 'parts': [{'kind': 'text', 'text': 'Buy now'}]}}}).json()
        message = Message.model_validate(reply['result'])
        self.assertEqual(message.role, 'agent')
        self.assertIn('cannot access requests, authorize or purchase', message.parts[0].root.text)

    def test_invalid_and_unsupported_requests(self):
        for payload, code in [([], -32600),
                ({'jsonrpc': '2.0', 'id': 1, 'method': 'tasks/get'}, -32601),
                ({'jsonrpc': '2.0', 'id': 1, 'method': 'message/send', 'params': {}}, -32602)]:
            self.assertEqual(self.client.post('/a2a', json=payload).json()['error']['code'], code)
        self.assertEqual(self.client.post('/a2a', content='{').json()['error']['code'], -32700)
