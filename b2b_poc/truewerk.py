"""Read-only UCP catalog adapter. Results/images are never persisted or cached."""
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlparse
import httpx

ENDPOINT='https://truewerk.myshopify.com/api/ucp/mcp'
# Shopify explicitly publishes this fixture for protocol testing. A deployed
# Delta Works integration should publish its own publicly fetchable profile.
PROFILE='https://shopify.dev/ucp/agent-profiles/2026-08-25/valid-with-capabilities.json'
TOOLS=frozenset({'search_catalog','lookup_catalog','get_product'})
CATEGORIES=frozenset({'workwear','clothing','apparel','bedrijfskleding','werkkleding','kleding','work_clothing','clothes','pants','trousers','jackets','shirts','work_pants','work_clothes'})
QUERY_WORDS=set('cold outdoor indoor breathable durable abrasion work wear workwear clothing clothes apparel pants pant trousers werkpant shirt shirts tshirt tee t-shirt t-shirts polo polos jacket jackets vest vests hoodie hoodies rain waterproof warm winter summer thermal insulated fleece lightweight stretch women womens woman men mens unisex black white grey gray blue navy green olive khaki brown orange yellow red hi vis high visibility safety sun protection shorts short bib bibs overalls overall gloves glove hat hats beanie beanies socks sock belt belts cotton polyester softshell t1 t2 t3 t4 pro cloud av b1 s3 m1 m2 werkjacket werkshirt werkshort'.split())


def safe_query(query):
    # Product terms only: never forward the full conversation, address, names,
    # credentials or other buyer context to the external shop.
    text=str(query).casefold()[:300]
    translations={'werkbroeken':'work pants','werkbroek':'work pants','werkkleding':'workwear','bedrijfskleding':'workwear','kleding':'clothing','regenjas':'rain jacket','regenjassen':'rain jackets','jassen':'jackets','jas':'jacket','truien':'hoodies','handschoenen':'gloves','buitenwerk':'outdoor work','buiten':'outdoor','binnen':'indoor','zomer':'summer','winter':'winter','warm':'warm','koud':'cold','regen':'rain','nat':'rain','waterdicht':'waterproof','bewegingsvrijheid':'stretch'}
    for source,target in translations.items():text=re.sub(r'\b'+source+r'\b',target,text)
    tokens=re.findall(r'[a-z0-9-]+',text)
    return ' '.join(token for token in tokens if token in QUERY_WORDS)[:160] or 'workwear'


def decode(response):
    response.raise_for_status()
    if 'text/event-stream' in response.headers.get('content-type',''):
        data='\n'.join(line[6:] for line in response.text.splitlines() if line.startswith('data: '))
        # Streamable HTTP sends one JSON-RPC response per requested call here.
        for chunk in data.splitlines():
            try:
                value=json.loads(chunk)
                if 'result' in value or 'error' in value:return value
            except ValueError:pass
        raise ValueError('Invalid UCP response')
    return response.json()


async def catalog_call(tool,catalog,*,endpoint=None):
    if tool not in TOOLS:raise ValueError('Only read-only catalog tools are permitted')
    endpoint=endpoint or ENDPOINT
    headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
    import os
    if os.environ.get("ENABLE_EXTERNAL_CATALOG") != "1":
        raise ValueError("External catalogue disabled in this demo")
    async with httpx.AsyncClient(timeout=30,follow_redirects=False) as client:
        response=await client.post(endpoint,headers=headers,json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'delta-works-catalog-reader','version':'0.1'}}})
        init=decode(response)
        if 'error' in init:raise ValueError('TRUEWERK protocol negotiation failed')
        if response.headers.get('mcp-session-id'):headers['Mcp-Session-Id']=response.headers['mcp-session-id']
        headers['MCP-Protocol-Version']=init['result'].get('protocolVersion','2025-03-26')
        await client.post(endpoint,headers=headers,json={'jsonrpc':'2.0','method':'notifications/initialized'})
        result=decode(await client.post(endpoint,headers=headers,json={'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':tool,'arguments':{'meta':{'ucp-agent':{'profile':PROFILE}},'catalog':catalog}}}))
        if 'error' in result or result.get('result',{}).get('isError'):raise ValueError('TRUEWERK catalog request failed')
        result=result['result']
        if result.get('structuredContent'):return result['structuredContent']
        return json.loads('\n'.join(block.get('text','') for block in result.get('content',[]) if block.get('type')=='text'))


