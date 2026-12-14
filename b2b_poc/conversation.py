"""Bind conversational action requests to real application state, not prose."""
import re

REVIEW_REQUESTS={'toon aankoopvoorwaarden','bekijk aankoopvoorwaarden','review purchase conditions','prepare authorization',
 'maak maar aan','maak het maar aan','maak aan','stel maar op','maak het mandaat aan','maak een mandaat aan',
 'maak het aankoopmandaat aan','stel het aankoopmandaat op','prepare the mandate','create the mandate','go ahead'}


def claims_action(nl,en):
    text=(nl+' '+en).casefold()
    mandate=bool(re.search(r'mandaat|mandaten|mandate',text))
    past=bool(re.search(r'aangemaakt|klaargezet|gegenereerd|ondertekend|created|generated|signed|prepared|ready',text))
    return (mandate and past) or bool(re.search(r'inkoop is.*bevestigd|bestelling is.*geplaatst|order (?:has been|is).*placed|payment (?:has been|is).*processed',text))


def wants_review(text,last_assistant=''):
    normalized=re.sub(r'\s+',' ',text.strip().casefold()).rstrip('.! ')
    if normalized in REVIEW_REQUESTS:return True
    return normalized in {'ja','ja graag','doe maar','yes','yes please'} and bool(re.search(r'mandaat|mandate|aankoopvoorwaarden|purchase conditions',last_assistant.casefold()))


def format_eur(value,nl=False):
    amount=f'{value/100:,.2f}'
    if nl:amount=amount.translate(str.maketrans({',':'.','.':','}))
    return '€'+amount


async def prepare_review(session_id,text):
    from b2b_poc import agent
    try:
        result=await agent.review(session_id)
    except ValueError as exc:
        s=agent.read(session_id)
        s['history'].append({'role':'user','text':text})
        eligible=[c for c in s.get('comparisons',[]) if not c.get('error')]
        over=[c for c in eligible if not c.get('within_budget')]
        if over and not any(c.get('within_budget') for c in eligible):
            cheapest=min(over,key=lambda c:c['total_minor'])
            cap=s['scope']['budget_minor'];price=cheapest['total_minor'];name=cheapest['merchant']['name']
            nl=f"Ik heb nog geen mandaten aangemaakt. Het passende aanbod bij {name} kost {format_eur(price,True)} inclusief btw en bezorging, boven je budget van {format_eur(cap,True)}. Wil je een ander model kiezen, je budget aanpassen of wachten op een prijsdaling?"
            en=f"No mandates have been created. The matching offer at {name} costs {format_eur(price)}, including VAT and delivery, above your {format_eur(cap)} budget. Would you like another model, a different budget, or to wait for a price drop?"
        elif str(exc).startswith('Please specify:'):
            missing=str(exc)[len('Please specify:'):].strip()
            names={'width_cm':'breedte','depth_cm':'diepte','height_adjustable':'zit-sta-keuze','desk_height_min_cm':'minimale werkhoogte','desk_height_max_cm':'maximale werkhoogte',
                   'seat_height_min_cm':'minimale zithoogte','seat_height_max_cm':'maximale zithoogte','seat_depth_cm':'zitdiepte','max_load_kg':'draagvermogen','chair_use':'stoelgebruik',
                   'explicitly allowed stores':'expliciet toegestane winkels','total budget including VAT and delivery':'totaalbudget inclusief btw en bezorging','full Netherlands delivery address':'volledig afleveradres','future delivery deadline':'uiterste leverdatum','products and quantities':'producten en aantallen'}
            nl_missing=missing
            for key in sorted(names,key=len,reverse=True):nl_missing=nl_missing.replace(key,names[key])
            nl='Ik heb nog geen mandaten aangemaakt. Voor een controleerbare aankoopopdracht ontbreken nog: '+nl_missing+'. Kun je dit aanvullen?'
            en='No mandates have been created. The purchase brief still needs: '+missing+'. Could you provide this?'
        else:
            nl='Ik heb geen mandaten aangemaakt: de opdracht voldoet nog niet aan alle voorwaarden. Kies een passend aanbod of pas de eisen aan. Voor TRUEWERK kan ik alleen zoeken en vergelijken.'
            en='No mandates have been created: the brief does not yet meet all conditions. Choose a suitable offer or adjust the requirements. TRUEWERK supports search and comparison only.'
        agent.add_message(s,nl,en)
        agent.save(s)
        return agent.public(s)
    s=agent.read(session_id);s['history'].append({'role':'user','text':text});agent.save(s)
    if result['status']=='awaiting_payment':
        agent.add_message(s,'Het open checkout mandate bestaat al. Voor betaling is nog je afzonderlijke betaalakkoord nodig. Open de business wallet om de betaalvoorwaarden apart goed te keuren.',
            'The open checkout mandate already exists. Your separate payment approval is still required. Open the business wallet to approve payment separately.')
        agent.save(s);return agent.public(s)
    if result['status']=='authorized':return agent.public(s)
    return agent.conversation_event(session_id,'review',{'review':result['review'],'review_hash':result['review_hash']})
