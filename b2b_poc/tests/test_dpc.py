from b2b_poc import tests as _isolated_test_storage
import copy
from jsonschema.exceptions import ValidationError
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from b2b_poc import dpc,wallet_core

class DPCTests(unittest.TestCase):
    def test_draft_schema_constraints(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(wallet_core, 'WALLET_STATE', Path(tmp)):
            record = dpc.issue_all()[0]
            payload, display = record['payload'], record['display']
            with self.assertRaises(ValidationError):
                dpc.validate(dict(payload, credential_id=123), display)
            bad_display = copy.deepcopy(display)
            del bad_display['card']['card_art']
            with self.assertRaises(ValidationError):
                dpc.validate(payload, bad_display)

    def test_issuance_validation_and_tampering(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(wallet_core,'WALLET_STATE',Path(tmp)):
            records=dpc.issue_all()
            self.assertEqual(len(records),2)
            self.assertEqual(records,dpc.issue_all())
            self.assertNotEqual(records[0]['payload']['cnf'],records[1]['payload']['cnf'])
            self.assertNotEqual(records[0]['payload']['card_id'],records[1]['payload']['card_id'])
            for record in records:
                self.assertEqual(dpc.verify(record),record['payload'])
                bad=copy.deepcopy(record);bad['credential']=bad['credential'].split('~')[0]+'~invalid~'
                with self.assertRaises(Exception):dpc.verify(bad)
                bad=copy.deepcopy(record);bad['payload']['cardholder_name']='Emma'
                with self.assertRaises(Exception):dpc.validate(bad['payload'],bad['display'])
                bad=copy.deepcopy(record);bad['display']['card']['last_four']='12345'
                with self.assertRaises(Exception):dpc.validate(bad['payload'],bad['display'])
            self.assertNotIn('credential',dpc.summaries()[0])
