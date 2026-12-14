"""Deterministic entry and model guidance for ordinary furniture conversations."""
import re
from b2b_poc.models import Scope,Requirement,requirements

CHAIR_TYPES={
 'office_task':('Bureaustoel','Office chair','Voor werken aan een bureau','For desk work'),
 'visitor':('Bezoekersstoel','Visitor chair','Voor bezoekers en ontvangstruimtes','For visitors and reception areas'),
 'meeting':('Vergaderstoel','Meeting chair','Voor vergaderruimtes','For meeting rooms'),
 'multipurpose':('Multifunctionele stoel','Multipurpose chair','Voor wisselend gebruik','For mixed use'),
 'drafting':('Hoge werkstoel','Drafting chair','Voor een hoge werktafel','For a high work surface')}

TABLE_TYPES={
 'desk':('Bureau','Office desk','Voor een individuele werkplek','For an individual workspace'),
 'sit_stand':('Zit-stabureau','Sit-stand desk','Voor afwisselend zitten en staan','For alternating sitting and standing'),
 'meeting':('Vergadertafel','Meeting table','Voor samen vergaderen','For meetings'),
 'bench':('Gedeelde werktafel','Bench desk','Voor meerdere werkplekken','For shared workspaces'),
 'executive':('Directiebureau','Executive desk','Voor een ruime individuele werkplek','For a spacious individual workspace')}

async def guide_models(session_id):
    from b2b_poc import agent
    s=agent.read(session_id);reqs=requirements(Scope.model_validate(s['scope']))
    if s['status']!='draft' or not reqs or any(r.category not in ('chairs','desks') for r in reqs):return None
    pending=[r for r in reqs if not r.acceptable_item_ids]
    if not pending:return None
    req=next((r for r in pending if r.category=='chairs' and not r.specifications.get('chair_use')),None)
    if req:
        cats=await agent.catalogs()
        available={p['specifications'].get('chair_use') for cat in cats for p in cat.get('products',[]) if p['category']=='chairs' and p.get('stock',0)>=req.qty}
        options=[{'id':id,'nl':v[0],'en':v[1],'description_nl':v[2],'description_en':v[3]} for id,v in CHAIR_TYPES.items() if id in available]
        agent.add_message(s,f'Waarvoor wil je de {req.qty} stoel(en) gebruiken? Kies eerst een type. Daarna laat ik passende modellen zien met kleur, opties en maten; je kiest nog geen winkel.',
            f'What will you use the {req.qty} chair(s) for? Choose a type first. Then I will show matching models with their colors, options and dimensions; no store is selected.',
            'chair_type',{'revision':s['revision'],'requirement_id':req.id,'options':options})
        agent.save(s);return agent.public(s)
    table=next((r for r in pending if r.category=='desks' and not r.specifications.get('table_use')),None)
    if table:
        cats=await agent.catalogs()
        available={p['specifications'].get('table_use') for cat in cats for p in cat.get('products',[]) if p['category']=='desks' and p.get('stock',0)>=table.qty}
        options=[{'id':id,'nl':v[0],'en':v[1],'description_nl':v[2],'description_en':v[3]} for id,v in TABLE_TYPES.items() if id in available]
        agent.add_message(s,'Wat voor tafel zoek je? Kies eerst het gebruik of type. Daarna kies je een concreet model met kleur, afmetingen en opties.',
            'What kind of table do you need? Choose its use or type first. Then choose a specific model with color, dimensions and options.',
            'chair_type',{'subject':'table','revision':s['revision'],'requirement_id':table.id,'options':options})
        agent.save(s);return agent.public(s)
    return await agent.discover(session_id)

async def choose_table_type(session_id,revision,requirement_id,table_use):
    from b2b_poc import agent
    s=agent.read(session_id)
    if s['revision']!=revision or s['status']!='draft':raise ValueError('Review changed; use the current choices')
    if table_use not in TABLE_TYPES:raise ValueError('Unknown table type')
    reqs=requirements(Scope.model_validate(s['scope']))
    req=next((r for r in reqs if r.id==requirement_id and r.category=='desks'),None)
    if not req:raise ValueError('Unknown table requirement')
    req.specifications['table_use']=table_use;req.acceptable_item_ids=[]
    agent.update_scope(session_id,{'requirements':[r.model_dump() for r in reqs]})
    return await agent.discover(session_id)

