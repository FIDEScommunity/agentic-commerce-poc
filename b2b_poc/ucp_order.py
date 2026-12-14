"""UCP current-order snapshot, with AP2 evidence on a separate application API."""
import copy,json,time
from b2b_poc import ucp,ucp_catalog,ucp_profiles

def snapshot(service,o):
    delivery=service.fulfillment(o['order_id']) if o['status']=='completed' else None
    lines=[{**copy.deepcopy(l),'quantity':{'original':l['quantity'],'total':l['quantity'],'fulfilled':l['quantity'] if delivery and delivery['status']=='delivered' else 0},'status':'fulfilled' if delivery and delivery['status']=='delivered' else 'processing'} for l in o['line_items']]
    refs=[{'id':l['id'],'quantity':l['quantity']['total']} for l in lines]
    tracking='DEMO-'+o['order_id'][:8];url='http://localhost:5180/orders/'+o['order_id']
    events=[]
    if delivery:
        for event in delivery['events']:
            events.append({'id':o['order_id']+':'+event['status'],'type':'processing' if event['status']=='confirmed' else event['status'],'occurred_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(event['at'])),'line_items':refs,'tracking_number':tracking,'tracking_url':url,'carrier':'Demo simulator','description':'SIMULATED delivery; no physical shipment'})
    expectations=[]
    if o.get('fulfillment'):
        destination=ucp.selected_destination({'fulfillment':o['fulfillment']})
        expectations=[{'id':'delivery','line_items':refs,'method_type':'shipping','destination':{k:v for k,v in destination.items() if k!='id'},'description':'SIMULATED demo delivery'}]
    value={'ucp':ucp_catalog.metadata(ucp_catalog.ORDER),'id':o['order_id'],'checkout_id':o.get('checkout_id',o['order_id']),'permalink_url':url,'line_items':lines,'fulfillment':{'expectations':expectations,'events':events},'currency':o['currency'],'totals':[{'type':'subtotal','amount':sum(l['item']['price']*l['quantity']['total'] for l in lines)},{'type':'total','amount':o.get('amount_due',o['amount_charged'])}]}
    ucp_catalog.validate('order',None,value);return value

def install(mcp,service,db):
    def read(id):
        with db() as c:row=c.execute("SELECT data FROM orders WHERE merchant=? AND json_extract(data,'$.order_id')=?",(service.id,id)).fetchone()
        if not row:raise ValueError('Unknown order')
        return json.loads(row['data'])
    @mcp.tool()
    @ucp_profiles.operation(service.id,ucp_catalog.ORDER)
    def get_order(meta:dict,id:str)->dict:
        ucp.negotiate(meta)
        try:read(id)
        except ValueError:
            value={'ucp':{**ucp_catalog.metadata(ucp_catalog.ORDER),'status':'error'},'messages':[{'type':'error','code':'not_found','content':'Order not found','severity':'unrecoverable'}]}
            ucp.validate('shopping/types/error_response',value);return value
        return snapshot(service,service.payment_status(id))
    @mcp.tool()
    @ucp_profiles.operation(service.id,ucp_catalog.ORDER)
    def get_order_evidence(meta:dict,id:str)->dict:
        """Application API for signed AP2 receipts and demo delivery evidence, not UCP commerce."""
        ucp.negotiate(meta);o=read(id)
        return {'order':o,'delivery':service.fulfillment(id) if o['status']=='completed' else None}

def validate_against_evidence(resource,order,delivery=None):
    """Bind the standard snapshot to separately verified AP2/application evidence."""
    ucp_catalog.validate('order',None,resource)
    if resource['id']!=order['order_id'] or resource['checkout_id']!=order.get('checkout_id',order['order_id']) or resource['currency']!=order['currency']:
        raise ValueError('UCP order identity mismatch')
    total=next(t['amount'] for t in resource['totals'] if t['type']=='total')
    if total!=order.get('amount_due',order['amount_charged']):raise ValueError('UCP order amount mismatch')
    actual=[(l['id'],l['item'],l['quantity']['total'],l['totals']) for l in resource['line_items']]
    expected=[(l['id'],l['item'],l['quantity'],l['totals']) for l in order['line_items']]
    if actual!=expected:raise ValueError('UCP order line items mismatch')
    if delivery is not None:
        events=resource['fulfillment']['events']
        expected=[('processing' if e['status']=='confirmed' else e['status'],time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime(e['at']))) for e in delivery['events']]
        # Proof can be retrieved just after a delivery transition; the older
        # snapshot must be an identical prefix of the append-only signed log.
        if [(e['type'],e['occurred_at']) for e in events]!=expected[:len(events)]:raise ValueError('UCP delivery evidence mismatch')
        refs=[{'id':l['id'],'quantity':l['quantity']} for l in order['line_items']]
        if any(e['line_items']!=refs for e in events):raise ValueError('UCP delivered quantities mismatch')
