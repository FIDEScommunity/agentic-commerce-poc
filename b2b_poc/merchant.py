"""Independent merchant MCP service with signed AP2 checkout and demo settlement."""
import json
import os
import sqlite3
import time
import uuid
from datetime import timedelta
from fastmcp import FastMCP
from ap2.sdk.constraints import check_checkout_constraints, check_payment_constraints
from ap2.sdk.generated.types.checkout import Checkout
from ap2.sdk.generated.checkout_mandate import CheckoutMandate
from ap2.sdk.generated.payment_mandate import PaymentMandate
from ap2.sdk.mandate import MandateClient
from ap2.sdk.generated.open_checkout_mandate import OpenCheckoutMandate
from b2b_poc import ucp
from b2b_poc.models import Line
from b2b_poc.protocol import ROOT, STATE, key, public_key, sign, verify_jwt, verify_open, digest, today

from b2b_poc.ap2_receipts import open_reference,closed_reference,seal_order,create as create_receipt

MERCHANT_IDS = ('dutch_office_store', 'tulip_office_store')
IMAGES = ROOT / 'AP2/code/samples/python/src/roles/dutch_office_store/images'


def db():
    connection = sqlite3.connect(STATE / 'commerce.sqlite', timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA journal_mode=WAL')
    connection.executescript('''
      CREATE TABLE IF NOT EXISTS stock (merchant TEXT, sku TEXT, qty INTEGER, price INTEGER, PRIMARY KEY(merchant,sku));
      CREATE TABLE IF NOT EXISTS quotes (id TEXT PRIMARY KEY, merchant TEXT, data TEXT);
      CREATE TABLE IF NOT EXISTS orders (mandate_id TEXT PRIMARY KEY, merchant TEXT, data TEXT);
      CREATE TABLE IF NOT EXISTS revoked (mandate_id TEXT PRIMARY KEY);
    ''')
    return connection


class MerchantService:
    def __init__(self, merchant_id):
        if merchant_id not in MERCHANT_IDS:
            raise ValueError('Unknown merchant')
        self.catalog = json.loads((ROOT / 'b2b_poc/catalogs' / (merchant_id + '.json')).read_text())
        from b2b_poc.reference_products import merchant_offers
        self.catalog['products'].extend(merchant_offers(merchant_id))
        self.id = merchant_id
        self.info = self.catalog['merchant']
        self.products = {p['item_id']: p for p in self.catalog['products']}
        self.signing_key = key(merchant_id)
        with db() as conn:
            for p in self.products.values():
                conn.execute('INSERT OR IGNORE INTO stock VALUES (?,?,?,?)', (self.id, p['item_id'], p['stock'], p['unit_price_minor']))

    def product(self, sku, conn=None):
        p = self.products.get(sku)
        if not p:
            raise ValueError('Unknown article number: ' + sku)
        if conn is None:
            with db() as connection:
                return self.product(sku, connection)
        stock = conn.execute('SELECT * FROM stock WHERE merchant=? AND sku=?', (self.id, sku)).fetchone()
        return {**{k:v for k,v in p.items() if k != 'search_terms'}, 'stock': stock['qty'], 'unit_price_minor': stock['price'],
                'currency': 'EUR', 'prices_include_vat': True, 'delivery_days': self.catalog['delivery_days'],
                'merchant_id': self.id, 'image_url': p.get('external_image_url') or '/assets/products/' + p['image']['path'].split('/')[-1]}

    def inventory(self, query=''):
        import re
        terms = re.findall(r'[\w-]+', query.casefold())
        result = []
        with db() as conn:
            for sku, p in self.products.items():
                tokens = set(re.findall(r'[\w-]+', ' '.join([sku,p['name'],p['description'],*p['search_terms']]).casefold()))
                if not terms or any(t in tokens for t in terms):
                    result.append(self.product(sku, conn))
        return {'merchant': self.info, 'products': result, 'delivery_days': self.catalog['delivery_days']}

    def validate_lines(self,lines,conn=None):
        quantities={}
        for line in lines:quantities[line.item_id]=quantities.get(line.item_id,0)+line.qty
        entries=[self.product(sku,conn) for sku in quantities]
        for product in entries:
            if product['stock']<quantities[product['item_id']]:raise ValueError('Insufficient stock: '+product['item_id'])
        return entries,sum(p['unit_price_minor']*quantities[p['item_id']] for p in entries)

    def prepare(self, lines, open_checkout, open_payment, fulfillment=None,checkout_id=None,allow_incomplete=False):
        mandate,payment=verify_open(open_checkout,open_payment) if open_checkout else (None,None)
        entries, total = self.validate_lines(lines)
        if fulfillment is None and not allow_incomplete:raise ValueError('UCP fulfillment is required for physical goods')
        quote_id=checkout_id or str(uuid.uuid4());nonce=quote_id
        expiry = int(time.time()) + 300
        quantities = {}
        for line in lines:
            quantities[line.item_id]=quantities.get(line.item_id,0)+line.qty
        payload = {'id': quote_id, 'merchant': self.info, 'currency': 'EUR', 'status': 'ready_for_complete', 'links': [],
                   'line_items': [{'id':'li_'+str(i),'item':{'id':p['item_id'],'title':p['name'],'price':p['unit_price_minor']},
                     'quantity':quantities[p['item_id']], 'totals':[{'type':'subtotal','amount':p['unit_price_minor']*quantities[p['item_id']]},{'type':'total','amount':p['unit_price_minor']*quantities[p['item_id']]}]} for i,p in enumerate(entries)],
                   'totals':[{'type':'subtotal','amount':total},{'type':'total','amount':total}],
                   'ucp':ucp.metadata(self.id),'fulfillment':ucp.fulfillment(fulfillment,['li_'+str(i) for i in range(len(entries))],self.catalog['delivery_days']) if fulfillment else None,
                   'expires_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(expiry))}
        if not fulfillment:payload.pop('fulfillment');payload['status']='incomplete'
        if fulfillment and not ucp.delivers_to(self.id,ucp.selected_destination(payload)):
            payload['status']='incomplete'
            for method in payload['fulfillment']['methods']:
                for group in method['groups']:
                    group['options']=[];group.pop('selected_option_id',None)
            payload['messages']=[{'type':'error','code':'address_undeliverable','severity':'recoverable',
                'path':'$.fulfillment.methods[0].destinations','content':'Deze winkel bezorgt niet op dit adres / This store does not deliver to this address.'}]

        if mandate is not None:
            violations = check_checkout_constraints(mandate, Checkout.model_validate(payload))
            if violations:
                raise ValueError('; '.join(violations))
            from ap2.sdk.generated.types.amount import Amount
            from ap2.sdk.generated.open_payment_mandate import AllowedPaymentInstruments
            candidate=PaymentMandate(transaction_id='pending',payee=self.info,payment_amount=Amount(amount=total,currency='EUR'),payment_instrument=next(c.allowed[0] for c in payment.constraints if isinstance(c,AllowedPaymentInstruments)))
            if check_payment_constraints(payment,candidate,open_checkout_hash=open_reference(open_checkout)):raise ValueError('Payment price trigger or approved amount exceeded')
        ucp.sign_checkout(payload,self.signing_key)
        token = sign(payload,self.signing_key)
        data = {'checkout': payload, 'checkout_jwt':token,'nonce':nonce,'expires':expiry,
                'open_checkout':open_checkout,'open_payment':open_payment}
        with db() as conn:
            conn.execute('INSERT OR REPLACE INTO quotes VALUES (?,?,?)', (quote_id,self.id,json.dumps(data)))
        return {'expires':expiry,'quote_id':quote_id,'checkout':payload,'checkout_jwt':token,'checkout_hash':digest(token),'nonce':nonce}

    def complete(self, quote_id, checkout_chain, payment_chain):
        with db() as conn:
            row = conn.execute('SELECT data FROM quotes WHERE id=? AND merchant=?',(quote_id,self.id)).fetchone()
        if not row:
            raise ValueError('Unknown checkout')
        quote = json.loads(row['data'])
        if not quote.get('open_checkout'):
            from b2b_poc.ucp_merchant import root
            quote.update(open_checkout=root(checkout_chain),open_payment=root(payment_chain))
        client = MandateClient()
        from b2b_poc.protocol import mandate_issuer
        issuer = mandate_issuer(quote['open_checkout'])
        check_payloads = client.verify(token=checkout_chain, key_or_provider=lambda _:issuer, expected_aud=self.id, expected_nonce=quote['nonce'], clock_skew_seconds=0)
        pay_payloads = client.verify(token=payment_chain, key_or_provider=lambda _:issuer, expected_aud=self.id, expected_nonce=quote['nonce'], clock_skew_seconds=0)
        if len(check_payloads)!=2 or len(pay_payloads)!=2:
            raise ValueError('Expected two-hop AP2 mandate chains')
        mandate, payment = verify_open(quote['open_checkout'], quote['open_payment'])
        if OpenCheckoutMandate.model_validate(check_payloads[0]) != mandate:
            raise ValueError('Checkout authorization mismatch')
        if payment.model_validate(pay_payloads[0]) != payment:
            raise ValueError('Payment authorization mismatch')
        closed = CheckoutMandate.model_validate(check_payloads[1])
        paid = PaymentMandate.model_validate(pay_payloads[1])
        if closed.checkout_jwt != quote['checkout_jwt'] or closed.checkout_hash != digest(quote['checkout_jwt']):
            raise ValueError('Checkout hash mismatch')
        payload = ucp.decode_checkout(closed.checkout_jwt, self.signing_key) if quote['checkout'].get('ucp') else verify_jwt(closed.checkout_jwt, self.signing_key)
        total = next(t['amount'] for t in payload['totals'] if t['type']=='total')
        violations = check_checkout_constraints(mandate, Checkout.model_validate(payload))
        violations += check_payment_constraints(payment, paid, open_checkout_hash=open_reference(quote['open_checkout']))
        if paid.transaction_id != closed.checkout_hash or paid.payment_amount.amount != total or paid.payment_amount.currency != 'EUR':
            violations.append('Payment amount or transaction binding mismatch')
        if violations:
            raise ValueError('; '.join(violations))
        quote['closed_checkout_reference']=closed_reference(checkout_chain)
        quote['closed_payment_reference']=closed_reference(payment_chain)
        authorization_id=open_reference(quote['open_checkout'])
        from b2b_poc import stripe_hnp
        if paid.payment_instrument.id.startswith(stripe_hnp.PREFIX):
            return self.complete_hnp(quote,mandate,payment,paid,payload,total)
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            used=conn.execute("SELECT data FROM orders WHERE merchant=? AND json_extract(data,'$.checkout_id')=?",(self.id,quote['checkout']['id'])).fetchone()
            if used and json.loads(used['data'])['mandate_id']!=authorization_id:raise ValueError('Checkout already completed under another authorization')
            existing = conn.execute('SELECT data FROM orders WHERE mandate_id=?',(authorization_id,)).fetchone()
            if existing:
                order = json.loads(existing['data'])
                if order['merchant_id'] != self.id:
                    raise ValueError('Authorization already used at another merchant')
                return order
            if int(time.time()) >= quote['expires']:
                raise ValueError('Checkout expired; compare again')
            if conn.execute('SELECT 1 FROM revoked WHERE mandate_id=?',(authorization_id,)).fetchone():
                raise ValueError('Authorization revoked')
            if payload.get('status')!='ready_for_complete':raise ValueError('Checkout is not ready for completion')
            lines = [Line(item_id=li['item']['id'],qty=li['quantity']) for li in payload['line_items']]
            entries, current_total = self.validate_lines(lines,conn)
            current = {p['item_id']:p['unit_price_minor'] for p in entries}
            if current_total!=total or any(current[li['item']['id']]!=li['item']['price'] for li in payload['line_items']):
                raise ValueError('Quote changed; request a fresh checkout')
            from b2b_poc import payment_demo, payment_psp
            order_id = str(uuid.uuid5(uuid.NAMESPACE_URL, 'delta-order:' + authorization_id))
            psp = payment_psp.agent_adapter(self.id, order_id)
            if psp:
                payment_result = payment_psp.create(self.id, order_id, total, mandate_id=authorization_id)
                payment_result.update(instrument_id=paid.payment_instrument.id,
                    instrument_description=paid.payment_instrument.description,
                    transaction_id=closed.checkout_hash)
            else:
                payment_result=payment_demo.settle({'open_checkout':quote['open_checkout'],'open_payment':quote['open_payment'],
                    'payment_chain':payment_chain,'merchant_id':self.id,'nonce':quote['nonce'],
                    'transaction_id':closed.checkout_hash,'amount':total})
            for line in lines:
                conn.execute('UPDATE stock SET qty=qty-? WHERE merchant=? AND sku=?',(line.qty,self.id,line.item_id))
            order = {'order_id':order_id, 'mandate_id':authorization_id, 'merchant_id':self.id, 'merchant':self.info['name'],
                     'status':'completed', 'payment_result':payment_result,'payment_status':'simulated', 'payment_method':'demo_card', 'amount_charged':total,
                     'currency':'EUR', 'line_items':payload['line_items'], 'fulfillment':payload['fulfillment'],'delivery_address':ucp.selected_destination(payload).get('street_address',''),
                     'delivery_by':ucp.delivery_date(payload), 'created_at':int(time.time()), 'checkout_id':quote['checkout']['id'],'checkout_hash':closed.checkout_hash,'closed_checkout_reference':quote['closed_checkout_reference'],'closed_payment_reference':quote['closed_payment_reference']}
            if psp:
                order.update(status='payment_pending', payment_status=payment_result['status'],
                    payment_method=payment_result['provider']+'_test_creditcard', amount_charged=0, amount_due=total,
                    stock_reserved=True, test_mode=True)
            seal_order(order,self.signing_key)
            conn.execute('INSERT INTO orders VALUES (?,?,?)',(authorization_id,self.id,json.dumps(order)))
        return order


    def complete_hnp(self,quote,mandate,payment,paid,payload,total):
        from b2b_poc import stripe_hnp
        authorization_id=open_reference(quote['open_checkout'])
        stripe_hnp.binding_for(self.id,paid.payment_instrument.id)
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            used=conn.execute("SELECT data FROM orders WHERE merchant=? AND json_extract(data,'$.checkout_id')=?",(self.id,quote['checkout']['id'])).fetchone()
            if used and json.loads(used['data'])['mandate_id']!=authorization_id:raise ValueError('Checkout already completed under another authorization')
            existing=conn.execute('SELECT data FROM orders WHERE mandate_id=?',(authorization_id,)).fetchone()
            if existing:
                order=json.loads(existing['data'])
                if order['merchant_id']!=self.id:raise ValueError('Authorization already used at another merchant')
            else:
                if time.time()>=quote['expires']:raise ValueError('Checkout expired')
                if conn.execute('SELECT 1 FROM revoked WHERE mandate_id=?',(authorization_id,)).fetchone():raise ValueError('Authorization revoked')
                lines=[Line(item_id=li['item']['id'],qty=li['quantity']) for li in payload['line_items']]
                entries,current_total=self.validate_lines(lines,conn)
                prices={p['item_id']:p['unit_price_minor'] for p in entries}
                if current_total!=total or any(prices[li['item']['id']]!=li['item']['price'] for li in payload['line_items']):raise ValueError('Quote changed')
                order_id=str(uuid.uuid5(uuid.NAMESPACE_URL,'delta-order:'+authorization_id))
                order={'order_id':order_id,'mandate_id':authorization_id,'merchant_id':self.id,'merchant':self.info['name'],
                    'status':'payment_pending','payment_status':'submitting','payment_method':'stripe_hnp_test_creditcard',
                    'amount_charged':0,'amount_due':total,'currency':'EUR','line_items':payload['line_items'],
                    'fulfillment':payload['fulfillment'],'delivery_address':ucp.selected_destination(payload).get('street_address',''),'delivery_by':ucp.delivery_date(payload),
                    'created_at':int(time.time()),'checkout_id':quote['checkout']['id'],'checkout_hash':paid.transaction_id,'stock_reserved':True,'test_mode':True,
                    'closed_checkout_reference':quote['closed_checkout_reference'],'closed_payment_reference':quote['closed_payment_reference'],
                    'authorization_expires':min(quote['expires'],mandate.exp,payment.exp),
                    'payment_result':{'provider':'stripe','mode':'test','status':'submitting','hnp':True,
                        'instrument_id':paid.payment_instrument.id,'instrument_description':paid.payment_instrument.description,
                        'transaction_id':paid.transaction_id,'checkout_url':None}}
                for line in lines:conn.execute('UPDATE stock SET qty=qty-? WHERE merchant=? AND sku=?',(line.qty,self.id,line.item_id))
                seal_order(order,self.signing_key)
                conn.execute('INSERT INTO orders VALUES (?,?,?)',(authorization_id,self.id,json.dumps(order)))
        # PSP I/O starts only after the durable reservation transaction has committed.
        return self.payment_status(order['order_id'])

    def hnp_payment_status(self,order):
        from b2b_poc import stripe_hnp
        if order['status']!='payment_pending':return order
        result=None
        try:
            p=order['payment_result'];instrument=p['instrument_id']
            if p.get('payment_id'):
                result=stripe_hnp.refresh(self.id,order['order_id'],order['amount_due'],p['payment_id'],instrument)
            else:
                with stripe_hnp.db() as c:
                    attempt=c.execute('SELECT response FROM operations WHERE id=?',('payment:'+order['order_id'],)).fetchone()
                # Recover a known PSP object even if authorization has since expired/revoked.
                known=json.loads(attempt['response']) if attempt and attempt['response'] else None
                if known and known.get('id'):
                    result=stripe_hnp.refresh(self.id,order['order_id'],order['amount_due'],known['id'],instrument)
                else:
                    with db() as c:revoked=c.execute('SELECT 1 FROM revoked WHERE mandate_id=?',(order['mandate_id'],)).fetchone()
                    from b2b_poc import wallet_core
                    with wallet_core.db() as c:
                        row=c.execute("SELECT data FROM requests WHERE json_extract(data,'$.mandate_id')=?",(order['mandate_id'],)).fetchone()
                    wallet_record=json.loads(row['data']) if row else {}
                    wallet_ok=wallet_record.get('status')=='approved' and 'office_policy' not in wallet_record.get('checkout_payload',{})
                    binding=stripe_hnp.binding_for(self.id,instrument,require_active=False)
                    valid=not revoked and wallet_ok and time.time()<order['authorization_expires'] and binding['status']=='active'
                    if not valid:
                        result={'status':'reconciliation_required' if attempt else 'canceled'}
                    else:result=stripe_hnp.create(self.id,order['order_id'],order['amount_due'],instrument)
        except ValueError:
            # Network uncertainty or invalid evidence never means unpaid and never releases stock.
            result={'status':'reconciliation_required'}
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            current=json.loads(c.execute('SELECT data FROM orders WHERE mandate_id=?',(order['mandate_id'],)).fetchone()['data'])
            if current['status']!='payment_pending':return current
            current['payment_result'].update(result);current['payment_status']=result['status']
            if result['status']=='paid':current.update(status='completed',amount_charged=current['amount_due'],paid_at=int(time.time()))
            elif result['status'] in ('failed','canceled','expired'):
                current['status']='payment_failed'
                if current.get('stock_reserved'):
                    for li in current['line_items']:c.execute('UPDATE stock SET qty=qty+? WHERE merchant=? AND sku=?',(li['quantity'],self.id,li['item']['id']))
                    current['stock_reserved']=False
            seal_order(current,self.signing_key)
            c.execute('UPDATE orders SET data=? WHERE mandate_id=?',(json.dumps(current),current['mandate_id']))
        return current

    def payment_status(self, order_id):
        from b2b_poc import payment_psp
        with db() as c:
            row=c.execute("SELECT data FROM orders WHERE merchant=? AND json_extract(data,'$.order_id')=?",(self.id,order_id)).fetchone()
        if row and json.loads(row['data']).get('payment_method')=='stripe_hnp_test_creditcard':return self.hnp_payment_status(json.loads(row['data']))
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute("SELECT data FROM orders WHERE merchant=? AND json_extract(data,'$.order_id')=?", (self.id, order_id)).fetchone()
            if not row: raise ValueError('Unknown order')
            order = json.loads(row['data'])
            if order.get('payment_method') not in payment_psp.METHODS or order['status'] != 'payment_pending':
                return order
            result = payment_psp.METHODS[order['payment_method']].refresh(self.id, order_id, order['amount_due'], order['payment_result']['payment_id'])
            order['payment_result'].update(result)
            order['payment_status'] = result['status']
            if result['status'] == 'paid':
                order.update(status='completed', amount_charged=order['amount_due'], paid_at=int(time.time()))
            elif result['status'] in ('failed', 'canceled', 'expired'):
                order['status'] = 'payment_failed'
                if order.get('stock_reserved'):
                    for line in order['line_items']:
                        conn.execute('UPDATE stock SET qty=qty+? WHERE merchant=? AND sku=?', (line['quantity'], self.id, line['item']['id']))
                    order['stock_reserved'] = False
            order.pop('receipt_jwt', None)
            seal_order(order,self.signing_key)
            conn.execute('UPDATE orders SET data=? WHERE mandate_id=?', (json.dumps(order), order['mandate_id']))
            return order

    def fulfillment(self,order_id):
        with db() as connection:
            row=connection.execute("SELECT data FROM orders WHERE merchant=? AND json_extract(data,'$.order_id')=?",(self.id,order_id)).fetchone()
        if not row:raise ValueError('Unknown order')
        order=json.loads(row['data'])
        if order['status']!='completed':raise ValueError('Order is not paid')
        elapsed=time.time()-order.get('paid_at',order['created_at'])
        ship_after=max(1,int(os.environ.get('DELTA_DEMO_SHIP_SECONDS','10')))
        deliver_after=max(ship_after+1,int(os.environ.get('DELTA_DEMO_DELIVER_SECONDS','30')))
        status='delivered' if elapsed>=deliver_after else ('shipped' if elapsed>=ship_after else 'confirmed')
        events=[{'status':'confirmed','at':order['created_at']}]
        if status in ('shipped','delivered'):events.append({'status':'shipped','at':order['created_at']+ship_after})
        if status=='delivered':events.append({'status':'delivered','at':order['created_at']+deliver_after})
        payload={'order_id':order_id,'merchant_id':self.id,'status':status,'simulated':True,'events':events,'tracking_reference':'DEMO-'+order_id[:8]}
        return {**payload,'fulfillment_jwt':sign(payload,self.signing_key)}


def create_server(merchant_id):
    service = MerchantService(merchant_id)
    mcp = FastMCP(service.info['name'])
    from b2b_poc import ucp_catalog
    ucp_catalog.install(mcp,service)
    from b2b_poc.ucp_merchant import install
    install(mcp,service,db)
    from b2b_poc import ucp_order
    ucp_order.install(mcp,service,db)
    from b2b_poc import ucp_profiles
    ucp_profiles.install_transport(mcp,merchant_id)
    return mcp

if __name__=='__main__':
    merchant_id = os.environ.get('OFFICE_MERCHANT_ID','dutch_office_store')
    from starlette.middleware import Middleware
    from b2b_poc.ucp_profiles import ProfileHTTPMiddleware
    create_server(merchant_id).run(transport='http', host='127.0.0.1', port=int(os.environ.get('OFFICE_MERCHANT_PORT','8091')),middleware=[Middleware(ProfileHTTPMiddleware,mid=merchant_id)])
