"""Test-only PSP adapter. No AP2 credentials or card data leave the demo."""
import hashlib
import json
import os
import re
import sqlite3
import time
from urllib.parse import urlparse
import httpx
from b2b_poc.protocol import STATE

TERMINAL = {'paid', 'failed', 'canceled', 'expired'}


def enabled(merchant_id):
    selected = [m.strip() for m in os.environ.get('DELTA_MOLLIE_MERCHANTS', '').split(',')]
    return merchant_id in selected


def validate_config():
    selected = [m.strip() for m in os.environ.get('DELTA_MOLLIE_MERCHANTS', '').split(',') if m.strip()]
    if any(m not in ('dutch_office_store', 'tulip_office_store') for m in selected):
        raise ValueError('Unknown Mollie demo merchant configuration')
    for mid in selected:
        api_key(mid)
    return selected


def api_key(merchant_id):
    value = os.environ.get('MOLLIE_TEST_API_KEY_' + merchant_id.upper()) or os.environ.get('MOLLIE_TEST_API_KEY', '')
    if not value.startswith('test_') or not re.fullmatch(r'test_[A-Za-z0-9]+', value):
        raise ValueError('Mollie Test API key missing or invalid; live keys are not accepted')
    return value


def request(merchant_id, method, path, payload=None, idempotency=None):
    headers = {'Authorization': 'Bearer ' + api_key(merchant_id)}
    if idempotency:
        headers['Idempotency-Key'] = idempotency
    try:
        with httpx.Client(timeout=20, follow_redirects=False) as client:
            response = client.request(method, 'https://api.mollie.com/v2/' + path, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()
    except (httpx.HTTPError, ValueError):
        # Never surface provider bodies/headers: they may contain sensitive data.
        raise ValueError('Mollie request failed; retry status check without creating another payment') from None


def amount(minor):
    if type(minor) is not int or minor <= 0:
        raise ValueError('Invalid payment amount')
    return {'currency': 'EUR', 'value': f'{minor // 100}.{minor % 100:02d}'}


def checked(payment, merchant_id, order_id, minor):
    if (payment.get('mode') != 'test' or payment.get('method') != 'creditcard'
        or payment.get('amount') != amount(minor)
        or payment.get('metadata') != {'demo_order_id': order_id, 'merchant_id': merchant_id}
        or not re.fullmatch(r'tr_[A-Za-z0-9]+', payment.get('id', ''))
        or payment.get('status') not in {'open', 'pending', 'authorized', *TERMINAL}):
        raise ValueError('Mollie payment binding mismatch')
    checkout = payment.get('_links', {}).get('checkout', {}).get('href')
    if checkout:
        url = urlparse(checkout)
        if url.scheme != 'https' or url.hostname not in ('www.mollie.com', 'mollie.com', 'checkout.mollie.com') or url.username or url.password or url.port not in (None, 443):
            raise ValueError('Untrusted Mollie checkout URL')
    return {'payment_id': payment['id'], 'status': payment['status'], 'checkout_url': checkout,
            'provider': 'mollie', 'mode': 'test', 'simulation': True,
            'amount': minor, 'currency': 'EUR', 'instrument_binding': 'not_verified_by_psp'}


def create(merchant_id, order_id, minor, *, return_url=None, description=None):
    api_key(merchant_id)
    payload = {'amount': amount(minor), 'method': 'creditcard',
               'description': description or 'Delta Works demo ' + order_id,
               'redirectUrl': return_url or 'http://localhost:5190/',
               'metadata': {'demo_order_id': order_id, 'merchant_id': merchant_id}}
    webhook = os.environ.get('DELTA_MOLLIE_WEBHOOK_URL')
    if webhook:
        if urlparse(webhook).scheme != 'https':
            raise ValueError('Mollie webhook requires HTTPS')
        payload['webhookUrl'] = webhook
    # Durable immutable attempt before network I/O, separate from merchant transaction.
    # Mollie only retains idempotency keys for one hour; never blindly retry later.
    with sqlite3.connect(STATE / 'mollie-attempts.sqlite', timeout=30) as c:
        c.execute('CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, data TEXT, created REAL, response TEXT)')
        c.execute('BEGIN IMMEDIATE')
        old = c.execute('SELECT data,created,response FROM attempts WHERE id=?', (order_id,)).fetchone()
        if old:
            # A deployment must not alter an already submitted idempotent request.
            frozen = json.loads(old[0])
            payload['redirectUrl'] = frozen['redirectUrl']
        serialized = json.dumps(payload, sort_keys=True)
        if old:
            if old[0] != serialized:
                raise ValueError('Mollie payment attempt changed; manual reconciliation required')
            if old[2]:
                return checked(json.loads(old[2]), merchant_id, order_id, minor)
            if time.time() - old[1] > 3300:
                raise ValueError('Uncertain Mollie payment; reconcile in dashboard before retrying')
        else:
            c.execute('INSERT INTO attempts VALUES (?,?,?,NULL)', (order_id, serialized, time.time()))
    result = request(merchant_id, 'POST', 'payments', payload,
                     hashlib.sha256(('delta-mollie-test:' + order_id).encode()).hexdigest())
    public = checked(result, merchant_id, order_id, minor)
    with sqlite3.connect(STATE / 'mollie-attempts.sqlite', timeout=30) as c:
        # Store only fields needed to recover; never store card details.
        safe = {k: result[k] for k in ('id', 'mode', 'method', 'amount', 'metadata', 'status')}
        safe['_links'] = {'checkout': {'href': public['checkout_url']}}
        c.execute('UPDATE attempts SET response=? WHERE id=?', (json.dumps(safe), order_id))
    return public


def refresh(merchant_id, order_id, minor, payment_id):
    if not re.fullmatch(r'tr_[A-Za-z0-9]+', payment_id):
        raise ValueError('Invalid Mollie payment ID')
    result = request(merchant_id, 'GET', 'payments/' + payment_id)
    if result.get('id') != payment_id:
        raise ValueError('Mollie payment ID mismatch')
    return checked(result, merchant_id, order_id, minor)
