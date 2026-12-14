"""Source-attributed product identifiers; never infer an MPN from an arbitrary SKU."""
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlparse,parse_qs
import httpx

APPLE_SOURCE='https://www.apple.com/education/pricelists/pdfs/Apple_US_Education_Institution_Price_List.pdf'
# Explicit manufacturer references checked against Apple's published price list.
# This is a small verified reference set, not a guessed Apple SKU pattern.
MANUFACTURER_REFERENCES={
    'MXP63LL/A':{'brand':'Apple','model':'AirPods 4','anc':False,'source':APPLE_SOURCE},
    'MXP93LL/A':{'brand':'Apple','model':'AirPods 4','anc':True,'source':APPLE_SOURCE},
}

def valid_isbn(value):
    code=re.sub(r'[\s-]','',str(value or '')).upper()
    if re.fullmatch(r'\d{9}[\dX]',code) and sum((10-i)*(10 if c=='X' else int(c)) for i,c in enumerate(code))%11==0:return code
    if re.fullmatch(r'97[89]\d{10}',code):
        total=sum(int(n)*(1 if i%2==0 else 3) for i,n in enumerate(code[:-1]))
        if (10-total%10)%10==int(code[-1]):return code
    return None

def identifiers(value):
    result={}
    for key in ('gtin','gtin8','gtin12','gtin13','gtin14','ean','upc','barcode'):
        code=str(value.get(key) or '').strip()
        if code.isascii() and code.isdigit() and len(code) in (8,12,13,14):
            total=sum(int(n)*(3 if i%2==0 else 1) for i,n in enumerate(reversed(code[:-1])))
            if (10-total%10)%10==int(code[-1]):result['gtin']=code;break
    isbn=valid_isbn(value.get('isbn')) or valid_isbn(result.get('gtin'))
    if isbn:result['isbn']=isbn
    mpn=value.get('mpn') or value.get('manufacturer_part_number')
    if isinstance(mpn,str) and mpn.strip():result['mpn']=mpn.strip()[:160]
    return result

class StructuredProducts(HTMLParser):
    def __init__(self):super().__init__();self.active=False;self.parts=[];self.documents=[]
    def handle_starttag(self,tag,attrs):
        if tag=='script':self.active=dict(attrs).get('type','').lower()=='application/ld+json';self.parts=[]
    def handle_data(self,text):
        if self.active:self.parts.append(text)
    def handle_endtag(self,tag):
        if tag=='script' and self.active:
            try:self.documents.append(json.loads(''.join(self.parts)))
            except (ValueError,TypeError):pass
            self.active=False

def structured_identifiers(html,variant_id,sku,product_url=None):
    parser=StructuredProducts();parser.feed(html)
    matches=[]
    def walk(node):
        if isinstance(node,list):
            for child in node:walk(child)
        elif isinstance(node,dict):
            types=node.get('@type',[]);types=[types] if isinstance(types,str) else types
            if any(t in types for t in ('Product','Book','Audiobook')):
                urls=[node.get('url',''),node.get('@id','')]
                exact_url=any(isinstance(u,str) and parse_qs(urlparse(u).query).get('variant')==[variant_id.rsplit('/',1)[-1]] for u in urls)
                product_match=bool(product_url and any(isinstance(u,str) and urlparse(u).path.rstrip('/')==urlparse(product_url).path.rstrip('/') for u in urls))
                if exact_url or product_match or (sku and str(node.get('sku','')).strip()==sku):
                    ids=identifiers(node)
                    brand=node.get('brand',{});brand=brand.get('name','') if isinstance(brand,dict) else brand
                    if ids:matches.append((ids,str(brand or '')[:120]))
            for key in ('@graph','hasVariant','itemListElement','item'):
                if key in node:walk(node[key])
    for doc in parser.documents:walk(doc)
    # Ambiguous or contradictory markup is not a verified identity.
    if not matches:return {},''
    unique={(json.dumps(ids,sort_keys=True),brand) for ids,brand in matches}
    if len(unique)!=1:return {},''
    return matches[0]

async def page_identifiers(url,variant_id,sku,allow_product_level=False):
    # Only invoked with the matched storefront's product URL. Check every hop.
    import asyncio, socket, ipaddress
    from urllib.parse import urljoin
    try:
        async with httpx.AsyncClient(timeout=12,follow_redirects=False) as client:
            for _ in range(4):
                p=urlparse(url or '')
                if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443):return {},''
                addresses=await asyncio.to_thread(socket.getaddrinfo,p.hostname,443,type=socket.SOCK_STREAM)
                if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):return {},''
                async with client.stream('GET',url,headers={'Accept':'text/html'}) as response:
                    if response.status_code in (301,302,303,307,308):
                        url=urljoin(url,response.headers.get('location',''));continue
                    if response.status_code!=200:return {},''
                    chunks=[];size=0
                    async for chunk in response.aiter_bytes():
                        size+=len(chunk)
                        if size>2_000_000:return {},''
                        chunks.append(chunk)
                return structured_identifiers(b''.join(chunks).decode('utf-8',errors='replace'),variant_id,sku,url if allow_product_level else None)
    except (httpx.HTTPError,OSError,ValueError):pass
    return {},''

def manufacturer_reference(sku,title):
    ref=MANUFACTURER_REFERENCES.get(sku or '')
    if not ref or not re.search(r'airpods\s*4\b',title,re.I):return None
    anc=bool(re.search(r'active noise cancellation|\banc\b|actieve ruis',title,re.I))
    if anc!=ref['anc']:return None
    return ref

