"""Full original strict native report wire into original SQL; SCRIPTED RPCs."""
import copy
import hashlib
import unittest
from unittest.mock import patch

import test_ordinary_checklist_applied as fixture


class OriginalChecklistReportDecoding(unittest.TestCase):
    def fixture(self,deliverables=None,operations=None,incomplete=False):
        helper=fixture.OriginalChecklistApplied('runTest');self.addCleanup(helper.doCleanups)
        f,h,module,provider,envelope,rpc,calls,native,prepared=helper.fixture(incomplete=incomplete)
        report=envelope['input']['results']['checklist']['output']['report']
        report.update(dispositions=[],changes=[],commit_message=None,operations=operations or [],audience=None,deliverables=deliverables)
        schema=module.native_controls._json(h.base_files['workflows/native.yml'][1])['schemas']['task-report']
        self.assertEqual(set(report),set(schema['required']))
        native['structured_sha256']=hashlib.sha256(f.rc.go_json(report)).hexdigest()
        return f,h,module,provider,envelope,rpc,calls,native,prepared

    def test_required_nulls_and_original_json_string_fields_retain_raw_digest_and_decoded_sql(self):
        for value,operations,incomplete in ((None,[],False),('{"fraction":0.1,"items":[1]}',['{}'],False),('{}',[],True)):
            f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture(value,operations,incomplete)
            raw=copy.deepcopy(envelope['input']['results']['checklist']['output']['report'])
            with self.subTest(value=value,incomplete=incomplete),patch.object(f.rc,'_rpc',side_effect=rpc):
                result=module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
            self.assertEqual(result['output']['native_report'],raw)
            self.assertEqual(result['output']['complete'],not incomplete)
            row=next(r for r in f.rows('submissions') if r['round']==1)
            decoded=module.app.decode_native_report(raw)
            self.assertEqual(f.core.bounded_json(row['report']),decoded)
            self.assertEqual(f.core.read_artifact(h.repo,result['output']['report'])['report'],decoded)
            proof=f.core.read_artifact(h.repo,next(r['result'] for r in f.rows('operations') if r['kind']==module._KIND))
            self.assertEqual(proof['native']['structured_sha256'],hashlib.sha256(f.rc.go_json(raw)).hexdigest())
            self.assertEqual(proof['inputs']['report'],raw)
            self.assertEqual(len(calls),4)

    def test_original_decoder_failure_keeps_raw_wire_and_checklist_rejection_keeps_decoded_wire(self):
        for value,operations,checklist_error in (('{',[],False),('{}',['{'],False),('{}',[],True)):
            f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture(value,operations)
            raw=envelope['input']['results']['checklist']['output']['report']
            if checklist_error:raw['checklist']=[]
            native['structured_sha256']=hashlib.sha256(f.rc.go_json(raw)).hexdigest()
            with self.subTest(value=value,operations=operations,checklist_error=checklist_error),patch.object(f.rc,'_rpc',side_effect=rpc):
                result=module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)['result']
            self.assertFalse(result['output']['complete'])
            expected=module.app.decode_native_report(raw) if checklist_error else raw
            row=next(r for r in f.rows('report_rejections') if r['round']==1)
            self.assertEqual(f.core.bounded_json(row['report']),expected)
            self.assertEqual(f.core.read_artifact(h.repo,result['output']['report'])['report'],expected)
            self.assertEqual(result['output']['native_report'],raw)

    def test_decoded_equivalent_report_never_substitutes_for_exact_raw_native_structured_digest(self):
        f,h,module,provider,envelope,rpc,calls,native,prepared=self.fixture('{}',['{}'])
        raw=envelope['input']['results']['checklist']['output']['report']
        decoded=module.app.decode_native_report(raw)
        self.assertNotEqual(f.rc.go_json(raw),f.rc.go_json(decoded))
        native['structured_sha256']=hashlib.sha256(f.rc.go_json(decoded)).hexdigest()
        before={t:f.rows(t) for t in ('claims','operations','reservations','submissions','report_rejections')}
        with patch.object(f.rc,'_rpc',side_effect=rpc),self.assertRaises(f.rc.RuntimeUnavailable):
            module.accept(envelope,h.repo,provider,f.ledger,f.plan,_actions_root=h.actions)
        self.assertEqual(before,{t:f.rows(t) for t in before})
