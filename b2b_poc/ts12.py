"""Isolated TS12 1.0.1 payment-binding experiment; no payment execution.

Based on EU TS12, CC BY 4.0, sections 3, 4:
https://github.com/eu-digital-identity-wallet/eudi-doc-standards-and-technical-specifications/blob/main/docs/technical-specifications/ts12-electronic-payments-SCA-implementation-with-wallet.md
This is not a PSP-issued SCA attestation or a regulatory SCA compliance claim.
"""
import json,secrets,time,logging
from b2b_poc import mobile_wallet as m,wallet_core as core
TYPE='urn:eudi:sca:payment:1'
MANDATE_TYPE='urn:eudi:sca:emandate:1'

def vct():return m.base_url()+'/mobile/types/sca-test'
def schema():
    return {'type':'object','required':['transaction_id','payee','currency','amount'],'additionalProperties':False,'properties':{
        'transaction_id':{'type':'string'},'payee':{'type':'object','required':['name','id'],'additionalProperties':False,'properties':{'name':{'type':'string'},'id':{'type':'string'}}},
        'currency':{'type':'string','const':'EUR'},'amount':{'type':'number','minimum':0}}}
def metadata():
    labels=[(['transaction_id'],4,'Testreferentie','Test reference','Testreferenz'),(['payee','name'],1,'Ontvanger','Payee','Empfänger'),(['payee','id'],3,'Testontvanger-ID','Test payee ID','Testempfänger-ID'),(['amount'],1,'Bedrag','Amount','Betrag'),(['currency'],1,'Valuta','Currency','Währung')]
    def localized(nl,en,de):return [{'lang':lang,'value':text} for lang,text in [('nl',nl),('en',en),('de',de)]]
    result={'vct':vct(),'name':'TEST · Delta Works TS12 SCA','description':'Test credential for transaction binding. No bank account or payment authority.',
        'category':'urn:eu:europa:ec:eudi:sua:sca',
        'display':[{'lang':lang,'name':'TEST · Delta Works TS12 SCA'} for lang in ('en','nl','de')],
        'transaction_data_types':{TYPE:{'schema':schema(),'claims':[{'path':['payload',*path],'visualisation':level,'display':[{'lang':lang,'label':label} for lang,label in [('nl',nl),('en',en),('de',de)]]} for path,level,nl,en,de in labels],
            'ui_labels':{'affirmative_action_label':localized('Bevestig testbetaling','Confirm test payment','Testzahlung bestätigen'),'denial_action_label':localized('Annuleren','Cancel','Abbrechen'),'transaction_title':localized('TEST · Geen echte betaling','TEST · No actual payment','TEST · Keine echte Zahlung'),'security_hint':localized('Alleen een cryptografische test. Er wordt geen geld overgemaakt.','Cryptographic test only. No money will be transferred.','Nur kryptografischer Test. Es wird kein Geld überwiesen.')}}}}


    mandate_labels=[(['transaction_id'],4,'Testreferentie','Test reference','Testreferenz'),(['purpose'],1,'Opdracht en voorwaarden','Assignment and conditions','Auftrag und Bedingungen'),(['end_date'],2,'Geldig tot','Valid until','Gültig bis')]
    result['transaction_data_types'][MANDATE_TYPE]={'schema':mandate_schema(),'claims':[{'path':['payload',*path],'visualisation':level,'display':[{'lang':lang,'label':label} for lang,label in [('nl',nl),('en',en),('de',de)]]} for path,level,nl,en,de in mandate_labels],
        'ui_labels':{'affirmative_action_label':localized('Bevestig testopdracht','Confirm test assignment','Testauftrag bestätigen'),'denial_action_label':localized('Annuleren','Cancel','Abbrechen'),'transaction_title':localized('TEST · Begrensde opdracht','TEST · Bounded assignment','TEST · Begrenzter Auftrag'),'security_hint':localized('Dit test alleen de weergave en cryptografische binding. Er wordt niets besteld of betaald.','Display and cryptographic binding test only. Nothing is ordered or paid.','Nur Anzeige und kryptografische Bindung testen. Keine Bestellung oder Zahlung.')}}
    return result


