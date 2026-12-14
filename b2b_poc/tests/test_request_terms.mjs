import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
const ctx={Intl,Date};vm.createContext(ctx);
vm.runInContext(fs.readFileSync(new URL('../static/request-terms.js',import.meta.url),'utf8').replaceAll('export function','function'),ctx);
const s={scope:{requirements:[{id:'chairs',name:'Stoelen',qty:2,specifications:{colour:'black'}}],budget_minor:99999,delivery_address:'Office <address>',delivery_by:'2026-12-01',purchase_mode:'price_watch',search_until:'2026-11-20'},authorization:{open_checkout:{constraints:[{type:'checkout.line_items',items:[{id:'chairs',quantity:2,acceptable_items:[{id:'SKU-1',title:'Office chair'}]}]},{type:'checkout.allowed_merchants',allowed:[{id:'shop',name:'Approved shop'}]}]},open_payment:{constraints:[{type:'payment.amount_range',currency:'EUR',max:60000},{type:'payment.allowed_payees',allowed:[{name:'Approved payee'}]},{type:'payment.allowed_payment_instruments',allowed:[{description:'Demo card'}]}],iat:1790000000,exp:1790001000}}};
test('terms reflect signed claims rather than proposed budget and do not invent recurrence',()=>{
 const html=ctx.requestTermsHTML(s,{language:'en'});
 for(const value of ['Search assignment','Budget & payment','Open Checkout','Open Payment','UCP · Fulfillment','SKU-1','Approved shop','Approved payee','Demo card'])assert.ok(html.includes(value),value);
 assert.ok(html.includes('600.00'));assert.ok(!html.includes('999.99'));
 assert.ok(!html.includes('ON_DEMAND'));assert.ok(!html.includes('Maximum occurrences'));
 assert.ok(html.includes('Agent settings'));assert.ok(html.includes('Search criteria'));
 assert.ok(html.includes('Office &lt;address&gt;'));
});
test('pending requests distinguish proposed conditions from actual authorization in both languages',()=>{
 const pending={scope:s.scope};
 assert.ok(ctx.requestTermsHTML(pending,{language:'en'}).includes('No payment authorization received yet'));
 const nl=ctx.requestTermsHTML(pending,{language:'nl'});assert.ok(nl.includes('Voorgesteld totaalbudget'));assert.ok(nl.includes('Nog geen aankoopgoedkeuring'));
});
