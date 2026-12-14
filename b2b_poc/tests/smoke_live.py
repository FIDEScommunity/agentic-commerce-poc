"""Live transport smoke: creates a draft only, does not authorize a purchase."""
import asyncio
import httpx
from fastmcp import Client

async def main():
    async with Client('http://127.0.0.1:8090/mcp',timeout=60) as client:
        tools=await client.list_tools()
        workspace=(await client.call_tool('create_workspace',{})).data
        sid=workspace['id']
        catalogs=(await client.call_tool('list_merchant_catalogs',{})).data
        assert [len(c['products']) for c in catalogs]==[20,20]
        chat=(await client.call_tool('clarify_requirements',{'session_id':sid,'message':'We willen vijf bureaus en vijf stoelen voor onze nieuwe projectruimte. Het totale budget is 7500 euro inclusief btw en bezorging. Wat moeten we nog afspreken?'})).data
        comparison=(await client.call_tool('compare_merchants',{'session_id':sid})).data
        assert len(comparison['comparisons'])==2
        assert comparison['status']=='draft'
        assert chat['scope']['budget_minor']==750000
        assert chat['status']=='draft'
        print('Shopping MCP:',len(tools),'tools; both catalogs 20 products; comparison OK; Dutch clarification OK; no purchase authorized.')
        print('Draft workspace:',sid)

if __name__=='__main__':asyncio.run(main())
