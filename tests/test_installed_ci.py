"""Installed dk-ci observation adapter, with scripted ports and local helper state only."""
from collections import Counter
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
    def test_normal_ci_complete_does_not_invent_merge_readiness(self):
        result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual((result['complete'], result['ready'], result['provisional']), (True, False, False))
        self.assertEqual(set(self.engine.started[0]['intent']['inputs']), set(INPUTS))

    def test_original_preset_full_capture_and_zero_native_occurrences(self):
        before, _ = derived_package._files(self.install)
        with patch.object(dk_pr_fix, 'stage_request', wraps=dk_pr_fix.stage_request) as stage:
            self.assertEqual(self.dispatch()['status'], 'complete')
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

    def test_rerun_approval_merge_and_other_remote_grants_refuse(self):
        for action in ('rerun_ci', 'approve_fork_ci', 'merge', 'reply', 'push'):
            with self.subTest(action=action):
                self.request['authorizations'] = {action: {'request_id': 'explicit', 'instruction': 'Do it.', 'source': 'chat:1'}}
                self.pre_effect('request.authorizations')

    def test_invocation_stage_permission_custom_skill_and_semantic_overrides_refuse(self):
        for invocation in ({'options': {'tasks': []}}, {'permissions': {'rerun_ci': True}},
                           {'skills': [self.skill()]}, {'prompts': [{'id': 'custom', 'text': 'Change behavior.'}]}):
            with self.subTest(invocation=invocation):
                self.context['request']['inputs']['invocation'] = invocation
                self.pre_effect('invocation')

    def test_every_bounded_option_rejects_boolean_out_of_bounds_and_unknown(self):
        for name, (low, high) in dk_ci.BOUNDS.items():
            for value in (True, low - 1, high + 1):
                with self.subTest(name=name, value=value):
                    self.context['request']['inputs']['entry_inputs'] = {'options': {name: value}}
                    self.pre_effect('options.' + name)
        self.context['request']['inputs']['entry_inputs'] = {'options': {'unknown': 1}}
        self.pre_effect('unsupported option')

    def test_assignment_native_controls_unknown_envelope_and_wrong_entry_refuse(self):
        inputs = self.context['request']['inputs']
        self.request['assignment_contract'] = 'cf-initial-assignment-v1'
        self.pre_effect('assignment_contract')
        self.request.pop('assignment_contract')
        for field, value in (('entry_inputs', {'controls': {'turns': 1}}), ('component_controls', True),
                             ('workflow_inputs', {'tasks': []})):
            inputs[field] = value
            with self.subTest(field=field):
                self.pre_effect()
            inputs.pop(field)
        self.context['scope']['skill'] = 'dk-pr-fix'
        self.pre_effect('dispatcher.scope')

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

    def test_fixed_stage_tasks_and_repair_tampering_hits_original_guard(self):
        transport = installed_workflows.CIObservationTransport(self.context, self.engine, install=self.install,
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install}, retained_root=self.retained)
        original = self.prepared()
        self.assertEqual((original['tasks'], original['stages']),
                         ([], [{'kind': 'ci', 'phase': 'tasks', 'id': 'stage_1'}]))
        other = admission._prepare(self.request, None, {'options': {'tasks': ['read-feedback']}}, self.deployment,
            dk_pr_fix.role_catalog(self.install), {'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install})
        mutations = [lambda v: v['stages'].append({'kind': 'ci', 'phase': 'finalizers'}),
            lambda v: v['tasks'].append(copy.deepcopy(other['tasks'][0])),
            lambda v: v['limits'].update(ci_repairs_per_cycle=1),
            lambda v: v['options']['reviewers'].update(value=['review']),
            lambda v: v['effective_permissions']['rerun_ci'].update(effective=True)]
        for mutation in mutations:
            value = copy.deepcopy(original);mutation(value)
            with self.subTest(mutation=mutation), self.assertRaises(admission.AdmissionError):
                transport._check_prepared(value)
        self.assertEqual(self.engine.calls, Counter())
        self.assertFalse(self.state.exists())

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
    def test_allowed_boolean_results_preserve_original_completion_and_readiness(self):
        for complete, ready, provisional in ((False, False, False), (False, False, True),
                                              (True, False, False), (True, False, True), (True, True, False)):
            self.engine.outputs = {'complete': complete, 'ready': ready, 'provisional': provisional}
            result = self.dispatch()
            with self.subTest(outputs=self.engine.outputs):
                self.assertEqual(result['status'], 'complete' if complete else 'settled', result)
                self.assertEqual({key: result[key] for key in ('complete', 'ready', 'provisional')}, self.engine.outputs)
                self.assertNotIn('clean_review', result)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_missing_extra_nonboolean_and_inconsistent_readiness_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        outputs = self.engine.outputs.copy()
        invalid = [{k: v for k, v in outputs.items() if k != name} for name in outputs]
        invalid += [{**outputs, 'clean_review': True}, {**outputs, 'complete': 1}, {**outputs, 'ready': 'true'},
                    {**outputs, 'provisional': 0}, {'complete': False, 'ready': True, 'provisional': False},
                    {'complete': True, 'ready': True, 'provisional': True}]
        for value in invalid:
            self.engine.outputs = value
            with self.subTest(outputs=value):
                self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_substituted_run_workflow_source_host_scope_plan_and_lifecycle_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        mutations = [lambda v: v.update(plan_identity='a' * 64), lambda v: v['workflow'].update(run_id='b' * 32),
            lambda v: v['workflow']['package'].update(workflow='workflows/main.yml'),
            lambda v: v['workflow']['package'].update(skill='dk-pr-fix'),
            lambda v: v['workflow']['package'].update(digest='a' * 64),
            lambda v: v['workflow']['package'].update(host_digest='a' * 64),
            lambda v: v['workflow']['provenance'].update(source_digest='a' * 64),
            lambda v: v['workflow']['provenance'].update(host_digest='a' * 64),
            lambda v: v['workflow']['provenance'].update(workspace_digest='a' * 64),
            lambda v: v['workflow']['provenance'].update(skill='dk-pr-fix'),
            lambda v: v.update(terminal=False), lambda v: v.update(succeeded=False)]
        for mutation in mutations:
            self.engine.mutate = mutation
            with self.subTest(mutation=mutation):
                self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_running_gate_unreadable_terminal_and_failed_original_do_not_complete(self):
        self.engine.ready, self.engine.status = False, 'running'
        result = self.dispatch()
        self.assertEqual(result['status'], 'waiting', result)
        self.assertIn('gates', result)
        self.assertNotIn('complete', result);self.assertNotIn('outputs', result['workflow_result'])
        for status in ('succeeded', 'failed', 'canceled'):
            self.engine.status = status
            with self.subTest(status=status):
                result = self.dispatch();self.assertEqual(result['status'], 'blocked', result)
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
        source = Path(__file__).resolve().parents[1]
        env = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'XDG_STATE_HOME': str(self.state),
            'PYTHONPATH': os.pathsep.join((str(self.install / 'host'), str(source / 'tests'), str(source)))}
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

    def test_independent_receipt_binding_corruption_cannot_hide_behind_valid_reservation(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        [receipt] = list((self.retained / 'packages').glob('*.json'));raw = receipt.read_bytes();calls = self.engine.calls.copy()
        mutations = [lambda v: v.update(key='a' * 64),
            lambda v: v['identity'].update(skill='dk-pr-fix'),
            lambda v: v['identity'].update(workflow='workflows/main.yml'),
            lambda v: v['identity'].update(workflow='workflows/feedback-reply.yml'),
            lambda v: v['identity'].update(host_digest='a' * 64), lambda v: v['identity'].update(digest='a' * 64)]
        for number, mutation in enumerate(mutations):
            value = json.loads(raw);mutation(value);changed = admission.canonical(value);receipt.write_bytes(changed)
            with self.subTest(mutation=mutation), self.assertRaises(recovery.RecoveryError):
                recovery.audit(self.state / 'cf-workflows')
            target = self.base / ('refused-' + str(number))
            with self.assertRaises(recovery.RecoveryError):
                recovery.backup(self.state, target, install=self.install)
            self.assertFalse(target.exists());self.assertEqual(receipt.read_bytes(), changed)
        receipt.write_bytes(raw);receipt.unlink()
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.engine.calls, calls)

    def test_retained_ci_shape_scope_and_capture_substitutions_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        path = self.saved_path();raw = path.read_bytes();calls = self.engine.calls.copy()
        mutations = [lambda v: v['workflow']['intent']['inputs'].update(tasks=[]),
            lambda v: v['workflow']['intent']['inputs'].update(adapters={'unexpected': {}}),
            lambda v: v['workflow']['intent']['inputs']['limits'].update(ci_repairs_per_cycle=1),
            lambda v: v['workflow']['intent']['inputs']['permissions'].update(rerun_ci=True),
            lambda v: v['workflow']['intent']['inputs'].update(assignment_contract='legacy'),
            lambda v: v['workflow']['intent'].update(derived_root=str(self.base / 'foreign')),
            lambda v: v['configured'].update(selected_runtime='foreign'),
            lambda v: v['binding']['pure'].update(identity='a' * 64)]
        for mutation in mutations:
            value = json.loads(raw);mutation(value);changed = admission.canonical(value);path.write_bytes(changed)
            with self.subTest(mutation=mutation), self.assertRaises(recovery.RecoveryError):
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

    def test_existing_contracts_remain_exact_and_ci_is_not_a_configuration_session(self):
        expected = {'dk-pr-feedback-read': ('workflows/feedback-read.yml', ('complete', 'provisional')),
            'dk-pr-feedback-address': ('workflows/feedback-address.yml', ('complete', 'provisional')),
            'dk-pr-feedback-reply': ('workflows/feedback-reply.yml', ('complete', 'provisional')),
            'dk-pr-fix': ('workflows/main.yml', ('complete', 'ready', 'provisional', 'clean_review'))}
        for entry, (workflow, outputs) in expected.items():
            contract = installed_workflow_state.contract(entry)
            self.assertEqual((contract.workflow, contract.outputs), (workflow, outputs))
        self.assertEqual(installed_workflow_state.contract(ENTRY).required_inputs, INPUTS)
        self.assertEqual(self.dispatch()['status'], 'complete')
        session = {'intent': {'scope': self.context['scope'], 'derived_root': self.engine.started[0]['intent']['derived_root'],
            'derived_digest': 'a' * 64, 'inputs': {}}, 'correlation_key': 'original', 'purpose': 'configuration',
            'result_workflow': 'workflows/configure-explain.yml', 'result_job': 'explain', 'result_step': 'session',
            'expected_pure_identity': 'a' * 64}
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported installed session skill'):
            installed_recovery.session(session, False, self.retained, self.context['scope'])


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
        with sqlite3.connect(path) as db:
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
        self.github.runs[2]['head_sha'] = 'c' * 40
        refused = self.observation(self.plan, 'changed-head-evidence', 1001.0)
        self.assertEqual((refused['status'], refused['ready'], refused['classifications']), ('failed', False, []))
        self.assertIn('does not bind exact', refused['rejected'][0]['reason'])
        self.github.runs[2]['head_sha'] = self.github.head
        self.github.unavailable.add('logs')
        unavailable = self.observation(self.plan, 'missing-exact-logs', 1002.0)
        self.assertEqual((unavailable['status'], unavailable['ready']), ('failed', False))
        self.assertIn('logs expired', unavailable['rejected'][0]['reason'])
        self.github.unavailable.clear()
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
