"""Live, cross-merchant discovery. Never issues mandates or creates orders."""
import re
from urllib.parse import urlparse
from b2b_poc import truewerk

ENDPOINT='https://catalog.shopify.com/api/ucp/mcp'
MODES={'specific','free','product'}

def safe_link(value):
    try:
        p=urlparse(value or '')
        return value if p.scheme=='https' and p.hostname and not p.username and not p.password else None
    except ValueError:return None

def domains(value):
    result=[]
    for part in re.split(r'[,;\s]+',value.strip()):
        if not part:continue
        host=urlparse(part if '://' in part else 'https://'+part).hostname or ''
        host=host.lower().removeprefix('www.')
        if not re.fullmatch(r'[a-z0-9-]+(?:\.[a-z0-9-]+)+',host):raise ValueError('Gebruik winkeldomeinen zoals nike.com, zalando.nl')
        result.append(host)
    return list(dict.fromkeys(result))

def open_search(session_id,text=None):
    from b2b_poc import agent
    s=agent.read(session_id)
    if s['status'] not in ('draft','stopped') or s.get('wallet_request_id'):raise ValueError('Start een nieuw gesprek voor deze zoekopdracht')
    if text:s['history'].append({'role':'user','text':text})
    size=re.search(r'\b(?:maat|size)\s*(\d+(?:[.,]\d+)?)',text or '',re.I)
    budget=re.search(r'(?:€\s*|maximaal\s*|maximum\s*)(\d+(?:[.,]\d{1,2})?)',text or '',re.I)
    data={'mode':'','query':'running shoes' if re.search(r'hardloopschoen|running shoe',text or '',re.I) else (text or '')[:180],
          'size':size.group(1) if size else '', 'budget':budget.group(1).replace(',','.') if budget else '', 'shops':''}
    s['discovery_request']=data
    agent.add_message(s,'Wil je bij specifieke winkels zoeken, of laat je de winkelkeuze vrij? Je kunt een product omschrijven of meteen een merk en model noemen.',
        'Would you like to search specific stores, or leave the store open? Describe a product or name a brand and model.','global_search',data)
    agent.save(s);return agent.public(s)

async def search(session_id,mode,query,size='',budget=None,shops='',brand='',reference_only=False):
    from b2b_poc import agent
    if mode not in MODES:raise ValueError('Kies eerst hoe je wilt zoeken')
    query=query.strip();size=size.strip();brand=brand.strip()
    if len(brand)>80:raise ValueError('Gebruik een merknaam van maximaal 80 tekens')
    if not query or len(query)>180 or len(size)>30:raise ValueError('Vul een korte productomschrijving of modelnaam in')
    if budget is not None and (not 0<budget<=1000000):raise ValueError('Vul een geldig budget in')
    allowed=domains(shops) if mode=='specific' else []
    if mode=='specific' and not allowed:raise ValueError('Vul de toegestane winkeldomeinen in')
    s=agent.read(session_id)
    if s['status'] not in ('draft','stopped') or s.get('wallet_request_id'):raise ValueError('Start een nieuw gesprek voor deze zoekopdracht')
    request={'mode':mode,'query':query,'size':size,'budget':budget,'shops':', '.join(allowed),'brand':brand}
    if reference_only:request['reference_only']=True
    # Persist only the explicit search request; catalog responses remain transient.
    s['discovery_request']=request
    agent.add_message(s,('Dit zijn vier brongecontroleerde voorbeelden van bestaande producten. Bekijk eerst de details en kies de exacte uitvoering. Actuele winkelprijzen en levering worden hier niet geclaimd.' if reference_only else 'Ik zoek live naar producten. Resultaten zijn kandidaten: de exacte uitvoering, totaalprijs en levering moeten nog worden gecontroleerd.'),
        ('These are four source-reviewed examples of real products. Inspect the details and choose an exact configuration. No current store prices or delivery are claimed.' if reference_only else 'Searching live products. Results are candidates: exact configuration, total price and delivery still need checking.'),'global_results',request)
    agent.save(s)
    return await hydrate(agent.public(s))

