"""Live read-only UCP smoke through the Shopping Agent; never creates carts."""
import asyncio
from fastmcp import Client
async def main():
    async with Client('http://127.0.0.1:8090/mcp',timeout=100) as client:
        s=(await client.call_tool('create_workspace',{})).data
        result=(await client.call_tool('search_workwear',{'session_id':s['id'],'query':'work pants'})).data
        data=result['history'][-1]['data']
        assert not data.get('live_error'), 'TRUEWERK connection failed'
        products=data['live']['products']
        assert products and all(p['read_only'] for p in products)
        assert products[0]['price']['currency']=='USD'
        print('TRUEWERK live search:',len(products),'products; USD; read-only.')
        print('QA workspace:',s['id'])
        details=(await client.call_tool('get_workwear_details',{'session_id':s['id'],'product_id':products[0]['id']})).data
        live=details['history'][-1]['data']
        assert not live.get('live_error'), 'Product details failed'
        assert live['live']['products'][0]['variants']
        assert result['status']=='draft'
        print('Product detail variants verified; no purchase authorized.')
if __name__=='__main__':asyncio.run(main())
