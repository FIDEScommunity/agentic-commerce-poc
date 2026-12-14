"""Stripe hosted Checkout, test keys only; no AP2/card credentials are sent."""
import hashlib
import json
import os
import re
import sqlite3
import time
from urllib.parse import urlparse
import httpx
from b2b_poc.protocol import STATE

API_VERSION = '2026-10-28.endive'


def enabled(merchant_id):
    return merchant_id in [m.strip() for m in os.environ.get('DELTA_STRIPE_MERCHANTS', '').split(',')]


def api_key(merchant_id):
    value = os.environ.get('STRIPE_TEST_SECRET_KEY_' + merchant_id.upper()) or os.environ.get('STRIPE_TEST_SECRET_KEY', '')
    if not re.fullmatch(r'(sk|rk)_test_[A-Za-z0-9]+', value):
        raise ValueError('Stripe test secret key missing or invalid; live and publishable keys are not accepted')
    return value


def request(merchant_id, method, path, payload=None, idempotency=None):
    headers = {'Authorization': 'Bearer ' + api_key(merchant_id), 'Stripe-Version': API_VERSION}
    if idempotency:headers['Idempotency-Key'] = idempotency
    try:
        with httpx.Client(timeout=20, follow_redirects=False) as client:
            response = client.request(method, 'https://api.stripe.com/v1/' + path, headers=headers, data=payload)
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError):
        raise ValueError('Stripe request failed; check existing payment status before retrying') from None


def checked(session, merchant_id, order_id, minor):
    if (session.get('object') != 'checkout.session' or session.get('livemode') is not False
        or session.get('mode') != 'payment' or session.get('currency') != 'eur'
        or type(session.get('amount_total')) is not int or session['amount_total'] != minor
        or session.get('metadata') != {'demo_order_id': order_id, 'merchant_id': merchant_id}
        or session.get('client_reference_id') != order_id
        or session.get('payment_method_types') != ['card']
        or not re.fullmatch(r'cs_test_[A-Za-z0-9]+', session.get('id', ''))
        or session.get('status') not in ('open', 'complete', 'expired')
        or session.get('payment_status') not in ('unpaid', 'paid')):
        raise ValueError('Stripe payment binding mismatch')
    # A success redirect, completed session or card decline alone proves no payment.
    if session['payment_status'] == 'paid':
        if session['status'] != 'complete':raise ValueError('Stripe inconsistent payment status')
        status = 'paid'
    elif session['status'] == 'expired':status = 'expired'
    elif session['status'] == 'complete':status = 'pending'
    else:status = 'open'
    checkout = session.get('url')
    if checkout:
        url = urlparse(checkout)
        if url.scheme != 'https' or url.hostname != 'checkout.stripe.com' or url.username or url.password or url.port not in (None,443):
            raise ValueError('Untrusted Stripe checkout URL')
    from b2b_poc.stripe_confirmation import network_reference
    network=network_reference(session.get('payment_intent'),minor) if status=='paid' else None
    return {**({'network_confirmation_id':network} if network else {}),'payment_id': session['id'], 'status': status, 'checkout_url': checkout,
            'provider': 'stripe', 'mode': 'test', 'simulation': True, 'amount': minor,
            'currency': 'EUR', 'instrument_binding': 'not_verified_by_psp'}


def create(merchant_id, order_id, minor, *, return_url=None, description=None):
    api_key(merchant_id)
    if type(minor) is not int or minor <= 0:raise ValueError('Invalid payment amount')
    return_url = return_url or 'http://localhost:5190/'
    payload = {'mode': 'payment', 'success_url': return_url, 'cancel_url': return_url,
        'allowed_payment_method_types[0]': 'card', 'client_reference_id': order_id,
        'metadata[demo_order_id]': order_id, 'metadata[merchant_id]': merchant_id,
        'line_items[0][price_data][currency]': 'eur',
        'line_items[0][price_data][unit_amount]': str(minor),
        'line_items[0][price_data][product_data][name]': description or 'Delta Works demo order ' + order_id,
        'line_items[0][quantity]': '1'}
    # Keep attempts separate from the merchant's stock/order transaction.
    with sqlite3.connect(STATE/'stripe-attempts.sqlite', timeout=30) as c:
        c.execute('CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, data TEXT, created REAL, response TEXT)')
        c.execute('BEGIN IMMEDIATE')
        old = c.execute('SELECT data,created,response FROM attempts WHERE id=?', (order_id,)).fetchone()
        if old:
            # A deployment must not alter an already submitted idempotent request.
            frozen = json.loads(old[0])
            payload['success_url'] = frozen['success_url']
            payload['cancel_url'] = frozen['cancel_url']
        serialized = json.dumps(payload, sort_keys=True)
        if old:
            if old[0] != serialized:raise ValueError('Stripe payment attempt changed; reconcile manually')
            if old[2]:return checked(json.loads(old[2]), merchant_id, order_id, minor)
            # Stripe retains idempotency keys at least 24 hours; fail closed earlier.
            if time.time()-old[1] > 23*3600:raise ValueError('Uncertain Stripe payment; reconcile before retrying')
        else:c.execute('INSERT INTO attempts VALUES (?,?,?,NULL)', (order_id, serialized, time.time()))
    session = request(merchant_id, 'POST', 'checkout/sessions', payload,
        hashlib.sha256(('delta-stripe-test:' + order_id).encode()).hexdigest())
    public = checked(session, merchant_id, order_id, minor)
    safe = {k:session.get(k) for k in ('id','object','livemode','mode','currency','amount_total',
        'metadata','client_reference_id','payment_method_types','status','payment_status','url')}
    with sqlite3.connect(STATE/'stripe-attempts.sqlite', timeout=30) as c:
        c.execute('UPDATE attempts SET response=? WHERE id=?', (json.dumps(safe), order_id))
    return public


def refresh(merchant_id, order_id, minor, payment_id):
    if not re.fullmatch(r'cs_test_[A-Za-z0-9]+', payment_id):raise ValueError('Invalid Stripe session ID')
    session = request(merchant_id, 'GET', 'checkout/sessions/' + payment_id+'?expand%5B%5D=payment_intent.latest_charge')
    if session.get('id') != payment_id:raise ValueError('Stripe session ID mismatch')
    return checked(session, merchant_id, order_id, minor)