def mandate_schema():
    return {'type':'object','required':['transaction_id','purpose'],'additionalProperties':False,'properties':{'transaction_id':{'type':'string','minLength':1,'maxLength':36},'purpose':{'type':'string','minLength':1,'maxLength':1000},'end_date':{'type':'string','format':'date-time'}}}


def mandate_payload():
    from datetime import datetime,timedelta,timezone
    now=datetime.now(timezone.utc)
    delivery=(now+timedelta(days=14)).date().isoformat()
    text=('TEST: GEEN BESTELLING OF BETALING.\n'
        'Opdracht aan de Shopping Agent van Delta Works: zoek 2 zwarte bureaustoelen voor dagelijks kantoorwerk. '
        'Eisen: verstelbare zithoogte 42-54 cm, zitdiepte 48 cm, draagvermogen minimaal 120 kg, lendensteun en verstelbare armsteunen.\n'
        'Alleen Dutch Office Store en Tulip Office Store. Kies de goedkoopste passende aanbieding. '
        'Maximaal EUR 1.500 totaal, inclusief btw en bezorging. Eén bestelling bij één leverancier. '
        'Geen vervangende producten en geen deellevering.\n'
        'Bezorgadres: Demo Havenstraat 10, 3011 AA Rotterdam, Nederland. Uiterste leverdatum: '+delivery+'. '
        'Deze opdracht is 24 uur geldig. Betaling vereist afzonderlijke toestemming.\n'
        'Dit is uitsluitend een test van de opdrachtweergave en het ondertekenen; er wordt niets uitgevoerd.')
    return {'transaction_id':'TEST-'+secrets.token_hex(8),'purpose':text,'end_date':(now+timedelta(hours=24)).isoformat()}


def start(user_id,mode='payment'):

    if mode not in ('payment','mandate','mandate_minimal'):raise ValueError('Unknown TS12 test mode')
    if user_id not in ('buyer','approver'):raise ValueError('Select a test credential holder')
    now=int(time.time());id=secrets.token_urlsafe(32);state=secrets.token_urlsafe(32)
    transaction={'type':TYPE,'credential_ids':['sca'],'transaction_data_hashes_alg':['sha-256'],'payload':{'transaction_id':'TEST-'+secrets.token_hex(8),'payee':{'name':'TEST · Dutch Office Store','id':'urn:delta-works:test-payee:dutch-office-store'},'currency':'EUR','amount':1.23}}
    if mode in ('mandate','mandate_minimal'):
        payload=mandate_payload()
        if mode=='mandate_minimal':
            payload={'transaction_id':payload['transaction_id'],'purpose':'TEST: geen bestelling of betaling uitvoeren. Opdracht aan de Shopping Agent van Delta Works: zoek 2 zwarte bureaustoelen bij Dutch Office Store of Tulip Office Store, maximaal EUR 1.500 inclusief btw en bezorging. Betaling vereist afzonderlijke toestemming.'}
        transaction.update(type=MANDATE_TYPE,payload=payload)
    import jsonschema
    jsonschema.validate(transaction['payload'],mandate_schema() if mode in ('mandate','mandate_minimal') else schema())
    request={'client_id':'x509_san_dns:'+m.urlparse(m.base_url()).hostname,'response_type':'vp_token','response_mode':'direct_post','response_uri':m.base_url()+'/mobile/response',
        'nonce':secrets.token_urlsafe(32),'state':state,'transaction_data':[m.encoded(transaction)],
        'dcql_query':{'credentials':[{'id':'sca','format':'dc+sd-jwt','meta':{'vct_values':[vct()]},'claims':[{'path':['demo_subject']},{'path':['pan_last_four']},{'path':['scheme']}]}]},
        'client_metadata':{'vp_formats_supported':{'dc+sd-jwt':{'sd-jwt_alg_values':['ES256'],'kb-jwt_alg_values':['ES256']}}}}
    s={'purpose':'ts12_mandate_test' if mode in ('mandate','mandate_minimal') else 'ts12_test','test_variant':mode,'request':request,'request_id':'','user_id':user_id,'created_at':now,'expires':now+300,'status':'pending','stage':'test'}
    with core.db() as c:
        m.put(c,id,'presentation',s);m.put(c,state,'response',{'expires':s['expires'],'id':id});core.event(c,'ts12_test_requested','',user_id,{'type':transaction['type'],'payment_execution':False})
    return {'id':id,'authorization_uri':'openid4vp://?'+m.urlencode({'client_id':request['client_id'],'request_uri':m.base_url()+'/mobile/request/'+id}),'expires_at':s['expires'],'test':True}

