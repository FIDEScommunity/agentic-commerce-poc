"""Durable, paginated mandate index independent of the active conversation."""
import json
import time
from b2b_poc.merchant import db


def schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS mandate_audit (
        id TEXT PRIMARY KEY, session_id TEXT NOT NULL, mandate_id TEXT,
        kind TEXT NOT NULL, status TEXT NOT NULL, created_at INTEGER NOT NULL,
        summary TEXT NOT NULL, merchants TEXT NOT NULL, search_text TEXT NOT NULL, payload TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS audit_date ON mandate_audit(created_at DESC,id DESC)')
    conn.execute('CREATE INDEX IF NOT EXISTS audit_session ON mandate_audit(session_id,created_at DESC)')


def retain(conn, session, events):
    schema(conn)
    scope=session.get('scope',{})
    summary=', '.join(f"{r['qty']} × {r['name']}" for r in scope.get('requirements',[])) or 'Delta Works'
    merchants=sorted({p['merchant_id'] for p in session.get('selections',[])})
    for event in events:
        payload=json.dumps(event['payload'],ensure_ascii=False)
        search=' '.join([event['id'],session['id'],event.get('mandate_id') or '',event['kind'],summary,*merchants,payload]).casefold()
        conn.execute('''INSERT INTO mandate_audit VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET status=excluded.status''',
            (event['id'],session['id'],event.get('mandate_id'),event['kind'],event['status'],event['created_at'],summary,json.dumps(merchants),search,payload))


def migrate():
    from b2b_poc.agent import mandate_audit
    with db() as conn:
        schema(conn)
        for row in conn.execute('SELECT data FROM sessions').fetchall():
            session=json.loads(row['data'])
            retain(conn,session,mandate_audit(session))


def expire(conn):
    conn.execute("UPDATE mandate_audit SET status='expired' WHERE status='signed' AND CAST(json_extract(payload,'$.exp') AS INTEGER)<=?",(int(time.time()),))


def search(q='',session_id='',kind='',status='',merchant='',sort='newest',page=1,page_size=25,date_from='',date_to='',allowed_sessions=None):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    clauses=[];args=[]
    if allowed_sessions is not None:
        clauses.append('session_id IN ('+','.join('?' for _ in allowed_sessions)+')' if allowed_sessions else '0')
        args.extend(allowed_sessions)
    for field,value in [('session_id',session_id),('kind',kind),('status',status)]:
        if value:clauses.append(field+'=?');args.append(value)
    if merchant:clauses.append('EXISTS (SELECT 1 FROM json_each(merchants) WHERE value=?)');args.append(merchant)
    # All words must match, including literal %/_; no SQL wildcard interpretation.
    for word in q.casefold().split():
        clauses.append('instr(search_text,?)>0');args.append(word)
    for value,operator,end in [(date_from,'>=',False),(date_to,'<',True)]:
        if value:
            day=datetime.strptime(value,'%Y-%m-%d').replace(tzinfo=ZoneInfo('Europe/Amsterdam'))
            if end:day+=timedelta(days=1)
            clauses.append('created_at'+operator+'?');args.append(int(day.timestamp()))
    where=' WHERE '+' AND '.join(clauses) if clauses else ''
    direction='ASC' if sort=='oldest' else 'DESC'
    page=max(1,page);page_size=min(100,max(1,page_size))
    with db() as conn:
        expire(conn)
        total=conn.execute('SELECT count(*) FROM mandate_audit'+where,args).fetchone()[0]
        page=min(page,max(1,(total+page_size-1)//page_size))
        rows=conn.execute('SELECT id,session_id,mandate_id,kind,status,created_at,summary,merchants FROM mandate_audit'+where+f' ORDER BY created_at {direction},rowid {direction} LIMIT ? OFFSET ?',args+[page_size,(page-1)*page_size]).fetchall()
        facets={field:[r[0] for r in conn.execute('SELECT DISTINCT '+field+' FROM mandate_audit ORDER BY '+field)] for field in ('kind','status')}
        facets['merchants']=[r[0] for r in conn.execute('SELECT DISTINCT value FROM mandate_audit,json_each(merchants) ORDER BY value')]
    items=[{**dict(row),'merchants':json.loads(row['merchants'])} for row in rows]
    return {'items':items,'total':total,'page':page,'page_size':page_size,'facets':facets}


def detail(event_id):
    with db() as conn:
        expire(conn)
        row=conn.execute('SELECT * FROM mandate_audit WHERE id=?',(event_id,)).fetchone()
    if row is None:raise ValueError('Unknown audit record')
    return {**{k:row[k] for k in ('id','session_id','mandate_id','kind','status','created_at','summary')},'merchants':json.loads(row['merchants']),'payload':json.loads(row['payload'])}