async def choose_type(session_id,revision,requirement_id,chair_use):
    from b2b_poc import agent
    s=agent.read(session_id)
    if s['revision']!=revision or s['status']!='draft':raise ValueError('Review changed; use the current choices')
    if chair_use not in CHAIR_TYPES:raise ValueError('Unknown chair type')
    reqs=requirements(Scope.model_validate(s['scope']))
    req=next((r for r in reqs if r.id==requirement_id and r.category=='chairs'),None)
    if not req:raise ValueError('Unknown chair requirement')
    req.specifications['chair_use']=chair_use;req.acceptable_item_ids=[]
    agent.update_scope(session_id,{'requirements':[r.model_dump() for r in reqs]})
    return await agent.discover(session_id)

async def control(session_id,text):
    from b2b_poc import agent
    normalized=re.sub(r'[^\w\s]',' ',text.casefold())
    normalized=re.sub(r'\s+',' ',normalized).strip()
    stop=re.fullmatch(r'(?:(?:geeft niet|ok|oke|oké|okay|no worries|never mind|nevermind) )*(?:stop(?: maar)?|laat maar|laat het maar|annuleer(?: maar)?|cancel(?: it)?|stop here|laten we stoppen)',normalized)
    if not stop:return None
    s=agent.read(session_id);s['history'].append({'role':'user','text':text})
    if s['status']=='completed':
        agent.add_message(s,'Prima, ik stop hier. De al geplaatste bestelling blijft bestaan.',
            'Of course, I will stop here. The order already placed remains in effect.')
    else:
        agent.revoke(s);s['status']='stopped';s['revision']+=1
        agent.add_message(s,'Prima, ik stop met deze aanvraag. Ik ga hiervoor niets meer bestellen.',
            'Of course, I have stopped this request. I will not place an order for it.')
    agent.save(s);return agent.public(s)

