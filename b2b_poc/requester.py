"""Sophie demo identity, owned workspaces and durable in-app notifications."""
import hashlib
import json
import secrets
import time
from fastapi import HTTPException
from b2b_poc.merchant import db

PERSON={'id':'sophie','name':'Sophie Bakker','role_nl':'Medewerker','role_en':'Employee','organization':'Delta Works','demo':True,'wallet_access':False}


def schema(c):
    c.execute('CREATE TABLE IF NOT EXISTS requester_deleted (session_id TEXT PRIMARY KEY,user_id TEXT,deleted_at INTEGER)')
    c.execute('CREATE TABLE IF NOT EXISTS requester_accounts (token TEXT PRIMARY KEY,user_id TEXT,expires INTEGER)')
    c.execute('CREATE TABLE IF NOT EXISTS requester_workspaces (session_id TEXT PRIMARY KEY,user_id TEXT,created INTEGER,submitted INTEGER,cutoff INTEGER)')
    c.execute('CREATE TABLE IF NOT EXISTS requester_events (id TEXT PRIMARY KEY,session_id TEXT,user_id TEXT,event_key TEXT,created INTEGER,label_nl TEXT,label_en TEXT,read_at INTEGER,UNIQUE(session_id,event_key))')


def login():
    token=secrets.token_urlsafe(32)
    with db() as c:
        schema(c);c.execute('INSERT INTO requester_accounts VALUES (?,?,?)',(token,PERSON['id'],int(time.time())+43200))
    return token


def user(request):
    with db() as c:
        schema(c)
        row=c.execute('SELECT user_id FROM requester_accounts WHERE token=? AND expires>?',(request.cookies.get('shopping-demo-session',''),int(time.time()))).fetchone()
    if not row:raise HTTPException(401,'Demo-login required')
    return PERSON.copy()


def owns(sid,uid='sophie'):
    with db() as c:
        schema(c);return c.execute('SELECT 1 FROM requester_workspaces WHERE session_id=? AND user_id=? AND session_id NOT IN (SELECT session_id FROM requester_deleted)',(sid,uid)).fetchone() is not None


def assign(sid,uid='sophie'):
    from b2b_poc import agent
    s=agent.read(sid)
    if s['status']=='deleted' or is_deleted(sid):raise HTTPException(404,'Unknown draft')
    with db() as c:
        schema(c)
        old=c.execute('SELECT user_id FROM requester_workspaces WHERE session_id=?',(sid,)).fetchone()
        if old and old['user_id']!=uid:raise HTTPException(403,'Workspace belongs to another requester')
        c.execute('INSERT OR IGNORE INTO requester_workspaces VALUES (?,?,?,NULL,NULL)',(sid,uid,int(time.time())))
        capture(c,s)
    return enrich(agent.public(s),uid)


def capture(c,s):
    schema(c)
    owner=c.execute('SELECT * FROM requester_workspaces WHERE session_id=?',(s['id'],)).fetchone()
    if not owner:return
    if not owner['submitted'] and s.get('wallet_request_id'):
        c.execute('UPDATE requester_workspaces SET submitted=?,cutoff=? WHERE session_id=?',(int(time.time()),next((i for i,m in enumerate(s['history']) if m.get('kind') in ('authorization','monitoring','psp_payment','mollie_payment','order','delivery')),len(s['history'])),s['id']))
        event(c,s['id'],owner['user_id'],'submitted','Aanvraag verstuurd','Request submitted',read=True)
    if not (owner['submitted'] or s.get('wallet_request_id')):return
    labels={'partially_approved':('Aankoop goedgekeurd; betaalgoedkeuring volgt','Purchase approved; payment approval follows'),
        'approved':('Aankoop en betaling goedgekeurd','Purchase and payment approved'),
        'rejected':('Aanvraag afgewezen','Request rejected'),'revoked':('Toestemming ingetrokken','Authorization revoked'),
        'expired':('Goedkeuring verlopen','Approval expired'),'cancelled':('Aanvraag geannuleerd','Request cancelled')}
    w=s.get('wallet_status')
    if w in labels and (w not in ('partially_approved','approved') or not s.get('wallet_approvals')):
        event(c,s['id'],owner['user_id'],'wallet:'+w,*labels[w])
    for approval in s.get('wallet_approvals',[]):
        if approval['stage']=='checkout':event(c,s['id'],owner['user_id'],'wallet:partially_approved','Aankoop goedgekeurd','Purchase approved')
        if approval['stage']=='payment':event(c,s['id'],owner['user_id'],'wallet:approved','Betaling goedgekeurd','Payment approved')
    if s['status']=='payment_pending':event(c,s['id'],owner['user_id'],'payment_pending','Betaling wacht op afronding in de Business Wallet','Payment awaits completion in the Business Wallet')
    if s['status']=='payment_failed':event(c,s['id'],owner['user_id'],'payment_failed','Betaling niet afgerond','Payment not completed')
    if s['status']=='completed':
        if s.get('order',{}).get('payment_result',{}).get('status')=='paid':
            event(c,s['id'],owner['user_id'],'paid','Testbetaling bevestigd','Test payment confirmed')
        event(c,s['id'],owner['user_id'],'ordered','Bestelling bevestigd','Order confirmed')
    delivery=s.get('delivery',{}).get('status')
    if delivery in ('shipped','delivered'):
        event(c,s['id'],owner['user_id'],'delivery:'+delivery,*({'shipped':('Demo-bestelling verzonden','Demo order shipped'),'delivered':('Demo-bestelling bezorgd','Demo order delivered')}[delivery]))


