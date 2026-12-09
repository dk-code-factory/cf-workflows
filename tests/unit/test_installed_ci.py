"""Installed CI capture, original-run recovery and persisted helper clock wiring.

Preset and report permutations are in test_installed_ci_rules.
"""
from collections import Counter
from contextlib import closing
import copy
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

from test_admission import Fixture
import test_installed_workflows as read_fixture
from cf_workflows import (admission, derived_package, dk_ci, dk_pr_fix, installed_dispatch,
    installed_plans, installed_recovery, installed_workflow_state, installed_workflows,
    package, recovery, runtime_package)

ENTRY = 'dk-ci'
WORKFLOW = 'workflows/ci.yml'
INPUTS = ('request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits', 'permissions',
          'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns')


class CIEngine(read_fixture.Engine):
    def __init__(self, case):
        super().__init__(case)
        self.outputs = {'complete': True, 'ready': False, 'provisional': False}

    def package_identity(self, *, root):
        files, _ = derived_package._files(Path(root))
        host = {name: [mode, hashlib.sha256(raw).hexdigest()]
                for name, (mode, raw) in files.items() if name.startswith('host/')}
        return {**super().package_identity(root=root), 'skill': ENTRY, 'workflow': WORKFLOW,
                'host_digest': admission.digest(host)}

    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate'] = item['coordinate'].replace(installed_workflows.WORKFLOW, WORKFLOW, 1)
        value['identity'] = admission.digest({k: v for k, v in value.items() if k != 'identity'})
        return value

    def projection(self, workflow):
        value = super().projection(workflow)
        value['provenance']['skill'] = ENTRY
        return value


class CICase(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.state = self.base / 'state'
        environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.engine = CIEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context = {'version': 1, 'skill': ENTRY, 'scope': {
            'version': 1, 'skill': ENTRY, 'request_id': 'original', 'workspace': str(self.repo),
            'original_root': str(self.install), 'original_digest': identity['digest'],
            'host_digest': identity['host_digest'], 'request_digest': '6' * 64},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                'request': self.request, 'deployment': self.deployment, 'configuration': None, 'phase': 'run'}}}
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])

    def dispatch(self):
        return installed_dispatch.dispatch(self.context, self.engine)

    def refused(self, value):
        self.assertIn(value['status'], ('blocked', 'rejected'), value)
        self.assertNotIn('complete', value)
        self.assertNotIn('ready', value)

    def saved_path(self):
        [path] = list((self.retained / 'workflows').glob('*.json'))
        return path

    def private_request(self):
        [path] = list(self.state.rglob(Path(self.engine.started[0]['intent']['inputs']['request']).name))
        return json.loads(path.read_bytes())


