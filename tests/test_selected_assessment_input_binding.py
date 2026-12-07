"""Real original producer/Ledger and byte injuries; SCRIPTED ports, no native run."""
import ast
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

import test_selected_original_ledger_inputs as original
from cf_workflows import acceptance, admission, component_controls, validator_binding
from cf_workflows import selected_claim_inputs as selected, selected_semantic_ledger as proof
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.validator_binding import BindingError


class InputBinding(unittest.TestCase):
    def setUp(self):
        # Compose the original fixture without rediscovering its inherited tests.
        self.f = original.OriginalLedger('test_canonical_codex_records_exact_actual_fresh_ledger_split')
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def accepted(self, provider=None, child=False):
        f = self.f
        if provider:
            f.transport,f.arguments = f.producer('claude-child' if child else 'claude',
                model='claude-sonnet-4-6',provider=provider,child=child)
        result,value = f.accepted()
        self.assertEqual((value['version'],value['kind']),(3,'cf-selected-original-ledger-inputs-v3'))
        self.assertEqual((value['planning']['version'],value['planning']['kind']),
            (2,'selected-original-assessment-split-v2'))
        return result,value

    def rows(self):
        return {name:[dict(row) for row in self.f.ledger.db.execute('SELECT * FROM '+name+' ORDER BY seq')]
            for name in ('acceptances','assessments')}

    def retained_files(self):
        return {p.relative_to(self.f.transport.retained_root).as_posix():p.read_bytes()
            for p in self.f.transport.retained_root.rglob('*') if p.is_file()}

    def rehash(self, *, version=None):
        f = self.f
        [path] = (f.transport.retained_root/'selected-ledger-plans').glob('*.json')
        plan = admission.load_json(path.read_bytes())
        if version:
            plan['version'],plan['kind'] = version,'selected-original-assessment-split-v'+str(version)
        else:
            plan['split']['invalidated']['skill:lint-skill'] = ['content']
        plan['key'] = admission.digest({k:v for k,v in plan.items() if k!='key'})
        path.chmod(0o600);path.write_bytes(admission.canonical(plan))
        reserve = path.with_suffix('.reserved');reserve.chmod(0o600)
        reserve.write_bytes(admission.canonical({'key':plan['key']}))
        self.assertEqual(admission.load_json(path.read_bytes()),plan)
        self.assertEqual(admission.load_json(reserve.read_bytes()),{'key':plan['key']})
        return plan

    def fresh(self):
        f = self.f;old = f.transport
        f.ledger.close();f.ledger = acceptance.Ledger(f.ledger.path,create=False)
        f.addCleanup(f.ledger.close)
        f.transport = selected.SelectedClaimTransport(copy.deepcopy(old.context),old.engine,
            roots=f.roots,install=f.install,retained_root=old.retained_root)
        # Bind through the actual canonical route; no handwritten acceptance.
        result = f.preflight();self.assertNotEqual(result['preflight'],'admitted')
        return f.transport

    def anchored(self, value):
        f = self.f;plan = value['planning'];item = value['semantic'];slot = item['slot']
        inputs = slot['session']['intent']['inputs']
        self.assertEqual(inputs['input']['original_assessment'],{'version':2,
            'kind':'selected-original-assessment-input-v2','planning_key':plan['key']})
        legacy = validator_binding.validate_inputs(plan['assignment'],f.roots,_reader=f.transport._selected_readable)
        self.assertEqual({k:v for k,v in inputs['input'].items() if k!='original_assessment'},legacy['input'])
        self.assertEqual(inputs['prompt'],legacy['prompt'])
        self.assertEqual(item['receipt']['inputs_digest'],component_controls.digest(inputs,'dispatcher-pure-v1'))
        for collection in (f.transport.engine.configured,f.transport.engine.started):
            self.assertEqual(len(collection),1)
            self.assertEqual(collection[0]['intent']['inputs'],inputs)
        actual = SemanticTransport._validator_result(f.transport,plan['assignment'],slot['session'],
            item['receipt']['pure_report'],{'run_id':slot['run_id']})
        self.assertEqual(actual['result_ref'],item['committed']['acceptances'][0]['result_ref'])
        self.assertEqual(actual['result_ref'],item['committed']['assessments'][0]['result_ref'])
        self.assertEqual(actual['observation']['skills_loaded'],[])
        self.assertEqual(actual['observation']['tool_policy']['grant']['native_tools'],[])

    def test_actual_codex_native_input_and_committed_result_ref_consume_original_split(self):
        _,value = self.accepted();self.anchored(value)

    def test_actual_claude_local_validator_input_consumes_original_split(self):
        _,value = self.accepted(admission.CLAUDE_PROVIDER);self.anchored(value)

    def test_actual_claude_declared_read_child_remains_skill_free_assessment(self):
        _,value = self.accepted(admission.CLAUDE_PROVIDER,child=True);self.anchored(value)
        [child] = value['source_proposal']['prepared']['skills']['lint-skill']['children']
        self.assertEqual((child['tools'],child['max_turns'],child['max_calls']),(['Read'],2,1))

    def test_rehashed_two_actual_files_fresh_transport_refuses_unchanged_canonical_history(self):
        self.accepted();before = self.retained_files();rows = self.rows();plan = self.rehash()
        after = self.retained_files();changed = {p for p in before if before[p]!=after[p]}
        self.assertEqual(len(changed),2)
        self.assertTrue(all(p.startswith('selected-ledger-plans/') for p in changed))
        transport = self.fresh()
        with self.assertRaisesRegex(BindingError,'input binding differs'):transport._original_ledger_inputs()
        self.assertEqual(self.rows(),rows)
        self.assertEqual(self.retained_files(),after)
        self.assertEqual(plan['split']['invalidated'],{'skill:lint-skill':['content']})
        self.f.no_target(transport)

    def test_rehashed_plan_slot_receipt_and_input_hash_still_refuse_actual_committed_rows(self):
        _,value = self.accepted();f = self.f;rows = self.rows();plan = self.rehash()
        # Corrupt ACTUAL local slot/receipt consistently, including its full input
        # pure report. Keep actual original configured/result and committed rows.
        _,dbpath = f.transport._index();index = f.transport._load_index(dbpath)
        [slot] = index['slots'];session = copy.deepcopy(slot['session'])
        session['intent']['inputs']['input']['original_assessment']['planning_key'] = plan['key']
        bare = {k:v for k,v in session.items() if k not in ('expected_identity','expected_pure_identity')}
        report_scope = {'original_package_digest':session['intent']['scope']['original_digest'],
            'derived_package_digest':session['intent']['derived_digest'],
            'host_digest':session['intent']['scope']['host_digest'],
            'request_digest':session['intent']['scope']['request_digest'],
            'workspace_digest':hashlib.sha256(session['intent']['scope']['workspace'].encode()).hexdigest()}
        report,binding = f.transport._inspect_semantic(bare,report_scope)
        session['expected_pure_identity'] = report['identity'];slot['session'] = session
        f.transport._write_index(dbpath,index)
        [path] = (f.transport.retained_root/'selected-semantic').glob('*.json')
        receipt = admission.load_json(path.read_bytes())
        receipt.update(session={k:v for k,v in session.items() if k!='expected_identity'},
            pure_report=report,binding=binding,
            inputs_digest=component_controls.digest(session['intent']['inputs'],'dispatcher-pure-v1'))
        path.chmod(0o600);path.write_bytes(admission.canonical(receipt))
        self.assertEqual(f.transport._load_index(dbpath)['slots'][0]['session'],session)
        self.assertEqual(admission.load_json(path.read_bytes()),receipt)
        native = SemanticTransport._validator_result(f.transport,plan['assignment'],session,report,{'run_id':slot['run_id']})
        self.assertNotEqual(native['result_ref'],rows['acceptances'][0]['result_ref'])
        self.assertEqual(f.transport.engine.started[0]['intent']['inputs'],
            value['semantic']['slot']['session']['intent']['inputs'])
        transport = self.fresh()
        with self.assertRaisesRegex(BindingError,'missing or duplicated'):transport._original_ledger_inputs()
        self.assertEqual(self.rows(),rows);f.no_target(transport)

    def test_rehashed_plan_before_pure_inspection_refuses_without_validator_start(self):
        f = self.f;capture = proof._capture_assessment_split;called = []
        def corrupt(*args,**kwargs):
            result = capture(*args,**kwargs);self.rehash();called.append(True);return result
        with patch.object(proof,'_capture_assessment_split',side_effect=corrupt):
            result = f.preflight()
        self.assertEqual(called,[True]);self.assertNotEqual(result['preflight'],'admitted')
        self.assertEqual(f.transport.engine.started,[])
        self.assertEqual(self.rows(),{'acceptances':[],'assessments':[]})
        self.assertFalse((f.transport.retained_root/'selected-semantic').exists())

    def test_postcommit_lost_ack_rehashed_actual_files_refuse_original_history(self):
        self.f.race(lost=True);rows = self.rows();self.rehash();transport = self.fresh()
        with self.assertRaisesRegex(BindingError,'input binding differs'):transport._original_ledger_inputs()
        self.assertEqual(self.rows(),rows);self.f.no_target(transport)

    def test_actual_prior_version_race_input_keeps_original_invalidated(self):
        value = self.f.race();self.anchored(value)

    def test_real_start_ack_loss_retains_one_marker_and_no_replacement(self):
        f = self.f;f.transport.engine.lost = True
        self.assertEqual(f.preflight()['preflight'],'waiting')
        [slot] = f.transport._selected_slots();inputs = copy.deepcopy(slot['session']['intent']['inputs'])
        f.transport.engine.lost = False
        self.assertEqual(f.preflight()['preflight'],'admitted')
        self.assertEqual(f.transport._original_ledger_inputs().document()['semantic']['slot']['session']['intent']['inputs'],inputs)
        f.no_target(f.transport)

    def test_actual_ledger_backup_restore_preserves_v2_input_and_v3_proof(self):
        _,value = self.accepted();f = self.f;backup = f.base/'original-backup.sqlite3'
        f.ledger.backup(backup);f.ledger.close();f.ledger.path.unlink()
        restored = acceptance.Ledger.restore(backup,f.ledger.path)
        if restored is not None:restored.close()
        f.ledger = acceptance.Ledger(f.ledger.path,create=False);f.addCleanup(f.ledger.close)
        f.ledger.path.chmod(0o600)
        transport = self.fresh();changes = f.ledger.db.total_changes
        self.assertEqual(transport._original_ledger_inputs().document(),value)
        self.assertEqual(f.ledger.db.total_changes,changes);f.no_target(transport)

    def marker_injury(self, change):
        _,value = self.accepted();slot = value['semantic']['slot'];inputs = copy.deepcopy(slot['session']['intent']['inputs'])
        change(inputs)
        with self.assertRaises((BindingError,admission.AdmissionError)):
            self.f.transport._check_original_task(value['planning']['assignment'],inputs)
        self.f.no_target(self.f.transport)

    def test_missing_marker_cannot_silently_use_old_v1_parser(self):
        self.marker_injury(lambda v:v['input'].pop('original_assessment'))

    def test_extra_marker_field_refuses(self):
        self.marker_injury(lambda v:v['input']['original_assessment'].update(permission=True))

    def test_boolean_marker_version_refuses(self):
        self.marker_injury(lambda v:v['input']['original_assessment'].update(version=True))

    def test_string_marker_version_refuses(self):
        self.marker_injury(lambda v:v['input']['original_assessment'].update(version='2'))

    def test_old_marker_version_refuses(self):
        self.marker_injury(lambda v:v['input']['original_assessment'].update(version=1))

    def test_foreign_marker_kind_refuses(self):
        self.marker_injury(lambda v:v['input']['original_assessment'].update(kind='caller-declared'))

    def test_foreign_marker_key_refuses(self):
        self.marker_injury(lambda v:v['input']['original_assessment'].update(planning_key='0'*64))

    def test_extra_native_input_field_refuses(self):
        self.marker_injury(lambda v:v['input'].update(permission=True))

    def test_replaced_actual_assignment_refuses_v2_marker(self):
        self.marker_injury(lambda v:v['input']['assignment'].update(publication=True))

    def test_replaced_actual_readable_bytes_refuse_v2_marker(self):
        def change(v):v['input']['files'][next(iter(v['input']['files']))] += '\nchanged'
        self.marker_injury(change)

    def test_old_unanchored_planning_record_refuses_without_upgrade_or_restart(self):
        self.accepted();self.rehash(version=1);before = self.retained_files();transport = self.fresh()
        with self.assertRaisesRegex(BindingError,'planning identity differs'):transport._original_ledger_inputs()
        self.assertEqual(self.retained_files(),before);self.f.no_target(transport)

    def test_private_input_call_without_actual_plan_boundary_refuses(self):
        f = self.f;f.transport._selected_original_ledger = f.ledger
        with self.assertRaisesRegex(BindingError,'original captured split'):
            proof.assessment_inputs(f.transport,{}, {})
        with self.assertRaises(BindingError):proof._CapturedAssessment({'accepted':True})
        self.assertEqual(f.transport.engine.started,[])

    def test_input_mailbox_limit_applies_to_complete_v2_marker(self):
        self.accepted();f = self.f;plan = proof._planning(f.transport);task = plan['assignment']
        legacy = validator_binding.validate_inputs(task,f.roots,_reader=f.transport._selected_readable)
        # Actual encoded legacy input fits the ORIGINAL cap; the mandatory
        # marker crosses it. Keep original constants, never omit/truncate data.
        limit = validator_binding.MAILBOX - validator_binding.MAILBOX_RESERVE
        key = next(iter(legacy['input']['files']))
        legacy['input']['files'][key] += 'Z' * (limit - len(admission.canonical(legacy)) - 1)
        self.assertEqual(len(admission.canonical(legacy)),limit-1)
        with self.assertRaisesRegex(BindingError,'mailbox'):proof.assessment_inputs(f.transport,task,legacy)
        f.no_target(f.transport)

    def test_original_validator_session_ast_is_exact_after_only_closed_branch_removed(self):
        path = Path(__file__).parents[1]/'cf_workflows/installed_semantics.py'
        tree = ast.parse(path.read_text());cls = next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='SemanticTransport')
        node = next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='validator_session')
        branch = next(n for n in ast.walk(node) if isinstance(n,ast.If) and isinstance(n.test,ast.Compare)
            and ast.unparse(n.test)=='type(self) is SelectedClaimTransport')
        parent = next(n for n in ast.walk(node) if hasattr(n,'body') and branch in n.body)
        i = parent.body.index(branch)
        self.assertEqual(ast.unparse(parent.body[i-1]),'from .selected_claim_inputs import SelectedClaimTransport')
        del parent.body[i-1:i+1]
        self.assertEqual(hashlib.sha256(ORIGINAL_VALIDATOR_SESSION.encode()).hexdigest(),
            '33f59e16c2360e239675f45c6c7261639fc6db3f13c79de536b1e3f3844db866')
        # Parse both in the SAME interpreter:3.13 adds AST fields to the same
        # original source. No production grammar/behavior is waived.
        expected = ast.parse(ORIGINAL_VALIDATOR_SESSION).body[0]
        self.assertEqual(ast.dump(node,include_attributes=False),ast.dump(expected,include_attributes=False))


