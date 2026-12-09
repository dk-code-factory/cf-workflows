"""Prospective-plan package staging, durable scope and source recapture wiring.

Evidence field and control permutations live in test_installed_plan_rules.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_admission import Fixture
from test_installed_plan_rules import report, validate  # Preserve the shared fixture API.
from cf_workflows import admission, dk_pr_fix, installed_plans, package, runtime_package, scoped_admission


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
        context['request'] = {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
            'phase': 'inspect', 'request': copy.deepcopy(self.request),
            'configuration': None, 'deployment': copy.deepcopy(self.deployment)}}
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