class CICapture(CICase):

    def test_original_preset_full_capture_and_zero_native_occurrences(self):
        before, _ = derived_package._files(self.install)
        with patch.object(dk_pr_fix, 'stage_request', wraps=dk_pr_fix.stage_request) as stage:
            result = self.dispatch()
        self.assertEqual(result['status'], 'complete')
        self.assertEqual((result['complete'], result['ready'], result['provisional']), (True, False, False))
        self.assertEqual(set(self.engine.started[0]['intent']['inputs']), set(INPUTS))
        prepared = stage.call_args.args[0]
        snapshot = prepared['snapshot']; inputs = self.engine.started[0]['intent']['inputs']
        self.assertEqual(prepared['inputs'], inputs)
        self.assertEqual(snapshot['plan']['stages'], [{'kind': 'ci', 'phase': 'tasks', 'id': 'stage_1'}])
        self.assertEqual(snapshot['plan']['tasks'], [])
        self.assertEqual((inputs['tasks'], inputs['finalizers'], inputs['reviewers'], inputs['adapters']),
                         ([{'stage': 'ci'}], [], [], {}))
        self.assertEqual(inputs['limits']['ci_repairs_per_cycle'], 0)
        self.assertEqual(inputs['ci'], dk_ci.ENTRY['options'])
        self.assertFalse(any(inputs['permissions'].values()))
        self.assertEqual(self.private_request()['authorizations'], {})
        captured, _ = derived_package._files(Path(self.engine.started[0]['intent']['derived_root']))
        self.assertEqual({p: v for p, v in before.items() if p.startswith('workflows/')},
                         {p: v for p, v in captured.items() if p.startswith('workflows/')})
        descriptor = json.loads(captured['plugin.yaml'][1])
        self.assertEqual(next(s for s in descriptor['skills'] if s['name'] == ENTRY)['workflow'], WORKFLOW)
        import yaml
        original = yaml.safe_load(captured[WORKFLOW][1])['jobs']['observe']['with']
        self.assertEqual((original['mode'], original['entry']), ('fix', 'dk-ci'))
        saved = derived_package.read(self.saved_path())
        self.assertTrue(saved['attempted'])
        self.assertEqual(saved['workflow'], self.engine.started[0])
        self.assertEqual(saved['binding']['pure']['occurrences'], [])
        self.assertEqual(saved['binding']['pure']['inputs_digest'], installed_plans.inputs_digest(inputs))
        self.assertEqual(saved['binding']['request_inputs_digest'], admission.digest(self.context['request']['inputs']))
        self.assertEqual(saved['configured']['selected_runtime'], installed_plans.CODEX_RUNTIME)
        self.assertEqual(self.engine.calls['configured'], 1)
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(derived_package._files(self.install)[0], before)

    def test_current_timing_limits_and_single_option_precedence_survive(self):
        document = self.configuration([self.scope('configured', 'personal', 'me', options={
            'ci': {'timeout_seconds': 600, 'poll_interval_seconds': 5, 'no_checks_grace_seconds': 0},
            'limits': {'ci_repairs_per_cycle': 4, 'ci_reruns_per_head': 1, 'review_cycles': 2}})])
        inputs = self.context['request']['inputs'];inputs['configuration'] = document
        inputs['entry_inputs'] = {'options': {'classification_timeout_seconds': 120}}
        self.assertEqual(self.dispatch()['status'], 'complete')
        projected = self.engine.started[0]['intent']['inputs']
        self.assertEqual(projected['ci'], {'timeout_seconds': 600, 'poll_interval_seconds': 5,
            'classification_timeout_seconds': 120, 'no_checks_grace_seconds': 0,
            'pending_extension_seconds': 1800, 'max_pending_extensions': 1})
        self.assertEqual((projected['limits']['ci_repairs_per_cycle'], projected['limits']['ci_reruns_per_head'],
                          projected['limits']['review_cycles']), (0, 1, 2))


class CIRefusals(CICase):
    def pre_effect(self, path=None):
        value = self.dispatch();self.refused(value)
        if path is not None:
            self.assertIn(path, str(value))
        self.assertEqual(self.engine.calls, Counter())
        self.assertFalse(self.state.exists())


    def test_configured_semantic_input_refuses_before_effects(self):
        self.context['request']['inputs']['configuration'] = self.configuration([
            self.scope('custom', 'personal', 'me', prompts=[{'id': 'prompt', 'slot': 'additional',
                'text': 'A replacement CI policy.'}])])
        self.pre_effect()

    def test_original_source_or_host_mismatch_refuses_before_capture(self):
        for field in ('original_digest', 'host_digest'):
            original = self.context['scope'][field];self.context['scope'][field] = 'a' * 64
            with self.subTest(field=field), patch.object(derived_package, 'stage', wraps=derived_package.stage) as stage:
                self.pre_effect('original installed package identity differs');stage.assert_not_called()
            self.context['scope'][field] = original

    def test_missing_result_api_and_configured_refusal_never_start(self):
        original = self.engine.read_workflow_result;self.engine.read_workflow_result = None
        self.pre_effect('workflow_result_api')
        self.engine.read_workflow_result = original;self.engine.configured = {'bound': False}
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(derived_package.read(self.saved_path())['attempted'])

    def test_oversized_reservation_refuses_before_configured_or_request_staging(self):
        self.engine.pure_padding = 1000000
        with patch.object(dk_pr_fix, 'stage_request', wraps=dk_pr_fix.stage_request) as stage:
            self.refused(self.dispatch());stage.assert_not_called()
        self.assertEqual(self.engine.calls['configured'], 0)
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(list((self.retained / 'workflows').glob('*.json')))


