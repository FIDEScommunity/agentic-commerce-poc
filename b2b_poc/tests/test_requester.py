from b2b_poc import tests as _isolated_test_storage
import json
import unittest
from fastapi.testclient import TestClient
from b2b_poc.tests import test_flow
from b2b_poc import agent,requester
from b2b_poc.merchant import db


class RequesterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await test_flow.FlowTests.asyncSetUp(self)
        with db() as c:
            requester.schema(c)
            for table in ('requester_accounts','requester_events','requester_workspaces'):c.execute('DELETE FROM '+table)
        from b2b_poc.web import app
        self.client=TestClient(app);self.addCleanup(self.client.close)

    def login(self):
        result=self.client.post('/api/demo-login')
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()['name'],'Sophie Bakker')
        self.assertFalse(result.json()['wallet_access'])
        self.assertIn('HttpOnly',result.headers['set-cookie'])

    def wallet_approve(self,*args):return test_flow.FlowTests.wallet_approve(self,*args)

    async def test_login_owned_workspaces_logout_and_service_boundary(self):
        self.assertEqual(self.client.post('/api/sessions').status_code,401)
        self.login()
        new=self.client.post('/api/sessions').json()
        self.assertEqual(new['requester']['id'],'sophie')
        self.assertEqual(self.client.get('/api/sessions/'+new['id']).status_code,200)
        self.assertEqual(self.client.get('/api/sessions/'+self.sid).status_code,403)
        self.assertEqual(self.client.get('/api/my/orders/'+self.sid).status_code,404)
        self.assertEqual([r['id'] for r in self.client.get('/api/my/orders').json()],[new['id']])
        self.assertEqual(self.client.patch('/api/sessions/'+self.sid+'/scope',json={'budget_minor':1}).status_code,403)
        from b2b_poc.wallet_client import service_secret
        anon=TestClient(self.client.app)
        self.assertEqual(anon.get('/api/sessions/'+self.sid,headers={'Authorization':'Bearer '+service_secret()}).status_code,200)
        self.assertEqual(anon.get('/api/sessions/'+self.sid,headers={'Authorization':'Bearer '+service_secret(),'Origin':'http://evil.example'}).status_code,401)
        anon.close()
        self.client.post('/api/logout')
        self.assertEqual(self.client.get('/api/my/orders').status_code,401)

    async def test_explicit_import_preserves_existing_evidence_and_no_historical_alerts(self):
        self.login()
        await test_flow.FlowTests.approved(self)
        await agent.execute(self.sid)
        before=agent.read(self.sid)
        self.assertEqual(self.client.post('/api/my/import',json={'session_id':self.sid}).status_code,400)
        r=self.client.post('/api/my/import',json={'session_id':self.sid,'confirmed':True})
        self.assertEqual(r.status_code,200)
        self.assertEqual(agent.read(self.sid),before)
        self.assertTrue(requester.owns(self.sid))
        self.assertTrue(requester.notifications())
        self.assertTrue(all(n['read_at'] for n in requester.notifications()))
        other=agent.create_session()['id'];requester.assign(other,'another-person')
        self.assertEqual(self.client.post('/api/my/import',json={'session_id':other,'confirmed':True}).status_code,403)

    async def test_approval_order_delivery_notifications_are_durable_and_not_duplicated(self):
        self.login();requester.assign(self.sid)
        await test_flow.FlowTests.approved(self)
        s=agent.read(self.sid)
        owned=agent.public(s)
        self.assertTrue(owned['requester']['submitted_at'])
        cutoff=owned['requester']['chat_cutoff']
        completed=await agent.execute(self.sid)
        self.assertEqual(completed['requester']['chat_cutoff'],cutoff)
        notes=requester.notifications()
        self.assertTrue(any(n['label_en']=='Order confirmed' for n in notes))
        self.assertTrue(any(n['label_en']=='Payment approved' for n in notes))
        timeline=list(reversed(notes));labels=[n['label_en'] for n in timeline]
        self.assertLess(labels.index('Purchase approved'),labels.index('Payment approved'))
        self.assertNotIn('Request submitted',[n['label_en'] for n in notes])
        before=len(notes)
        for _ in range(3):agent.save(agent.read(self.sid))
        self.assertEqual(len(requester.notifications()),before)
        eid=notes[0]['id'];self.client.post('/api/my/notifications/'+eid+'/read')
        read=next(n for n in requester.notifications() if n['id']==eid)['read_at']
        self.client.post('/api/my/notifications/'+eid+'/read')
        self.assertEqual(next(n for n in requester.notifications() if n['id']==eid)['read_at'],read)
        current=agent.read(self.sid);current['delivery']['status']='shipped';agent.save(current)
        self.assertTrue(any(n['label_en']=='Demo order shipped' and not n['read_at'] for n in requester.notifications()))
        self.assertEqual(requester.orders()[0]['status'],'shipped')

    async def test_audit_and_notifications_do_not_include_unowned_sessions(self):
        self.login()
        await test_flow.FlowTests.approved(self)
        private_events=agent.mandate_audit(agent.read(self.sid))
        self.assertEqual(self.client.get('/api/mandates').json()['total'],0)
        self.assertEqual(self.client.get('/api/mandates/'+private_events[0]['id']).status_code,404)
        requester.assign(self.sid,'another-person')
        self.assertEqual(self.client.get('/api/my/notifications').json(),[])
        self.assertEqual(self.client.post('/api/my/notifications/not-mine/read').status_code,404)

    async def test_delete_unsubmitted_draft_is_owned_durable_and_cannot_be_reopened(self):
        self.login();requester.assign(self.sid)
        before=agent.read(self.sid)['history']
        self.assertTrue(self.client.get('/api/my/orders/'+self.sid).json()['requester']['can_delete'])
        result=self.client.delete('/api/my/orders/'+self.sid)
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.client.delete('/api/my/orders/'+self.sid).status_code,200)
        self.assertNotIn(self.sid,[r['id'] for r in requester.orders()])
        self.assertEqual(self.client.get('/api/my/orders/'+self.sid).status_code,404)
        self.assertEqual(self.client.get('/api/sessions/'+self.sid).status_code,410)
        self.assertEqual(self.client.post('/api/my/import',json={'session_id':self.sid,'confirmed':True}).status_code,404)
        self.assertEqual(agent.read(self.sid)['history'],before)
        other=agent.create_session()['id'];requester.assign(other,'another-person')
        self.assertEqual(self.client.delete('/api/my/orders/'+other).status_code,404)
        self.assertEqual(agent.read(other)['status'],'draft')

    async def test_submitted_or_paid_request_cannot_be_deleted(self):
        self.login();requester.assign(self.sid)
        await test_flow.FlowTests.approved(self)
        self.assertEqual(self.client.delete('/api/my/orders/'+self.sid).status_code,409)
        self.assertFalse(requester.orders()[0]['can_delete'])
        await agent.execute(self.sid)
        self.assertEqual(self.client.delete('/api/my/orders/'+self.sid).status_code,409)
        self.assertFalse(self.client.get('/api/my/orders/'+self.sid).json()['requester']['can_delete'])

    async def test_timeline_distinguishes_purchase_and_payment_approver(self):
        from b2b_poc import wallet_core
        self.login();requester.assign(self.sid)
        agent.update_scope(self.sid,{'budget_minor':650000})
        review=await agent.review(self.sid);rid=review['wallet_request_id']
        wallet_core.approve(rid,'buyer','checkout',review['review_hash'],True)
        agent.sync_wallet(self.sid)
        wallet_core.approve(rid,'approver','payment',review['review_hash'],True)
        agent.sync_wallet(self.sid)
        notes=requester.notifications()
        purchase=next(n for n in notes if n['label_en']=='Purchase approved')
        payment=next(n for n in notes if n['label_en']=='Payment approved')
        self.assertEqual(purchase['actor'],'Emma de Vries')
        self.assertEqual(payment['actor'],'Mark van Dijk')
        self.assertEqual(purchase['actor_type'],'demo_person')
        self.assertEqual(payment['action_at'],wallet_core.read(rid)['approvals'][1]['signed_at'])
        await agent.execute(self.sid)
        self.assertEqual(next(n for n in requester.notifications() if n['label_en']=='Order confirmed')['actor'],'Shopping Agent')
        current=agent.read(self.sid);current['delivery']['status']='shipped';agent.save(current)
        self.assertEqual(next(n for n in requester.notifications() if n['label_en']=='Demo order shipped')['actor_type'],'simulation')

    async def test_queued_scope_update_cannot_revive_removed_draft(self):
        import asyncio,httpx
        self.login();requester.assign(self.sid)
        await agent.LOCK.acquire()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.client.app),base_url='http://testserver',cookies=self.client.cookies) as client:
            queued=asyncio.create_task(client.patch('/api/sessions/'+self.sid+'/scope',json={'budget_minor':100000}))
            await asyncio.sleep(0)
            requester.delete_draft(self.sid)
            agent.LOCK.release()
            response=await queued
        self.assertEqual(response.status_code,410)
        self.assertEqual(agent.read(self.sid)['status'],'deleted')
