from b2b_poc import tests as _isolated_test_storage
import unittest
from b2b_poc import agent, audit
from b2b_poc.merchant import db

class AuditTests(unittest.TestCase):
    def setUp(self):
        agent.init()
        with db() as conn:
            conn.execute('DELETE FROM mandate_audit')
            conn.execute('DELETE FROM sessions')

    def record(self,s,kind='open_checkout',timestamp=100,status='signed',payload=None):
        agent.record_mandate(s,kind,payload or {'article':'DSK-R180-OAK','note':'100%_valid'},status)
        s['mandate_events'][-1]['created_at']=timestamp
        agent.save(s)
        return s['mandate_events'][-1]['id']

    def test_reset_restart_preserve_and_revoke_old_events(self):
        s=agent.read(agent.create_session()['id']);s['mandate_id']='audit-mandate'
        event_id=self.record(s)
        replacement=agent.reset_session(s['id'])
        self.assertNotEqual(replacement['id'],s['id'])
        agent.init()  # startup migration must be idempotent
        rows=audit.search()
        self.assertEqual(rows['total'],1)
        self.assertEqual(rows['items'][0]['status'],'revoked')
        self.assertEqual(audit.detail(event_id)['payload']['article'],'DSK-R180-OAK')
        self.assertEqual(audit.search(session_id=replacement['id'])['total'],0)
        self.assertEqual(audit.search(session_id=s['id'])['total'],1)

    def test_hundreds_pagination_sort_filters_search_and_lazy_payload(self):
        s=agent.read(agent.create_session()['id'])
        s['scope']['requirements']=[{'id':'desk','name':'Oak desk','qty':5,'category':'desks'}]
        s['selections']=[{'merchant_id':'tulip_office_store'}]
        for i in range(260):
            agent.record_mandate(s,'open_payment' if i%2 else 'closed_checkout',{'article':f'SKU-{i}','note':'100%_valid'})
            s['mandate_events'][-1]['created_at']=1000+i
        agent.save(s)
        result=audit.search()
        self.assertEqual(result['total'],260)
        self.assertEqual(len(result['items']),25)
        self.assertEqual(result['items'][0]['created_at'],1259)
        self.assertNotIn('payload',result['items'][0])
        self.assertEqual(audit.search(sort='oldest')['items'][0]['created_at'],1000)
        self.assertEqual(len(audit.search(page=11)['items']),10)
        self.assertEqual(audit.search(kind='open_payment',merchant='tulip_office_store',q='oak')['total'],130)
        self.assertEqual(audit.search(q='SKU-259')['total'],1)
        self.assertEqual(audit.search(q="' OR 1=1 --")['total'],0)
        self.assertEqual(audit.search(q='100%_valid')['total'],260)
        self.assertEqual(audit.search(session_id='missing')['total'],0)
        self.assertEqual(audit.search(date_from='2026-10-29')['total'],0)
        self.assertEqual(audit.search(date_to='1970-01-01')['total'],260)

    def test_legacy_migration_and_immutable_payload_snapshot(self):
        s=agent.read(agent.create_session()['id'])
        s['authorization']={'mandate_id':'legacy','approved_at':42,'open_checkout':{'saved':'actual'}}
        agent.save(s)
        agent.init();agent.init()
        self.assertEqual(audit.search()['total'],1)
        self.assertEqual(audit.detail('legacy:open_checkout')['payload'],{'saved':'actual'})
        s['authorization']['open_checkout']={'saved':'modified'}
        agent.save(s)
        self.assertEqual(audit.detail('legacy:open_checkout')['payload'],{'saved':'actual'})

    def test_expired_stays_visible_and_filterable(self):
        s=agent.read(agent.create_session()['id'])
        event_id=self.record(s,payload={'exp':1,'article':'expired desk'})
        self.assertEqual(audit.search(status='expired')['total'],1)
        self.assertEqual(audit.detail(event_id)['status'],'expired')
        self.assertEqual(audit.detail(event_id)['payload']['exp'],1)
