// Human-readable projections of recorded mandate claims, never invented defaults.
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function requestTermsHTML(s,{language='nl',formatSpec}={}){
 const nl=language!=='en',t=(a,b)=>nl?a:b,scope=s.scope||{};
 const recorded=kind=>s.authorization?.[kind]||(s.mandates||[]).findLast(m=>m.kind===kind)?.payload;
 const checkout=recorded('open_checkout'),payment=recorded('open_payment');
 const constraint=(m,type)=>(m?.constraints||[]).find(c=>c.type===type);
 const money=(n,c='EUR')=>new Intl.NumberFormat(nl?'nl-NL':'en-IE',{style:'currency',currency:c}).format(n/100);
 const deliveryDate=n=>new Date(n).toLocaleString(nl?'nl-NL':'en-GB');
 const date=n=>new Date(n*1000).toLocaleString(nl?'nl-NL':'en-GB');
 const row=(label,value)=>`<div class="term-row"><dt>${esc(label)}</dt><dd>${value}</dd></div>`;
 const chips=values=>values.length?values.map(v=>`<span class="term-chip">${esc(v)}</span>`).join(' '):'—';
 const group=(title,badge,body,note='')=>`<section class="term-group"><div class="term-heading"><h3>${esc(title)}</h3><span class="term-source${badge==='AP2 · Open Checkout Mandate'?' term-source-checkout':badge==='AP2 · Open Payment Mandate'?' term-source-payment':''}">${esc(badge)}</span></div>${body}${note?`<p class="muted">${esc(note)}</p>`:''}</section>`;
 const merchants=constraint(checkout,'checkout.allowed_merchants')?.allowed;
 const lines=constraint(checkout,'checkout.line_items')?.items;
 const offers=(s.review?.options||s.comparisons||[]).filter(offer=>!offer.error).flatMap(offer=>offer.lines||[]);
 const productImage=requirement=>requirement.image_url||(requirement.acceptable_item_ids?.length?offers.find(line=>
  line.requirement_id===requirement.id&&requirement.acceptable_item_ids.includes(line.product?.item_id)
 )?.product?.image_url:undefined);
 const specs=(scope.requirements||[]).map(r=>{const image=productImage(r);return `<div class="term-product"><h4>${esc(r.name)}</h4>${image?.startsWith('/assets/products/')?`<img class="term-product-image" src="${esc(image)}" alt="">`:''}${Object.entries(r.product_identity?.identifiers||{}).map(([k,v])=>`<p class="muted">${esc(k.toUpperCase())}: ${esc(v)}</p>`).join('')}${Object.keys(r.specifications||{}).length?`<ul>${Object.entries(r.specifications).map(([k,v])=>`<li>${esc(formatSpec?formatSpec(k,v):k.replaceAll('_',' ')+': '+v)}</li>`).join('')}</ul>`:`<p class="muted">${t('Geen verdere producteisen vastgelegd','No further product requirements recorded')}</p>`}</div>`;}).join('');
 let purchase=checkout?`<dl class="term-list">${(lines||[]).map(r=>row(`${r.quantity} × ${scope.requirements?.find(x=>x.id===r.id)?.name||r.id}`,`<ul class="term-items">${(r.acceptable_items||[]).map(i=>`<li>${esc(i.title||i.id)} <small>${esc(i.id)}</small></li>`).join('')}</ul>`)).join('')}${row(t('Toegestane winkels','Allowed merchants'),chips((merchants||[]).map(m=>m.name||m.id)))}</dl>`:`<p class="muted">${t('Nog geen aankoopgoedkeuring ontvangen. De onderstaande opdracht is een voorstel.','No purchase authorization received yet. This request is a proposal.')}</p><dl class="term-list">${(scope.requirements||[]).map(r=>row(r.name,esc(r.qty)+' ×')).join('')}${row(t('Voorgestelde winkels','Proposed merchants'),chips((scope.allowed_merchant_ids||[]).map(m=>({dutch_office_store:'Dutch Office Store',tulip_office_store:'Tulip Office Store'}[m]||m))))}</dl>`;
 const merchantCheckout=(s.mandates||[]).findLast(m=>m.kind==='merchant_checkout')?.payload;
 const method=merchantCheckout?.fulfillment?.methods?.[0];
 const destination=method?.destinations?.find(d=>d.id===method.selected_destination_id);
 const address=destination||scope.shipping_address;
 const addressText=address?[address.street_address,address.postal_code,address.address_locality,address.address_country].filter(Boolean).join(', '):scope.delivery_address;
 const delivery=`<dl class="term-list">${row(t('Afleveradres','Delivery address'),esc(addressText||'—'))}${row(t('Gewenste uiterste leverdatum','Requested delivery deadline'),esc(scope.delivery_by||'—'))}${(method?.groups||[]).map(g=>{const o=g.options?.find(x=>x.id===g.selected_option_id);return o?row(t('Leveroptie van de winkel','Merchant delivery option'),esc(o.title)+(o.latest_fulfillment_time?'<br>'+esc(deliveryDate(o.latest_fulfillment_time)):'')):'';}).join('')}</dl>`;
 const search=group(t('Zoek criteria','Search criteria'),t('Zoekcriteria','Search criteria'),specs||'<p>—</p>',t('Producteisen voor de selectie van passende artikelen.','Product requirements for selecting suitable items.'));
 const allowed=group(t('Wat mag de agent bestellen?','What may the agent order?'),'AP2 · Open Checkout Mandate',purchase);
 const shipping=group(t('Waar en wanneer leveren?','Where and when to deliver?'),'UCP · Fulfillment',delivery,t('Leveringswensen uit je opdracht; na selectie ook de levering uit de winkelcheckout. Deze wensen zijn geen aparte beperkingen in het open aankoopmandaat.','Delivery preferences from your request; after selection, delivery from the merchant checkout too. These preferences are not separate constraints in the open checkout mandate.'));
 const workflow=group(t('Zoekperiode en monitoring','Search period and monitoring'),t('Agentinstellingen','Agent settings'),`<dl class="term-list">${row(t('Zoekwijze','Search mode'),scope.purchase_mode==='price_watch'?t('Wachten op een passende prijs','Wait for a matching price'):t('Direct zoeken','Search immediately'))}${scope.search_until?row(t('Zoeken tot en met','Search through'),esc(scope.search_until)):''}</dl>`);
 const amount=constraint(payment,'payment.amount_range'),payees=constraint(payment,'payment.allowed_payees')?.allowed,instruments=constraint(payment,'payment.allowed_payment_instruments')?.allowed;
 const payBody=payment?`<dl class="term-list">${amount?row(t('Valuta','Currency'),esc(amount.currency))+row(t('Maximum per betaling','Maximum per payment'),money(amount.max,amount.currency))+(amount.min!=null?row(t('Minimum per betaling','Minimum per payment'),money(amount.min,amount.currency)):''):''}${payees?row(t('Toegestane ontvangers','Allowed payees'),chips(payees.map(p=>p.name||p.id))):''}${instruments?row(t('Toegestane betaalmiddelen','Allowed payment instruments'),chips(instruments.map(i=>i.description||i.id))):''}</dl>`:`<p class="muted">${t('Nog geen betaalgoedkeuring ontvangen.','No payment authorization received yet.')}</p>${scope.budget_minor!=null?`<dl class="term-list">${row(t('Voorgesteld totaalbudget','Proposed total budget'),money(scope.budget_minor))}</dl>`:''}`;
 const reference=constraint(payment,'payment.reference');
 const binding=reference?.conditional_transaction_id?`<p class="muted">${t('Deze betaaltoestemming is gekoppeld aan de aankooptoestemming voor deze opdracht.','This payment authorization is linked to the purchase authorization for this request.')}</p>`:'';
 const recurrence=constraint(payment,'payment.agent_recurrence'),execution=constraint(payment,'payment.execution_date');
 const timing=payment?`<dl class="term-list">${recurrence?row(t('Frequentie','Frequency'),esc(recurrence.frequency))+(recurrence.max_occurrences!=null?row(t('Maximaal aantal betalingen','Maximum occurrences'),esc(recurrence.max_occurrences)):''):''}${execution?.not_before?row(t('Betalen vanaf','Pay from'),esc(execution.not_before)):''}${execution?.not_after?row(t('Betalen tot','Pay until'),esc(execution.not_after)):''}${payment.iat?row(t('Afgegeven op','Issued at'),esc(date(payment.iat))):''}${payment.exp?row(t('Betaaltoestemming geldig tot','Payment authorization valid until'),esc(date(payment.exp))):''}</dl>`:'';
 return `<section class="inline-card request-terms"><h2>${t('Zoekopdracht','Search assignment')}</h2>${search}${allowed}${shipping}${workflow}</section><section class="inline-card request-terms"><h2>${t('Budget en betaling','Budget & payment')}</h2>${group(t('Wat mag de agent betalen?','What may the agent pay?'),'AP2 · Open Payment Mandate',payBody+binding)}${timing?group(t('Wanneer mag de agent betalen?','When may the agent pay?'),'AP2',timing):''}</section>`;
}

