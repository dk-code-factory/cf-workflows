"""Actual canonical Q2 checks with a stack-only projection association; SCRIPTED ports."""
import ast
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import installed_selected_semantics as projection
from cf_workflows import selected_semantic_revised as revised
from cf_workflows import admission
from cf_workflows.validator_binding import BindingError
import test_selected_revised_accepted as actual


class ProjectionFactor(unittest.TestCase):
    def test_full_projection_statement_order_and_original_transport_are_exact(self):
        root=Path(__file__).resolve().parents[1]
        tree=ast.parse((root/'cf_workflows/installed_selected_semantics.py').read_bytes())
        def function(name):
            return copy.deepcopy(next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name==name))
        method=function('_selected_specialization')
        start=function('_selected_projection_start');finish=function('_selected_projection_finish')
        method.body=[method.body[0],*start.body[:-1],*method.body[2:-1],*finish.body]
        self.assertEqual(ast.dump(method,include_attributes=False),
            ast.dump(ast.parse('class Original:\n'+ORIGINAL_SOURCE).body[0].body[0],include_attributes=False))
        self.assertEqual(hashlib.sha256((root/'cf_workflows/selected_claim_inputs.py').read_bytes()).hexdigest(),ORIGINAL_TRANSPORT)


class ProjectionAssociation(unittest.TestCase):
    def setUp(self):
        self.f=actual.RevisedAccepted('test_actual_codex_third_validator_accepts_original_revised_compiler_and_committed_rows')
        self.f.setUp();self.addCleanup(self.f.doCleanups)

    def intercept(self,check):
        original=revised._selected_revised_projection;seen=[]
        def observed(transport,outcome,association,**arguments):
            seen.append(association);check(original,transport,outcome,association,arguments)
            return original(transport,outcome,association,**arguments)
        with patch.object(revised,'_selected_revised_projection',side_effect=observed):
            proof=self.f.accepted()
        self.assertEqual(len(seen),1);self.assertTrue(seen[0].used)
        self.assertEqual(len(self.f.f.transport.engine.started),3)
        return proof

    def test_original_initial_projection_and_both_real_observers_keep_all_full_projection_checks(self):
        with patch.object(revised,'projection_request',wraps=revised.projection_request) as request, \
             patch.object(projection,'_selected_projection_finish',wraps=projection._selected_projection_finish) as finish:
            proof=self.f.accepted();self.assertEqual((request.call_count,finish.call_count),(1,2))
            self.f.fresh();self.assertEqual(self.f.f.transport.original_revised_inputs().document(),proof)
            self.assertEqual((request.call_count,finish.call_count),(1,3))
        self.assertEqual(len(self.f.f.transport.engine.started),3)

    def test_genuine_set_values_are_copied_without_serialization_or_aliasing(self):
        def check(call,transport,outcome,association,arguments):
            def sets(value):
                if isinstance(value,set):return [value]
                if isinstance(value,dict):return [item for v in value.values() for item in sets(v)]
                if isinstance(value,(list,tuple)):return [item for v in value for item in sets(v)]
                return []
            saved=sets(association.content);current=sets(revised._projection_values(transport,outcome))
            self.assertTrue(saved,'actual canonical state must retain its native set values')
            self.assertEqual(saved,current)
            self.assertTrue(all(left is not right for left,right in zip(saved,current)))
            actual=sets({'context':transport.context,'prepared':transport._selected_prepared,
                'structural':transport._selected_structural,'target':transport._selected_target,
                'proof':transport._selected_proof,'record':transport._selected_record})
            self.assertTrue(actual)
            sentinel='changed-after-authenticated-original-set'
            self.assertNotIn(sentinel,actual[0]);actual[0].add(sentinel)
            try:
                with self.assertRaises(BindingError):call(transport,outcome,association,**arguments)
                self.assertNotIn(sentinel,saved[0])
            finally:actual[0].remove(sentinel)
            self.assertFalse(association.used)
        self.intercept(check)

    def test_foreign_actual_transport_refuses_stack_association(self):
        def check(call,transport,outcome,association,arguments):
            with self.assertRaisesRegex(BindingError,'foreign'):
                call(copy.copy(transport),outcome,association,**arguments)
        self.intercept(check)

    def test_changed_actual_outcome_refuses_stack_association(self):
        def check(call,transport,outcome,association,arguments):
            changed=copy.deepcopy(outcome);changed['assessment']['summary']='Changed after authenticated observation.'
            with self.assertRaisesRegex(BindingError,'changed after'):
                call(transport,changed,association,**arguments)
        self.intercept(check)

    def test_changed_actual_current_record_refuses_stack_association(self):
        def check(call,transport,outcome,association,arguments):
            old=transport._selected_record
            changed='0'*64 if old['prepared_digest']!='0'*64 else '1'*64
            transport._selected_record={**old,'prepared_digest':changed}
            try:
                with self.assertRaisesRegex(BindingError,'changed after'):
                    call(transport,outcome,association,**arguments)
            finally:transport._selected_record=old
        self.intercept(check)

    def test_changed_actual_configuration_still_hits_original_projection_guard(self):
        def check(call,transport,outcome,association,arguments):
            config=Path(transport.roots['repository'])/'agents.yml';old=config.read_bytes()
            config.write_bytes(old+b'\n# changed after genuine observation\n')
            try:
                with self.assertRaisesRegex(BindingError,'source or configuration changed'):
                    call(transport,outcome,association,**arguments)
            finally:config.write_bytes(old)
            # Failed projection consumed its frame; a fresh frame is made only
            # by the actual observer, so this intercepted failed call refuses.
        original=revised._selected_revised_projection;seen=[]
        def observed(transport,outcome,association,**arguments):
            seen.append(association);check(original,transport,outcome,association,arguments)
            raise BindingError('intentional controlled projection failure')
        self.f.answered()
        with patch.object(revised,'_selected_revised_projection',side_effect=observed):
            result=self.f.f.preflight()
        self.assertNotEqual(result['preflight'],'admitted',result)
        self.assertEqual(len(seen),1);self.assertTrue(seen[0].used)
        self.assertIsNone(self.f.f.transport._selected_revised_inputs)
        self.assertEqual(len(self.f.f.transport.engine.started),3)

    def test_original_end_expired_before_projection_refuses_without_consuming(self):
        def check(call,transport,outcome,association,arguments):
            with patch('cf_workflows.installed_sessions.time.clock_gettime_ns',return_value=association.end_ns):
                with self.assertRaises(admission.AdmissionError):call(transport,outcome,association,**arguments)
            self.assertFalse(association.used)
        self.intercept(check)

    def test_actual_consumed_stack_association_cannot_be_reused(self):
        original=revised._selected_revised_projection;seen=[]
        def observed(transport,outcome,association,**arguments):
            value=original(transport,outcome,association,**arguments);seen.append(association)
            with self.assertRaisesRegex(BindingError,'already consumed'):
                original(transport,outcome,association,**arguments)
            return value
        with patch.object(revised,'_selected_revised_projection',side_effect=observed):self.f.accepted()
        self.assertEqual(len(seen),1);self.assertTrue(seen[0].used)

    def test_handwritten_association_has_no_original_seal(self):
        with self.assertRaises(BindingError):revised._ProjectionAssociation(self.f.f.transport,{},'invented',2_000_000_000)


