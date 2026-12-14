import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../static/requester.js',import.meta.url),'utf8');
const context={document:{documentElement:{},querySelector:()=>null},Intl,Date,encodeURIComponent};
vm.createContext(context);vm.runInContext(source.replace(/^import .*;\n/,'').replace('export const portal=','globalThis.portal='),context);
const terms=fs.readFileSync(new URL('../static/request-terms.js',import.meta.url),'utf8');
Object.assign(context,vm.runInNewContext(terms.replaceAll('export function','function')+'\n({evidenceHTML,timelineHTML});'));
const draft={id:'s',history:[{kind:'welcome'},{kind:'quick_brief'}]};
assert.equal(context.portal.history(draft).length,2);
assert.equal(context.portal.confirmation(draft),'');
const sent={...draft,requester:{submitted_at:100,chat_cutoff:2},history:[...draft.history,{kind:'authorization'},{kind:'psp_payment'},{kind:'order'},{kind:'delivery'}]};
assert.equal(context.portal.history(sent).length,2);
assert.equal(sent.history.length,6,'Filtering chat must retain full audit history');
assert.ok(!context.portal.history(sent).some(m=>m.kind==='delivery'));
const html=context.portal.confirmation(sent);
assert.ok(html.includes('Aanvraag verstuurd'));assert.ok(html.includes('data-my-request="s"'));
assert.ok(!html.includes('checkout'));assert.ok(!html.includes('Business Wallet →'));
console.log('Requester chat retains drafting history and one submission link, without later payment/delivery updates.');
const nodes=new Map();
context.document.querySelector=selector=>{if(!nodes.has(selector))nodes.set(selector,{hidden:true,textContent:'',innerHTML:'',setAttribute(k,v){this[k]=v;}});return nodes.get(selector);};
vm.runInContext("me={name:'Sophie Bakker'};notes=[{id:'n',session_id:'s',created:100,label_nl:'Bestelling bevestigd',label_en:'Order confirmed',read_at:null}];rows=[{id:'s',title:'2 stoelen'}];header();",context);
assert.equal(nodes.get('#home-new-request').textContent,'Nieuwe opdracht');
vm.runInContext("options={language:()=> 'en'};header();",context);
assert.equal(nodes.get('#home-new-request').textContent,'New request');
assert.equal(nodes.get('#home-orders').textContent,'My requests');
vm.runInContext("options={language:()=> 'nl'};header();",context);
assert.equal(nodes.get('#notification-badge').hidden,false);assert.equal(nodes.get('#notification-badge').textContent,1);
assert.ok(nodes.get('#notification-bell')['aria-label'].includes('ongelezen'));
vm.runInContext('renderBell()',context);
assert.ok(nodes.get('#notification-panel').innerHTML.includes('Bestelling bevestigd'));
vm.runInContext('notes[0].read_at=100;header()',context);assert.equal(nodes.get('#notification-badge').hidden,true);
const proof=context.evidenceHTML([{id:'m',kind:'open_payment',status:'signed',created_at:100,payload:{note:'<script>unsafe</script>'}}]);
assert.ok(!proof.includes('Mandaten en bewijs'));assert.ok(proof.includes('Open Payment Mandate'));
assert.ok(!proof.includes('<script>unsafe'));assert.ok(proof.includes('&lt;script&gt;'));
context.chosenView=null;context.selectView=v=>{context.chosenView=v;};
vm.runInContext("options={setView:selectView};detailId='old-detail';portal.openOrders();",context);
assert.equal(context.chosenView,'orders');assert.equal(nodes.get('#notification-panel').hidden,true);
assert.equal(vm.runInContext('detailId',context),null);
vm.runInContext("options={language:()=> 'nl'};detailId=null;rows=[{id:'draft',title:'Testconcept',status:'draft',created_at:100,can_delete:true},{id:'sent',title:'Ingediend',status:'approval_pending',created_at:100,can_delete:false}];",context);
await vm.runInContext('renderOrders()',context);
const list=nodes.get('#requester-panel').innerHTML;
assert.ok(list.includes('data-delete-draft="draft"'));
assert.ok(!list.includes('data-delete-draft="sent"'));

const timeline=context.timelineHTML({requester:{name:'Sophie',submitted_at:10},mandates:[
 {id:'checkout',kind:'open_checkout',created_at:20,payload:{}},
 {id:'payment',kind:'open_payment',created_at:30,payload:{}},
 {id:'closed',kind:'closed_payment',created_at:40,payload:{}},
 {id:'legacy',kind:'unknown_proof',created_at:25,payload:{}}]},[
 {kind:'wallet:partially_approved',created:20,actor:'Emma',label_nl:'Aankoop goedgekeurd'},
 {kind:'wallet:approved',created:30,actor:'Mark',label_nl:'Betaling goedgekeurd'},
 {kind:'payment_pending',created:40,actor:'Shopping Agent',label_nl:'Wacht op betaling'}]);
assert.equal((timeline.match(/data-evidence=/g)||[]).length,4,'Every piece of evidence appears exactly once');
assert.ok(timeline.indexOf('Aankoop goedgekeurd')<timeline.indexOf('Open Checkout Mandate'));
assert.ok(timeline.indexOf('Open Checkout Mandate')<timeline.indexOf('Betaling goedgekeurd'));
assert.ok(timeline.indexOf('Betaling goedgekeurd')<timeline.indexOf('Open Payment Mandate'));
assert.ok(timeline.indexOf('Wacht op betaling')<timeline.indexOf('Closed Payment Mandate'));
assert.ok(!timeline.includes('Testbetaling bevestigd'),'Closed payment credential must not imply a successful payment');
assert.ok(timeline.includes('unknown_proof'),'Unmapped historic evidence remains accessible');