# Exact original535 source, independently pinned before the U0 input branch.
ORIGINAL_VALIDATOR_SESSION = "def validator_session(self, task):\n        if task.get('provider') != admission.CLAUDE_PROVIDER or self._validator_binding is None:\n            raise BindingError('validator has no tool-free scoped admission')\n        lifecycle = []\n        for answer in task['clarifications']:\n            key = (answer['gate_id'], answer['answer_id'])\n            authorized = self._answered_gates.get(key)\n            if authorized is None or any(answer[name] != authorized[name] for name in\n                    ('gate_id', 'evidence_id', 'answer_id', 'value')):\n                raise BindingError('validator clarification lacks the original answered gate')\n            lifecycle.append(authorized)\n        correlation = 'cfg-validation-' + admission.digest({'claim': task['claim'], 'answers': lifecycle})[:40]\n        hook = getattr(type(self), '_selected_semantic_request', None)\n        original = hook(self, 'validation', correlation, task['request_id'], task) if hook else None\n        if original is None:\n            reader = getattr(type(self), '_selected_readable', None)\n            inputs = validator_binding.validate_inputs(task, self.roots,\n                _reader=(lambda key, expected: reader(self, key, expected)) if reader else None)\n            session, scope = self._semantic_session(inputs, correlation, 'validation')\n            report, binding = self._inspect_semantic(session, scope)\n            if binding != self._validator_binding:\n                raise BindingError('exact validator controls differ from structural admission')\n            before = getattr(type(self), '_selected_before_send', None)\n            if before: before(self, session, report, binding, task['request_id'])\n        else:\n            session, report, binding = original\n        session, run = self._send(session, report, task['request_id'])\n        return self._validator_result(task, session, report, run)"
