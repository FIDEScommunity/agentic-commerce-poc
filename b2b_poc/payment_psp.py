"""Route each merchant to its configured test PSP, preserving recorded providers."""
import os
from b2b_poc import mollie_test, stripe_test

METHODS = {'mollie_test_creditcard': mollie_test, 'stripe_test_creditcard': stripe_test}


def validate_config():
    mollie_test.validate_config()
    selected = [m.strip() for m in os.environ.get('DELTA_STRIPE_MERCHANTS','').split(',') if m.strip()]
    for mid in selected:
        if mid not in ('dutch_office_store','tulip_office_store'):raise ValueError('Unknown Stripe demo merchant')
        stripe_test.api_key(mid)
        if mollie_test.enabled(mid):raise ValueError('A merchant cannot use Mollie and Stripe simultaneously')


def adapter(merchant_id):
    if mollie_test.enabled(merchant_id) and stripe_test.enabled(merchant_id):
        raise ValueError('Conflicting PSP configuration')
    if stripe_test.enabled(merchant_id):return stripe_test
    if mollie_test.enabled(merchant_id):return mollie_test
    return None


def agent_adapter(merchant_id, order_id):
    """Use local settlement for new Mollie agent orders in the HNP demo."""
    psp = adapter(merchant_id)
    if psp is not mollie_test or os.environ.get('DELTA_AGENT_SIMULATE_MOLLIE') != '1':
        return psp

    from b2b_poc.protocol import STATE
    import sqlite3
    for provider in ('mollie', 'stripe'):
        path = STATE / (provider + '-attempts.sqlite')
        if not path.exists():
            continue
        with sqlite3.connect(path, timeout=30) as conn:
            if conn.execute('SELECT 1 FROM attempts WHERE id=?', (order_id,)).fetchone():
                raise ValueError('A PSP payment was already attempted; reconcile before local settlement')
    return None


def wallet_return_url(mandate_id=None):
    """Resolve the request from server-owned wallet records, never browser input."""
    import json
    from b2b_poc import wallet_core
    base = 'http://localhost:5190/'
    if mandate_id is None:return base
    with wallet_core.db() as conn:
        rows = conn.execute('SELECT id,data FROM requests').fetchall()
    matches = [row['id'] for row in rows if json.loads(row['data']).get('mandate_id') == mandate_id]
    if len(matches) != 1:raise ValueError('Payment must belong to one wallet request')
    from uuid import UUID
    return base + '?request=' + str(UUID(matches[0]))


def create(merchant_id, order_id, minor, mandate_id=None):
    import sqlite3
    from b2b_poc.protocol import STATE
    psp = adapter(merchant_id)
    if psp is None:raise ValueError('No PSP configured')
    other = 'mollie' if psp is stripe_test else 'stripe'
    path = STATE/(other+'-attempts.sqlite')
    if path.exists():
        with sqlite3.connect(path, timeout=30) as conn:
            if conn.execute('SELECT 1 FROM attempts WHERE id=?',(order_id,)).fetchone():
                raise ValueError('Payment already attempted at another PSP; reconcile before switching')
    return psp.create(merchant_id, order_id, minor, return_url=wallet_return_url(mandate_id))
