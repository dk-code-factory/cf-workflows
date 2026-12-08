"""Scoped handoff policies over literal assignments and narrow memory ports."""
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yaml

from tests import dk_pr_fix  # Registers the shipped production helpers only.
from prfix import initial_candidate
from tests import installed_scoped_reuse_component as component
from tests import installed_scoped_reuse_fixture as fixture


def load(name):
    spec = importlib.util.spec_from_file_location('scoped_rule_' + name, fixture.FIXTURE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HOST, ENDPOINT = load('host'), load('codex_app_server')


class ReachedPackageIdentity(BaseException):
    pass


class MemoryObservation:
    def __init__(self):
        self.stream = io.StringIO()

    def open(self, mode):
        assert mode == 'x'
        return self

    def __enter__(self):
        return self.stream

    def __exit__(self, *_):
        self.value = json.loads(self.stream.getvalue())


class MemoryWorkspace:
    def __init__(self):
        self.observation = MemoryObservation()

    def __truediv__(self, name):
        if name == 'source.txt':
            return SimpleNamespace(read_bytes=lambda: b'literal original source')
        assert name == '.fixture-observations/codex-turns.jsonl'
        return self.observation


class ScopedReuseRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.run',
                       'subprocess.Popen', 'sqlite3.connect', 'socket.socket', 'tempfile.mkdtemp'):
            guard = patch(target, side_effect=AssertionError('scoped rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_configuration_delta_changes_only_original_unused_model(self):
        configuration = {'agents': {'native': {'model': 'selected'}, 'unused': {'model': 'unused-seed-model'}},
                         'execution': {'network': 'none'}}
        changed = fixture.change_unused(configuration)
        self.assertEqual(changed['agents']['unused']['model'], 'unused-reuse-model')
        self.assertEqual(configuration['agents']['unused']['model'], 'unused-seed-model')
        changed['agents']['unused']['model'] = 'unused-seed-model'
        self.assertEqual(changed, configuration)
        for malformed in ({'agents': {}}, {'agents': {'unused': {'model': 'already-changed'}}}):
            with self.subTest(configuration=malformed), self.assertRaises((ValueError, KeyError)):
                fixture.change_unused(malformed)

    def test_candidate_covers_complete_delivery_and_removes_only_declared_routing(self):
        assignment = {'format': 'format', 'claim': 'original', 'invocation': 1,
            'task': {'assignment': 'inspect', 'definition': 'leaf', 'runtime_fingerprint': 'A', 'extension': {'x': 1}},
            'snapshot': {'full': 'snapshot'}, 'instructions': 'original', 'settings': {'full': 'settings'},
            'findings': [], 'verified_existing_fixes': {}, 'payload': {}, 'authorization': {}, 'report_contract': 'typed'}
        first = initial_candidate.render(assignment, turns=8)
        changed = copy.deepcopy(assignment)
        changed.update(claim='other', invocation=2); changed['task']['runtime_fingerprint'] = 'B'
        self.assertEqual(first, initial_candidate.render(changed, turns=8))
        self.assertNotIn('claim', first['task_input']); self.assertNotIn('invocation', first['task_input'])
        for key in ('snapshot', 'instructions', 'settings', 'findings', 'payload', 'authorization', 'report_contract'):
            changed = copy.deepcopy(assignment); changed[key] = {'changed': key}
            with self.subTest(field=key):
                self.assertNotEqual(first, initial_candidate.render(changed, turns=8))

    def test_native_prompt_requires_exact_base_schema_appendix_and_turns(self):
        phase = component.ScopedPhase.__new__(component.ScopedPhase)
        phase.case, phase.installed = self, Path('/literal/installed')
        schema = {'type': 'object', 'additionalProperties': False, 'properties': {'complete': {'type': 'boolean'}}}
        original = {'jobs': {'initial': {'steps': [{'with': {'output': {
            'format': 'json', 'repair-attempts': 0, 'schema': 'task-report'}}}]}}, 'schemas': {'task-report': schema}}
        candidate = {'prompt': 'Inspect the exact original assignment.', 'turns': 8}
        appendix = ('Structured output contract:\n'
            '- Return only valid JSON.\n'
            '- Do not wrap the JSON in markdown.\n'
            '- Do not include prose before or after the JSON.\n'
            '- The JSON must match this schema:\n' +
            json.dumps(schema, sort_keys=True, indent=2, ensure_ascii=False) + '\n')
        native = {'prompt': candidate['prompt'] + '\n\n' + appendix, 'turns': 8,
                  'output': {'format': 'json', 'schema': schema}}
        def read(path, *args, **kwargs):
            self.assertEqual(path, phase.installed / 'workflows/native.yml')
            return yaml.safe_dump(original)
        with patch.object(Path, 'read_text', read):
            phase.assert_native_prompt(native, candidate)
            changes = {
                'base': {'prompt': native['prompt'].replace('exact original', 'different', 1)},
                'base_only': {'prompt': candidate['prompt']},
                'missing_appendix': {'prompt': candidate['prompt'] + '\n\n'},
                'duplicate_appendix': {'prompt': native['prompt'] + appendix},
                'extra_suffix': {'prompt': native['prompt'] + 'extra'},
                'prose': {'prompt': native['prompt'].replace('only valid JSON', 'any text', 1)},
                'schema': {'output': {'format': 'json', 'schema': {'type': 'string'}}},
                'repair': {'output': {**native['output'], 'repair_attempts': 1}},
                'turns': {'turns': 7},
                'matching_changed_schema_and_prompt': {
                    'output': {'format': 'json', 'schema': {**schema, 'additionalProperties': True}},
                    'prompt': native['prompt'].replace('"additionalProperties": false', '"additionalProperties": true', 1)},
            }
            for name, change in changes.items():
                with self.subTest(change=name), self.assertRaises(AssertionError):
                    phase.assert_native_prompt({**native, **change}, candidate)

    def test_artifact_reference_is_relative_content_addressed_and_matches_value(self):
        namespace = Path('/literal/namespace')
        value = {'original': ['immutable', 1]}
        reference = 'artifacts/' + hashlib.sha256(fixture.canonical(value)).hexdigest() + '.json'
        reader = Mock(return_value=value)
        with patch.object(component, 'read', reader):
            self.assertEqual(component.artifact(namespace, reference), value)
            reader.assert_called_once_with(namespace / reference)
            reader.reset_mock()
            for invalid in ('/outside.json', '../outside.json', 'artifacts/not-a-hash.json', None):
                with self.subTest(reference=invalid), self.assertRaisesRegex(ValueError, 'artifact reference'):
                    component.artifact(namespace, invalid)
            reader.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'artifact bytes differ'):
                component.artifact(namespace, 'artifacts/' + 'b' * 64 + '.json')

    def test_scoped_request_requires_exact_version_and_phase_before_reservation(self):
        engine = SimpleNamespace(read_asset=Mock(return_value=json.dumps({
            'request_reference': 'requests/fixed.json', 'scoped_reuse': True})),
            package_identity=Mock(side_effect=ReachedPackageIdentity))
        context = {'skill': fixture.SKILL, 'scope': {'workspace': '/literal/workspace', 'original_root': '/literal/installed'}}
        for request in ({'fixture_version': True, 'phase': 'seed'}, {'fixture_version': 1, 'phase': 'other'},
                        {'fixture_version': 1}, {'fixture_version': 1, 'phase': 'seed', 'extra': True}):
            with self.subTest(request=request), self.assertRaises(ValueError):
                HOST.dispatch({**context, 'request': request}, engine)
        engine.package_identity.assert_not_called()
        for phase in ('seed', 'reuse'):
            with self.subTest(phase=phase), self.assertRaises(ReachedPackageIdentity):
                HOST.dispatch({**context, 'request': {'fixture_version': 1, 'phase': phase}}, engine)
        self.assertEqual(engine.package_identity.call_count, 2)

    def test_strict_endpoint_excludes_routing_and_hashes_complete_typed_assignment(self):
        instance = ENDPOINT.Endpoint.__new__(ENDPOINT.Endpoint)
        instance.workspace = MemoryWorkspace()
        instance.state, instance.thread, instance.turn, instance.events, instance.complete = 'turn', 'thread', 'turn', [], False
        assignment = {'payload_contract': fixture.CONTRACT, 'task': {'id': 'actual-task', 'skill': 'assess-scope',
            'definition': 'leaf', 'kind': 'scope', 'writes': False, 'checklist': [{'id': 'actual-check'}]}}
        schema = {'required': ['complete', 'checklist', 'findings', 'evidence', 'blockers', 'dispositions',
            'changes', 'commit_message', 'operations', 'audience', 'deliverables'], 'additionalProperties': False}
        def frame(value):
            return {'id': 1, 'method': 'turn/start', 'params': {'threadId': instance.thread,
                'input': [{'type': 'text', 'text': '\n\nTask input (JSON):\n' + json.dumps(value)}], 'outputSchema': schema}}
        for key in ('claim', 'invocation'):
            with self.subTest(routing=key), self.assertRaisesRegex(ValueError, 'routing'):
                instance.handle(frame({**assignment, key: 'forged'}))
        result = instance.handle(frame(assignment))
        observation = instance.workspace.observation.value
        self.assertEqual(observation['input_sha256'], hashlib.sha256(fixture.canonical(assignment)).hexdigest())
        self.assertNotIn('claim', observation); self.assertNotIn('invocation', observation)
        self.assertEqual(result[-1]['params']['turn']['status'], 'completed')
        self.assertEqual(observation['report']['checklist'], [{'id': 'actual-check', 'status': 'completed', 'evidence': ['current-source']}])
        self.assertTrue(instance.complete)
