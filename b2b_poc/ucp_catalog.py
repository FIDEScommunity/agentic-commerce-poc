"""Published UCP catalog shapes; business attributes use standard metadata."""
import copy,json,base64
from b2b_poc import ucp,ucp_profiles
from b2b_poc.protocol import digest
from jsonschema import Draft202012Validator,FormatChecker,ValidationError

SEARCH='dev.ucp.shopping.catalog.search';LOOKUP='dev.ucp.shopping.catalog.lookup';ORDER='dev.ucp.shopping.order'
def validate(name,definition,value):
    uri=ucp.BASE+'schemas/shopping/'+name+'.json'
    schema=ucp.DOCS[uri] if definition is None else {'$ref':uri+'#/$defs/'+definition}
    try:Draft202012Validator(schema,registry=ucp.REGISTRY,format_checker=FormatChecker()).validate(value)
    except ValidationError as exc:raise ValueError('Invalid UCP '+name+' '+str(definition)+' at '+'.'.join(map(str,exc.absolute_path))) from None

def metadata(cap):
    active=ucp_profiles.ACTIVE.get()
    return active.response(cap) if active else {'version':ucp.VERSION,'capabilities':{cap:[{'version':ucp.VERSION}]}}
def product(service,p):
    price={'amount':p['unit_price_minor'],'currency':p['currency']}
    description={'plain':p['description']};media=[{'type':'image','url':p['image_url'] if p['image_url'].startswith('http') else 'http://localhost:5180'+p['image_url']}]
    # UCP intentionally leaves business characteristics/inventory amounts in metadata.
    extras={k:copy.deepcopy(v) for k,v in p.items() if k not in {'item_id','name','category','description','unit_price_minor','currency','image_url','merchant_id','stock','image'}}
    extras['stock_quantity']=p['stock']
    variant={'id':p['item_id'],'sku':p['item_id'],'title':p['name'],'description':description,'price':price,'availability':{'available':p['stock']>0,'status':'in_stock' if p['stock'] else 'out_of_stock'},'metadata':extras,'media':media,'seller':{'name':service.info['name']}}
    value={'id':'product:'+p['item_id'],'title':p['name'],'description':description,'categories':[{'value':p['category'],'taxonomy':'merchant'}],'price_range':{'min':price,'max':price},'variants':[variant],'media':media,'url':'http://localhost:5180/shops/'+service.id.replace('_','-')+'/products/'+p['item_id']}
    ucp.validate('shopping/types/product',value);return value

def local_product(value,mid):
    v=value['variants'][0];meta=copy.deepcopy(v.get('metadata',{}))
    qty=meta.pop('stock_quantity',int(v.get('availability',{}).get('available',False)))
    image=v.get('media',value.get('media',[]))[0]['url']
    if image.startswith('http://localhost:5180/assets/products/'):image=image[len('http://localhost:5180'):]
    return {**meta,'item_id':v['id'],'name':v['title'],'description':v['description'].get('plain',''),'category':value.get('categories',[{'value':''}])[0]['value'],'unit_price_minor':v['price']['amount'],'currency':v['price']['currency'],'stock':qty,'merchant_id':mid,'image_url':image}

def install(mcp,service):
    def matching(catalog):
        filters=catalog.get('filters',{});price=filters.get('price',{})
        if set(filters)-{'price','categories'}:raise ValueError('Unsupported UCP catalog filter')
        if price and catalog.get('context',{}).get('currency','EUR')!='EUR':raise ValueError('Price filters require EUR; currency conversion is unavailable')
        values=[]
        for p in service.inventory(catalog.get('query',''))['products']:
            if filters.get('categories') and p['category'] not in filters['categories']:continue
            if price.get('min') is not None and p['unit_price_minor']<price['min']:continue
            if price.get('max') is not None and p['unit_price_minor']>price['max']:continue
            values.append(product(service,p))
        return values
    @mcp.tool()
    @ucp_profiles.operation(service.id,SEARCH)
    def search_catalog(meta:dict,catalog:dict)->dict:
        ucp.negotiate(meta);validate('catalog_search','search_request',catalog)
        values=matching(catalog);pagination=catalog.get('pagination',{});limit=min(pagination.get('limit',10),100);offset=0
        signature=digest({k:v for k,v in catalog.items() if k!='pagination'})
        if pagination.get('cursor'):
            try:
                cursor=json.loads(base64.urlsafe_b64decode(pagination['cursor']+'==='))
                if cursor['query']!=signature or cursor['merchant']!=service.id:raise ValueError()
                offset=cursor['offset']
                if type(offset) is not int or offset<0:raise ValueError()
            except Exception:raise ValueError('Invalid UCP catalog cursor') from None
        more=offset+limit<len(values);page={'has_next_page':more,'total_count':len(values)}
        if more:page['cursor']=base64.urlsafe_b64encode(json.dumps({'query':signature,'merchant':service.id,'offset':offset+limit}).encode()).decode().rstrip('=')
        response={'ucp':metadata(SEARCH),'products':values[offset:offset+limit],'pagination':page}
        validate('catalog_search','search_response',response);return response
    @mcp.tool()
    @ucp_profiles.operation(service.id,LOOKUP)
    def lookup_catalog(meta:dict,catalog:dict)->dict:
        ucp.negotiate(meta);validate('catalog_lookup','lookup_request',catalog)
        if len(catalog['ids'])>100:raise ValueError('request_too_large')
        values=[];found=set()
        for p in matching(catalog):
            v=p['variants'][0];ids=[i for i in catalog['ids'] if i in (p['id'],v['id'],v['sku'])]
            if ids:
                v['inputs']=[{'id':i,'match':'featured' if i==p['id'] else 'exact'} for i in dict.fromkeys(ids)];values.append(p);found.update(ids)
        response={'ucp':metadata(LOOKUP),'products':values}
        missing=[{'type':'info','code':'not_found','content':i} for i in dict.fromkeys(catalog['ids']) if i not in found]
        if missing:response['messages']=missing
        validate('catalog_lookup','lookup_response',response);return response
    @mcp.tool()
    @ucp_profiles.operation(service.id,LOOKUP)
    def get_product(meta:dict,catalog:dict)->dict:
        ucp.negotiate(meta);validate('catalog_lookup','get_product_request',catalog)
        values=[p for p in matching(catalog) if catalog['id'] in (p['id'],p['variants'][0]['id'])]
        if not values:
            response={'ucp':{**metadata(LOOKUP),'status':'error'},'messages':[{'type':'error','code':'not_found','content':'Product not found','severity':'unrecoverable'}]}
            ucp.validate('shopping/types/error_response',response);return response
        # A concrete variant ID takes precedence over requested selections.
        # Fixed demo products have no option axes, so effective selection is empty.
        value=values[0];value['selected']=[]
        response={'ucp':metadata(LOOKUP),'product':value}
        validate('catalog_lookup','get_product_response',response);return response
