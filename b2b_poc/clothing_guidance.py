"""Supplier-neutral clothing intake; merchant data supplies later variant options."""
import re
from b2b_poc import truewerk

PRODUCTS={
 'werkbroek':'work pants','werkbroeken':'work pants','broeken':'pants','broek':'pants','pants':'pants','trousers':'pants',
 'regenjas':'rain jacket','regenjassen':'rain jacket','jassen':'jacket','jas':'jacket','jacket':'jacket','jackets':'jackets',
 'polo':'polo','polos':'polos','shirt':'shirt','shirts':'shirts','werkshirt':'work shirt','werkshirts':'work shirts',
 'overalls':'overalls','overall':'overalls','shorts':'shorts','korte broek':'shorts','hoodie':'hoodie','hoodies':'hoodies',
 'handschoenen':'gloves','gloves':'gloves','sokken':'socks','socks':'socks'}

def identify(text):
    for word in sorted(PRODUCTS,key=len,reverse=True):
        if re.search(r'(?<!\w)'+re.escape(word)+r'(?!\w)',text):return PRODUCTS[word]
    return None

async def handle(session_id,text):
    from b2b_poc import agent
    s=agent.read(session_id)
    if s['status']!='draft' or s.get('wallet_request_id'):return None
    normalized=re.sub(r'\s+',' ',text.casefold()).strip().rstrip('.!? ')
    broad=bool(re.search(r'\b(kleding|werkkleding|bedrijfskleding|clothing|workwear|apparel)\b',normalized))
    category=identify(normalized)
    last=next((m for m in reversed(s['history']) if m['role']=='assistant'),{})
    awaiting=last.get('kind')=='clothing_guidance'
    # Avoid capturing unrelated follow-ups just because an old clothing search exists.
    if not (broad or category or awaiting):return None
    if awaiting and normalized in ('stop','stop maar','laat maar'):return None
    previous=s.get('clothing_request',{})
    query=category or (previous.get('query') if awaiting else None)
    s['history'].append({'role':'user','text':text})
    if not query:
        s['clothing_request']={'stage':'type'}
        agent.add_message(s,'Ik help je graag de juiste kleding te vinden. Wat voor kleding zoek je en waarvoor wil je die gebruiken?',
            'I can help you find the right clothing. What kind of clothing do you need, and what will you use it for?', 'clothing_guidance',{'stage':'type'})
    else:
        # These are explicit search terms, not a fixed product attribute schema.
        terms=truewerk.safe_query(normalized)
        category_terms=set(query.split())|{'work','wear','workwear','clothing'}
        extra=[word for word in terms.split() if word not in category_terms]
        skip=normalized in ('geen voorkeur','geen specifieke eisen','toon modellen','laat modellen zien','laat maar zien','no preference','show models','show me models')
        answered_use=awaiting and previous.get('stage')=='use'
        if not extra and not skip and not answered_use:
            s['clothing_request']={'stage':'use','query':query}
            agent.add_message(s,'Waarvoor ga je deze kleding gebruiken? Denk aan binnen- of buitenwerk en warm, koud of nat weer. Zijn er eigenschappen die je belangrijk vindt, zoals bewegingsvrijheid of bescherming?',
                'What will you use this clothing for? Consider indoor or outdoor work and warm, cold or wet weather. Are any properties important, such as freedom of movement or protection?',
                'clothing_guidance',{'stage':'use'})
        else:
            query=truewerk.safe_query(query+' '+' '.join(extra))
            s['clothing_request']={'stage':'models','query':query}
            agent.save(s)
            return agent.search_clothing(session_id,query)
    agent.save(s);return agent.public(s)
