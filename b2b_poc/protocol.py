import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from jwcrypto import jwk, jwt
from ap2.sdk.mandate import MandateClient
from ap2.sdk.generated.open_payment_mandate import OpenPaymentMandate
from ap2.sdk.utils import compute_sha256_b64url
from ap2.sdk.generated.open_checkout_mandate import OpenCheckoutMandate

ROOT = Path(__file__).resolve().parents[1]
STATE = Path(os.environ.get('DELTA_STATE_DIR', ROOT / '.runtime/delta-works'))
STATE.mkdir(parents=True, exist_ok=True)
# Keep SDK evidence local to this isolated run; never return keys or chains in UI.
import ap2.sdk.mandate as _mandate
_mandate.LOG_FILE_PATH = str(STATE / 'ap2-operations.log')


def key(name):
    path = STATE / (name + '.jwk')
    if path.exists():
        value = jwk.JWK.from_json(path.read_text())
        if name == 'delta-agent':
            value.update(kid='delta-shopping-agent-key-1')
            (STATE / (name + '.pub')).write_text(value.export_public())
        return value
    value = jwk.JWK.generate(kty='EC', crv='P-256')
    value.update(kid='delta-shopping-agent-key-1' if name == 'delta-agent' else name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(value.export_private())
    (STATE / (name + '.pub')).write_text(value.export_public())
    return value


def public_key(name):
    return jwk.JWK.from_json((STATE / (name + '.pub')).read_text())


def sign(payload, signing_key):
    token = jwt.JWT(header={'alg': 'ES256', 'kid': signing_key.key_id}, claims=payload)
    token.make_signed_token(signing_key)
    return token.serialize()


def verify_jwt(token, signing_key):
    return json.loads(jwt.JWT(jwt=token, key=signing_key, algs=['ES256']).claims)


def verify_open(checkout_token, payment_token):
    client = MandateClient()
    issuer = mandate_issuer(checkout_token)
    from pydantic import ConfigDict,ValidationError
    class StandardCheckout(OpenCheckoutMandate):
        model_config=ConfigDict(extra='forbid')
    class StandardPayment(OpenPaymentMandate):
        model_config=ConfigDict(extra='forbid')
    try:
        checkout = client.verify(token=checkout_token, key_or_provider=issuer, payload_type=StandardCheckout, clock_skew_seconds=0).mandate_payload
        payment = client.verify(token=payment_token, key_or_provider=issuer, payload_type=StandardPayment, clock_skew_seconds=0).mandate_payload
    except ValidationError:raise ValueError('Mandate contains non-standard fields or unsupported constraints; request new approval') from None
    now = int(time.time())
    if not checkout.exp or not payment.exp or min(checkout.exp, payment.exp) <= now:
        raise ValueError('Authorization expired; request new approval.')
    return OpenCheckoutMandate.model_validate(checkout.model_dump()), OpenPaymentMandate.model_validate(payment.model_dump())


def digest(value):
    if not isinstance(value, str):
        value = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return compute_sha256_b64url(value)


def today():
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo('Europe/Amsterdam')).date()


def did_jwk(public):
    import base64
    if hasattr(public,'export_public'):public=json.loads(public.export_public())
    material={k:public[k] for k in ('kty','crv','x','y')}
    return 'did:jwk:'+base64.urlsafe_b64encode(json.dumps(material,separators=(',',':')).encode()).rstrip(b'=').decode()


def mandate_issuer(token):
    import base64
    first=token.split('~',1)[0].split('.')[0]
    header=json.loads(base64.urlsafe_b64decode(first+'='*((4-len(first)%4)%4)))
    if 'x5c' in header:
        from b2b_poc.certificates import verification_key
        claims=json.loads(base64.urlsafe_b64decode(token.split('~',1)[0].split('.')[1]+'==='))
        return verification_key(header,claims.get('iss',''))
    name=header.get('kid')
    issuers={'delta-wallet':'delta-wallet','delta-works-wallet-key-1':'delta-wallet','delta-user':'delta-user'}
    issuers[did_jwk(public_key('delta-wallet'))+'#0']='delta-wallet'
    if name not in issuers:raise ValueError('Untrusted mandate issuer')
    return public_key(issuers[name])