def state(variant):
    ids=variant.get('identifiers',{});evidence=variant.get('identity_sources',[])
    complete=bool(not variant.get('identity_conflict') and evidence and (ids.get('gtin') or ids.get('isbn') or (ids.get('mpn') and variant.get('brand'))))
    return {'status':'identified' if complete else 'incomplete','identifiers':ids,
        'brand':variant.get('brand',''),'sources':evidence,
        'reason':None if complete else ('De bronnen geven tegenstrijdige productnummers; controle nodig.' if variant.get('identity_conflict') else 'De bron beperkt momenteel het ophalen van aanvullende productgegevens. Het artikelnummer kon nog niet worden vastgesteld.' if variant.get('identity_lookup_status')=='rate_limited' else 'De geraadpleegde bronnen leveren nog geen onderbouwde GTIN/EAN, ISBN of fabrikantartikelnummer met merk voor deze uitvoering.')}

async def ajax_variant(product_url,variant_id):
    """Read the public Shopify Product API, bound to the exact numeric variant ID."""
    import asyncio,socket,ipaddress
    from urllib.parse import urljoin
    p=urlparse(product_url or '')
    if not p.path.startswith('/products/'):return {},None,'unavailable'
    url=p._replace(path=p.path.rstrip('/')+'.js',query='',fragment='').geturl()
    try:
        async with httpx.AsyncClient(timeout=12,follow_redirects=False) as client:
            for _ in range(4):
                p=urlparse(url)
                if p.scheme!='https' or not p.hostname or p.username or p.password or p.port not in (None,443):return {},None,'unavailable'
                addresses=await asyncio.to_thread(socket.getaddrinfo,p.hostname,443,type=socket.SOCK_STREAM)
                if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):return {},None,'unavailable'
                async with client.stream('GET',url,headers={'Accept':'application/json'}) as response:
                    if response.status_code in (301,302,303,307,308):
                        url=urljoin(url,response.headers.get('location',''));continue
                    if response.status_code==429:return {},url,'rate_limited'
                    if response.status_code!=200:return {},url,'unavailable'
                    parts=[];size=0
                    async for part in response.aiter_bytes():
                        size+=len(part)
                        if size>2_000_000:return {},url,'unavailable'
                        parts.append(part)
                product=json.loads(b''.join(parts))
                variant=next((v for v in product.get('variants',[]) if str(v.get('id'))==variant_id.rsplit('/',1)[-1]),None)
                if variant:return identifiers(variant),url,'checked'
                return {},url,'variant_not_found'
    except (httpx.HTTPError,OSError,ValueError,TypeError,AttributeError):pass
    return {},None,'unavailable'

def labelled_identifiers(text,allow_variant_identifiers=False):
    """Extract explicitly named identifiers, never arbitrary numbers or SKUs."""
    results={};conflict=False
    labels={
        'mpn':r'manufacturer\s*(?:part\s*)?(?:number|code)|manufacturer\s*part\s*(?:no\.?|#)|MPN|fabrikant(?:artikelnummer|nummer|code)|hersteller(?:nummer|artikelnummer)|n[uú]mero\s*de\s*pieza',
        'gtin':r'EAN(?:\s*/\s*GTIN)?|GTIN(?:-?(?:8|12|13|14))?|UPC',
        'isbn':r'ISBN(?:-?(?:10|13))?'}
    for kind,label in labels.items():
        if kind!='mpn' and not allow_variant_identifiers:continue
        pattern=r'\b(?:'+label+r')\b\s*[:#]?\s*'+(r'([A-Za-z0-9][A-Za-z0-9._/-]{2,60})' if kind=='mpn' else r'([0-9][0-9 -]{6,25}[0-9Xx])')
        values=set()
        for match in re.finditer(pattern,text,re.I):
            value=match.group(1).strip()
            if kind=='mpn':
                if any(c.isdigit() for c in value):values.add(value)
            else:
                code=re.sub(r'[\s-]','',value)
                parsed=identifiers({kind:code})
                if parsed.get(kind):values.add(parsed[kind])
        if len(values)==1:results[kind]=values.pop()
        elif len(values)>1:conflict=True
    return results,conflict

def source_brand(product):
    for key in ('brand','vendor'):
        value=product.get(key)
        if isinstance(value,dict):value=value.get('name')
        if isinstance(value,str) and value.strip():return value.strip()[:120]
    # These names are recognized only when explicitly present in the product title.
    # This does not infer a manufacturer number from a brand-specific SKU pattern.
    title=product.get('title','')
    brands=('Lenovo','Apple','Samsung','Dell','HP','ASUS','Acer','Microsoft','Bosch','Makita','DeWalt','Philips','Sony','LG','LEGO','Nike','Adidas','FALKE','TRUEWERK','Canon','Epson','Brother','Logitech','Jabra')
    description=product.get('description',{})
    if isinstance(description,dict):description=description.get('html') or description.get('plain','')
    plain=re.sub(r'\s+',' ',re.sub(r'<[^>]+>',' ',str(description)))
    for brand in brands:
        if re.search(r'\b(?:brand|merk|marca|hersteller)\s*:?\s*'+re.escape(brand)+r'(?!\w)',plain,re.I):return brand
        if re.match(r'^(?:(?:new|nieuw|refurbished|used)\s+)?'+re.escape(brand)+r'(?!\w)',title,re.I):return brand
    return ''
