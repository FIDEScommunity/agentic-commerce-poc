"""Local test PKI for the organization issuer. Never a qualified seal.

The public root is pinned locally; external wallets must explicitly trust it.
"""
import base64
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from jwcrypto import jwk
from b2b_poc.protocol import STATE


def issuer_identifier():
    origin=os.environ.get('DELTA_MOBILE_BASE_URL','http://localhost:5190').rstrip('/')
    parsed=urlparse(origin)
    if parsed.path or parsed.query or parsed.fragment or parsed.username or not parsed.hostname or (parsed.scheme!='https' and origin not in ('http://localhost:5190','http://127.0.0.1:5190')):
        raise ValueError('Issuer requires an HTTPS origin (loopback allowed for tests)')
    return origin+'/mobile'


def ensure():
    from b2b_poc import wallet_core as core
    core.WALLET_STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    root_path=core.WALLET_STATE/'test-root.pem'
    leaf_path=core.WALLET_STATE/'organization-certificate.pem'
    now=datetime.now(timezone.utc)
    ca_key=serialization.load_pem_private_key(core.private_key('delta-test-ca').export_to_pem(private_key=True,password=None),password=None)
    if root_path.exists():
        root=x509.load_pem_x509_certificate(root_path.read_bytes())
    else:
        name=x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME,'Delta Works TEST'),x509.NameAttribute(NameOID.COMMON_NAME,'Delta Works Demo Root CA - NOT FOR PRODUCTION')])
        root=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=3650)).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).add_extension(x509.KeyUsage(digital_signature=False,content_commitment=False,key_encipherment=False,data_encipherment=False,key_agreement=False,key_cert_sign=True,crl_sign=True,encipher_only=False,decipher_only=False),critical=True).sign(ca_key,hashes.SHA256()))
        root_path.write_bytes(root.public_bytes(serialization.Encoding.PEM))
    identifier=issuer_identifier()
    key=core.private_key('delta-wallet')
    public=serialization.load_pem_public_key(key.export_to_pem())
    leaf=x509.load_pem_x509_certificate(leaf_path.read_bytes()) if leaf_path.exists() else None
    if leaf is None or identifier not in leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.UniformResourceIdentifier) or leaf.not_valid_after_utc<now+timedelta(days=91) or leaf.public_key().public_numbers()!=public.public_numbers():
        name=x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME,'Delta Works'),x509.NameAttribute(NameOID.COMMON_NAME,'Delta Works Demo Issuer - TEST')])
        leaf=(x509.CertificateBuilder().subject_name(name).issuer_name(root.subject).public_key(public).serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=365)).add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True).add_extension(x509.KeyUsage(digital_signature=True,content_commitment=True,key_encipherment=False,data_encipherment=False,key_agreement=False,key_cert_sign=False,crl_sign=False,encipher_only=False,decipher_only=False),critical=True).add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(identifier),x509.DNSName(urlparse(identifier).hostname)]),critical=False).sign(ca_key,hashes.SHA256()))
        leaf_path.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    (STATE/'delta-wallet-ca.pem').write_bytes(root.public_bytes(serialization.Encoding.PEM))
    return leaf,root


def signing_header():
    leaf,root=ensure()
    return {'kid':'delta-works-wallet-key-1','x5c':[base64.b64encode(c.public_bytes(serialization.Encoding.DER)).decode() for c in (leaf,root)]}


def verification_key(header,issuer=None):
    """Validate the supplied two-cert chain against our pinned root and org key."""
    try:
        chain=header['x5c']
        if not isinstance(chain,list) or len(chain)!=2:raise ValueError()
        leaf,root=[x509.load_der_x509_certificate(base64.b64decode(c,validate=True)) for c in chain]
        pinned=x509.load_pem_x509_certificate((STATE/'delta-wallet-ca.pem').read_bytes())
        if root.fingerprint(hashes.SHA256())!=pinned.fingerprint(hashes.SHA256()):raise ValueError()
        now=datetime.now(timezone.utc)
        for cert in (leaf,root):
            if not cert.not_valid_before_utc<=now<cert.not_valid_after_utc:raise ValueError()
        if not root.extensions.get_extension_for_class(x509.BasicConstraints).value.ca or leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:raise ValueError()
        if not root.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign or not leaf.extensions.get_extension_for_class(x509.KeyUsage).value.digital_signature:raise ValueError()
        if leaf.issuer!=root.subject:raise ValueError()
        root.public_key().verify(root.signature,root.tbs_certificate_bytes,ec.ECDSA(root.signature_hash_algorithm))
        root.public_key().verify(leaf.signature,leaf.tbs_certificate_bytes,ec.ECDSA(leaf.signature_hash_algorithm))
        key=jwk.JWK.from_pyca(leaf.public_key())
        pinned_key=jwk.JWK.from_json((STATE/'delta-wallet.pub').read_text())
        if key.thumbprint()!=pinned_key.thumbprint():raise ValueError()
        if issuer is not None and issuer not in leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.UniformResourceIdentifier):raise ValueError()
        return key
    except Exception as exc:
        raise ValueError('Untrusted or invalid organization test certificate') from exc


def info():
    leaf,root=ensure()
    return {'subject':leaf.subject.rfc4514_string(),'issuer':leaf.issuer.rfc4514_string(),'valid_from':leaf.not_valid_before_utc.isoformat(),'valid_until':leaf.not_valid_after_utc.isoformat(),'sha256':leaf.fingerprint(hashes.SHA256()).hex(),'root_sha256':root.fingerprint(hashes.SHA256()).hex(),'test':True}


def create_mandate(payload):
    from ap2.sdk.sdjwt import common
    from ap2.sdk.disclosure_metadata import DisclosureMetadata
    from b2b_poc import wallet_core as core
    claims=common.selectively_disclosable_claims(common.delegate_claims_from_model(payload),DisclosureMetadata.from_model(payload))
    claims['iss']=issuer_identifier()
    return common.issue_sd_jwt(claims=claims,issuer_key=core.private_key('delta-wallet'),header_params=signing_header(),add_decoy_claims=False,serialization_format='compact').sd_jwt_issuance