async def hydrate(result):
    import copy
    result=copy.deepcopy(result)
    latest=next((m for m in reversed(result['history']) if m.get('kind')=='global_results'),None)
    if not latest:return result
    data=latest['data'];request={k:v for k,v in data.items() if k not in ('live','error')}
    from b2b_poc import reference_products
    references=reference_products.search(data['query'],data.get('brand','')) if data['mode']!='specific' else []
    if data.get('reference_only'):
        data['live']={'products':references,'coverage':'Brongecontroleerde productvoorbeelden','request':request,'identity_required':False,'identity_stage':'confirmation'}
        return result
    payload={'query':(data.get('brand','')+' '+data['query']).strip()+(f" size EU {data['size']}" if data.get('size') else ''),
        'context':{'address_country':'NL','currency':'EUR','language':'nl'},'pagination':{'limit':6}}
    if data.get('budget'):payload['filters']={'price':{'max':round(data['budget']*100)}}
    try:
        raw=await truewerk.catalog_call('search_catalog',payload,endpoint=ENDPOINT)
        products=[];allowed=domains(data.get('shops','')) if data['mode']=='specific' else []
        for p in raw.get('products',[]):
            offers=[]
            for v in p.get('variants',[]):
                seller=v.get('seller',{});url=safe_link(v.get('url'));host=(urlparse(url).hostname or '').removeprefix('www.') if url else ''
                if allowed and not any(host==d or host.endswith('.'+d) for d in allowed):continue
                offers.append({'seller':seller.get('name') or host,'url':url,'price':v.get('price'),
                    'options':v.get('options',[]),'available':v.get('availability',{}).get('available')})
            if allowed and not offers:continue
            description=p.get('description',{})
            products.append({'id':p.get('id'),'name':p.get('title','Product'),
                'description':truewerk.description_text(description.get('plain') or description.get('html','')),
                'image':next((truewerk.safe_url(m.get('url'),True) for m in p.get('media',[]) if m.get('type')=='image' and truewerk.safe_url(m.get('url'),True)),None),
                'options':p.get('options',[]),'offers':offers})
        data['live']={'products':references+products,'coverage':'Productvoorbeelden + Shopify Global Catalog','request':request,
            'identity_required':False,'identity_stage':'confirmation'}
    except Exception:
        if references:data['live']={'products':references,'coverage':'Brongecontroleerde productvoorbeelden','request':request,'live_catalog_unavailable':True}
        else:data['error']=True
    return result

async def handle(session_id,text):
    from b2b_poc import agent
    s=agent.read(session_id)
    if re.search(r'(?:toon|bekijk|show).*productvoorbeelden|voorbeelden.*(?:gtin|artikelnummer)',text,re.I):
        return await search(session_id,'free','productvoorbeelden',reference_only=True)
    last=next((m for m in reversed(s['history']) if m['role']=='assistant'),{})
    if last.get('kind')=='global_search':
        normalized=text.casefold().strip().rstrip('.!')
        modes={'1':'specific','specifieke winkels':'specific','2':'free','vrije winkelkeuze':'free','3':'free','specifiek product':'free'}
        if normalized in modes:
            mode=modes[normalized];data=dict(last['data']);data['mode']=mode
            s['discovery_request']=data;s['history'].append({'role':'user','text':text})
            agent.add_message(s,'Vul nu het product en je voorwaarden in. Je kunt daarna live zoeken.','Enter the product and your requirements, then search live.','global_search',data)
            agent.save(s);return agent.public(s)
    # The existing furniture demo retains its guided ordering flow. Live discovery
    # accepts arbitrary product descriptions and requires no category menu.
    fresh=not any(m.get('role')=='user' for m in s.get('history',[]))
    clothing=bool(re.search(r'\b(kleding|werkkleding|jas|jassen|broek|werkbroek|werkbroeken|shirt|shirts|polo|schoenen)\b',text,re.I))
    supported_brand=fresh and bool(re.search(r'\b(apple|lenovo|macbook|thinkpad|vidaxl)\b',text,re.I))
    generic=fresh and bool(re.search(r'\b(koop|kopen|zoek|zoeken|bestellen|purchase|buy|looking for)\b',text,re.I)) and not re.search(r'stoel|tafel|bureau|chair|desk|table',text,re.I)
    if s['status'] in ('draft','stopped') and not s.get('wallet_request_id') and (re.search(r'hardloopschoen|running shoe|zoek vrij|winkeloverstijgend',text,re.I) or (fresh and clothing) or generic or supported_brand):
        return open_search(session_id,text)
    return None


def product_images(media):
    return list(dict.fromkeys(url for m in media if m.get('type')=='image'
        for url in [truewerk.safe_url(m.get('url'),True)] if url))[:8]

def article_identifiers(value):
    from b2b_poc.product_identity import identifiers
    return identifiers(value)

