"""Public, read-only A2A discovery; never delegates purchases or reads sessions."""
from uuid import uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from a2a.types import AgentCard, MessageSendParams

router = APIRouter()
BASE = 'http://localhost:5180'
DESCRIPTION = (
    'Delta Works B2B Shopping Agent. This A2A interface only explains the local '
    'POC and its entry points; it cannot access requests, authorize or purchase. '
    'Procurement uses the Shopping UI and MCP; human approval uses the Business '
    'Wallet. PSP payments are test mode; delivery is simulated.'
)


def agent_card():
    return AgentCard.model_validate({
        'name': 'Delta Works Shopping Agent', 'description': DESCRIPTION,
        'version': '0.1.0', 'protocolVersion': '0.3.0',
        'url': BASE + '/a2a', 'preferredTransport': 'JSONRPC',
        'capabilities': {'streaming': False, 'pushNotifications': False},
        'defaultInputModes': ['text/plain'], 'defaultOutputModes': ['text/plain'],
        'skills': [{
            'id': 'procurement-entry-points', 'name': 'Explain procurement entry points',
            'description': DESCRIPTION, 'tags': ['b2b', 'procurement', 'discovery'],
            'examples': ['How can I use the Delta Works Shopping Agent?'],
        }],
    }).model_dump(mode='json', by_alias=True, exclude_none=True)


@router.get('/.well-known/agent-card.json')
async def card():
    return agent_card()


@router.post('/a2a')
async def rpc(request: Request):
    def error(code, message, request_id=None):
        return JSONResponse({'jsonrpc': '2.0', 'id': request_id,
                             'error': {'code': code, 'message': message}})
    try:
        body = await request.json()
    except ValueError:
        return error(-32700, 'Parse error')
    if (not isinstance(body, dict) or body.get('jsonrpc') != '2.0'
            or not isinstance(body.get('method'), str)
            or 'id' not in body or isinstance(body['id'], (bool, list, dict))):
        return error(-32600, 'Invalid Request')
    request_id = body['id']
    if body['method'] != 'message/send':
        return error(-32601, 'Method not found', request_id)
    try:
        params = MessageSendParams.model_validate(body.get('params'))
    except ValidationError:
        return error(-32602, 'Invalid params', request_id)
    if params.message.role != 'user' or not params.message.parts or any(
            part.root.kind != 'text' for part in params.message.parts):
        return error(-32005, 'Only user text messages are supported', request_id)
    if params.configuration and params.configuration.push_notification_config:
        return error(-32003, 'Push notifications are not supported', request_id)
    result = {
        'kind': 'message', 'role': 'agent', 'messageId': str(uuid4()),
        'parts': [{'kind': 'text', 'text': DESCRIPTION + '\nShopping UI: ' + BASE
                   + '\nBusiness Wallet: http://localhost:5190'
                   + '\nShopping MCP: http://localhost:8090/mcp'
                   + '\nUCP profile: ' + BASE + '/profiles/delta-works.json'}],
    }
    return {'jsonrpc': '2.0', 'id': request_id, 'result': result}
