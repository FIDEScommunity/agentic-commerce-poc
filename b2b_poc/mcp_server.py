"""Shopping Agent MCP delegates to the same durable service as the web UI."""
import httpx
from fastmcp import FastMCP
from b2b_poc.models import Selection
mcp=FastMCP('Delta Works — Shopping Agent')

async def api(method,path,data=None):
    async with httpx.AsyncClient(timeout=180) as client:
        from b2b_poc.wallet_client import service_secret
        r=await client.request(method,'http://127.0.0.1:5180'+path,json=data,headers={'Authorization':'Bearer '+service_secret()})
        if r.is_error:raise ValueError(r.json().get('detail','Shopping Agent request failed'))
        return r.json()

@mcp.tool()
async def create_workspace()->dict:
    """Start a generic empty procurement conversation for Delta Works (Dutch by default)."""
    return await api('POST','/api/sessions')

@mcp.tool()
async def get_workspace(session_id:str)->dict:
    """Read scope, current review, approval or completed simulated order."""
    return await api('GET',f'/api/sessions/{session_id}')

@mcp.tool()
async def clarify_requirements(session_id:str,message:str)->dict:
    """Discuss intent in English or Dutch; never authorizes or purchases."""
    return await api('POST',f'/api/sessions/{session_id}/assistant-message',{'text':message})

@mcp.tool()
async def update_requirements(session_id:str,scope_patch:dict)->dict:
    """Set explicit requirements. Budget is EUR cents incl VAT/delivery.
    Changes revoke prior authorization. Fields include requirements (id, category, name, qty, specifications), budget_minor,
    delivery_address, delivery_by (YYYY-MM-DD), height_adjustable, lumbar_support,
    Delivery is NL only. No substitutions/partial orders.
    """
    return await api('PATCH',f'/api/sessions/{session_id}/scope',scope_patch)

@mcp.tool()
async def list_merchant_catalogs()->list:
    """Query both independent merchant MCP catalogs, 20 articles per store."""
    return await api('GET','/api/catalogs')

@mcp.tool()
async def compare_merchants(session_id:str)->dict:
    """Compare eligible products for every requested order line at both stores, all-in EUR."""
    return await api('POST',f'/api/sessions/{session_id}/compare')

@mcp.tool()
async def select_articles(session_id:str,selections:list[Selection])->dict:
    """Choose exact article mappings for every requirement at one or both merchants; revokes approval."""
    return await api('POST',f'/api/sessions/{session_id}/selections',{'selections':[s.model_dump() for s in selections]})

@mcp.tool()
async def prepare_authorization(session_id:str)->dict:
    """Create review with exact articles, quantity, budget and delivery. Ask the
    human to review and approve in the separate Business Wallet using wallet_url. This tool does not authorize.
    """
    return await api('POST',f'/api/sessions/{session_id}/review')

@mcp.tool()
async def execute_authorized_purchase(session_id:str)->dict:
    """Execute only an already human-approved mandate. Idempotent demo payment.
    If approval is missing, direct the human to the separate Business Wallet.
    """
    return await api('POST',f'/api/sessions/{session_id}/execute')

@mcp.tool()
async def search_workwear(session_id:str,query:str='workwear')->dict:
    """Search TRUEWERK's real UCP catalog. English garment terms only. Live USD
    prices, variants and photos; strictly read-only. No carts or orders.
    """
    return await api('POST',f'/api/sessions/{session_id}/truewerk',{'query':query})

@mcp.tool()
async def get_workwear_details(session_id:str,product_id:str)->dict:
    """Read fresh TRUEWERK product details and size/colour variants by product ID.
    This tool cannot create a cart, checkout or order.
    """
    return await api('POST',f'/api/sessions/{session_id}/truewerk',{'product_id':product_id})

if __name__=='__main__':
    mcp.run(transport='http',host='127.0.0.1',port=8090)
