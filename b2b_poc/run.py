"""Supervise only this POC's processes; preserve all runtime evidence."""
import os
import json
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from b2b_poc.protocol import STATE, key


def main():
    from b2b_poc.payment_psp import validate_config
    validate_config()  # Refuse misconfigured PSP mode; never fall back to mock payments.
    for port in (5180,5190,8090,8091,8092,8093,8094):
        with socket.socket() as sock:
            if sock.connect_ex(('127.0.0.1',port))==0:
                raise SystemExit(f'Port {port} is occupied. No existing process was stopped.')
    key('delta-agent')
    from b2b_poc.wallet_client import service_secret
    service_secret()
    children=[];logs=[]
    def stop(*_):
        for child in children:
            child.terminate()
        for child in children:
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill()
        for log in logs:log.close()
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
    try:
        for mid,port in [('dutch_office_store',8091),('tulip_office_store',8092)]:
            log=open(STATE/(mid+'.log'),'a');logs.append(log)
            env={**os.environ,'OFFICE_MERCHANT_ID':mid,'OFFICE_MERCHANT_PORT':str(port)}
            children.append(subprocess.Popen([sys.executable,'-m','b2b_poc.merchant'],env=env,stdout=log,stderr=log))
        for role,port in [('provider',8093),('processor',8094)]:
            log=open(STATE/(role+'.log'),'a');logs.append(log)
            env={**os.environ,'DELTA_PAYMENT_ROLE':role}
            children.append(subprocess.Popen([sys.executable,'-m','uvicorn','b2b_poc.payment_demo:app','--host','127.0.0.1','--port',str(port)],env=env,stdout=log,stderr=log))
        for name,args in [('business-wallet',['-m','uvicorn','b2b_poc.wallet_web:app','--host','127.0.0.1','--port','5190']),('shopping-web',['-m','uvicorn','b2b_poc.web:app','--host','127.0.0.1','--port','5180']),('shopping-mcp',['-m','b2b_poc.mcp_server'])]:
            log=open(STATE/(name+'.log'),'a');logs.append(log)
            children.append(subprocess.Popen([sys.executable,*args],stdout=log,stderr=log))
        for _ in range(80):
            if any(c.poll() is not None for c in children):raise RuntimeError('A service exited; inspect local runtime logs')
            try:
                with urllib.request.urlopen('http://127.0.0.1:5180/health',timeout=1) as response:
                    if response.status==200:break
            except Exception:time.sleep(.25)
        else:raise RuntimeError('Shopping Agent did not become ready')
        print('Delta Works — Shopping Agent: http://localhost:5180',flush=True)
        print('Delta Works — Business Wallet: http://localhost:5190',flush=True)
        print('Shopping MCP: http://127.0.0.1:8090/mcp',flush=True)
        print('Merchants MCP: http://127.0.0.1:8091/mcp and http://127.0.0.1:8092/mcp',flush=True)
        print('Ctrl+C stops only these services. Existing state is preserved.',flush=True)
        while True:
            if any(c.poll() is not None for c in children):raise RuntimeError('A service exited; inspect local runtime logs')
            time.sleep(1)
    except KeyboardInterrupt:pass
    finally:stop()

if __name__=='__main__':main()