ORIGINAL_SOURCE='    def _selected_specialization(self, admitted, *, inputs, entry):\n        """Project only the current canonical post-semantic result onto its retained target.\n\n        Called by the original preflight after semantic.admit, never by public\n        ingress. No acceptance, capture, engine admission or target start occurs.\n        """\n        prepared, target, structural = self._selected_prepared, self._selected_target, self._selected_structural\n        _require(prepared is not None and target is not None and structural is not None and\n                 self._selected_proof is not None and entry == \'workflows/main.yml\',\n                 \'selected projection has no current original preparation\')\n        _require(admitted.get(\'preflight\') == \'admitted\' and admitted.get(\'structural\') == \'accepted\' and\n                 admitted.get(\'semantic\') == \'accepted\' and \'error\' not in admitted and\n                 admitted.get(\'proposal\') == self._selected_proposal and\n                 all(admitted.get(key) == structural[key] for key in\n                     (\'snapshot\', \'snapshot_digest\', \'admission_input\')),\n                 \'selected projection requires its exact semantically accepted proposal\')\n        expected = structural[\'admission\']\n        expected_request = expected[\'request_id\']\n        from .selected_claim_inputs import SelectedClaimTransport\n        if type(self) is SelectedClaimTransport and self._selected_supplement is not None:\n            from .selected_semantic_revised import projection_request\n            expected_request = projection_request(self)\n        observed = admitted[\'admission\']\n        _require(set(observed) == set(expected) and observed[\'semantic\'] == \'accepted\' and\n                 all(observed[key] == expected[key] for key in expected if key not in (\'semantic\', \'evidence_refs\')) and\n                 observed[\'evidence_refs\'][:len(expected[\'evidence_refs\'])] == expected[\'evidence_refs\'] and\n                 len(observed[\'evidence_refs\']) > len(expected[\'evidence_refs\']) and\n                 all(isinstance(ref, str) and ref.startswith(\'native:\') and len(ref) > len(\'native:\')\n                     for ref in observed[\'evidence_refs\'][len(expected[\'evidence_refs\']):]) and\n                 admitted[\'assessment\'][\'request_id\'] == expected_request and\n                 admitted[\'assessment\'][\'evidence_id\'] == semantic.evidence_id(structural),\n                 \'selected projection lacks its original semantic evidence\')\n        assessment = _fields(admitted[\'assessment\'], (\'request_id\', \'evidence_id\', \'validator\',\n            \'summary\', \'conflicts\', \'uncertainties\', \'resolved\'))\n        semantic.check_verdict({\'verdict\': \'accepted\', **{key: assessment[key] for key in\n            (\'summary\', \'conflicts\', \'uncertainties\', \'resolved\')}}, set(semantic.locations(structural)),\n            {answer[\'answer_id\'] for answer in admitted[\'clarifications\']})\n        reuse = _fields(admitted[\'reuse\'], (\'reused\', \'subjects\', \'invalidated\'))\n        references = expected[\'evidence_refs\'] + sorted({\'native:\' + reference for reference in reuse[\'reused\'].values()})\n        if assessment[\'validator\'] is not None:\n            validator = semantic.check_validator(assessment[\'validator\'], \'selected.validator\')\n            _require(validator[\'agent\'] == semantic.validator_agent(structural)[0] and\n                     validator[\'claim\'] == \'cfg-assess-\' + semantic.evidence_id(structural)[4:36],\n                     \'selected projection validator differs from its exact assignment\')\n            references.append(\'native:\' + validator[\'result_ref\'])\n        else:\n            _require(bool(reuse[\'reused\']) and reuse[\'subjects\'] == [],\n                     \'selected projection has no original validator or reused acceptance\')\n        _require(observed[\'evidence_refs\'] == references, \'selected projection semantic references differ\')\n        record = prepared[\'prepared\']\n        selected_role = next(iter(record[\'runtime\'][\'providers\']))\n        _require(admission.preparation_digest(record) == prepared[\'prepared_digest\'] ==\n                 target[\'manifest\'][\'prepared_digest\'] == self._selected_proof[\'prepared_digest\'] and\n                 self._selected_proof[\'manifest_key\'] == target[\'manifest\'][\'key\'] and\n                 self._selected_proof[\'manifest_sha256\'] == admission.digest(target[\'manifest\']) and\n                 self._selected_proof[\'component\'] == target[\'component\'] and\n                 structural[\'snapshot\'][\'capabilities\'][\'bindings\'][selected_role][\'scoped_evidence\'] ==\n                     self._selected_proof and\n                 skills.session_plan(admitted) == skills.prepared_session_plan(record) and\n                 dk_pr_fix.workflow_projection(admitted[\'snapshot\']) == dk_pr_fix.prepared_projection(record) and\n                 inputs == dk_pr_fix.prepared_projection(record)[\'inputs\'],\n                 \'selected projection differs from its original task or inputs\')\n        self.check_enclosing_scope()\n        config = admission.read_file(self.roots[\'repository\'], \'agents.yml\', \'engine_configuration\')\n        _require((config == self._selected_config or self._selected_record is not None and\n                 hashlib.sha256(config).hexdigest()==self._selected_record[\'structural\'][\'config_sha256\']) and\n                 self.engine.package_identity(root=str(self.install)) == target[\'manifest\'][\'source_package_identity\'],\n                 \'selected projection source or configuration changed\')\n        root = Path(target[\'root\'])\n        _require(root == self.retained_root / \'selected-targets\' / target[\'manifest\'][\'key\'],\n                 \'selected projection names another retained target\')\n        identity = derived_package._selected_read(root.with_suffix(\'.json\'), root,\n            target[\'manifest\'], target[\'inputs\'], self)\n        self._bind_selected_preparation(self._selected_proof[\'evidence\'], target, config, selected_role, prepared[\'prepared\'])\n        _require(identity == target[\'identity\'] and\n                 admission.read_file(self.roots[\'repository\'], \'agents.yml\', \'engine_configuration\') == config and\n                 self.engine.package_identity(root=str(self.install)) == target[\'manifest\'][\'source_package_identity\'],\n                 \'selected projection capture changed\')\n        return copy.deepcopy({\'kind\': \'installed_selected_skill_projection\', \'root\': target[\'root\'],\n            \'manifest\': target[\'manifest\'], \'inputs\': target[\'inputs\'], \'identity\': identity})\n'
ORIGINAL_TRANSPORT='eba067e39eb00c41196cc008dabca04e50cfc97e9704e0219cd0979bb76cb96d'