def normalize_detail(product):
    """Keep catalog defaults separate from explicit user selections."""
    description=product.get('description',{})
    return {'id':product['id'],'name':product.get('title','Product'),
        'description':truewerk.description_text(description.get('plain') or description.get('html','')),
        'image':next((truewerk.safe_url(m.get('url'),True) for m in product.get('media',[]) if m.get('type')=='image' and truewerk.safe_url(m.get('url'),True)),None),
        'images':product_images(product.get('media',[])),
        'identifiers':article_identifiers(product),
        'specifications':[truewerk.description_text(v) for v in product.get('metadata',{}).get('tech_specs',[]) if isinstance(v,str)][:16],
        'options':product.get('options',[]),
        'variants':[{'id':v.get('id'),'name':v.get('title',''),'brand':v.get('brand',''),'identity_sources':[],'sku':v.get('sku'),'barcode':v.get('barcode'),'identifiers':article_identifiers(v),'images':product_images(v.get('media',[])),
            'options':v.get('options',[]),'available':v.get('availability',{}).get('available'),
            'seller':v.get('seller',{}),'url':safe_link(v.get('url'))} for v in product.get('variants',[])]}

async def product_details(product_id,selected=None):
    if product_id.startswith('reference:'):
        from b2b_poc.reference_products import detail
        return detail(product_id)
    if not re.fullmatch(r'gid://shopify/(?:p/[A-Za-z0-9]+|Product/\d+)',product_id):raise ValueError('Ongeldig productnummer')
    payload={'id':product_id,'context':{'address_country':'NL','currency':'EUR','language':'nl'}}
    if selected:payload['selected']=selected
    raw=await truewerk.catalog_call('get_product',payload,endpoint=ENDPOINT)
    product=raw.get('product')
    if not product or not product.get('id'):raise ValueError('Het gekozen product is niet beschikbaar')
    normalized=normalize_detail(product)
    normalized['canonical_id']=normalized['id'];normalized['id']=product_id
    matches=matching_variants(normalized,selected or [])
    # Global Catalog can omit SKU. Retrieve only the matching reference variant
    # from its Shopify storefront, without selecting that merchant for purchase.
    candidates=matches or (normalized['variants'] if not normalized['options'] and len(normalized['variants'])==1 else [])
    if len(candidates)==1:
        variant=candidates[0];domain=variant.get('seller',{}).get('domain','')
        if re.fullmatch(r'[a-z0-9][a-z0-9-]*\.myshopify\.com',domain) and re.fullmatch(r'gid://shopify/ProductVariant/\d+',variant['id']):
            try:
                source=await truewerk.catalog_call('get_product',{'id':variant['id']},endpoint=f'https://{domain}/api/ucp/mcp')
                ref=next((v for v in source.get('product',{}).get('variants',[]) if v.get('id')==variant['id']),{})
                variant['sku']=ref.get('sku');variant['barcode']=ref.get('barcode')
                variant['identifiers'].update(article_identifiers(ref))
                variant['images']=product_images(ref.get('media',[])) or variant['images']
                from b2b_poc import product_identity
                source_url=f'https://{domain}/api/ucp/mcp'
                brand=ref.get('brand') or source.get('product',{}).get('brand') or ''
                variant['brand']=(brand.get('name','') if isinstance(brand,dict) else str(brand)) or product_identity.source_brand(source.get('product',{}))
                if article_identifiers(ref):variant['identity_sources'].append({'url':source_url,'method':'storefront_variant','label':'Productgegevens van de exacte winkelvariant'})
                source_product=source.get('product',{})
                single_edition=all(o.get('name')=='Title' and all(v.get('label')=='Default Title' for v in o.get('values',[])) for o in source_product.get('options',[]))
                description=source_product.get('description',{})
                description_text=truewerk.description_text(description.get('html') or description.get('plain',''),max_length=12000)
                labelled,conflict=product_identity.labelled_identifiers(description_text,allow_variant_identifiers=single_edition)
                if conflict:variant['identity_conflict']=True
                if labelled:
                    if any(k in variant['identifiers'] and variant['identifiers'][k]!=v for k,v in labelled.items()):variant['identity_conflict']=True
                    else:
                        variant['identifiers'].update(labelled)
                        variant['identity_sources'].append({'url':source_product.get('url') or source_url,'method':'labelled_product_identifiers','label':'Expliciet gelabeld productnummer in de bronbeschrijving'})
                reference=product_identity.manufacturer_reference(ref.get('sku'),normalized['name']+' '+ref.get('title',''))
                if reference:
                    variant['identifiers']['mpn']=ref['sku'];variant['brand']=reference['brand']
                    variant['identity_sources'].append({'url':reference['source'],'method':'manufacturer_reference','label':'Geverifieerde fabrikantreferentie'})
                if not variant['identifiers'].get('gtin'):
                    ajax_ids,ajax_url,lookup_status=await product_identity.ajax_variant(source.get('product',{}).get('url',''),variant['id'])
                    variant['identity_lookup_status']=lookup_status
                    if ajax_ids:
                        # Conflicts are not silently replaced by a secondary source.
                        if any(k in variant['identifiers'] and variant['identifiers'][k]!=v for k,v in ajax_ids.items()):
                            variant['identity_conflict']=True
                        else:
                            variant['identifiers'].update(ajax_ids)
                            variant['identity_sources'].append({'url':ajax_url,'method':'shopify_product_variant','label':'Barcodegegevens van de exacte productvariant'})
                if not variant['identifiers'] and variant.get('identity_lookup_status')!='rate_limited':
                    path=urlparse(source.get('product',{}).get('url','')).path
                    if path.startswith('/products/'):
                        page_url=source['product']['url'].split('?')[0]+f"?variant={variant['id'].rsplit('/',1)[-1]}"
                        single_edition=all(o.get('name')=='Title' and all(v.get('label')=='Default Title' for v in o.get('values',[])) for o in source.get('product',{}).get('options',[]))
                        page_ids,page_brand=await product_identity.page_identifiers(page_url,variant['id'],ref.get('sku'),allow_product_level=single_edition)
                        if page_ids:
                            variant['identifiers'].update(page_ids);variant['brand']=page_brand or variant['brand']
                            variant['identity_sources'].append({'url':page_url,'method':'structured_variant','label':'Gestructureerde gegevens gekoppeld aan deze variant'})
            except Exception:pass
    from b2b_poc import product_identity
    for v in normalized['variants']:v['identity']=product_identity.state(v)
    return normalized

