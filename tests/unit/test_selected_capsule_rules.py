"""Capsule/request rules over literal source bytes and acquired source ports.

Owned capture, original semantic journals, publication and restore stay in the
integration file. No repository or accepted workflow creates these fixtures.
"""
import copy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests.test_selected_applied_data import golden

sys.path.insert(0, str(Path(__file__).resolve().parents[2] /
                       'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
from prfix import selected_claim_inputs as capsule

rc = capsule.rc


def capsule_values():
    scope = {'version': 1, 'skill': 'dk-pr-fix', 'workspace': '/unit/workspace',
        'original_root': '/unit/install', 'original_digest': '1' * 64, 'host_digest': '2' * 64,
        'request_id': 'original-request', 'request_digest': '3' * 64}
    raw_request = {'inputs': {'request': {'instructions': 'Review the change.'},
        'deployment': {}, 'configuration': None, 'invocation': {}}}
    proposal = {'configuration': None, 'invocation': {}}
    prepared = {'runtime': {'providers': {'task': 'codex-app-server'}}}
    prepared_digest = capsule.digest(prepared)
    sessions = {'occurrences': [{'occurrence': 'selected-reviewer', 'skills': [{'id': 'lint'}]}],
                'verification': {'skills': []}}
    contract = {'anchor': '4' * 64, 'admission_digest': '5' * 64, 'sessions': sessions,
                'inputs': {}, 'source_files': {'source.yaml': hashlib.sha256(b'literal source').hexdigest()}}
    task = {'skills': [], 'tools': 'read-only', 'publication': False}
    session = {'expected_identity': '6' * 64, 'intent': {'inputs': {'input': {'assignment': task}}}}
    original = {'version': 1, 'kind': 'cf-selected-claim-original-inputs-v1', 'execution_authority': 'none',
        'scope': scope, 'raw_request': raw_request, 'raw_request_value_sha256': capsule.digest(raw_request),
        'proposal_key': '7' * 64, 'proposal': proposal, 'revision': None,
        'prepared_digest': prepared_digest, 'prepared': prepared,
        'semantic': {'admitted': {'preflight': 'admitted', 'structural': 'accepted', 'semantic': 'accepted',
            'snapshot_digest': contract['admission_digest'], 'assessment': {'validator': {'role': 'fixed-validator'}}},
            'task': task, 'slot': {'attempted': True, 'run_id': 'original-run', 'session': session,
                'application_request': 'original-application'},
            'receipt': {'proposal_key': '7' * 64, 'session': {key: value for key, value in session.items()
                if key != 'expected_identity'}, 'application_request': 'original-application'}},
        'projection': {'manifest': {'scope': scope, 'prepared_digest': prepared_digest,
            'source_files': {path: {'sha256': digest} for path, digest in contract['source_files'].items()}}, 'inputs': {}},
        'workflow_projection': {}, 'sessions': sessions,
        'source_proposal': {'revision': None, 'prepared': prepared, 'prepared_digest': prepared_digest,
            'key': '7' * 64, 'proposal': proposal, 'scope': scope,
            'preparation_inputs': {key: raw_request['inputs'][key] for key in ('request', 'deployment')}},
        'claim_authority': 'not_granted', 'applied_evidence': 'required-before-acceptance'}
    original['key'] = capsule.digest(original)
    original_closure = capsule.canonical({'files': contract['source_files']})
    value = {'version': 1, 'kind': 'cf-selected-input-capsule-v1', 'execution_authority': 'none',
        'input_key': capsule.digest({'scope': scope, 'raw_request': raw_request}), 'original': original,
        'source_anchor': contract['anchor'], 'original_closure': {'mode': 0o644,
            'sha256': hashlib.sha256(original_closure).hexdigest()}}
    value['key'] = capsule.digest(value)
    files = {'source.yaml': (0o644, b'literal source'), capsule.ORIGINAL_CLOSURE: (0o644, original_closure)}
    encode(files, value)
    base = {'source.yaml': files['source.yaml'], 'closure.json': files[capsule.ORIGINAL_CLOSURE]}
    selected = [{'selection': {'children': [], 'arguments': ''}}]
    return files, value, base, contract, selected


def encode(files, value):
    """Encode supplied values and the ordinary enclosing inventory, without validation."""
    files[capsule.PATH] = (0o644, capsule.canonical(value))
    original = rc.strict_json(files[capsule.ORIGINAL_CLOSURE][1])
    files['closure.json'] = (0o644, capsule.canonical({**original, 'files': {
        path: hashlib.sha256(raw).hexdigest() for path, (_, raw) in files.items() if path != 'closure.json'}}))


def read_values(value):
    endpoint, _ = golden()
    before = endpoint['dependency']['current_run']
    before['original_action'].update(workflow='workflows/helper.yml', job_id='action', step_id='action')
    scope = value['original']['scope']
    before['package'].update(digest=scope['original_digest'], host_digest=scope['host_digest'])
    before['provenance'] = {'version': 1, 'purpose': 'workflow', 'skill': 'dk-pr-fix',
        'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
    port = object.__new__(rc.RuntimeComponentPort)
    port._phase = 'execute'; port._operation = 'claim'; port._caller_end_ns = 200_000_000_000
    port._descriptor = {'socket': '/unit/socket', 'token': 'f' * 64}
    port._context = copy.deepcopy(before['original_action']); port._owner = copy.deepcopy(before['runtime_owner'])
    return port, before


class SelectedCapsuleRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('selected capsule rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        for name, value in (('monotonic', 100.0), ('monotonic_ns', 100_000_000_000)):
            clock = patch.object(rc.time, name, return_value=value)
            clock.start(); self.addCleanup(clock.stop)
        self.files, self.value, self.base, self.contract, self.selected = capsule_values()
        self.port, self.before = read_values(self.value)
        def source_values(files):
            self.assertEqual(files, self.base)
            return copy.deepcopy(self.contract), copy.deepcopy(self.selected)
        # The preexisting selected-source parser is a separate input contract.
        # Its actual produced graph/inventory remains integration coverage.
        parser = patch.object(capsule.selected_source, 'validate', side_effect=source_values)
        parser.start(); self.addCleanup(parser.stop)

    def read(self, raw_request=None):
        calls = []
        def rpc(descriptor, query, end):
            calls.append((copy.deepcopy(query), end))
            self.assertEqual(descriptor, self.port._descriptor)
            return copy.deepcopy(self.before) if query['operation'] == 'get_current_run' else {'acquired': 'source-frame'}
        with patch.object(rc, '_rpc', side_effect=rpc), \
                patch.object(capsule.native_controls, '_files', return_value={'helpers/literal.py': (0o444, b'helper')}), \
                patch.object(capsule.retained_source, '_decode_owned', return_value=(self.files, {'capture_identity': 'a' * 64})):
            context = capsule.read(self.port, self.value['original']['raw_request'] if raw_request is None else raw_request,
                                   _actions_root=Path('/unit/actions'))
        self.assertEqual([query['operation'] for query, _ in calls],
            ['get_current_run', 'get_current_source_closure_v1', 'get_current_run'])
        self.assertEqual({end for _, end in calls}, {102.0})
        return context

    def test_changed_original_request_values_refuse_the_acquired_capsule(self):
        context = self.read()
        self.assertEqual(context.original_inputs(), self.value['original'])
        changed = copy.deepcopy(self.value['original']['raw_request'])
        changed['inputs']['request']['instructions'] += ' changed'
        with self.assertRaises(rc.RuntimeUnavailable): self.read(changed)

    def test_foreign_original_request_provenance_refuses_context_publication(self):
        self.read()
        for field in ('request_id', 'request_digest', 'source_digest', 'workspace_digest'):
            with self.subTest(field=field):
                saved = self.before['provenance'][field]
                self.before['provenance'][field] = 'foreign-request' if field == 'request_id' else 'f' * 64
                with self.assertRaises(rc.RuntimeUnavailable): self.read()
                self.before['provenance'][field] = saved

    def test_expired_or_missing_original_end_refuses_before_rpc(self):
        self.read()
        for end in (0, None):
            with self.subTest(end=end), patch.object(rc, '_rpc', side_effect=AssertionError('unexpected expired RPC')):
                self.port._caller_end_ns = end
                with self.assertRaises(rc.RuntimeUnavailable):
                    capsule.read(self.port, self.value['original']['raw_request'], _actions_root=Path('/unit/actions'))

    def test_capsule_identity_schema_and_data_only_authority_are_closed(self):
        self.assertEqual(capsule.validate(self.files), (self.base, self.value))
        for field, value in (('version', True), ('kind', 'foreign'), ('execution_authority', 'granted'),
                             ('input_key', 'f' * 64), ('source_anchor', 'f' * 64), ('extra', True)):
            with self.subTest(field=field):
                changed = copy.deepcopy(self.value); changed[field] = value
                changed['key'] = capsule.digest({key: item for key, item in changed.items() if key != 'key'})
                files = copy.deepcopy(self.files); encode(files, changed)
                with self.assertRaises(rc.RuntimeUnavailable): capsule.validate(files)

    def test_rehashed_original_claim_and_semantic_authority_fields_are_bound(self):
        capsule.validate(self.files)
        for field, value in (('version', True), ('claim_authority', 'granted'), ('revision', {}),
                             ('raw_request_value_sha256', 'f' * 64), ('applied_evidence', 'not-required')):
            with self.subTest(field=field):
                changed = copy.deepcopy(self.value)
                changed['original'][field] = value
                changed['original']['key'] = capsule.digest({key: item for key, item in changed['original'].items() if key != 'key'})
                changed['key'] = capsule.digest({key: item for key, item in changed.items() if key != 'key'})
                files = copy.deepcopy(self.files); encode(files, changed)
                with self.assertRaises(rc.RuntimeUnavailable): capsule.validate(files)

    def test_context_constructor_cannot_grant_claim_permission(self):
        with self.assertRaises(rc.RuntimeUnavailable):
            capsule.SelectedInputContext({}, {}, {}, {}, {}, object(), Path('/unit/actions'), 200.0)
        context = self.read()
        first = context.original_inputs(); first['raw_request']['changed'] = True
        self.assertEqual(context.original_inputs(), self.value['original'])
        self.assertFalse(hasattr(context, 'before_reserve'))
        with patch.object(rc.time, 'monotonic', return_value=context.deadline):
            with self.assertRaises(rc.RuntimeUnavailable): context.original_inputs()
