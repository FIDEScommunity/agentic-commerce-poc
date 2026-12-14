"""Synthetic Stripe response for receipt tests, never a real network reference."""
def intent(minor,payment_method='pm_fixture'):
    value={'id':'pi_fixture','object':'payment_intent','livemode':False,'status':'succeeded','currency':'eur','amount':minor,'amount_received':minor,'payment_method':payment_method}
    value['latest_charge']=charge(value)
    return value

def charge(pi):
    return {'id':'ch_fixture','object':'charge','livemode':False,'status':'succeeded','paid':True,'captured':True,'currency':'eur','amount':pi['amount'],'amount_captured':pi['amount'],'payment_intent':pi['id'],'payment_method':pi.get('payment_method'),'payment_method_details':{'type':'card','card':{'network_transaction_id':'stripe-test-network-fixture'}}}
