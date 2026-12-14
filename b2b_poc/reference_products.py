"""Source-reviewed product identities, with separately labelled local demo offers.

No GS1 resolver, DPP, certification engine, live pricing or external purchase.
"""
import copy,json,re
from pathlib import Path
from b2b_poc.product_identity import identifiers
FILE=Path(__file__).parent/'catalogs/reference_products.json'

def records():
    data=json.loads(FILE.read_text())
    for p in data:
        if identifiers(p['identifiers'])!=p['identifiers']:raise ValueError('Invalid reference product identifier')
    return data

def get(product_id):
    slug=product_id.removeprefix('reference:')
    result=next((p for p in records() if p['id']==slug),None)
    if result is None:raise ValueError('Unknown reference product')
    return result

def identity(record):
    return {'brand':record['brand'],'identifiers':record['identifiers'],
        'configuration':record['configuration'],'sources':record['sources'],'reference_id':record['id']}

def detail(product_id):
    r=get(product_id);pid='reference:'+r['id']
    options=[{'name':k,'values':[{'label':v,'exists':True,'available':True}]} for k,v in r['configuration'].items()]
    proof={'status':'identified','identifiers':r['identifiers'],'brand':r['brand'],
        'sources':[{**s,'method':'reviewed_reference'} for s in r['sources']],'reason':None}
    return {'id':pid,'name':r['name'],'description':r['description'],'image':r['images'][0],
        'images':r['images'],'image_note':r.get('image_note',''),'options':options,'reference_example':True,
        'specifications':[f'{k}: {v}' for k,v in r['configuration'].items()], 'specifications_verified':True,
        'variants':[{'id':pid+':exact','options':[{'name':k,'label':v} for k,v in r['configuration'].items()],
            'available':True,'availability_kind':'reference_only','brand':r['brand'],'identifiers':r['identifiers'],
            'identity_sources':proof['sources'],'identity':proof,'images':r['images'],'seller':{},'url':r['sources'][0]['url']}],
        'identity':proof,'identified_options':[{'name':k,'label':v} for k,v in r['configuration'].items()], 'offers':[]}

def search(query='',brand=''):
    words=set(re.findall(r'[\w]+',(query+' '+brand).casefold()))
    stop={'ik','wil','een','de','het','en','of','zoek','zoeken','kopen','koop','voor','van','met','graag','i','want','a','to','buy','the','find','producten','products','productvoorbeelden','voorbeelden','voorbeeld'}
    words-=stop
    results=[]
    mentioned_brands={r['brand'].casefold() for r in records() if r['brand'].casefold() in words}
    for r in records():
        if mentioned_brands and r['brand'].casefold() not in mentioned_brands:continue
        hay=set(re.findall(r'[\w]+',' '.join([r['name'],r['brand'],*r['search_terms'],*r['identifiers'].values()]).casefold()))
        if brand and brand.casefold()!=r['brand'].casefold():continue
        if words and not words&hay:continue
        results.append(detail('reference:'+r['id']))
    return results

def merchant_offers(merchant_id):
    result=[]
    for r in records():
        result.append({'item_id':'REF-'+r['id'],'name':r['name'],'category':r['category'],
            'description':r['description'],'search_terms':r['search_terms'],
            'unit_price_minor':r['demo_prices_minor'][merchant_id],'stock':10,
            'specifications':r['specifications'],'image':{'path':'reference-placeholder'},
            'external_image_url':r['images'][0],'product_identity':identity(r),'offer_simulation':True,
            'offer_notice':'Gesimuleerde aanbieding bij een fictieve merchant; geen actuele fabrikant- of winkelprijs.'})
    return copy.deepcopy(result)