def event(c,sid,uid,key,nl,en,read=False):
    now=int(time.time());eid=hashlib.sha256((sid+':'+key).encode()).hexdigest()
    c.execute('INSERT OR IGNORE INTO requester_events VALUES (?,?,?,?,?,?,?,?)',(eid,sid,uid,key,now,nl,en,now if read else None))
    if key in ('wallet:partially_approved','wallet:approved') and (nl,en) in (('Aankoop goedgekeurd','Purchase approved'),('Betaling goedgekeurd','Payment approved')):
        c.execute('UPDATE requester_events SET label_nl=?,label_en=? WHERE id=?',(nl,en,eid))


def enrich(s,uid='sophie'):
    with db() as c:
        schema(c);r=c.execute('SELECT * FROM requester_workspaces WHERE session_id=? AND user_id=?',(s['id'],uid)).fetchone()
    if r:s['requester']={**PERSON,'created_at':r['created'],'submitted_at':r['submitted'],'chat_cutoff':r['cutoff'],'can_delete':deletable(s,r['submitted'])}
    return s


def status(s):
    if s['status']=='completed':return s.get('delivery',{}).get('status','confirmed')
    if s['status'] in ('payment_pending','payment_failed','authorized','awaiting_payment'):return s['status']
    if s.get('wallet_status') in ('rejected','revoked','expired','cancelled'):return s['wallet_status']
    if s.get('wallet_request_id'):return 'approval_pending'
    return s['status']


def orders(uid='sophie'):
    from b2b_poc import agent
    with db() as c:
        schema(c)
        rows=c.execute('SELECT s.data,w.created,w.submitted FROM sessions s JOIN requester_workspaces w ON w.session_id=s.id WHERE w.user_id=? ORDER BY w.created DESC,w.rowid DESC',(uid,)).fetchall()
    result=[]
    for row in rows:
        s=agent.read(json.loads(row['data'])['id'])
        if s['status'] in ('reset','deleted'):continue
        req=s['scope'].get('requirements',[])
        result.append({'id':s['id'],'title':' · '.join(str(r['qty'])+' × '+r['name'] for r in req) or 'Nieuwe aankoopopdracht',
            'created_at':row['created'],'status':status(s),'budget_minor':s['scope'].get('budget_minor'),
            'amount_minor':s.get('order',{}).get('amount_due',s.get('order',{}).get('amount_charged')),
            'merchant':s.get('order',{}).get('merchant'),'submitted':bool(s.get('wallet_request_id')), 'can_delete':deletable(s,row['submitted'])})
    return result