class CIGuards(CICase):
    def prepared(self):
        return admission._prepare(self.request, None, {'options': {**dk_ci.PRESET,
            'limits': {**admission.DEFAULTS['limits'], 'ci_repairs_per_cycle': 0}}}, self.deployment,
            dk_pr_fix.role_catalog(self.install), {'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install})


    def test_valid_selected_supplied_skill_cannot_enter_observation_guard(self):
        shutil.copytree(self.skills_root / 'lint', self.repo / 'lint')
        supplied = self.skill(root='repository')
        self.deployment['agents']['selected']['execution'] = {'mode': 'local'}
        transport = installed_workflows.CIObservationTransport(self.context, self.engine, install=self.install,
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install}, retained_root=self.retained)
        prepared = admission._prepare(self.request, None, {'skills': [supplied],
            'options': {'tasks': [{'task': 'address-feedback', 'skill': 'lint-skill'}]}}, self.deployment,
            dk_pr_fix.role_catalog(self.install), {'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install},
            read_asset=transport.read_asset)
        self.assertEqual(prepared['custom']['skills'], ['lint-skill'])
        self.assertEqual(prepared['skills']['lint-skill']['sha256'], supplied['sha256'])
        with self.assertRaisesRegex(admission.AdmissionError, 'CI observation preset accepts no custom inputs'):
            transport._check_prepared(prepared)
        self.assertEqual(self.engine.calls, Counter())
        self.assertFalse(self.state.exists())


class CIResults(CICase):

    def test_invalid_original_outputs_refuse_without_replacement(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.engine.outputs = {**self.engine.outputs, 'complete': 1}
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_foreign_original_run_refuses_without_replacement(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.engine.mutate = lambda value: value['workflow'].update(run_id='b' * 32)
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_running_and_failed_originals_do_not_complete(self):
        self.engine.ready, self.engine.status = False, 'running'
        result = self.dispatch()
        self.assertEqual(result['status'], 'waiting', result)
        self.assertIn('gates', result)
        self.assertNotIn('complete', result);self.assertNotIn('outputs', result['workflow_result'])
        self.engine.status = 'failed'
        result = self.dispatch()
        self.assertEqual(result['status'], 'blocked', result)
        self.assertNotIn('complete', result);self.assertNotIn('outputs', result['workflow_result'])
        self.assertEqual(self.engine.calls['start'], 1)


class CIReentry(CICase):
    def test_lost_start_ack_then_original_lookup_never_starts_again(self):
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        raw = self.saved_path().read_bytes()
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.saved_path().read_bytes(), raw)
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured'], self.engine.calls['lookup']), (1, 1, 1))

    def test_missing_original_lookup_remains_uncertain(self):
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = False;raw = self.saved_path().read_bytes()
        self.assertTrue(self.dispatch()['uncertain'])
        self.assertEqual(self.saved_path().read_bytes(), raw)
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_result_read_failure_retains_attempted_original(self):
        with patch.object(self.engine, 'read_workflow_result', side_effect=RuntimeError('lost readback')):
            self.refused(self.dispatch())
        self.assertTrue(derived_package.read(self.saved_path())['attempted'])
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_original_is_read_before_broken_current_preflight_config_and_installation(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        (self.repo / 'agents.yml').write_text('invalid current runtime\n')
        leaf = self.install / 'workflows/agents/leaf.yaml';leaf.write_bytes(leaf.read_bytes() + b'\n# newer source\n')
        with patch.object(dk_ci, 'preflight', side_effect=AssertionError('new admission')), \
             patch.object(installed_workflows.CIObservationTransport, 'verify_installation', side_effect=AssertionError('new package')):
            self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_changed_original_options_request_or_scope_refuse_without_replacement(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        raw = self.saved_path().read_bytes();calls = self.engine.calls.copy()
        original = copy.deepcopy(self.context)
        for field in ('options', 'request', 'scope'):
            self.context = copy.deepcopy(original)
            if field == 'options':
                self.context['request']['inputs']['entry_inputs'] = {'options': {'timeout_seconds': 1800}}
            elif field == 'request':
                self.context['request']['inputs']['request']['instructions'] += ' Changed.'
            else:
                self.context['scope']['host_digest'] = 'a' * 64
            with self.subTest(field=field):
                self.refused(self.dispatch());self.assertEqual(self.saved_path().read_bytes(), raw)
                self.assertEqual(self.engine.calls, calls)

    def test_missing_or_substituted_retained_package_holds_without_recapture(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        path = Path(self.engine.started[0]['intent']['derived_root']);raw = self.saved_path().read_bytes()
        (path / WORKFLOW).write_bytes((path / WORKFLOW).read_bytes() + b'\n# altered retained source\n')
        calls = self.engine.calls.copy();self.refused(self.dispatch());self.assertEqual(self.engine.calls, calls)
        shutil.rmtree(path);self.refused(self.dispatch())
        self.assertFalse(path.exists());self.assertEqual(self.saved_path().read_bytes(), raw)
        self.assertEqual(self.engine.calls, calls)


# Fresh-interpreter target: the generated host imports its staged runtime.
def generated_roundtrip(install, context, repository, state):
    install, repository, state = Path(install), Path(repository), Path(state)
    assert Path(installed_workflows.__file__).is_relative_to(install / 'host')
    case = SimpleNamespace(install=install, repo=repository, state=state,
        retained=state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(context['scope']))
    engine = CIEngine(case);entry = runpy.run_path(str(install / 'host/main.py'))['dispatch']
    first = entry(context, engine);assert first['status'] == 'complete', first
    assert entry(context, engine) == first
    assert engine.calls['start'] == engine.calls['configured'] == engine.calls['lookup'] == 1
    [path] = list((case.retained / 'workflows').glob('*.json'));saved = json.loads(path.read_bytes())
    assert saved['attempted'] and saved['workflow'] == engine.started[0]
    assert saved['binding']['request_inputs_digest'] == admission.digest(context['request']['inputs'])
    return {'first': first, 'workflow': engine.started[0], 'calls': dict(engine.calls),
        'runtime_origin': str(Path(installed_workflows.__file__)),
        'runtime_sha256': hashlib.sha256(Path(installed_workflows.__file__).read_bytes()).hexdigest(),
        'host_sha256': hashlib.sha256((install / 'host/main.py').read_bytes()).hexdigest()}


class CIGenerated(CICase):
    def test_codex_generated_host_dispatches_original_ci_from_staged_runtime(self):
        self.generated('codex')

    def test_claude_generated_host_dispatches_original_ci_from_staged_runtime(self):
        self.generated('claude')

    def generated(self, host):
        self.context['request']['inputs']['entry_inputs'] = {'options': {'timeout_seconds': 120, 'max_pending_extensions': 0}}
        read_fixture.FeedbackRead.generated_host(self, host)
        self.context['scope']['host_digest'] = CIEngine(self).package_identity(root=self.install)['host_digest']
        context = self.base / 'context.json';context.write_bytes(admission.canonical(self.context))
        source = Path(__file__).resolve().parents[2]
        env = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'XDG_STATE_HOME': str(self.state),
            'PYTHONPATH': os.pathsep.join((str(self.install / 'host'), str(source / 'tests/unit'), str(source / 'tests/integration'), str(source / 'tests'), str(source)))}
        code = ('import json,sys,cf_workflows.installed_workflows; from test_installed_ci import generated_roundtrip; '
                'print(json.dumps(generated_roundtrip(sys.argv[1],json.load(open(sys.argv[2])),sys.argv[3],sys.argv[4])))')
        result = subprocess.run([sys.executable, '-B', '-c', code, str(self.install), str(context),
            str(self.repo), str(self.state)], env=env, cwd=self.base, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        value = json.loads(result.stdout);inputs = value['workflow']['intent']['inputs']
        self.assertTrue(Path(value['runtime_origin']).is_relative_to(self.install / 'host'))
        self.assertEqual(value['runtime_sha256'], hashlib.sha256(Path(installed_workflows.__file__).read_bytes()).hexdigest())
        self.assertEqual(value['host_sha256'], hashlib.sha256((self.install / 'host/main.py').read_bytes()).hexdigest())
        self.assertEqual(set(inputs), set(INPUTS));self.assertEqual(inputs['tasks'], [{'stage': 'ci'}])
        self.assertEqual(inputs['ci']['timeout_seconds'], 120);self.assertEqual(inputs['ci']['max_pending_extensions'], 0)
        self.assertEqual(inputs['adapters'], {});self.assertFalse(any(inputs['permissions'].values()))
        self.assertEqual(value['first']['workflow_result']['outputs'], {'complete': True, 'ready': False, 'provisional': False})


class CIRecovery(CICase):
    def test_real_audit_backup_restore_preserves_one_original_lookup(self):
        self.engine.raise_start = True;self.assertTrue(self.dispatch()['uncertain'])
        original = copy.deepcopy(self.engine.started[0]);calls = self.engine.calls.copy()
        raw = self.saved_path().read_bytes();request = self.private_request()
        self.assertIn('installed_workflow', recovery.audit(self.state / 'cf-workflows')['files'].values())
        destination = self.base / 'backup';recovery.backup(self.state, destination, install=self.install)
        recovery.audit(destination / 'state', archive=True)
        shutil.rmtree(self.state);recovery.restore(destination, self.state, install=self.install)
        recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.engine.calls, calls);self.assertEqual(self.saved_path().read_bytes(), raw)
        self.assertEqual(self.private_request(), request)
        self.engine.found = False;self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = True;self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.started, [original]);self.assertEqual(self.engine.calls['configured'], 1)

    def test_corrupt_or_missing_receipt_blocks_audit_and_backup(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        [receipt] = list((self.retained / 'packages').glob('*.json'));raw = receipt.read_bytes();calls = self.engine.calls.copy()
        value = json.loads(raw)
        value['identity']['workflow'] = 'workflows/main.yml'
        changed = admission.canonical(value);receipt.write_bytes(changed)
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        target = self.base / 'refused'
        with self.assertRaises(recovery.RecoveryError):
            recovery.backup(self.state, target, install=self.install)
        self.assertFalse(target.exists());self.assertEqual(receipt.read_bytes(), changed)
        receipt.unlink()
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.engine.calls, calls)

    def test_corrupt_reservation_or_outer_scope_refuses_without_replacement(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        path = self.saved_path();raw = path.read_bytes();calls = self.engine.calls.copy()
        value = json.loads(raw)
        value['workflow']['intent']['inputs']['tasks'] = []
        changed = admission.canonical(value);path.write_bytes(changed)
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        self.refused(self.dispatch());self.assertEqual(path.read_bytes(), changed)
        self.assertEqual(self.engine.calls, calls)
        path.write_bytes(raw)
        outer = self.retained / 'outer-request.json';value = json.loads(outer.read_bytes())
        value['scope']['original_digest'] = 'a' * 64;outer.write_bytes(admission.canonical(value))
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.engine.calls, calls)

    def test_missing_tree_and_archive_corruption_refuse_restore_publication(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        backup = self.base / 'backup';recovery.backup(self.state, backup, install=self.install)
        calls = self.engine.calls.copy()
        [receipt] = list((backup / 'state/installed-sessions' / self.retained.name / 'packages').glob('*.json'))
        captured = receipt.with_suffix('');(captured / WORKFLOW).unlink()
        target = self.base / 'restore'
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(backup, target, install=self.install)
        self.assertFalse((target / 'cf-workflows').exists());self.assertEqual(self.engine.calls, calls)


class CIClockWiring(CICase):
    def capture(self, options):
        self.context['request']['inputs']['entry_inputs'] = {'options': options}
        self.engine.ready, self.engine.status = False, 'running'
        with patch.object(dk_pr_fix, 'stage_request', wraps=dk_pr_fix.stage_request) as stage:
            self.assertEqual(self.dispatch()['status'], 'waiting')
        prepared = stage.call_args.args[0]
        request = prepared['state']['request_document']
        self.namespace = Path(prepared['state']['namespace'])
        self.logical_run = request['logical_run']
        import dk_pr_fix as helper_fixtures  # noqa: F401 (checked-in helper path setup)
        from prfix.core import identity
        self.plan = {'pr': identity(request['pr']), 'logical_run': self.logical_run,
                     'snapshot': {'author_id': 999}, 'options': {'ci': copy.deepcopy(prepared['inputs']['ci'])}}
        import test_ci_skills as fixtures
        self.github = fixtures.CIGitHub()
        return prepared

    def observation(self, plan, operation, moment):
        import dk_pr_fix as helper_fixtures  # noqa: F401 (checked-in helper path setup)
        from prfix import ci, core
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.namespace)}), \
             patch('prfix.ci.time.time', return_value=moment), patch('prfix.core.time.time', return_value=moment):
            with core.Ledger(self.repo, self.logical_run, self.request['pr'].lower()) as ledger:
                return ci.observe(self.github, plan, ledger, operation)

    def rows(self):
        import sqlite3
        from prfix import core
        path = core.ledger_path(self.namespace, self.logical_run)
        with closing(sqlite3.connect(path)) as db, db:
            return {'deadlines': db.execute('SELECT name,value,started FROM deadlines ORDER BY name').fetchall(),
                    'reservations': db.execute('SELECT * FROM reservations ORDER BY name,operation').fetchall()}

    def test_configured_public_policy_reaches_original_exact_attempt_helper_and_registry(self):
        import sqlite3
        from test_ci_skills import WORKFLOW as actions_workflow
        selected = {'classifications': [{'check_id': '9', 'run_id': '2', 'job_id': '3', 'attempt': 1,
            'kind': 'exception', 'workflow': actions_workflow, 'job': 'Test', 'rule': 'allowed',
            'test': 'TestFlaky', 'signature': 'intermittent gateway timeout'}],
            'exceptions': [{'id': 'allowed', 'kind': 'test', 'workflow': actions_workflow, 'job': 'Test',
                'reason': 'Exact configured exception.', 'test': 'TestFlaky',
                'signature': 'intermittent gateway timeout'}]}
        document = self.configuration([self.scope('policy', 'personal', 'me', options={'ci': selected})])
        original = copy.deepcopy(document)
        self.context['request']['inputs']['configuration'] = document
        prepared = self.capture({'timeout_seconds': 1200, 'poll_interval_seconds': 5,
                                 'classification_timeout_seconds': 30, 'max_pending_extensions': 0})
        projected = self.engine.started[0]['intent']['inputs']
        self.assertEqual({key: projected['ci'][key] for key in selected}, selected)
        self.assertEqual(self.plan['options']['ci'], projected['ci'])
        self.assertEqual(prepared['inputs']['ci'], projected['ci'])
        self.assertEqual(document, original)
        self.assertEqual(projected['limits']['ci_repairs_per_cycle'], 0)
        self.assertFalse(any(projected['permissions'].values()))
        self.github.failed(9, 2, 3)
        accepted = self.observation(self.plan, 'configured-exact-attempt', 1000.0)
        self.assertEqual((accepted['status'], accepted['outcome'], accepted['ready'], accepted['repair']),
                         ('success', 'accepted_exceptions', True, False))
        self.assertEqual((accepted['deadline'], accepted['original_deadline'], accepted['extended'],
                          accepted['poll_interval']), (2200.0, 2200.0, False, '5'))
        [proof] = accepted['classifications']
        self.assertEqual((proof['head'], proof['check_id'], proof['run_id'], proof['job_id'], proof['attempt']),
                         (self.github.head, '9', '2', '3', 1))
        self.assertTrue(proof['verified']); self.assertTrue(proof['exempt'])
        self.assertEqual(proof['classifications'], selected['classifications'])
        self.assertEqual((self.github.calls['actions/runs'], self.github.calls['actions/jobs'],
                          self.github.calls['logs']), (1, 1, 1))
        # Configured exceptions are verified directly; they do not manufacture learned history.
        registry = self.namespace / 'registry/ci-tests.sqlite'
        self.assertTrue(registry.is_file())
        with sqlite3.connect(registry) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM observations').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM reads').fetchone()[0], 0)
        before = self.rows()
        self.assertEqual(len(before['deadlines']), 2)
        self.assertFalse(before['reservations'])
        self.github.checks[0]['attempt'] = 2
        moved = self.observation(self.plan, 'changed-attempt', 1003.0)
        self.assertEqual((moved['status'], moved['ready']), ('failed', False))
        self.assertIn('differs from observed Actions attempt', moved['rejected'][0]['reason'])
        self.github.checks[0]['attempt'] = 1
        late = self.observation(self.plan, 'expired-original-attempt', 1031.0)
        self.assertEqual((late['status'], late['rejected'][0]['reason']),
                         ('failed', 'classification window exhausted'))
        # The moved attempt opens its own original helper window, without replacing the first.
        after = self.rows()
        self.assertTrue(set(before['deadlines']).issubset(after['deadlines']))
        self.assertEqual(len(after['deadlines']), 3)
        self.assertFalse(after['reservations'])
        self.assertEqual(set(self.github.calls), {'capture', 'observe_ci', 'request',
                                                'actions/runs', 'actions/jobs', 'logs'})
        self.engine.ready, self.engine.status = True, 'succeeded'
        public = self.dispatch()
        self.assertEqual((public['complete'], public['ready'], public['provisional']), (True, False, False))
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_direct_composed_interruption_extension_and_recovery_share_original_clock(self):
        prepared = self.capture({'timeout_seconds': 120, 'pending_extension_seconds': 600, 'max_pending_extensions': 1})
        from test_admission import FakeTransport
        composed = dk_pr_fix.preflight(request=copy.deepcopy(self.request), deployment=copy.deepcopy(self.deployment),
            configuration=None, invocation={'options': {'ci': {'timeout_seconds': 3600, 'pending_extension_seconds': 3600,
                'max_pending_extensions': 1}}}, repository=self.repo, transport=FakeTransport(), install=self.install)
        self.assertEqual(composed['preflight'], 'admitted', composed)
        self.assertEqual(composed['state']['request_document']['logical_run'], prepared['state']['request_document']['logical_run'])
        composed_plan = {**self.plan, 'options': {'ci': composed['inputs']['ci']}}
        self.github.checks = [{'id': '9', 'name': 'Test', 'status': 'in_progress', 'conclusion': None,
                               'run_id': '', 'job_id': '', 'attempt': 0}]
        self.github.unavailable.add('observe_ci')
        with self.assertRaises(ConnectionError):
            self.observation(self.plan, 'interrupted', 1000.0)
        self.github.unavailable.clear()
        first = self.observation(self.plan, 'resume-direct', 1100.0)
        self.assertEqual((first['deadline'], first['extended']), (1120.0, False))
        extended = self.observation(self.plan, 'extension', 1121.0)
        self.assertEqual((extended['deadline'], extended['original_deadline'], extended['extended']), (1720.0, 1120.0, True))
        self.github.head = 'b' * 40
        later = self.observation(composed_plan, 'composed-new-head', 1500.0)
        self.assertEqual((later['deadline'], later['head']), (1720.0, 'b' * 40))
        before = self.rows();calls = self.engine.calls.copy()
        self.assertEqual([r[0] for r in before['deadlines']],
                         ['ci-pending-extension:' + self.logical_run, 'ci:' + self.logical_run])
        self.assertEqual(len(before['reservations']), 1)
        backup = self.base / 'clock-backup';recovery.backup(self.state, backup, install=self.install)
        recovery.audit(backup / 'state', archive=True)
        shutil.rmtree(self.state);recovery.restore(backup, self.state, install=self.install)
        recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.rows(), before);self.assertEqual(self.engine.calls, calls)
        self.assertEqual(self.dispatch()['status'], 'waiting')
        self.assertEqual(self.engine.calls['start'], 1);self.assertEqual(self.engine.calls['configured'], 1)
        observations = self.github.calls['observe_ci']
        with self.assertRaisesRegex(TimeoutError, 'deadline exhausted'):
            self.observation(composed_plan, 'exhausted', 1720.0)
        self.assertEqual(self.github.calls['observe_ci'], observations)
        self.assertEqual(self.rows(), before)
        self.assertFalse(any('rerun' in row[0] or 'repair' in row[0] for row in before['reservations']))

    def test_no_checks_and_exact_failed_attempt_windows_survive_reopen_without_new_namespace(self):
        self.capture({'timeout_seconds': 1200, 'no_checks_grace_seconds': 60,
                      'classification_timeout_seconds': 30, 'max_pending_extensions': 0})
        first = self.observation(self.plan, 'empty-start', 1000.0)
        self.assertEqual((first['status'], first['ready']), ('pending', False))
        enlarged = copy.deepcopy(self.plan);enlarged['options']['ci']['no_checks_grace_seconds'] = 600
        absent = self.observation(enlarged, 'empty-reopen', 1061.0)
        self.assertEqual((absent['status'], absent['ready'], absent['repair']), ('no_checks', False, False))
        self.github.failed(9, 2, 3)
        failed = self.observation(self.plan, 'failed-attempt', 1100.0)
        self.assertEqual(failed['status'], 'failed');self.assertFalse(failed['ready'])
        rows = self.rows();classification = [r for r in rows['deadlines'] if r[0].startswith('ci-classification:')]
        self.assertEqual(len(classification), 1)
        self.assertTrue(classification[0][0].startswith('ci-classification:' + self.logical_run + ':'))
        enlarged['options']['ci']['classification_timeout_seconds'] = 600
        late = self.observation(enlarged, 'same-attempt-reopen', 1131.0)
        self.assertEqual((late['status'], late['rejected'][0]['reason']), ('failed', 'classification window exhausted'))
        self.assertEqual(self.rows(), rows)
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertFalse(rows['reservations'])
