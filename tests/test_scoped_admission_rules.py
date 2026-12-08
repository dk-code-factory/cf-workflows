"""Scoped evidence and preparation decisions on literal in-memory records."""
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from cf_workflows import admission, scoped_admission, semantic


def report(definition='d' * 64):
    scope = {key: hashlib.sha256(key.encode()).hexdigest() for key in scoped_admission.SCOPE_FIELDS}
    return {**scope, 'version': 1, 'kind': 'dispatcher-plan-pure-v1',
            'selection_binding': 'captured-config-only', 'execution_authority': 'none',
            'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
            'bound': True, 'pending': False, 'admitted': True,
            'selected_role': 'reader', 'selected_runtime': scoped_admission.RUNTIME,
            'policy_revision': scoped_admission.POLICY_REVISION,
            'identity': '1' * 64, 'config_sha256': '2' * 64, 'sources_digest': '3' * 64,
            'inputs_digest': '4' * 64, 'occurrences': [{
                'coordinate': 'workflows/configure-explain.yml/jobs/explain/steps/0',
                'status': 'admitted', 'role_identity': '5' * 64,
                'definition_sha256': definition, 'definition_digest': '6' * 64,
                'controls_digest': '7' * 64, 'output_digest': '8' * 64,
                'runtime_policy': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                                   'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
                'effective_controls': {'model': 'reader-model', 'effort': '', 'native_tools': [],
                    'broker_grants': [], 'turns': 8, 'turn_ceiling': 32, 'formatting_tool': True}}]}


def prepared_record():
    return dict(profiles={}, semantic_required=False,
        original={'original_instructions': 'Explain this configuration.'},
        skills={'lint-skill': {'sha256': 'a' * 64}},
        effective_permissions={'push': {'effective': False}},
        tasks=[{'adapter': 'configure', 'writes': False}], stages=[{'kind': 'tasks'}],
        runtime={'providers': {'reader': admission.CLAUDE_PROVIDER, 'unselected': admission.CODEX_PROVIDER}})


class ScopedAdmissionRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('scoped unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.record = prepared_record()
        self.evidence = report()
        self.scope = {key: self.evidence[key] for key in scoped_admission.SCOPE_FIELDS}

    def prepare(self, record):
        arguments = dict(request={}, configuration=None, invocation={}, deployment={}, roles={}, roots={})
        with patch.object(admission, '_prepare', return_value=record) as compiler:
            result = admission.prepare(**arguments)
        compiler.assert_called_once_with({}, None, {}, {}, {}, {}, None, read_asset=None)
        return result

    def prepared(self, record=None):
        record = self.record if record is None else record
        return dict(preflight='prepared', structural='pending', semantic=None, prepared=record,
                    prepared_digest=admission.preparation_digest(record))

    def bind(self, evidence=None):
        return scoped_admission.binding(self.evidence if evidence is None else evidence,
            scope=self.scope, definition_sha256='d' * 64, model='reader-model',
            providers=self.record['runtime']['providers'])

    def admit(self, prepared=None):
        return scoped_admission.admit(self.prepared() if prepared is None else prepared, self.evidence,
            scope=self.scope, definition_sha256='d' * 64, engine='fixture-engine')

    def test_preparation_digest_is_order_independent_sensitive_and_default_compatible(self):
        record = self.record
        profiles = {'z': {admission.CLAUDE_SKILL_PROFILE, admission.CLAUDE_CHILD_PROFILE},
                    'a': {admission.CODEX_SKILL_PROFILE}}
        record['profiles'] = profiles
        before = copy.deepcopy(record)
        first = self.prepare(record)
        self.assertEqual(first['preflight'], 'prepared', first)
        self.assertIs(first['prepared'], record)
        self.assertIs(record['profiles'], profiles)
        self.assertEqual(record, before)
        self.assertNotIn('snapshot', first)
        self.assertEqual((first['structural'], first['semantic']), ('pending', None))
        wire = copy.deepcopy(record)
        wire['profiles'] = {'a': [admission.CODEX_SKILL_PROFILE],
                            'z': [admission.CLAUDE_SKILL_PROFILE, admission.CLAUDE_CHILD_PROFILE]}
        self.assertEqual(first['prepared_digest'], hashlib.sha256(json.dumps(wire, sort_keys=True,
            separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()).hexdigest())
        reordered = copy.deepcopy(record)
        reordered['profiles'] = {'a': {admission.CODEX_SKILL_PROFILE},
            'z': set([admission.CLAUDE_CHILD_PROFILE, admission.CLAUDE_SKILL_PROFILE])}
        self.assertEqual(first['prepared_digest'], self.prepare(reordered)['prepared_digest'])
        for field in ('profiles', 'skills'):
            changed = copy.deepcopy(record)
            if field == 'profiles': changed['profiles']['z'].remove(admission.CLAUDE_CHILD_PROFILE)
            else: changed['skills']['lint-skill']['sha256'] = 'f' * 64
            with self.subTest(field=field):
                self.assertNotEqual(self.prepare(changed)['prepared_digest'], first['prepared_digest'])
        plain = prepared_record()
        self.assertEqual(self.prepare(plain)['prepared_digest'], admission.digest(plain))
        unexpected = copy.deepcopy(record)
        unexpected['unrelated'] = {'not-a-wire-value'}
        self.assertEqual(self.prepare(unexpected)['preflight'], 'rejected')

    def test_profile_digest_rejects_wire_lists_nonstring_names_and_nonstring_values(self):
        for profiles in ([], {'task': ['wire-list']}, {3: {'profile'}}, {'task': {True}}):
            with self.subTest(profiles=profiles):
                self.assertEqual(self.prepare({**self.record, 'profiles': profiles})['preflight'], 'rejected')

    def test_selected_profiles_refuse_scoped_explanation_before_evidence(self):
        self.record['profiles'] = {'task': {admission.CODEX_SKILL_PROFILE}}
        with patch.object(scoped_admission, 'binding', side_effect=AssertionError('evidence consumed')) as binding:
            with self.assertRaisesRegex(admission.AdmissionError, 'only its bundled read-only plan'):
                self.admit()
            binding.assert_not_called()

    def test_changed_preparation_profile_and_original_inputs_reject_before_binding(self):
        self.record['profiles'] = {'task': {admission.CODEX_SKILL_PROFILE}}
        prepared = self.prepared()
        for field in ('profiles', 'original'):
            changed = copy.deepcopy(prepared)
            if field == 'profiles': changed['prepared']['profiles']['task'].add(admission.CLAUDE_SKILL_PROFILE)
            else: changed['prepared']['original']['original_instructions'] += ' changed'
            with self.subTest(field=field), patch.object(scoped_admission, 'binding') as binding:
                with self.assertRaisesRegex(admission.AdmissionError, 'local preparation changed before scoped binding'):
                    self.admit(changed)
                binding.assert_not_called()

    def test_valid_binding_omits_recursive_assignment_hashes_and_returns_detached_projection(self):
        original = copy.deepcopy(self.evidence)
        binding = self.bind()
        exact = copy.deepcopy(self.evidence)
        exact.update(identity='a' * 64, inputs_digest='b' * 64)
        exact['occurrences'][0].update(controls_digest='c' * 64, role_identity='f' * 64)
        self.assertEqual(self.bind(exact), binding)
        for field in ('config_sha256', 'sources_digest'):
            changed = {**self.evidence, field: 'e' * 64}
            with self.subTest(field=field): self.assertNotEqual(self.bind(changed), binding)
        binding['occurrence']['effective_controls']['model'] = 'mutated'
        self.assertEqual(self.evidence, original)

    def test_only_selected_requested_provider_is_forwarded_to_snapshot_compiler(self):
        expected_binding = self.bind()
        with patch.object(admission, '_finish', return_value={'snapshot': 'compiled'}) as finish:
            self.assertEqual(self.admit(), {'snapshot': 'compiled'})
        finish.assert_called_once_with(self.record, {
            'engine': 'fixture-engine', 'engine_required': [], 'required': [],
            'bindings': {'reader': {'provider': admission.CLAUDE_PROVIDER, 'scoped_evidence': expected_binding}}})

    def test_write_permissions_semantic_work_task_count_stage_and_adapter_reject_before_binding(self):
        changes = [dict(semantic_required=True), dict(effective_permissions={'push': {'effective': True}}),
            dict(tasks=[]), dict(tasks=[{'adapter': 'configure', 'writes': False}] * 2),
            dict(stages=[]), dict(stages=[{'kind': 'validation'}]),
            dict(tasks=[{'adapter': 'review', 'writes': False}]),
            dict(tasks=[{'adapter': 'configure', 'writes': True}])]
        for change in changes:
            with self.subTest(change=change), patch.object(scoped_admission, 'binding') as binding:
                with self.assertRaises(admission.AdmissionError): self.admit(self.prepared({**self.record, **change}))
                binding.assert_not_called()

    def test_pending_replay_foreign_definition_and_authority_controls_reject(self):
        baseline = report()
        scope = {key: baseline[key] for key in scoped_admission.SCOPE_FIELDS}
        changes = [
            lambda r: r.update(pending=True), lambda r: r.update(bound=False),
            lambda r: r.update(selection_binding='actual-configured-runner'),
            lambda r: r.update(request_digest='f' * 64),
            lambda r: r.update(selected_role='other'),
            lambda r: r.update(selected_runtime='codex-app-server@0.172.0'),
            lambda r: r.update(boundaries=[{'kind': 'helper'}]),
            lambda r: r['occurrences'][0].update(definition_sha256='e' * 64),
            lambda r: r['occurrences'][0].update(role_identity='invalid'),
            lambda r: r['occurrences'][0]['effective_controls'].update(native_tools=['Read']),
            lambda r: r['occurrences'][0]['effective_controls'].update(broker_grants=[{'server': 'engine'}]),
            lambda r: r['occurrences'][0]['effective_controls'].update(effort='high'),
            lambda r: r['occurrences'][0]['effective_controls'].update(turns=0),
            lambda r: r['occurrences'][0]['effective_controls'].update(formatting_tool=False),
            lambda r: r['occurrences'][0]['effective_controls'].update(model='other'),
            lambda r: r['occurrences'][0]['runtime_policy'].update(profile='fixture'),
            lambda r: r['occurrences'][0].update(status='pending'),
        ]
        for change in changes:
            candidate = copy.deepcopy(baseline)
            change(candidate)
            with self.subTest(candidate=candidate), self.assertRaises(admission.AdmissionError):
                scoped_admission.binding(candidate, scope=scope, definition_sha256='d' * 64,
                                         model='reader-model', providers={'reader': admission.CLAUDE_PROVIDER})

    def test_version_boolean_turns_ceiling_unknown_fields_and_occurrence_count_reject(self):
        mutations = [('version', True), ('occurrences.0.effective_controls.turns', True),
            ('occurrences.0.effective_controls.turn_ceiling', True),
            ('occurrences.0.effective_controls.turn_ceiling', 7), ('unknown', True),
            ('occurrences.0.effective_controls.unknown', True), ('occurrences', [])]
        for path, value in mutations:
            changed = copy.deepcopy(self.evidence)
            target = changed
            parts = path.split('.')
            for key in parts[:-1]: target = target[int(key)] if isinstance(target, list) else target[key]
            target[parts[-1]] = value
            with self.subTest(path=path), self.assertRaises(admission.AdmissionError): self.bind(changed)
