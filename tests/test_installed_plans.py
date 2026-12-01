"""Prospective evidence is scoped structural information, never an acceptance."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_admission import Fixture
from cf_workflows import admission, dk_pr_fix, installed_plans, package, runtime_package, scoped_admission


def report(**updates):
    value = {'version': 1, 'kind': 'dispatcher-plan-pure-v1', 'selection_binding': 'captured-config-only',
        'execution_authority': 'none', 'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
        'policy_revision': scoped_admission.POLICY_REVISION, 'bound': True, 'pending': True, 'admitted': False,
        'selected_role': 'selected', 'selected_runtime': installed_plans.CODEX_RUNTIME,
        **{key: '1' * 64 for key in (*scoped_admission.SCOPE_FIELDS, 'identity', 'config_sha256',
                                   'sources_digest', 'inputs_digest')},
        'boundaries': [{'coordinate': 'workflows/main.yml/prepare/prepare', 'kind': 'container',
                        'identity': '2' * 64, 'status': 'pending_execution_admission'}],
        'occurrences': [{'coordinate': 'workflows/main.yml/tasks/*', 'status': 'pending',
                         'role_identity': '3' * 64, 'reason': 'unresolved_occurrence_inputs'}]}
    value.update(updates)
    return value


def validate(value):
    return installed_plans.evidence(value, scope={key: '1' * 64 for key in scoped_admission.SCOPE_FIELDS},
        config_sha256='1' * 64, inputs_sha256='1' * 64, providers={'selected': admission.CODEX_PROVIDER},
        workflow='workflows/main.yml')


class ProspectiveEvidence(Fixture):
    def test_ephemeral_inspection_checks_original_durable_scope_without_reservation(self):
        context = {'version': 1, 'skill': 'dk-pr-fix', 'scope': {'version': 1, 'skill': 'dk-pr-fix',
            'request_id': 'same-outer', 'workspace': str(self.repo), 'original_root': str(dk_pr_fix.INSTALL),
            'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64}}
        scratch = self.base / 'ephemeral capture'
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / 'original durable state')}):
            port = installed_plans.ProspectiveTransport(context, object(), roots=self.roots, install=dk_pr_fix.INSTALL,
                retained_root=scratch, inspect_only=True, read_asset=lambda name: admission.bootstrap_bytes())
        self.assertEqual(port.retained_root, scratch)
        self.assertNotEqual(port.enclosing_root, scratch)
        self.assertFalse(port.enclosing_root.exists())
        port.check_enclosing_scope(reserve=False)
        self.assertFalse(port.enclosing_root.exists(), 'pure inspection reserved an original request')
        port.enclosing_root.mkdir(parents=True)
        record = port.enclosing_root / 'outer-request.json'
        original = {'schema_version': 1, 'kind': 'installed_outer_request', 'scope': copy.deepcopy(context['scope'])}
        original['scope']['request_digest'] = 'f' * 64
        record.write_bytes(admission.canonical(original))
        before = record.read_bytes()
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}
        with patch.object(installed_plans.derived_package, 'stage') as capture:
            result = port.structural_admission(request=self.request, configuration=None, invocation=None,
                deployment=self.deployment, roles=self.roles, roots=self.roots)
        self.assertEqual(result['preflight'], 'blocked', result)
        self.assertIn('different original scope', result['error']['message'])
        capture.assert_not_called()
        self.assertEqual(record.read_bytes(), before)
        self.assertEqual(list(port.enclosing_root.iterdir()), [record])
        self.assertFalse(scratch.exists())

    def test_public_capture_preserves_every_execution_byte_and_refuses_private_rebinding(self):
        source = runtime_package.stage(self.base / 'original installed source')
        class Engine:
            def package_identity(inner, *, root):
                root = Path(root)
                raw = (root / 'plugin.yaml').read_bytes()
                descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
                selected = next(item for item in descriptor['skills'] if item['name'] == 'dk-pr-fix')
                files, _ = installed_plans.derived_package._files(root)
                return {'digest': admission.digest({name: [mode, hashlib.sha256(content).hexdigest()]
                            for name, (mode, content) in files.items()}),
                    'host_digest': '2' * 64, 'name': descriptor['name'], 'version': descriptor['version'],
                    'engine_version': descriptor['engine-version'], 'skill': 'dk-pr-fix',
                    'workflow': selected['workflow']}
        engine = Engine()
        identity = engine.package_identity(root=source)
        context = {'skill': 'dk-pr-fix', 'scope': {'original_root': str(source),
            'original_digest': identity['digest'], 'host_digest': identity['host_digest']}}
        before, modes = installed_plans.derived_package._files(source)
        with self.assertRaisesRegex(ValueError, 'preserve the public workflow'):
            installed_plans.derived_package.stage(context, engine, self.base / 'scratch',
                target='workflows/configure-explain.yml', public=True)
        self.assertFalse((self.base / 'scratch').exists())
        destination, _ = installed_plans.derived_package.stage(context, engine, self.base / 'scratch',
            target='workflows/main.yml', public=True)
        after, derived_modes = installed_plans.derived_package._files(Path(destination))
        self.assertEqual(installed_plans.derived_package._files(source), (before, modes))
        self.assertEqual(set(before) - set(after), {'agents.yml'})
        self.assertEqual(derived_modes, modes)
        self.assertEqual({name for name in after if after[name] != before[name]}, {'plugin.yaml', 'closure.json'})
        expected = package.parse_descriptor(before['plugin.yaml'][1])
        expected['resources'] = [name for name in expected['resources'] if name != 'agents.yml']
        self.assertEqual(json.loads(after['plugin.yaml'][1]), expected)
        self.assertTrue(dk_pr_fix.verify_installation(destination))

    def test_pending_is_bound_but_does_not_create_a_scoped_admission(self):
        original = report()
        self.assertEqual(validate(original), original)
        with self.assertRaises(admission.AdmissionError):
            scoped_admission.binding(original)
        unsupported = report(bound=False, diagnostics=['unsupported_pending_controls'])
        unsupported.pop('identity')
        self.assertEqual(validate(unsupported), unsupported)

    def test_capture_controls_and_state_tampering_reject(self):
        for key in (*scoped_admission.SCOPE_FIELDS, 'inputs_digest', 'config_sha256', 'policy_revision',
                    'execution_authority', 'selected_runtime', 'selected_role', 'bound', 'pending', 'admitted'):
            with self.subTest(key=key):
                changed = report()
                changed[key] = not changed[key] if isinstance(changed[key], bool) else 'f' * 64
                with self.assertRaises(admission.AdmissionError):
                    validate(changed)
        for mutation in ('unknown', 'duplicate', 'foreign', 'pending_controls', 'missing_reason', 'bad_source'):
            with self.subTest(mutation=mutation):
                changed = report()
                if mutation == 'unknown':
                    changed['provider_capabilities'] = True
                elif mutation == 'duplicate':
                    changed['boundaries'].append(copy.deepcopy(changed['boundaries'][0]))
                elif mutation == 'foreign':
                    changed['occurrences'][0]['coordinate'] = 'workflows/forged.yml/task/run'
                elif mutation == 'pending_controls':
                    changed['occurrences'][0]['effective_controls'] = {'model': 'forged'}
                elif mutation == 'missing_reason':
                    changed['occurrences'][0].pop('reason')
                else:
                    changed['sources_digest'] = 'not a digest'
                with self.assertRaises(admission.AdmissionError):
                    validate(changed)

    def test_exact_go_digest_preserves_unicode_html_escaping_and_value_types(self):
        inputs = {'prompt': '<原文>&\u2028\u2029', 'nested': {'z': False, 'a': [8, None, 'é']}}
        raw = b'{"nested":{"a":[8,null,"\xc3\xa9"],"z":false},"prompt":"\\u003c\xe5\x8e\x9f\xe6\x96\x87\\u003e\\u0026\\u2028\\u2029"}'
        self.assertEqual(installed_plans.inputs_digest(inputs), hashlib.sha256(b'dispatcher-pure-v1\0' + raw).hexdigest())

    def test_materialized_occurrence_controls_are_complete_and_cannot_forge_a_subset(self):
        item = {'coordinate': 'workflows/main.yml/native/task', 'status': 'admitted', 'role_identity': '2' * 64,
            **{key: '3' * 64 for key in ('definition_sha256', 'definition_digest', 'controls_digest', 'output_digest')},
            'effective_controls': {'model': 'configured-codex', 'effort': 'high', 'native_tools': [],
                'broker_grants': [], 'turns': 8, 'turn_ceiling': 100, 'formatting_tool': True}}
        original = report(boundaries=[], occurrences=[item], pending=False, admitted=True)
        self.assertEqual(validate(original), original)
        for key in ('definition_sha256', 'definition_digest', 'controls_digest', 'output_digest'):
            changed = copy.deepcopy(original)
            changed['occurrences'][0].pop(key)
            with self.assertRaises(admission.AdmissionError):
                validate(changed)
        for key, value in (('native_tools', ['Read']), ('broker_grants', [{'tool': 'forged'}]),
                           ('turns', 101), ('effort', 'forged'), ('model', '')):
            changed = copy.deepcopy(original)
            changed['occurrences'][0]['effective_controls'][key] = value
            with self.assertRaises(admission.AdmissionError):
                validate(changed)
        changed = copy.deepcopy(original)
        changed['admitted'] = False
        with self.assertRaises(admission.AdmissionError):
            validate(changed)

    def test_local_constraints_and_capture_drift_precede_any_execution(self):
        class Engine:
            def __init__(self):
                self.calls = []
                self.drift = None

            def inspect_plan_pure_v1(inner, *, session):
                inner.calls.append(copy.deepcopy(session))
                inputs = session['intent']['inputs']
                value = report(inputs_digest=installed_plans.inputs_digest(inputs),
                    config_sha256=hashlib.sha256((self.repo / 'agents.yml').read_bytes()).hexdigest(),
                    workspace_digest=hashlib.sha256(str(self.repo).encode()).hexdigest())
                if len(inner.calls) == 2 and inner.drift:
                    value[inner.drift] = 'e' * 64
                return value

            def package_identity(inner, *, root):
                return {'digest': '1' * 64}

        engine = Engine()
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        context = {'version': 1, 'skill': 'dk-pr-fix', 'scope': {'version': 1, 'skill': 'dk-pr-fix',
            'request_id': 'outer', 'workspace': str(self.repo), 'original_root': str(dk_pr_fix.INSTALL),
            'original_digest': '1' * 64, 'host_digest': '1' * 64, 'request_digest': '1' * 64}}
        port = installed_plans.ProspectiveTransport(context, engine, roots=self.roots, install=dk_pr_fix.INSTALL,
            retained_root=self.base / 'scratch', inspect_only=True, read_asset=lambda name: admission.bootstrap_bytes())
        arguments = dict(request=self.request, configuration=None, invocation=None, deployment=self.deployment,
                         roles=self.roles, roots=self.roots)
        with patch.object(installed_plans.derived_package, 'stage', return_value=('captured', {'digest': '1' * 64})):
            with patch.object(installed_plans.ProspectiveTransport, 'check_enclosing_scope', create=True) as guard:
                result = port.structural_admission(**arguments)
            guard.assert_called_once_with(reserve=False)
            self.assertEqual(result['preflight'], 'inspected', result)
            self.assertEqual(len(engine.calls), 2)
            self.assertEqual(engine.calls[0]['intent']['secret_refs'], {'github_token': installed_plans.SECRET_REFERENCE})
            self.assertNotIn('expected_pure_identity', engine.calls[0])
            self.assertEqual(engine.calls[1]['expected_pure_identity'], '1' * 64)
            self.assertFalse(port.retained_root.exists())
            for field in ('identity', 'sources_digest', 'inputs_digest', 'original_package_digest', 'host_digest'):
                engine.calls.clear()
                engine.drift = field
                changed = port.structural_admission(**arguments)
                self.assertEqual(changed['preflight'], 'rejected', changed)
                self.assertEqual(len(engine.calls), 2)
            engine.calls.clear()
            invalid = {**self.request, 'logical_run': 'invalid run'}
            rejected = port.structural_admission(**{**arguments, 'request': invalid})
            self.assertEqual(rejected['preflight'], 'rejected')
            self.assertEqual(rejected['error']['path'], 'request.logical_run')
            self.assertEqual(engine.calls, [])
