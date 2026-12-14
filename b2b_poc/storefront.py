"""Guest webshop checkout with test PSPs, isolated from AP2 mandates.

Prices and stock come from the same merchant inventory. A redirect never proves
payment: only the configured adapter's authenticated, amount-bound response does.
"""
import hashlib,json,os,secrets,threading,time,uuid
from datetime import timedelta
from b2b_poc import payment_psp
from b2b_poc.merchant import db,MerchantService
from b2b_poc.protocol import digest,today

SLUGS={'dutch-office-store':'dutch_office_store','tulip-office-store':'tulip_office_store'}
_LOCKS={};_LOCK_GUARD=threading.Lock()
TERMINAL={'failed','canceled','expired'}

def init():
    with db() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS storefront_quotes(id TEXT PRIMARY KEY, merchant TEXT, owner TEXT, data TEXT);
        CREATE TABLE IF NOT EXISTS storefront_orders(id TEXT PRIMARY KEY, merchant TEXT, owner TEXT, attempt TEXT, data TEXT, UNIQUE(merchant,owner,attempt));''')

def owner(token):return hashlib.sha256(token.encode()).hexdigest()
def lock(id):
    with _LOCK_GUARD:return _LOCKS.setdefault(id,threading.Lock())
def service(slug):
    if slug not in SLUGS:raise ValueError('Unknown shop')
    return MerchantService(SLUGS[slug])
def provider(mid):
    p=payment_psp.adapter(mid)
    if p is None:raise ValueError('Deze winkel heeft nog geen test-betaalprovider ingesteld / Test payment provider unavailable')
    return p

def quote(slug,who,lines):
    init();s=service(slug);psp=provider(s.id);quantities={}
    if not lines or len(lines)>40:raise ValueError('Winkelmand is leeg of te groot / Invalid cart')
    for line in lines:
        sku=line['item_id'];qty=line['qty']
        if not isinstance(sku,str) or type(qty) is not int or not 1<=qty<=50:raise ValueError('Invalid article or quantity')
        quantities[sku]=quantities.get(sku,0)+qty
        if quantities[sku]>50:raise ValueError('Too many articles')
    with db() as c:
        products=[s.product(sku,c) for sku in sorted(quantities)]
        for p in products:
            if p['stock']<quantities[p['item_id']]:raise ValueError('Onvoldoende voorraad / Insufficient stock: '+p['item_id'])
    items=[{'item_id':p['item_id'],'name':p['name'],'image_url':p['image_url'],'qty':quantities[p['item_id']],'unit_price_minor':p['unit_price_minor']} for p in products]
    fee=s.catalog.get('delivery_fee_minor',0)
    q={'id':str(uuid.uuid4()),'lines':items,'subtotal_minor':sum(p['qty']*p['unit_price_minor'] for p in items),'delivery_fee_minor':fee,
        'provider':'stripe' if psp is payment_psp.stripe_test else 'mollie','currency':'EUR','prices_include_vat':True,'expires_at':int(time.time())+300,'delivery_days':s.catalog['delivery_days']}
    q['total_minor']=q['subtotal_minor']+fee
    with db() as c:c.execute('INSERT INTO storefront_quotes VALUES (?,?,?,?)',(q['id'],s.id,who,json.dumps(q)))
    return q

def read(id,mid,who=None):
    with db() as c:
        row=c.execute('SELECT owner,data FROM storefront_orders WHERE id=? AND merchant=?',(id,mid)).fetchone()
    if row is None or (who is not None and not secrets.compare_digest(row['owner'],who)):raise ValueError('Bestelling niet gevonden / Order not found')
    return json.loads(row['data'])
def save(c,o):c.execute('UPDATE storefront_orders SET data=? WHERE id=?',(json.dumps(o),o['id']))
def public(o):
    status=o['status'];fulfillment='not_started'
    if status=='paid':
        elapsed=time.time()-o['paid_at'];ship=max(1,int(os.environ.get('DELTA_DEMO_SHIP_SECONDS','10')));deliver=max(ship+1,int(os.environ.get('DELTA_DEMO_DELIVER_SECONDS','30')))
        fulfillment='delivered' if elapsed>=deliver else 'shipped' if elapsed>=ship else 'confirmed'
    return {k:o[k] for k in ('id','shop','merchant_name','provider','status','lines','subtotal_minor','delivery_fee_minor','total_minor','currency','customer','created_at','delivery_by','paid_at') if k in o}|{
        'payment_status':o.get('payment',{}).get('status','not_created'),'payment_mode':'test','fulfillment':fulfillment,'delivery_simulated':True,
        'checkout_path':f"/api/shops/{o['shop']}/orders/{o['id']}/pay" if status=='payment_pending' and o.get('payment',{}).get('checkout_url') else None,
        'can_retry':status in ('payment_error','creating'),'message':o.get('message'),'source':'webshop'}

def create(slug,who,quote_id,attempt,customer,origin):
    init();s=service(slug)
    if origin not in ('http://localhost:5180','http://127.0.0.1:5180'):raise ValueError('Invalid return origin')
    fingerprint=digest({'quote_id':quote_id,'customer':customer})
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT data FROM storefront_orders WHERE merchant=? AND owner=? AND attempt=?',(s.id,who,attempt)).fetchone()
        if old:
            o=json.loads(old['data'])
            if o['fingerprint']!=fingerprint:raise ValueError('Checkout attempt changed')
        else:
            from b2b_poc.ucp import delivers_to
            if not delivers_to(s.id,{'address_country':customer.get('country','NL'),'street_address':customer.get('address','')}):
                raise ValueError('Deze winkel bezorgt niet op dit adres / This store does not deliver to this address (address_undeliverable).')
            row=c.execute('SELECT data FROM storefront_quotes WHERE id=? AND merchant=? AND owner=?',(quote_id,s.id,who)).fetchone()
            if row is None:raise ValueError('Unknown quote')
            q=json.loads(row['data'])
            if q['expires_at']<=time.time():raise ValueError('Prijsopgave verlopen; ververs je winkelmand / Quote expired')
            psp=provider(s.id);name='stripe' if psp is payment_psp.stripe_test else 'mollie'
            if q['provider']!=name:raise ValueError('Payment provider changed; request a new quote')
            if q['delivery_fee_minor']!=s.catalog.get('delivery_fee_minor',0):raise ValueError('Delivery price changed; request a new quote')
            for line in q['lines']:
                p=s.product(line['item_id'],c)
                if p['unit_price_minor']!=line['unit_price_minor']:raise ValueError('Prijs gewijzigd; ververs je winkelmand / Price changed')
                if p['stock']<line['qty']:raise ValueError('Onvoldoende voorraad / Insufficient stock: '+line['item_id'])
                c.execute('UPDATE stock SET qty=qty-? WHERE merchant=? AND sku=?',(line['qty'],s.id,line['item_id']))
            id='web_'+str(uuid.uuid4())
            o={'id':id,'shop':slug,'merchant_id':s.id,'merchant_name':s.info['name'],'provider':name,'status':'creating','fingerprint':fingerprint,
                **{k:q[k] for k in ('lines','subtotal_minor','delivery_fee_minor','total_minor','currency')},'customer':customer,
                'created_at':int(time.time()),'delivery_by':str(today()+timedelta(days=q['delivery_days'])),'stock_reserved':True,
                'return_url':origin+'/shops/'+slug+'/orders/'+id,'last_checked_at':0}
            c.execute('INSERT INTO storefront_orders VALUES (?,?,?,?,?)',(id,s.id,who,attempt,json.dumps(o)))
    return checkout(o['id'],s.id,who)

def checkout(id,mid,who):
    with lock(id):
        o=read(id,mid,who)
        if o['status'] not in ('creating','payment_error'):return public(o)
        try:
            psp=provider(mid);name='stripe' if psp is payment_psp.stripe_test else 'mollie'
            if name!=o['provider']:raise ValueError('Payment provider changed; reconcile existing order')
            result=psp.create(mid,id,o['total_minor'],return_url=o['return_url'],description=o['merchant_name']+' · webshop '+id)
            o['payment']=result;o['status']='payment_pending';o.pop('message',None)
        except ValueError:
            # The PSP may have received the request. Keep the reservation and the
            # immutable attempt; a retry uses the same provider idempotency key.
            o['status']='payment_error';o['message']='Betaalpagina nog niet beschikbaar. Probeer opnieuw voor deze bestelling / Retry this existing order.'
        with db() as c:save(c,o)
        return public(o)

def refresh(id,mid,who=None):
    with lock(id):
        o=read(id,mid,who)
        if o['status']!='payment_pending' or time.time()-o.get('last_checked_at',0)<4:return public(o)
        psp=payment_psp.METHODS[o['provider']+'_test_creditcard']
        try:result=psp.refresh(mid,id,o['total_minor'],o['payment']['payment_id'])
        except ValueError:
            o['last_checked_at']=int(time.time());o['message']='Betaalstatus tijdelijk niet beschikbaar / Payment status temporarily unavailable'
            with db() as c:save(c,o)
            return public(o)
        o['payment']=result;o['last_checked_at']=int(time.time());o.pop('message',None)
        if result['status']=='paid':o.update(status='paid',paid_at=int(time.time()))
        elif result['status'] in TERMINAL:o['status']='payment_failed'
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            if o['status']=='payment_failed' and o['stock_reserved']:
                for line in o['lines']:c.execute('UPDATE stock SET qty=qty+? WHERE merchant=? AND sku=?',(line['qty'],mid,line['item_id']))
                o['stock_reserved']=False
            save(c,o)
        return public(o)

def tick():
    init()
    with db() as c:rows=c.execute("SELECT id,merchant FROM storefront_orders WHERE json_extract(data,'$.status')='payment_pending'").fetchall()
    for row in rows:
        try:refresh(row['id'],row['merchant'])
        except (ValueError,KeyError):logging_warning()

def logging_warning():
    import logging
    logging.getLogger(__name__).warning('Webshop payment refresh failed; order preserved for retry')