def complete(id,vp_token):
    with core.db() as c:
        c.execute('BEGIN IMMEDIATE');s=m.get(c,id,'presentation')
        if s.get('purpose') not in ('ts12_test','ts12_mandate_test') or s['status']!='pending':raise ValueError('Invalid TS12 test session')
        if not isinstance(vp_token,dict) or set(vp_token)!={'sca'} or not isinstance(vp_token['sca'],list) or len(vp_token['sca'])!=1 or not isinstance(vp_token['sca'][0],str):raise ValueError('One SCA presentation required')
        token=vp_token['sca'][0];value=m.unpack(token,'sca_test',s,c,require_transaction=False)
        if value.get('demo_subject')!='urn:delta-works:test-person:'+s['user_id']:raise ValueError('Wrong SCA test holder')
        proof=m.decode(token.split('~')[-1].split('.')[1]) # Signature already checked by unpack.
        if proof.get('transaction_data_hashes')!=[m.hashed(s['request']['transaction_data'][0])] or proof.get('transaction_data_hashes_alg','sha-256')!='sha-256':raise ValueError('TS12 transaction binding missing or incorrect')
        limitations=[]
        if 'response_mode' not in proof:limitations.append('missing_response_mode')
        elif proof['response_mode']!=s['request']['response_mode']:raise ValueError('TS12 response_mode incorrect')
        jti=proof.get('jti')
        if 'jti' not in proof:limitations.append('missing_jti')
        elif not isinstance(jti,str) or not 16<=len(jti)<=256:raise ValueError('TS12 invalid jti')
        methods={'knowledge':{'pin_less_than_6_digits','pin_6_or_more_digits','passphrase_less_than_8_chars','passphrase_8_to_11_chars','passphrase_12_or_more_chars','pattern','other'},'possession':{'key_in_remote_wscd','key_in_local_external_wscd','key_in_local_internal_wscd','key_in_local_native_wscd','other'},'inherence':{'fingerprint_device','fingerprint_external','face_device','face_external','other'}}
        categories=set()
        if 'amr' not in proof:limitations.append('missing_amr')
        else:
            amr=proof['amr']
            if not isinstance(amr,list):raise ValueError('Invalid TS12 amr')
            for entry in amr:
                if not isinstance(entry,dict) or len(entry)!=1:raise ValueError('Invalid TS12 amr')
                category,method=next(iter(entry.items()))
                if category not in methods or method not in methods[category]:raise ValueError('Unsupported TS12 authentication method')
                categories.add(category)
            if len(categories)<2:raise ValueError('TS12 requires two authentication categories when amr is supplied')
        proof_id=m.hashed('ts12:'+value['jti']+':'+(jti or s['request']['nonce']))
        if c.execute('SELECT 1 FROM mobile_objects WHERE id=? AND kind=?',(proof_id,'ts12_proof')).fetchone():raise ValueError('TS12 proof replay')
        m.put(c,proof_id,'ts12_proof',{'expires':value['exp']})
        s['status']='ts12_mandate_test_verified' if s['purpose']=='ts12_mandate_test' else 'ts12_test_verified';s['proof']=token;s['result']={'transaction_binding':True,'signature_verified':True,'proof_hash':m.hashed(token),'authentication_categories':sorted(categories),'limitations':limitations,'ts12_response_fields_complete':not limitations,'transaction_type':m.decode(s['request']['transaction_data'][0])['type'],'payment_executed':False,'order_executed':False}
        m.put(c,id,'presentation',s);core.event(c,s['status'],'',s['user_id'],{**s['result'],'dcql_query':s['request']['dcql_query']})
    logging.getLogger('uvicorn.error').info('TS12 test verified: transaction_binding=True; payment_executed=False')
    return {'status':s['status']}
