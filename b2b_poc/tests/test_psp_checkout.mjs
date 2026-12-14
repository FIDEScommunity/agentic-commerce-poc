import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../static/app.js',import.meta.url),'utf8');
const code=source.slice(source.indexOf('function pspPaymentHTML('),source.indexOf('function orderHTML('));
const ctx={state:{wallet_request_id:'request'},URL,encodeURIComponent,lang:()=> 'nl',money:n=>(n/100).toFixed(2),esc:v=>String(v??'')};
vm.createContext(ctx);vm.runInContext(code,ctx);
for(const provider of ['mollie','stripe']){
 const order={order_id:'o',status:'payment_pending',payment_result:{provider,checkout_url:'https://checkout.stripe.com/private-link'}};
 const html=ctx.pspPaymentHTML(order);
 assert.ok(html.includes('Open Business Wallet'));
 assert.ok(html.includes('http://localhost:5190/?request=request'));
 assert.ok(!html.includes('private-link'));
 assert.ok(!html.includes('data-execute'));
}
const wallet=fs.readFileSync(new URL('../wallet_static/app.js',import.meta.url),'utf8');
const block=wallet.slice(wallet.indexOf('function paidStatus('),wallet.indexOf('async function api('));
const wc={me:{id:'approver'},t:(nl,en)=>nl,money:n=>String(n/100),esc:v=>String(v??''),date:n=>String(n),encodeURIComponent,paymentCard:()=> 'Demo card'};
vm.createContext(wc);vm.runInContext(block,wc);
for(const provider of ['mollie','stripe']){
 const r={id:'r',approvals:[{stage:'payment',user_id:'approver'}],fulfillment:{payment:{provider,amount:12345,merchant:'Shop',status:'open',can_checkout:true}}};
 let html=wc.checkoutHTML(r);assert.ok(html.includes('/api/requests/r/checkout'));assert.ok(html.includes('Door de Shopping Agent gekozen winkel: <strong>Shop</strong>'));assert.ok(html.includes('<strong>123.45</strong>'));
 wc.me={id:'admin'};assert.ok(!wc.checkoutHTML(r).includes('href='));wc.me={id:'approver'};
 r.fulfillment.payment.can_checkout=false;r.fulfillment.payment.status='paid';
 html=wc.checkoutHTML(r);assert.ok(!html.includes('href='));assert.ok(html.includes('Betaald via'));
}
console.log('Checkout only in wallet, exact merchant/amount, payment approver access and paid state.');
const actionCode=wallet.slice(wallet.indexOf('function needsWalletAction('),wallet.indexOf('async function render('));
vm.runInContext(actionCode,wc);
const pending={status:'approved',approvals:[{stage:'payment',user_id:'approver'}],fulfillment:{payment:{can_checkout:true}}};
assert.equal(wc.needsWalletAction(pending),true);
wc.me={id:'admin'};assert.equal(wc.needsWalletAction(pending),false);
wc.me={id:'approver'};pending.fulfillment.payment.can_checkout=false;assert.equal(wc.needsWalletAction(pending),false);
const hnpRequest={status:'approved',approvals:[{stage:'payment',user_id:'approver'}],fulfillment:{payment:{provider:'stripe',hnp:true,status:'requires_action',amount:100,merchant:'Tulip',can_checkout:false}}};
assert.equal(wc.needsWalletAction(hnpRequest),true);
let hnpHtml=wc.checkoutHTML(hnpRequest);
assert.ok(hnpHtml.includes('Extra authenticatie vereist'));
assert.ok(!hnpHtml.includes('/checkout'));
assert.ok(hnpHtml.includes('start geen tweede betaling'));
hnpRequest.fulfillment.payment.status='paid';
assert.equal(wc.needsWalletAction(hnpRequest),false);
assert.ok(wc.checkoutHTML(hnpRequest).includes('Zelfstandig betaald'));
console.log('HNP authentication pauses visibly without a second checkout.');

assert.equal(wc.inboxCategory({status:'partially_approved'}),'pending');
assert.equal(wc.inboxCategory({status:'approved',fulfillment:{status:'watching'}}),'progress');
assert.equal(wc.inboxCategory({status:'expired',fulfillment:{status:'shipped'}}),'progress');
assert.equal(wc.inboxCategory({status:'approved',fulfillment:{status:'delivered'}}),'done');
assert.equal(wc.inboxCategory({status:'approved',fulfillment:{status:'payment_failed'}}),'done');
assert.equal(wc.inboxCategory({status:'rejected'}),'done');
pending.fulfillment.payment.can_checkout=true;
assert.equal(wc.inboxCategory(pending),'pending');

const termsFile=fs.readFileSync(new URL('../static/request-terms.js',import.meta.url),'utf8');
const elements=new Map();
const request={id:'r',session_id:'s',status:'pending',stage:'checkout',approvals:[],review:{
 scope:{requirements:[{id:'seat',qty:2,name:'Stoelen'}],budget_minor:70000},
 options:[{lines:[{requirement_id:'seat',product:{name:'Demo stoel'}}]}],
}};
const page={
 localStorage:{getItem:()=>null},location:{search:'',hash:''},URLSearchParams,
 document:{documentElement:{},querySelectorAll:()=>[],querySelector(selector){
  if(!elements.has(selector))elements.set(selector,{});
  return elements.get(selector);
 }},
 fetch:async path=>({ok:true,json:async()=>path==='/api/requests'?[request]:request}),
};
vm.createContext(page);
Object.assign(page,vm.runInNewContext(termsFile.replaceAll('export function','function')+'\n({requestTermsHTML,timelineHTML});'));
const preBoot=wallet.slice(0,wallet.indexOf('await action(async()=>{try{me=await api'));
vm.runInContext(preBoot.replace(" const {requestTermsHTML,timelineHTML}=await import('/shared/request-terms.js');",''),page);
await vm.runInContext("me={id:'buyer',approve_limit:650000}; render()",page);
assert.ok(elements.get('#main').innerHTML.includes('2 × Stoelen'));
await vm.runInContext("detail('r')",page);
assert.ok(elements.get('#main').innerHTML.includes('Demo stoel'));
assert.ok(elements.get('#main').innerHTML.includes('Aankoopmandaat goedkeuren'));
request.approvals=[{stage:'checkout',signed_at:20,name:'Emma'},{stage:'payment',signed_at:30,name:'Emma'}];
request.checkout_payload={constraints:[]};
request.payment_payload={constraints:[]};
await vm.runInContext("detail('r')",page);
assert.ok(elements.get('#main').innerHTML.includes('<strong>Open Checkout Mandate</strong>'));
assert.ok(elements.get('#main').innerHTML.includes('<strong>Open Payment Mandate</strong>'));