def notifications(uid='sophie'):
    with db() as c:
        schema(c)
        records=c.execute('SELECT e.*,s.data FROM requester_events e JOIN sessions s ON s.id=e.session_id WHERE e.user_id=? AND e.event_key!=? ORDER BY e.created DESC,e.rowid DESC',(uid,'submitted')).fetchall()
    result=[]
    for row in records:
        item={k:row[k] for k in ('id','session_id','created','label_nl','label_en','read_at')}
        item['kind']=row['event_key']
        item.update(action_actor(json.loads(row['data']),row['event_key']))
        if item['actor_type']=='demo_person' and row['event_key'] in ('wallet:partially_approved','wallet:approved'):
            item['label_nl'],item['label_en']=(('Aankoop goedgekeurd','Purchase approved') if row['event_key']=='wallet:partially_approved' else ('Betaling goedgekeurd','Payment approved'))
        result.append(item)
    rank={'wallet:partially_approved':1,'wallet:approved':2,'payment_pending':3,'paid':4,'ordered':5,'delivery:shipped':6,'delivery:delivered':7}
    return sorted(result,key=lambda n:(n.get('action_at',n['created']),rank.get(n['kind'],0)),reverse=True)


def action_actor(s,event_key):
    # Prefer the verified wallet sync snapshot. Retained wallet records can enrich
    # older events; never infer who entered a card at the external PSP.
    approvals=s.get('wallet_approvals',[])
    action=s.get('wallet_action')
    if not approvals and s.get('wallet_request_id') and event_key.startswith('wallet:'):
        try:
            from b2b_poc import wallet_core
            record=wallet_core.read(s['wallet_request_id'])
            if record['session_id']==s['id']:
                approvals=record.get('approvals',[]);action=record.get('status_action')
        except ValueError:pass
    stage={'wallet:partially_approved':'checkout','wallet:approved':'payment'}.get(event_key)
    if stage:
        approval=next((a for a in approvals if a['stage']==stage),None)
        if approval:return {'actor':approval['name'],'actor_type':'demo_person','action_at':approval['signed_at']}
        return {'actor':'Business Wallet','actor_type':'system'}
    if event_key in ('wallet:rejected','wallet:revoked','wallet:cancelled'):
        if action:
            from b2b_poc.wallet_core import USERS
            actor=next((u['name'] for u in USERS if u['id']==action['user_id']),None)
            if actor:return {'actor':actor,'actor_type':'demo_person','action_at':action['at']}
        return {'actor':'Business Wallet','actor_type':'system'}
    if event_key=='wallet:expired':return {'actor':'Systeem','actor_type':'system'}
    if event_key=='paid':return {'actor':s.get('order',{}).get('payment_result',{}).get('provider','PSP').title(),'actor_type':'psp'}
    if event_key.startswith('delivery:'):return {'actor':'Demo-leveringssimulator','actor_type':'simulation'}
    return {'actor':'Shopping Agent','actor_type':'agent'}


def mark_read(eid,uid='sophie'):
    with db() as c:
        schema(c)
        row=c.execute('SELECT 1 FROM requester_events WHERE id=? AND user_id=?',(eid,uid)).fetchone()
        if not row:raise HTTPException(404,'Unknown notification')
        c.execute('UPDATE requester_events SET read_at=COALESCE(read_at,?) WHERE id=? AND user_id=?',(int(time.time()),eid,uid))


def deletable(s, submitted_at=None):
    return s.get('status') in ('draft','stopped') and not submitted_at and not any(s.get(k) for k in ('wallet_request_id','mandate_id','authorization','order','review'))


def is_deleted(sid):
    with db() as c:
        schema(c)
        return c.execute('SELECT 1 FROM requester_deleted WHERE session_id=?',(sid,)).fetchone() is not None


def delete_draft(sid,uid='sophie'):
    with db() as c:
        schema(c);c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT s.data,w.submitted FROM sessions s JOIN requester_workspaces w ON w.session_id=s.id WHERE s.id=? AND w.user_id=?',(sid,uid)).fetchone()
        if not row:raise HTTPException(404,'Unknown draft')
        if c.execute('SELECT 1 FROM requester_deleted WHERE session_id=?',(sid,)).fetchone():return {'ok':True}
        s=json.loads(row['data'])
        if not deletable(s,row['submitted']):raise HTTPException(409,'Only an unsubmitted draft can be removed')
        c.execute('INSERT INTO requester_deleted VALUES (?,?,?)',(sid,uid,int(time.time())))
        s['status']='deleted'
        c.execute('UPDATE sessions SET data=? WHERE id=?',(json.dumps(s),sid))
    return {'ok':True}



def deleted_by(sid,uid):
    with db() as c:
        schema(c)
        return c.execute('SELECT 1 FROM requester_deleted WHERE session_id=? AND user_id=?',(sid,uid)).fetchone() is not None