def safe_url(value,image=False):
    parsed=urlparse(value or '')
    hosts={'cdn.shopify.com','images.ctfassets.net'} if image else {'truewerk.com','www.truewerk.com'}
    if parsed.scheme!='https' or parsed.hostname not in hosts:return None
    if not image and not parsed.path.startswith('/products/'):return None
    return value


class _PlainText(HTMLParser):
    def __init__(self):super().__init__();self.parts=[]
    def handle_data(self,data):self.parts.append(data)

def description_text(value,max_length=1500):
    parser=_PlainText();parser.feed(str(value or '')[:12000])
    return re.sub(r'\s+',' ',' '.join(parser.parts)).strip()[:max_length]

def normalize(product):
    variants=product.get('variants',[])
    images=[media.get('url') for variant in variants for media in variant.get('media',[]) if media.get('type')=='image']
    images += [media.get('url') for media in product.get('media',[]) if media.get('type')=='image']
    price=product.get('price_range',{}).get('min') or next((v.get('price') for v in variants if v.get('price')),None)
    return {'id':product['id'],'description':description_text(product.get('description',{}).get('html','')),'name':product.get('title','TRUEWERK product'),'url':safe_url(product.get('url')),
        'image_url':next((safe_url(u,True) for u in images if safe_url(u,True)),None),
        'options':product.get('options',[]),'selected':product.get('selected',[]),'price':price,'max_price':product.get('price_range',{}).get('max'),'merchant':'TRUEWERK','read_only':True,
        'variants':[{'id':v.get('id'),'sku':v.get('sku'),'title':v.get('title'),'price':v.get('price'),
                     'available':v.get('availability',{}).get('available'),'options':v.get('options',[])} for v in variants]}


async def search(query):
    query=safe_query(query)
    result=await catalog_call('search_catalog',{'query':query,'pagination':{'limit':3}})
    return {'query':query,'products':[normalize(p) for p in result.get('products',[])],'read_only':True}


async def details(product_id,selected=None):
    if not re.fullmatch(r'gid://shopify/Product/\d+',product_id):raise ValueError('Invalid product identifier')
    if selected is not None and (not isinstance(selected,list) or len(selected)>20 or any(not isinstance(o,dict) or set(o)!={'name','label'} or not all(isinstance(v,str) and 0<len(v)<=100 for v in o.values()) for o in selected)):raise ValueError('Invalid product options')
    result=await catalog_call('get_product',{'id':product_id,**({'selected':selected} if selected else {})})
    product=result.get('product')
    if not product:
        products=result.get('products',[])
        product=products[0] if products else result
    if product.get('id')!=product_id:raise ValueError('Unexpected product detail response')
    return normalize(product)


def selection_state(product,selected):
    """Merchant defaults are never interpreted as buyer choices."""
    options={o['name']:{v['label'] for v in o.get('values',[])} for o in product.get('options',[])}
    chosen={}
    for o in selected:
        if o['name'] in chosen or o['name'] not in options or o['label'] not in options[o['name']]:raise ValueError('Unknown or duplicate product option')
        chosen[o['name']]=o['label']
    missing=[name for name in options if name not in chosen]
    matches=[]
    if not missing:
        for v in product.get('variants',[]):
            actual={o['name']:o['label'] for o in v.get('options',[])}
            if all(actual.get(name)==value for name,value in chosen.items()):matches.append(v)
    variant=matches[0] if len(matches)==1 else None
    return {'missing':missing,'variant':variant,'complete':not missing and variant is not None,'available':variant.get('available') if variant else None}
