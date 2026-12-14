"""Explicit controls for local mock shops; never touches TRUEWERK."""
import time
from b2b_poc.merchant import MERCHANT_IDS, MerchantService, db


def catalog():
    return [{'merchant_id':mid,'name':MerchantService(mid).info['name'],'products':MerchantService(mid).inventory()['products']} for mid in MERCHANT_IDS]


def set_price(merchant_id,item_id,price_minor,stock=None):
    if merchant_id not in MERCHANT_IDS:raise ValueError('Only local demo shops can be changed')
    if type(price_minor) is not int or not 0<price_minor<=100000000:raise ValueError('Invalid EUR-cent price')
    if stock is not None and (type(stock) is not int or not 0<=stock<=10000):raise ValueError('Invalid stock')
    merchant=MerchantService(merchant_id)
    before=merchant.product(item_id)
    with db() as connection:
        connection.execute('CREATE TABLE IF NOT EXISTS demo_price_events (at INTEGER, merchant TEXT, sku TEXT, previous_price INTEGER, new_price INTEGER)')
        connection.execute('INSERT INTO demo_price_events VALUES (?,?,?,?,?)',(int(time.time()),merchant_id,item_id,before['unit_price_minor'],price_minor))
        connection.execute('UPDATE stock SET price=?, qty=? WHERE merchant=? AND sku=?',(price_minor,before['stock'] if stock is None else stock,merchant_id,item_id))
    return merchant.product(item_id)

if __name__=='__main__':
    import argparse,json
    from decimal import Decimal
    parser=argparse.ArgumentParser(description='Simulate a local merchant price drop, EUR incl VAT/delivery')
    parser.add_argument('--merchant',choices=MERCHANT_IDS,required=True)
    parser.add_argument('--sku',required=True)
    parser.add_argument('--price-eur',required=True)
    parser.add_argument('--stock',type=int)
    args=parser.parse_args()
    value=Decimal(args.price_eur)*100
    if value!=value.to_integral_value():raise SystemExit('Use at most two decimal places')
    result=set_price(args.merchant,args.sku,int(value),args.stock)
    print(json.dumps({'merchant':args.merchant,'item_id':args.sku,'price_minor':result['unit_price_minor'],'stock':result['stock']}))


def scenarios(session):
    """Preview seven single-product changes; never changes mandate scope."""
    from b2b_poc.models import Scope, Selection, requirements, selection_items
    from b2b_poc.protocol import digest
    import json
    stores=catalog();products={(s['merchant_id'],p['item_id']):{**p,'merchant_name':s['name']} for s in stores for p in s['products']}
    scope=Scope.model_validate(session['scope']);reqs=requirements(scope)
    picks=session.get('selections',[])
    approved=[]
    for pick in picks:
        mapping=selection_items(Selection(**pick))
        for req in reqs:
            if (pick['merchant_id'],mapping.get(req.id)) in products:
                approved.append((pick['merchant_id'],mapping[req.id],req.qty))
    def choose(category,mid=None):
        matches=[(m,sku,qty) for m,sku,qty in approved if products[m,sku]['category']==category and (not mid or mid==m)]
        if matches:return matches[0]
        fallback={'desks':'DSK-R160-WH','chairs':'CHR-F200-BK'}[category]
        m=mid or 'dutch_office_store'
        return m,fallback,1
    first=choose('desks');second=choose('desks','tulip_office_store');chair=choose('chairs')
    # Prefer an approved order line even for chair-only / exclusive-Tulip sessions.
    primary=approved[0] if approved else first
    unused=next(((*key,1) for key,p in products.items() if key not in {(m,sku) for m,sku,_ in approved} and p['category']=='desks' and key!=primary[:2]),first)
    configs=[('desk_drop',first,20,'Bureau: 20% goedkoper','Desk: 20% cheaper'),
             ('other_shop',second,30,'Bureau bij Tulip: 30% goedkoper','Tulip desk: 30% cheaper'),
             ('chair_drop',chair,20,'Stoel: 20% goedkoper','Chair: 20% cheaper'),
             ('small_drop',primary,5,'Kleine prijsdaling: 5%','Small price drop: 5%'),
             ('other_model',unused,25,'Ander model: 25% goedkoper','Another model: 25% cheaper'),
             ('out_of_stock',primary,None,'Artikel niet meer op voorraad','Article out of stock'),
             ('back_in_stock',primary,None,'Voorraad aanvullen','Replenish stock')]
    result=[]
    for sid,(mid,sku,qty),percent,nl,en in configs:
        p=products[mid,sku];price=p['unit_price_minor'];stock=p['stock']
        after_price=max(1,price*(100-percent)//100) if percent else price
        after_stock=0 if sid=='out_of_stock' else max(stock+5,qty) if sid=='back_in_stock' else stock
        in_scope=(mid,sku) in {(m,s) for m,s,_ in approved}
        effect_nl='De agent beoordeelt opnieuw de totale bestelling, prijsgrens, voorraad en overige afspraken. Dit scenario geeft geen toestemming.'
        effect_en='The agent rechecks the complete order, price trigger, stock and other conditions. This scenario does not grant approval.'
        if not in_scope:
            effect_nl='Dit artikel is niet opgenomen in de huidige goedgekeurde combinaties. De agent mag daardoor niet op dit model overstappen.'
            effect_en='This article is outside the currently approved combinations. The agent may not substitute this model.'
        elif sid=='out_of_stock':
            effect_nl='Deze winkel kan dit artikel niet leveren. De agent zoekt een andere toegestane combinatie of wacht.'
            effect_en='This store cannot supply this article. The agent checks other approved combinations or waits.'
        result.append({'id':sid,'title':{'nl':nl,'en':en},'merchant_id':mid,'merchant_name':p['merchant_name'],'item_id':sku,'name':p['name'],'category':p['category'],
            'before_price':price,'after_price':after_price,'before_stock':stock,'after_stock':after_stock,'change':'price' if percent else 'stock','in_scope':in_scope,'effect':{'nl':effect_nl,'en':effect_en}})
    for s in result:s['version']=digest(json.dumps(s,sort_keys=True))
    return result


def apply_scenario(session,scenario_id,version):
    scenario=next((s for s in scenarios(session) if s['id']==scenario_id),None)
    if scenario is None:raise ValueError('Unknown demo scenario')
    if scenario['version']!=version:raise ValueError('Demo scenario changed; reload the scenarios before applying')
    result=set_price(scenario['merchant_id'],scenario['item_id'],scenario['after_price'],scenario['after_stock'] if scenario['change']=='stock' else None)
    return {'scenario':scenario,'product':result}