def matching_variants(product,selected):
    state=truewerk.selection_state(product,selected)
    # Without option metadata we cannot establish that color/size are specified.
    if not product['options']:
        return [v for v in product['variants'] if v.get('identity',{}).get('status')=='identified'] if len(product['variants'])==1 else []
    if state['missing']:return []
    chosen={o['name']:o['label'] for o in selected}
    return [v for v in product['variants'] if v.get('id') and
        all(any(x['name']==name and x['label']==label for x in v['options']) for name,label in chosen.items())]

async def configure(session_id,revision,product_id,selected,variant_id=None,quantity=1,confirm=False):
    from b2b_poc import agent
    s=agent.read(session_id)
    if s['revision']!=revision or s['status'] not in ('draft','stopped') or s.get('wallet_request_id'):raise ValueError('De aanvraag is gewijzigd; gebruik de actuele productkeuze')
    request=s.get('discovery_request',{})
    if request.get('mode') not in ('free','product'):raise ValueError('Kies eerst vrije winkelkeuze')
    if not isinstance(quantity,int) or isinstance(quantity,bool) or not 1<=quantity<=1000:raise ValueError('Kies een geldig aantal')
    base=await product_details(product_id)
    truewerk.selection_state(base,selected)  # Validate before forwarding user values.
    product=await product_details(product_id,selected) if selected else base
    matches=matching_variants(product,selected)
    if variant_id and variant_id not in {v['id'] for v in matches}:raise ValueError('Deze variant hoort niet bij de gekozen uitvoering')
    variant=next((v for v in matches if v['id']==variant_id),None)
    if confirm:
        if not variant or variant.get('available') is not True:raise ValueError('Kies alle opties en een beschikbare variant voordat je bevestigt')
    from b2b_poc import product_identity
    identity=product_identity.state(variant) if variant else {'status':'incomplete'}
    if confirm and identity['status']!='identified':raise ValueError('Identificatie nog niet compleet; een onderbouwd artikelnummer ontbreekt')
    # Selection, not price or externally supplied descriptions, is durable.
    s['revision']+=1
    data={'product_id':product_id,'selected':selected,'quantity':quantity,'variant_id':variant_id,
        'confirmed':confirm,'revision':s['revision'],'requested_size':request.get('size',''),'identity':identity}
    s['discovery_selection']=data
    if s['history'][-1].get('kind')=='global_configuration' and not s['history'][-1]['data'].get('confirmed'):
        s['history'].pop()
    agent.add_message(s,
        'Je exacte productkeuze is vastgelegd. De winkelkeuze blijft vrij. Er is nog geen bestelling of mandaat.' if confirm else 'Kies de exacte uitvoering van dit model. Elke kleur, maat en andere optie moet expliciet gekozen worden.',
        'Your exact product choice is saved. The store remains open. No order or mandate exists.' if confirm else 'Choose the exact configuration. Explicitly select each color, size and other option.',
        'global_configuration',data)
    agent.save(s)
    result=agent.public(s)
    import copy
    result=copy.deepcopy(result)
    result['history'][-1]['data']['live']=product
    return result