async def handle(session_id,text):
    from b2b_poc import agent
    s=agent.read(session_id)
    text_normal=re.sub(r'\s+',' ',text.lower().strip()).rstrip('.!? ')
    reqs=requirements(Scope.model_validate(s['scope']))
    acknowledgement=re.sub(r'[,;:😉🙂😊)]+','',text_normal).strip()
    if acknowledgement in {'ok jammer','oke jammer','oké jammer','jammer','helaas','ah jammer','oh jammer','dat is jammer','okay too bad','oh well','too bad','thats a shame',"that's a shame",'bedankt','dank je','dankjewel','thanks','thank you'}:
        s['history'].append({'role':'user','text':text})
        thanks=acknowledgement in {'bedankt','dank je','dankjewel','thanks','thank you'}
        agent.add_message(s,'Graag gedaan!' if thanks else 'Ja, jammer inderdaad.',
            "You're welcome!" if thanks else 'Yes, a shame indeed.')
        agent.save(s);return agent.public(s)
    replacement=re.fullmatch(r'(?:doe|neem|geef)(?: dan)?(?: maar)? (\d+|een) (tafel|tafels|bureau|bureaus|stoel|stoelen|bureaustoel|bureaustoelen)',text_normal)
    replacement_en=re.fullmatch(r'(?:then )?(?:let\'s get|lets get|give me|i will have) (\d+|a|one) (tables?|desks?|chairs?) instead',text_normal)
    if replacement or replacement_en:
        number,noun=(replacement or replacement_en).groups()
        if reqs or s['status']=='stopped':
            agent.revoke(s)
            s['scope']=Scope().model_dump(mode='json');s['revision']+=1
            agent.save(s);reqs=[]
        text_normal=('ik wil ' if replacement else 'i want ')+number+' '+noun
    if s['status']=='stopped' and re.search(r'\b(stoel|stoelen|tafel|tafels|bureau|bureaus|chair|chairs|table|tables|desk|desks)\b',text_normal):
        s['scope']=Scope().model_dump(mode='json');s['status']='draft';s['revision']+=1;agent.save(s);reqs=[]
    if s['status']!='draft' or s.get('wallet_request_id'):return None
    capability=re.fullmatch(r'(?:kan ik|kunnen we|kan ik hier|kunnen we hier|kan ik ook|kunnen we ook) (tafel|tafels|bureau|bureaus|stoel|stoelen|bureaustoel|bureaustoelen) (?:kopen|bestellen)',text_normal)
    capability_en=re.fullmatch(r'(?:can i|can we|can i also|can we also) (?:buy|order) (tables?|desks?|chairs?|office chairs?)',text_normal)
    general_nl=re.fullmatch(r'(?:kan ik|kunnen we) (?:(?:ook|hier|dan) )?(.{1,100}?) (?:bestellen|kopen)',text_normal)
    general_en=re.fullmatch(r'(?:can i|can we) (?:also )?(?:buy|order) (.{1,100})',text_normal)
    if (general_nl or general_en) and not (capability or capability_en):
        product=(general_nl or general_en)[1]
        # Known local and search-only product families continue through their
        # normal guidance. Unknown names are checked against actual catalog data.
        known=re.search(r'\b(stoel|stoelen|bureaustoel|bureaustoelen|tafel|tafels|bureau|bureaus|vergadertafel|vergadertafels|zit-stabureau|chairs?|tables?|desks?|meubilair|furniture|kleding|werkkleding|bedrijfskleding|werkbroek|werkbroeken|clothes|clothing|workwear|pants|jackets?|shirts?)\b',product)
        if not known:
            cats=await agent.catalogs()
            available=[cat for cat in cats if not cat.get('error')]
            terms=set(re.findall(r'[\w-]+',product))
            matching=any(terms.intersection(set(re.findall(r'[\w-]+',(p['name']+' '+p['category']).casefold()))) for cat in available for p in cat.get('products',[]))
            if not matching:
                s['history'].append({'role':'user','text':text})
                if len(available)!=len(cats):
                    agent.add_message(s,f'Ik help je graag met inkopen, maar ik kan op dit moment niet controleren welke aangesloten leveranciers {product} verkopen.',
                        f'I am happy to help with purchasing, but I cannot currently check which connected suppliers sell {product}.')
                else:
                    agent.add_message(s,f'Ik help je graag met inkopen, maar op dit moment heb ik geen toegang tot leveranciers die {product} verkopen.',
                        f'I am happy to help with purchasing, but I currently do not have access to suppliers selling {product}.')
                agent.save(s);return agent.public(s)
    if not reqs and (capability or capability_en):
        noun=(capability or capability_en)[1]
        text_normal=('ik wil ' if capability else 'i want ')+noun
    # Only fully recognized simple requests bypass the language model. Richer
    # requests retain their explicit constraints through the regular extractor.
    table_match=re.fullmatch(r'(?:(?:ik wil|ik zoek|ik wil graag|ik zoek naar|ik heb|i want|i need|i would like) )?(\d+|een|one|a|an) (tafel|tafels|bureau|bureaus|vergadertafel|vergadertafels|zit-stabureau|zit-stabureaus|tables?|desks?|meeting tables?|sit-stand desks?)(?: (?:kopen|bestellen|nodig|buy|please))?',text_normal)
    if not reqs and table_match:
        number,kind=table_match.groups();qty=1 if number in ('een','one','a','an') else int(number)
        explicit='meeting' if 'vergader' in kind or 'meeting' in kind else 'sit_stand' if 'zit-sta' in kind or 'sit-stand' in kind else None
        req=Requirement(id='tables',category='desks',name=('Tafel' if qty==1 else 'Tafels') if s['language']=='nl' else ('Table' if qty==1 else 'Tables'),qty=qty,specifications={'table_use':explicit} if explicit else {})
        agent.update_scope(session_id,{'requirements':[req.model_dump()]})
        s=agent.read(session_id);s['history'].append({'role':'user','text':text});agent.save(s)
        return await guide_models(session_id)
    match=re.fullmatch(r'(?:(?:ik wil|ik zoek|ik wil graag|ik zoek naar|ik heb|i want|i need|i would like) )?(\d+|een|one|a|an) (bureaustoel|bureaustoelen|stoel|stoelen|office chairs?|chairs?)(?: (?:kopen|bestellen|nodig|buy|please))?',text_normal)
    if not reqs and match:
        number,kind=match.groups();qty=1 if number in ('een','one','a','an') else int(number)
        explicit_office='bureau' in kind or 'office' in kind
        req=Requirement(id='chairs',category='chairs',name=('Stoel' if qty==1 else 'Stoelen') if s['language']=='nl' else ('Chair' if qty==1 else 'Chairs'),qty=qty,specifications={'chair_use':'office_task'} if explicit_office else {})
        agent.update_scope(session_id,{'requirements':[req.model_dump()]})
        s=agent.read(session_id);s['history'].append({'role':'user','text':text});agent.save(s)
        return await guide_models(session_id)
    last=next((m for m in reversed(s['history']) if m['role']=='assistant'),{})
    if not reqs and last.get('kind')=='table_quantity' and re.fullmatch(r'\d+|een|one',text_normal):
        return await handle(session_id,('ik wil ' if s['language']=='nl' else 'i want ')+text_normal+' '+last['data']['noun'])
    if not reqs and re.fullmatch(r'(?:ik wil|ik zoek|i want|i need) (tafel|tafels|bureau|bureaus|table|tables|desk|desks)(?: kopen| bestellen)?',text_normal):
        noun='tafels' if s['language']=='nl' else 'tables'
        s['history'].append({'role':'user','text':text})
        agent.add_message(s,'Ja, ik kan je helpen tafels of bureaus te bestellen voor Delta Works. Hoeveel heb je nodig? Daarna kiezen we het type en het model.',
            'Yes, I can help you order tables or desks for Delta Works. How many do you need? Then we will choose the type and model.', 'table_quantity',{'noun':noun})
        agent.save(s);return agent.public(s)
    if not reqs and last.get('kind')=='chair_quantity' and re.fullmatch(r'\d+|een|one',text_normal):
        return await handle(session_id,('ik wil ' if s['language']=='nl' else 'i want ')+text_normal+' '+last['data']['noun'])
    if not reqs and re.fullmatch(r'(?:ik wil|ik zoek|i want|i need) (?:graag )?(stoel|stoelen|bureaustoel|bureaustoelen|chair|chairs|office chair|office chairs)(?: kopen| bestellen)?',text_normal):
        noun='bureaustoelen' if 'bureau' in text_normal else 'office chairs' if 'office' in text_normal else 'stoelen' if s['language']=='nl' else 'chairs'
        s['history'].append({'role':'user','text':text})
        agent.add_message(s,'Hoeveel stoelen wil je kopen? Daarna kiezen we het type en het model.',
            'How many chairs would you like to buy? Then we will choose the type and model.', 'chair_quantity',{'noun':noun})
        agent.save(s);return agent.public(s)
    if last.get('kind')=='price_decision' and text_normal in ('wacht op prijsdaling','wachten op een prijsdaling','wait for a price drop'):
        agent.add_message(s,'Kies in de kaart hieronder eerst tot en met welke dag de agent mag zoeken. Er start nog geen aankoop.',
            'First choose the last search day in the card below. No purchase starts yet.', 'price_decision',last['data'])
        agent.save(s);return agent.public(s)

    if last.get('kind')=='chair_type' and last['data'].get('subject')=='table':
        aliases={'bureau':'desk','office desk':'desk','zit-stabureau':'sit_stand','sit-stand desk':'sit_stand','vergadertafel':'meeting','meeting table':'meeting','gedeelde werktafel':'bench','bench desk':'bench','directiebureau':'executive','executive desk':'executive'}
        if text_normal in aliases:
            s['history'].append({'role':'user','text':text});agent.save(s)
            return await choose_table_type(session_id,s['revision'],last['data']['requirement_id'],aliases[text_normal])
    if last.get('kind')=='chair_type' and last['data'].get('subject')!='table':
        aliases={'bureaustoel':'office_task','voor bureauwerk':'office_task','voor mijn bureau':'office_task','office chair':'office_task','bezoekersstoel':'visitor','visitor chair':'visitor','vergaderstoel':'meeting','meeting chair':'meeting','multifunctionele stoel':'multipurpose','multipurpose chair':'multipurpose','hoge werkstoel':'drafting','drafting chair':'drafting'}
        if text_normal in aliases:
            s['history'].append({'role':'user','text':text});agent.save(s)
            return await choose_type(session_id,s['revision'],last['data']['requirement_id'],aliases[text_normal])
    if last.get('kind')=='purchase_preferences' and last['data']['revision']==s['revision']:
        if last['data']['stage']=='budget':
            amount=re.fullmatch(r'(?:maximaal |max |budget |€\s*)?(\d+(?:[.,]\d{1,2})?)(?: euro| euros| eur)?',text_normal)
            if amount:
                s['history'].append({'role':'user','text':text});agent.save(s)
                return await agent.purchase_preferences(session_id,s['revision'],budget_minor=round(float(amount[1].replace(',','.'))*100))
        if last['data']['stage']=='stores':
            stores={'dutch office store':['dutch_office_store'],'tulip office store':['tulip_office_store'],'beide winkels':['dutch_office_store','tulip_office_store'],'beide':['dutch_office_store','tulip_office_store'],'both stores':['dutch_office_store','tulip_office_store']}
            if text_normal in stores:
                s['history'].append({'role':'user','text':text});agent.save(s)
                return await agent.purchase_preferences(session_id,s['revision'],allowed_merchant_ids=stores[text_normal])
    return None
