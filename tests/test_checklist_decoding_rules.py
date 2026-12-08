"""Native report decoding and retained-row checks without workflow execution."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix  # Helper import path only; no fixture ancestry.
from prfix import app, core, ordinary_checklist_applied as applied, runtime_controls as rc

ROOT = Path('/unit/checklist-decoding')
AGENT = 'agent_' + 'a' * 32


def report(deliverables=None, operations=None, complete=True):
    return {'complete': complete, 'checklist': [], 'findings': [], 'evidence': [], 'blockers': [],
        'dispositions': [], 'changes': [], 'commit_message': None,
        'operations': [] if operations is None else operations, 'audience': None, 'deliverables': deliverables}


def delivery_values(raw):
    # This is the already validated delivery projection consumed by the digest
    # rule. Full source/current-owner validation belongs to the caller.
    context = SimpleNamespace(files=(('workflows/native.yml', 0o644,
        b'{"schemas":{"task-report":{"type":"object"}}}'),))
    prepared = {'output': {'prompt': 'review prompt', 'task_input': {'task': 'review'}},
        'native': {'agent': AGENT, 'session_fingerprint': 'b' * 64,
            'definition_sha256': 'c' * 64, 'definition_identity': 'd' * 64,
            'delivery': {'model': 'unit-model', 'effort': 'high', 'turns': 8},
            'continuation': {'workflow': 'workflows/native.yml', 'job_id': 'checklist',
                'step_id': 'task', 'run_id': 'e' * 32},
            'latest': {'invocation_id': 'original-invocation', 'message_owner_attempt_id': 'original-owner', 'sequence': 1},
            'worker': {'task_turns': 8}}}
    instruction = (b'Structured output contract:\n- Return only valid JSON.\n'
        b'- Do not wrap the JSON in markdown.\n- Do not include prose before or after the JSON.\n'
        b'- The JSON must match this schema:\n{\n  "type": "object"\n}\n')
    output_hash = hashlib.sha256(b'helper-native-dependency-output-contract-v2\0{"format":"json","schema":{"type":"object"}}').hexdigest()
    prepared['native']['output_contract_sha256'] = output_hash
    value = {key: copy.deepcopy(prepared['native'][key]) for key in
        ('agent', 'session_fingerprint', 'definition_sha256', 'definition_identity', 'delivery')}
    value.update(coordinate='workflows/native.yml/jobs/checklist/steps/task',
        current_run={'original_action': {'run_id': 'e' * 32}}, skill_identity='',
        attempt_id='selected-attempt', selected_attempt_id='selected-attempt',
        task_attempt_id='next-owner', message_owner_attempt_id='next-owner', invocation_id='next-invocation',
        operation_digest='f' * 64, dispatch_input_digest='1' * 64,
        structured_sha256=hashlib.sha256(rc.go_json(raw)).hexdigest(),
        prompt_sha256=hashlib.sha256(b'helper-native-dependency-prompt-v2\0review prompt\n\n' + instruction).hexdigest(),
        input_sha256=hashlib.sha256(b'helper-native-dependency-task-input-v2\0{"task":"review"}').hexdigest(),
        output_sha256=output_hash, message={'sequence': 2, 'generation': 1, 'status': 'succeeded'},
        worker={'task_turns': 8, 'remaining_turns': 5, 'status': 'idle'})
    return value, context, prepared, {'agent': AGENT, 'report': raw}


class ChecklistDecodingRules(unittest.TestCase):
    def check_rows(self, raw, *, complete=True, error=None):
        try: decoded = app.decode_native_report(raw)
        except app.ReportContractError: decoded = raw
        reference = 'artifacts/' + '2' * 64 + '.json'
        claim = {'id': 'claim-original', 'task': 'review', 'report': reference,
            'state': 'complete' if complete else 'incomplete', 'coverage': 'coverage-original' if complete else ''}
        assignment = {'task': {'kind': 'review', 'checklist': []}, 'findings': []}
        artifact = {'claim': claim['id'], 'agent': AGENT, 'round': 1, 'report': copy.deepcopy(decoded)}
        if error is not None: artifact['contract_error'] = error
        encoded = core.canonical(decoded).decode()
        def execute(sql, parameters):
            if sql == 'SELECT agent,report,reason FROM report_rejections WHERE claim_id=? AND round=1':
                self.assertEqual(parameters, (claim['id'],))
                row = (AGENT, encoded, error) if error is not None else None
            elif sql == 'SELECT agent,report FROM submissions WHERE claim_id=? AND round=1':
                self.assertEqual(parameters, (claim['id'],))
                row = None if error is not None else (AGENT, encoded)
            elif sql == 'SELECT task,kind,fingerprint,agent,report FROM accepted_reports WHERE reference=?':
                self.assertEqual(parameters, (reference,))
                row = ('review', 'review', claim['coverage'], AGENT, encoded)
            else: raise AssertionError('unexpected SQL: ' + sql)
            return SimpleNamespace(fetchone=lambda: row)
        def read(root, requested):
            self.assertEqual((root, requested), (ROOT, reference))
            return copy.deepcopy(artifact)
        feedback = {'checklist': [], 'prior_report': reference, 'original_findings': []}
        if error is not None: feedback['contract_error'] = error
        result = {'claim': claim['id'], 'complete': complete, 'agent': AGENT, 'settled': complete,
            'feedback': feedback, 'report': reference}
        ledger = SimpleNamespace(db=SimpleNamespace(execute=execute))
        with patch.object(core, 'read_artifact', side_effect=read):
            applied._result_rows(ROOT, ledger, claim, assignment, {'agent': AGENT, 'report': raw}, result)
            # The stored representation is part of the rule: swapping raw and
            # decoded forms must refuse even when their meanings agree.
            if raw != decoded:
                artifact['report'] = copy.deepcopy(raw)
                with self.assertRaises(rc.RuntimeUnavailable):
                    applied._result_rows(ROOT, ledger, claim, assignment, {'agent': AGENT, 'report': raw}, result)
        return decoded

    def test_required_nulls_and_original_json_string_fields_retain_decoded_rows(self):
        for value, operations, complete in ((None, [], True),
                ('{"fraction":0.1,"items":[1]}', ['{}'], True), ('{}', [], False)):
            raw = report(value, operations, complete)
            original = copy.deepcopy(raw)
            with self.subTest(value=value, complete=complete):
                decoded = self.check_rows(raw, complete=complete)
                self.assertNotIn('commit_message', decoded); self.assertNotIn('audience', decoded)
                if value is None: self.assertNotIn('deliverables', decoded)
                else: self.assertEqual(decoded['deliverables'], core.bounded_json(value))
                self.assertEqual(decoded['operations'], [{}] if operations else [])
                self.assertEqual(raw, original)

    def test_original_decoder_failure_keeps_raw_wire_and_checklist_rejection_keeps_decoded_wire(self):
        for value, operations, checklist_error in (('{', [], False), ('{}', ['{'], False), ('{}', [], True)):
            raw = report(value, operations)
            with self.subTest(value=value, operations=operations, checklist_error=checklist_error):
                if checklist_error:
                    expected = app.decode_native_report(raw)
                else:
                    with self.assertRaises(app.ReportContractError): app.decode_native_report(raw)
                    expected = raw
                self.assertEqual(self.check_rows(raw, complete=False, error='invalid report'), expected)

    def test_open_fields_require_bounded_json_objects_and_preserve_retained_object_reports(self):
        for field in ('deliverables', 'operations'):
            for value in ('[]', 'null', '1', '"text"', '{"value":NaN}', '{"value":"\\ud800"}'):
                raw = report(); raw[field] = [value] if field == 'operations' else value
                with self.subTest(field=field, value=value), self.assertRaises(app.ReportContractError):
                    app.decode_native_report(raw)
        original = report({'fraction': .1}, [{'kind': 'comment', 'payload': {'body': 'original'}}])
        original.pop('commit_message'); original.pop('audience')
        self.assertEqual(app.decode_native_report(original), original)

    def test_decoded_equivalent_report_never_substitutes_for_exact_raw_native_structured_digest(self):
        raw = report('{}', ['{}'])
        value, context, prepared, inputs = delivery_values(raw)
        self.assertIs(applied._native_delivery(value, context, prepared, inputs), value)
        decoded = app.decode_native_report(raw)
        self.assertNotEqual(rc.go_json(raw), rc.go_json(decoded))
        value['structured_sha256'] = hashlib.sha256(rc.go_json(decoded)).hexdigest()
        with self.assertRaises(rc.RuntimeUnavailable): applied._native_delivery(value, context, prepared, inputs)