async def hydrate_configuration(result):
    import copy
    result=copy.deepcopy(result)
    message=result['history'][-1];data=message['data']
    try:
        product=await product_details(data['product_id'],data.get('selected'))
        matching_variants(product,data.get('selected',[]))
        data['live']=product
    except Exception:data['error']=True
    return result


async def identified_candidate(product_id,allowed=None):
    """Probe reference configurations, never record defaults as user choices."""
    def eligible(product):
        for variant in product['variants']:
            host=(urlparse(variant.get('url') or '').hostname or '').removeprefix('www.')
            if allowed and not any(host==d or host.endswith('.'+d) for d in allowed):continue
            if variant.get('identity',{}).get('status')=='identified':
                return {'identity':variant['identity'],'selected':variant.get('options',[])}
        return None
    base=await product_details(product_id)
    found=eligible(base)
    if found:return found
    names={o['name'] for o in base.get('options',[])}
    attempted=set()
    for variant in base['variants'][:2]:
        selected=[o for o in variant.get('options',[]) if o.get('name') in names]
        key=tuple(sorted((o['name'],o['label']) for o in selected))
        if not selected or {o['name'] for o in selected}!=names or key in attempted:continue
        attempted.add(key)
        product=await product_details(product_id,selected)
        found=eligible(product)
        if found:return found
    return None


async def reference_to_brief(session_id,revision,product_id):
    from b2b_poc import agent,reference_products
    from b2b_poc.models import Requirement,ProductIdentity,Scope,requirements,specification_matches
    s=agent.read(session_id);chosen=s.get('discovery_selection',{})
    if s['status']!='draft' or s.get('wallet_request_id') or s['revision']!=revision:raise ValueError('De aanvraag is gewijzigd; gebruik de actuele productkeuze')
    if not chosen.get('confirmed') or chosen.get('product_id')!=product_id:raise ValueError('Bevestig eerst de exacte productuitvoering')
    record=reference_products.get(product_id)
    req=Requirement(id='ref_'+record['id'],category=record['category'],name=record['name'],qty=chosen['quantity'],
        specifications=record['specifications'],acceptable_item_ids=['REF-'+record['id']],
        product_identity=ProductIdentity.model_validate(reference_products.identity(record)))
    reqs=[r for r in requirements(Scope.model_validate(s['scope'])) if r.id!=req.id]+[req]
    patch={'requirements':[r.model_dump() for r in reqs],'desks':0,'chairs':0}
    budget=s.get('discovery_request',{}).get('budget')
    if budget and not s['scope'].get('budget_minor'):patch['budget_minor']=round(budget*100)
    agent.update_scope(session_id,patch);s=agent.read(session_id)
    prices=[]
    for catalog in await agent.catalogs():
        total=0
        for line in reqs:
            matches=[p for p in catalog.get('products',[]) if specification_matches(p,line)]
            if not matches:break
            total+=min(p['unit_price_minor'] for p in matches)*line.qty
        else:prices.append(total)
    agent.add_message(s,
        'Het echte product en de exacte uitvoering staan nu in je aankoopopdracht. Voor het vervolg gebruiken Dutch Office Store en Tulip Office Store gesimuleerde aanbiedingen. De getoonde prijzen en levering zijn demo-data, geen actuele aanbiedingen van de fabrikant. Kies nu je maximale totaalbudget; daarna kies je apart de toegestane demo-winkels en levering.',
        'The real product and exact configuration are in your purchase brief. Dutch Office Store and Tulip Office Store supply simulated offers for the next steps. Prices and delivery are demo data, not current manufacturer offers. Set the total budget, then choose allowed demo stores and delivery.',
        'purchase_preferences',{'revision':s['revision'],'stage':'budget','price_range':[min(prices),max(prices)] if prices else None,'offer_simulation':True})
    agent.save(s);return agent.public(s)
