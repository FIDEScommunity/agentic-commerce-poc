"""Authenticated loopback adapter; the shopping agent never loads wallet signing keys."""
import os,secrets
from pathlib import Path
import httpx
from b2b_poc.protocol import STATE
SECRET_FILE=STATE/'wallet-service-auth'

def service_secret():
    if not SECRET_FILE.exists():
        try:
            fd=os.open(SECRET_FILE,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            with os.fdopen(fd,'w') as f:f.write(secrets.token_urlsafe(48))
        except FileExistsError:pass
    return SECRET_FILE.read_text()

def call(method,path,data=None):
    with httpx.Client(timeout=15) as client:
        r=client.request(method,'http://127.0.0.1:5190/service'+path,json=data,headers={'Authorization':'Bearer '+service_secret()})
    if r.is_error:raise ValueError(r.json().get('detail','Wallet service unavailable'))
    return r.json()