const timelineDate=(timestamp,language)=>new Date(timestamp*1000).toLocaleString(language==='nl'?'nl-NL':'en-GB');
export function evidenceHTML(items,language="nl"){
 const t=(nl,en)=>language==="nl"?nl:en;
 const when=timestamp=>timelineDate(timestamp,language);
 const names={open_checkout:'Open Checkout Mandate',open_payment:'Open Payment Mandate',closed_checkout:'Closed Checkout Mandate',closed_payment:'Closed Payment Mandate',merchant_checkout:t('Checkout van de winkel','Merchant checkout'),checkout_chain:t('Delegatie aankoop','Checkout delegation'),payment_chain:t('Delegatie betaling','Payment delegation'),checkout_receipt:t('Bestelbevestiging','Checkout receipt'),payment_receipt:t('Betaalbewijs','Payment receipt'),receipt:t('Bestel- en betaaloverzicht','Order and payment summary')};return items.map(m=>`<details class="evidence-item" data-evidence="${esc(m.id)}"><summary><strong>${esc(names[m.kind]||m.kind)}</strong><span>${esc(m.status)}</span></summary><small>${when(m.created_at)}</small><pre>${esc(JSON.stringify(m.payload,null,2))}</pre></details>`).join('');}
export function timelineHTML(s,events,language="nl"){
 const nl=()=>language==="nl",t=(a,b)=>nl()?a:b,when=timestamp=>timelineDate(timestamp,language);
 const steps=events.map(n=>({...n,at:n.action_at??n.created,evidence:[]}));
 if(s.requester.submitted_at)steps.unshift({at:s.requester.submitted_at,actor:s.requester.name,label_nl:'Aanvraag verstuurd',label_en:'Request submitted',evidence:[]});
 const stages={open_checkout:['wallet:partially_approved'],open_payment:['wallet:approved'],closed_checkout:['ordered'],merchant_checkout:['ordered'],checkout_chain:['ordered'],closed_payment:['paid','payment_pending','payment_failed'],payment_chain:['paid','payment_pending','payment_failed'],checkout_receipt:['ordered'],payment_receipt:['paid','payment_failed'],receipt:['ordered','paid']};
 for(const m of s.mandates||[]){
  let step=(stages[m.kind]||[]).map(kind=>steps.find(n=>n.kind===kind)).find(Boolean);
  if(!step){step={at:m.created_at,actor:t('Systeem','System'),label_nl:'Mandaat of bewijs vastgelegd',label_en:'Mandate or evidence recorded',evidence:[]};steps.push(step);}
  step.evidence.push(m);
 }
 steps.sort((a,b)=>a.at-b.at);
 return steps.length?`<ol class="request-timeline">${steps.map(n=>`<li><time>${when(n.at)}</time><p><strong>${esc(n.actor||t('Systeem','System'))}</strong> · ${esc(nl()?n.label_nl:n.label_en)}</p>${evidenceHTML(n.evidence,language)}</li>`).join('')}</ol>`:`<p>${t('Nog geen verdere updates','No further updates')}</p>`;
}
