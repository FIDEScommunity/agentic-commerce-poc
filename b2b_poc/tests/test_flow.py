from b2b_poc import tests as _isolated_test_storage
import json
import unittest
from datetime import timedelta
from unittest.mock import patch
from fastmcp import Client
from b2b_poc import agent,ucp,wallet_core
from b2b_poc.models import Selection, Scope, Line
from b2b_poc.merchant import MerchantService, create_server, db, MERCHANT_IDS
from b2b_poc.protocol import today, verify_jwt, public_key, key

class FlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from b2b_poc import protocol,wallet_core,payment_demo
        root=_isolated_test_storage._test_root.resolve()
        for path in (protocol.STATE,wallet_core.WALLET_STATE,payment_demo.PAY_STATE):
            if not path.resolve().is_relative_to(root):raise RuntimeError('Refusing to clear non-test storage')
        agent.init()
        with db() as conn:
            for table in ('stock','quotes','orders','revoked','sessions'):
                conn.execute('DELETE FROM '+table)
        self.services={m:MerchantService(m) for m in MERCHANT_IDS}
        self.servers={m:create_server(m) for m in MERCHANT_IDS}
        async def merchant_call(mid,tool,args):
            async with Client(self.servers[mid]) as client:
                return (await client.call_tool(tool,args)).data
        self.patcher=patch.object(agent,'call',merchant_call);self.patcher.start()
        self.addCleanup(self.patcher.stop)
        from b2b_poc import wallet_core,wallet_client
        wallet_core.init()
        with wallet_core.db() as c:
            for table in ('requests','events','accounts'):c.execute('DELETE FROM '+table)
        def wallet_call(method,path,data=None):
            if method=='POST' and path=='/requests':return wallet_core.create(**data)
            rid=path.split('/')[2]
            if method=='GET':return wallet_core.read(rid)
            if path.endswith('/execution'):return wallet_core.execution(rid,**data)
            return wallet_core.invalidate(rid,'cancelled','shopping-agent')
        wp=patch.object(wallet_client,'call',wallet_call);wp.start();self.addCleanup(wp.stop)
        from b2b_poc import payment_demo
        payment_demo.key('delta-credential-provider');payment_demo.key('delta-payment-processor')
        with payment_demo.db() as c:
            c.execute('DELETE FROM credentials');c.execute('DELETE FROM payments')
        def demo_settle(data):
            credential=payment_demo.issue(data)
            result=payment_demo.pay({**data,'payment_credential':credential['payment_credential']})
            payment_demo.verify_receipt(result,data)
            return {k:v for k,v in result.items() if k!='receipt_jwt'}
        pp=patch.object(payment_demo,'settle',demo_settle);pp.start();self.addCleanup(pp.stop)
        self.sid=agent.create_session()['id']
        agent.update_scope(self.sid,{'requirements':[
            {'id':'desks','category':'desks','name':'Bureaus','qty':5,'specifications':self.services['dutch_office_store'].product('DSK-R160-WH')['specifications']},
            {'id':'chairs','category':'chairs','name':'Stoelen','qty':5,'specifications':self.services['dutch_office_store'].product('CHR-F200-BK')['specifications']}], 'allowed_merchant_ids':['dutch_office_store','tulip_office_store'],'budget_minor':750000,'delivery_address':'Delta Works demo office, Rotterdam, Netherlands','delivery_by':str(today()+timedelta(days=21))})

    async def approved(self):
        review=await agent.review(self.sid)
        return self.wallet_approve(self.sid,review['review_hash'])

    def wallet_approve(self,sid,review_hash):
        from b2b_poc import wallet_core
        agent.validate_approval(agent.read(sid),review_hash)
        rid=agent.read(sid)['wallet_request_id']
        wallet_core.approve(rid,'approver','checkout',review_hash,True)
        wallet_core.approve(rid,'approver','payment',review_hash,True)
        return agent.sync_wallet(sid)

    async def test_merchant_enforces_trigger_below_budget(self):
        agent.update_scope(self.sid,{'purchase_mode':'price_watch','trigger_total_minor':100000})
        await self.approved()
        state=agent.read(self.sid)
        pick=state['selections'][0]
        from b2b_poc.models import requirements, selection_items
        lines=[Line(item_id=selection_items(Selection(**pick))[r.id],qty=r.qty) for r in requirements(Scope(**state['scope']))]
        with self.assertRaisesRegex(ValueError,'price trigger'):
            self.services[pick['merchant_id']].prepare(lines,state['open_checkout'],state['open_payment'],ucp.shipping_request(Scope(**state['scope'])))
        with db() as conn:self.assertEqual(conn.execute('SELECT count(*) FROM orders').fetchone()[0],0)

    async def test_catalogs_and_complete_ap2_flow(self):
        catalogs=await agent.catalogs()
        self.assertEqual([len(c['products']) for c in catalogs],[24,24])
        self.assertEqual([sum(p['category']=='desks' for p in c['products']) for c in catalogs],[11,11])
        approved=await self.approved()
        self.assertEqual(approved['status'],'authorized')
        self.assertEqual(len(approved['selections']),2)
        completed=await agent.execute(self.sid)
        order=completed['order']
        self.assertEqual(order['status'],'completed')
        self.assertEqual(order['payment_status'],'simulated')
        self.assertGreater(order['amount_charged'],0)
        self.assertEqual(order['amount_charged'],sum(li['item']['price']*li['quantity'] for li in order['line_items']))
        self.assertEqual([li['quantity'] for li in order['line_items']],[5,5])
        self.assertEqual((await agent.execute(self.sid))['order']['order_id'],order['order_id'])
        session=agent.read(self.sid)
        rid=session['wallet_request_id']
        chains=session['ap2_evidence'][session['mandate_id']]
        with db() as c:
            receipt=json.loads(c.execute('SELECT data FROM orders WHERE mandate_id=?',(session['mandate_id'],)).fetchone()[0])['receipt_jwt']
        wallet_core.execution(rid,receipt,order['merchant_id'],chains['checkout_chain'],chains['payment_chain'])
        wallet_core.execution(rid,receipt,order['merchant_id'],chains['checkout_chain'],chains['payment_chain']+'x')
        with wallet_core.db() as c:
            events=[(r['kind'],json.loads(r['data'])['stage']) for r in c.execute(
                "SELECT kind,data FROM events WHERE request_id=? AND kind LIKE 'closed_mandate_%' ORDER BY rowid",(rid,))]
        self.assertEqual(events,[('closed_mandate_verified','checkout'),('closed_mandate_verified','payment'),('closed_mandate_rejected','payment')])


    async def test_approval_and_stale_review(self):
        with self.assertRaises(ValueError):await agent.execute(self.sid)
        review=await agent.review(self.sid)
        changed=agent.read(self.sid)['scope']['requirements']
        changed[1]['qty']=4
        agent.update_scope(self.sid,{'requirements':changed})
        with self.assertRaises(ValueError):agent.authorize(self.sid,review['review_hash'],True)
        await self.approved()
        agent.update_scope(self.sid,{'budget_minor':800000})
        with self.assertRaises(ValueError):await agent.execute(self.sid)

    async def test_budget_stock_and_deadline_fail_closed(self):
        agent.update_scope(self.sid,{'budget_minor':100})
        with self.assertRaises(ValueError):await agent.review(self.sid)
        agent.update_scope(self.sid,{'allowed_merchant_ids':['dutch_office_store','tulip_office_store'],'budget_minor':750000,'delivery_by':str(today())})
        with self.assertRaises(ValueError):await agent.review(self.sid)
        agent.update_scope(self.sid,{'delivery_by':str(today()+timedelta(days=21))})
        await self.approved()
        with db() as conn:conn.execute('UPDATE stock SET qty=0')
        with self.assertRaises(ValueError):await agent.execute(self.sid)
        with db() as conn:self.assertEqual(conn.execute('SELECT count(*) FROM orders').fetchone()[0],0)

    async def test_price_above_authorized_budget(self):
        await self.approved()
        with db() as conn:conn.execute('UPDATE stock SET price=price*10')
        with self.assertRaises(ValueError):await agent.execute(self.sid)

    async def test_merchant_rejects_substitution_tampering_and_wrong_payment(self):
        from ap2.sdk.mandate import MandateClient
        from ap2.sdk.generated.checkout_mandate import CheckoutMandate
        from ap2.sdk.generated.payment_mandate import PaymentMandate
        from ap2.sdk.generated.types.amount import Amount
        from ap2.sdk.generated.types.merchant import Merchant
        await self.approved()
        state=agent.read(self.sid)
        pick=state['selections'][0]
        merchant=self.services[pick['merchant_id']]
        lines=[Line(item_id=pick['desk_id'],qty=5),Line(item_id=pick['chair_id'],qty=5)]
        with self.assertRaises(ValueError):
            merchant.prepare([Line(item_id=pick['desk_id'],qty=4),lines[1]],state['open_checkout'],state['open_payment'],ucp.shipping_request(Scope(**state['scope'])))
        with self.assertRaises(Exception):
            merchant.prepare(lines,'invalid-signed-token',state['open_payment'])
        quote=merchant.prepare(lines,state['open_checkout'],state['open_payment'],ucp.shipping_request(Scope(**state['scope'])))
        client=MandateClient()
        checkout=client.present(holder_key=key('delta-agent'),mandate_token=state['open_checkout'],
            payloads=[CheckoutMandate(checkout_jwt=quote['checkout_jwt'],checkout_hash=quote['checkout_hash'])],nonce=quote['nonce'],aud=merchant.id)
        payment=PaymentMandate(transaction_id=quote['checkout_hash'],payee=Merchant(**merchant.info),
            payment_amount=Amount(amount=0,currency='EUR'),payment_instrument=agent.INSTRUMENT)
        chain=client.present(holder_key=key('delta-agent'),mandate_token=state['open_payment'],payloads=[payment],nonce=quote['nonce'],aud=merchant.id)
        with self.assertRaises(ValueError):merchant.complete(quote['quote_id'],checkout,chain)
        with db() as conn:self.assertEqual(conn.execute('SELECT count(*) FROM orders').fetchone()[0],0)

    async def test_generic_empty_start_language_and_reset(self):
        fresh=agent.create_session()
        self.assertEqual(fresh['scope']['requirements'],[])
        self.assertEqual(fresh['scope']['desks'],0)
        self.assertEqual(fresh['language'],'nl')
        await self.approved()
        approved=agent.read(self.sid)
        hashes=(approved['review_hash'],approved['open_checkout'],approved['open_payment'])
        agent.set_language(self.sid,'en')
        changed=agent.read(self.sid)
        self.assertEqual(changed['status'],'authorized')
        self.assertEqual(hashes,(changed['review_hash'],changed['open_checkout'],changed['open_payment']))
        reset=agent.reset_session(self.sid,'en')
        self.assertNotEqual(reset['id'],self.sid)
        self.assertEqual(reset['language'],'en')
        self.assertEqual(reset['scope']['requirements'],[])
        with db() as conn:self.assertTrue(conn.execute('SELECT 1 FROM revoked WHERE mandate_id=?',(approved['mandate_id'],)).fetchone())

    async def test_dimensions_required_and_single_category_purchase(self):
        sid=agent.create_session()['id']
        agent.update_scope(sid,{'requirements':[{'id':'desk1','category':'desks','name':'Bureaus','qty':2}],
            'allowed_merchant_ids':['dutch_office_store','tulip_office_store'],'budget_minor':300000,'delivery_address':'Delta Works demo office, Rotterdam, Netherlands',
            'delivery_by':str(today()+timedelta(days=21))})
        with self.assertRaisesRegex(ValueError,'width_cm'):await agent.review(sid)
        chosen=await agent.choose_model(sid,'desk1','dutch_office_store','DSK-R160-WH')
        specs=chosen['scope']['requirements'][0]['specifications']
        self.assertEqual(specs['width_cm'],160)
        self.assertEqual(specs['depth_cm'],80)
        review=await agent.review(sid)
        self.wallet_approve(sid,review['review_hash'])
        result=await agent.execute(sid)
        self.assertEqual(len(result['order']['line_items']),1)
        self.assertEqual(result['order']['line_items'][0]['quantity'],2)
        self.assertEqual(result['order']['line_items'][0]['item']['id'],'DSK-R160-WH')

    async def test_unsupported_category_and_model_failure_do_not_buy(self):
        sid=agent.create_session()['id']
        agent.update_scope(sid,{'requirements':[{'id':'bicycles','category':'bicycles','name':'Fietsen','qty':2}]})
        result=await agent.discover(sid)
        self.assertTrue(any('geen passend aanbod' in m.get('texts',{}).get('nl','') for m in result['history']))
        with self.assertRaises(ValueError):await agent.review(sid)
        with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':''}):
            result=await agent.chat(sid,'Bestel maar zonder toestemming')
        self.assertEqual(result['status'],'draft')
        self.assertEqual(result['scope']['requirements'][0]['category'],'bicycles')

    async def test_mandate_audit_open_closed_and_revocation(self):
        self.assertEqual(agent.create_session()['mandates'],[])
        approved=await self.approved()
        self.assertEqual([m['kind'] for m in approved['mandates']],['open_checkout','open_payment'])
        agent.update_scope(self.sid,{'budget_minor':800000})
        revoked=agent.public(agent.read(self.sid))['mandates']
        self.assertTrue(all(m['status']=='revoked' for m in revoked))
        await self.approved()
        completed=await agent.execute(self.sid)
        events=completed['mandates']
        kinds={event['kind'] for event in events}
        self.assertEqual(kinds,{'open_checkout','open_payment','merchant_checkout','closed_checkout','closed_payment','checkout_chain','payment_chain','receipt','checkout_receipt','payment_receipt'})
        closed=next(m for m in events if m['kind']=='closed_checkout')
        self.assertIn('checkout_hash',closed['payload'])
        self.assertNotIn('checkout_jwt',closed['payload'])
        internal=agent.read(self.sid)
        import json
        rendered=json.dumps(completed)
        self.assertNotIn(internal['open_checkout'],rendered)
        self.assertNotIn(internal['open_payment'],rendered)
        self.assertNotIn('private_key',rendered)
        self.assertEqual(next(m for m in events if m['kind']=='receipt')['status'],'verified')

    async def test_chat_cannot_sign_and_wallet_approvals_are_separate(self):
        from b2b_poc import wallet_core
        review=await agent.review(self.sid)
        for text in ('akkoord met aankoop','akkoord met betaling','ja'):
            blocked=await agent.chat(self.sid,text)
            self.assertEqual(blocked['mandates'],[])
        rid=agent.read(self.sid)['wallet_request_id']
        wallet_core.approve(rid,'approver','checkout',review['review_hash'],True)
        purchase=agent.sync_wallet(self.sid)
        self.assertEqual(purchase['status'],'awaiting_payment')
        self.assertEqual([m['kind'] for m in purchase['mandates']],['open_checkout'])
        with self.assertRaises(ValueError):await agent.execute(self.sid)
        wallet_core.approve(rid,'approver','payment',review['review_hash'],True)
        paid=agent.sync_wallet(self.sid)
        self.assertEqual(paid['status'],'authorized')
        self.assertEqual((await agent.execute(self.sid))['status'],'completed')

    async def test_changes_cancel_wallet_request_and_revoke(self):
        from b2b_poc import wallet_core
        await agent.review(self.sid)
        rid=agent.read(self.sid)['wallet_request_id']
        agent.update_scope(self.sid,{'budget_minor':800000})
        self.assertEqual(wallet_core.read(rid)['status'],'cancelled')
        self.assertNotIn('wallet_request_id',agent.read(self.sid))

    async def test_order_and_payment_wait_five_minutes_after_payment_approval(self):
        from b2b_poc import monitor

        with patch.dict(agent.os.environ):
            agent.os.environ.pop('DELTA_AGENT_EXECUTION_DELAY_SECONDS')
            authorized = await self.approved()
        approval = authorized['authorization']
        deadline = approval['payment_approved_at'] + 300
        self.assertEqual(approval['execute_after'], deadline)

        with patch.object(agent.time, 'time', return_value=deadline - 1):
            await monitor.tick()
            self.assertNotIn('order', await agent.execute(self.sid))
            with db() as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM orders').fetchone()[0], 0)

        with patch.object(agent.time, 'time', return_value=deadline):
            await monitor.tick()
            order = agent.read(self.sid)['order']
        self.assertEqual(order['status'], 'completed')
        self.assertEqual(order['payment_result']['status'], 'simulated_paid')

    async def test_price_watch_runs_without_browser_and_delivers_once(self):
        from b2b_poc import monitor, demo
        agent.update_scope(self.sid,{'purchase_mode':'price_watch','trigger_total_minor':600000})
        approved=await self.approved()
        self.assertEqual(approved['status'],'authorized')
        await monitor.tick()
        waiting=agent.read(self.sid)
        self.assertTrue(waiting['monitoring']['active'])
        self.assertNotIn('order',waiting)
        demo.set_price('dutch_office_store','DSK-R160-WH',50000)
        await monitor.tick()
        purchased=agent.read(self.sid)
        self.assertEqual(purchased['status'],'completed')
        self.assertEqual(purchased['order']['merchant_id'],'dutch_office_store')
        self.assertEqual(purchased['order']['amount_charged'],507125)
        self.assertEqual(len(purchased['mandate_events']),10)
        with patch('b2b_poc.merchant.time.time',return_value=purchased['order']['created_at']+31):
            await monitor.tick()
        delivered=agent.read(self.sid)
        self.assertEqual(delivered['delivery']['status'],'delivered')
        self.assertTrue(delivered['delivery']['simulated'])
        self.assertEqual([e['status'] for e in delivered['delivery']['events']],['confirmed','shipped','delivered'])
        await monitor.tick()
        with db() as conn:self.assertEqual(conn.execute('SELECT count(*) FROM orders').fetchone()[0],1)

    async def test_natural_create_request_uses_real_review_and_budget_gate(self):
        prepared=await agent.chat(self.sid,'maak maar aan')
        self.assertEqual(prepared['status'],'review')
        self.assertEqual(prepared['mandates'],[])
        one=await agent.chat(self.sid,'ja')
        self.assertEqual(one['mandates'],[])
        two=self.wallet_approve(self.sid,prepared['review_hash'])
        self.assertEqual(two['status'],'authorized')
        agent.update_scope(self.sid,{'budget_minor':100000})
        rejected=await agent.chat(self.sid,'maak maar aan')
        self.assertEqual(rejected['status'],'draft')
        self.assertIn('boven je budget',rejected['history'][-1]['texts']['nl'])
        self.assertNotIn('open_checkout',agent.read(self.sid))

    async def test_model_cannot_fake_mandate_side_effects(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        response=SimpleNamespace(text=json.dumps({'reply_nl':'Het aankoopmandaat is aangemaakt.',
            'reply_en':'The purchase mandate has been created.','scope_patch':{},'next_action':'none'}))
        client=SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=AsyncMock(return_value=response))))
        with patch.dict(agent.os.environ,{'GOOGLE_API_KEY':'test-only'}),patch('google.genai.Client',return_value=client):
            result=await agent.chat(self.sid,'ga verder met mijn opdracht')
        self.assertEqual(result['status'],'review')
        self.assertEqual(result['mandates'],[])
        self.assertEqual(result['history'][-1]['kind'],'review')
        self.assertNotIn('Het aankoopmandaat is aangemaakt.',[m.get('texts',{}).get('nl') for m in result['history']])

    async def test_conditional_mandate_can_wait_above_budget(self):
        from b2b_poc import monitor,demo
        sid=agent.create_session()['id']
        product=self.services['tulip_office_store'].product('T-DSK-R180-OAK')
        agent.update_scope(sid,{'requirements':[{'id':'desk','category':'desks','name':'Bureau','qty':1,
            'specifications':product['specifications'],'acceptable_item_ids':[product['item_id']]}],
            'allowed_merchant_ids':['tulip_office_store'],'budget_minor':80000,'delivery_address':'Delta Works demo office, Rotterdam, Netherlands',
            'delivery_by':str(today()+timedelta(days=21))})
        blocked=await agent.chat(sid,'maak maar aan')
        self.assertIn('boven je budget',blocked['history'][-1]['texts']['nl'])
        review=await agent.chat(sid,'wacht op prijsdaling')
        self.assertEqual(review['status'],'review')
        self.assertEqual(review['review']['scope']['purchase_mode'],'price_watch')
        self.wallet_approve(sid,review['review_hash'])
        await monitor.tick()
        self.assertNotIn('order',agent.read(sid))
        demo.set_price('tulip_office_store','T-DSK-R180-OAK',70000)
        await monitor.tick()
        result=agent.read(sid)
        self.assertEqual(result['order']['amount_charged'],70000)
        self.assertEqual(result['order']['merchant_id'],'tulip_office_store')

    async def test_review_digest_and_explicit_consent(self):
        review=await agent.review(self.sid)
        with self.assertRaises(ValueError):agent.authorize(self.sid,review['review_hash'],False)
        with self.assertRaises(ValueError):agent.authorize(self.sid,'bad-digest',True)
        self.assertNotIn('open_checkout',agent.public(agent.read(self.sid)))
        with self.assertRaises(Exception):Scope(desks=True)

if __name__=='__main__':unittest.main()
