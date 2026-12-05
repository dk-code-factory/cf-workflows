"""Fixed public address ingress and recovery, using scripted engine ports only."""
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
import unittest
from unittest.mock import patch

from test_admission import Fixture
import test_installed_workflows as read_fixture
from cf_workflows import (admission, derived_package, dk_pr_feedback, dk_pr_fix, installed_dispatch,
    installed_recovery, installed_workflow_state, installed_workflows, recovery, runtime_package)

ENTRY = 'dk-pr-feedback-address'
WORKFLOW = 'workflows/feedback-address.yml'


class AddressEngine(read_fixture.Engine):
    def package_identity(self, *, root):
        return {**super().package_identity(root=root), 'skill': ENTRY, 'workflow': WORKFLOW}

    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate'] = item['coordinate'].replace(read_fixture.installed_workflows.WORKFLOW, WORKFLOW, 1)
        value['identity'] = admission.digest({k: v for k, v in value.items() if k != 'identity'})
        return value

    def projection(self, workflow):
        value = super().projection(workflow)
        value['provenance']['skill'] = ENTRY
        return value


def generated_roundtrip(install, context, repository, state):
    """Executed in a fresh interpreter importing the staged runtime, not repository aliases."""
    install, repository, state = Path(install), Path(repository), Path(state)
    assert Path(installed_workflows.__file__).is_relative_to(install / 'host')
    case = SimpleNamespace(install=install, repo=repository, state=state,
        retained=state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(context['scope']))
    engine = AddressEngine(case)
    entry = runpy.run_path(str(install / 'host/main.py'))['dispatch']
    first = entry(context, engine)
    assert first['status'] == 'complete', first
    assert entry(context, engine) == first
    assert engine.calls['start'] == engine.calls['configured'] == engine.calls['lookup'] == 1
    return {'first': first, 'workflow': engine.started[0], 'calls': dict(engine.calls),
            'runtime_origin': str(Path(installed_workflows.__file__)),
            'runtime_sha256': hashlib.sha256(Path(installed_workflows.__file__).read_bytes()).hexdigest()}


class AddressCase(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.state = self.base / 'state'
        environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.engine = AddressEngine(self)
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

    def saved_path(self):
        [path] = list((self.retained / 'workflows').glob('*.json'))
        return path


class AddressAdmission(AddressCase):
    def test_fixed_original_three_tasks_and_options_reach_bound_capture(self):
        commands = [['python3', '-c', 'print("validation")']]
        self.context['request']['inputs']['entry_inputs'] = {'options': {'additional_validation_commands': commands}}
        before, _ = derived_package._files(self.install)
        result = self.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual(set(inputs), set(dk_pr_feedback.INPUTS) | {'validation_commands'})
        self.assertEqual(inputs['validation_commands'], commands)
        self.assertEqual(workflow['intent']['secret_refs'], {'github_token': 'CF_WORKFLOWS_GITHUB_TOKEN'})
        derived, _ = derived_package._files(Path(workflow['intent']['derived_root']))
        selected = next(s for s in json.loads(derived['plugin.yaml'][1])['skills'] if s['name'] == ENTRY)
        self.assertEqual(selected['workflow'], WORKFLOW)
        self.assertEqual({n: v for n, v in derived.items() if n.startswith('workflows/')},
                         {n: v for n, v in before.items() if n.startswith('workflows/')})
        import yaml
        original = yaml.safe_load(derived[WORKFLOW][1])['jobs']['feedback']['with']
        self.assertEqual(original['tasks'], ['read-feedback', 'reconcile-decisions', 'address-feedback'])
        self.assertEqual((original['finalizers'], original['reviewers']), ([], []))
        record = derived_package.read(self.saved_path())
        self.assertTrue(record['attempted'])
        self.assertEqual(record['workflow'], workflow)
        self.assertEqual(record['configured']['selected_runtime'], 'codex-app-server@0.172.0')
        self.assertEqual(record['binding']['pure']['inputs_digest'],
                         read_fixture.installed_plans.inputs_digest(inputs))
        self.assertEqual(derived_package._files(self.install)[0], before)

    def test_invalid_options_provider_commands_and_selection_refuse_before_effects(self):
        inputs = self.context['request']['inputs']
        invalid = [{'options': {'invented': True}}, {'options': {'additional_validation_commands': [['codex', 'run']]}},
                   {'options': {'additional_validation_commands': [['/usr/bin/claude', 'run']]}},
                   {'options': {'additional_validation_commands': [['x']] * 33}},
                   {'options': {'additional_validation_commands': [['x' * (65 << 10)]]}},
                   {'options': {'additional_validation_commands': 'not-argument-arrays'}}, {'controls': {'turns': 1}}]
        for entry_inputs in invalid:
            with self.subTest(inputs=entry_inputs):
                inputs['entry_inputs'] = entry_inputs
                self.refused(self.dispatch())
                self.assertFalse(self.state.exists())
                self.assertEqual(self.engine.calls, Counter())
        inputs.pop('entry_inputs')
        for invocation in ({'options': {'tasks': []}}, {'adapters': {}}, {'permissions': {'push': True}}):
            with self.subTest(invocation=invocation):
                inputs['invocation'] = invocation
                self.refused(self.dispatch())
                self.assertFalse(self.state.exists())
                self.assertEqual(self.engine.calls, Counter())

    def test_remote_authority_custom_prompt_and_unsupported_provider_never_start(self):
        self.request['authorizations'] = {'reply': {'request_id': 'forged'}}
        self.refused(self.dispatch())
        self.assertFalse(self.state.exists())
        self.request['authorizations'] = {}
        self.context['request']['inputs']['invocation'] = {'prompts': {'address-feedback': 'custom'}}
        self.refused(self.dispatch())
        self.context['request']['inputs'].pop('invocation')
        self.deployment['agents']['selected']['provider'] = admission.CLAUDE_PROVIDER
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertEqual(self.engine.calls['configured'], 0)

    def test_missing_result_api_and_configured_refusal_do_not_attempt_start(self):
        original = self.engine.read_workflow_result
        self.engine.read_workflow_result = None
        self.refused(self.dispatch())
        self.assertFalse(self.state.exists())
        self.engine.read_workflow_result = original
        self.engine.configured = {'bound': False}
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(derived_package.read(self.saved_path())['attempted'])

    def test_oversized_reservation_refuses_before_configured_and_start(self):
        self.engine.pure_padding = 1000000
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['configured'], 0)
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(list((self.retained / 'workflows').glob('*.json')))


class AddressResults(AddressCase):
    def test_engine_success_does_not_invent_complete_or_provisional(self):
        for complete, provisional in ((False, False), (False, True), (True, False)):
            with self.subTest(complete=complete, provisional=provisional):
                self.engine.outputs = {'complete': complete, 'provisional': provisional}
                result = self.dispatch()
                self.assertEqual(result['status'], 'complete' if complete else 'settled', result)
                self.assertIs(result['complete'], complete)
                self.assertIs(result['provisional'], provisional)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_result_root_runtime_capture_and_typed_output_substitutions_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        mutations = [lambda v: v.update(plan_identity='7' * 64),
            lambda v: v['workflow'].update(run_id='8' * 32),
            lambda v: v['workflow']['package'].update(workflow='workflows/feedback-read.yml'),
            lambda v: v['workflow']['package'].update(skill='dk-pr-feedback-read'),
            lambda v: v['workflow']['provenance'].update(host_digest='9' * 64),
            lambda v: v['workflow']['provenance'].update(skill='dk-pr-feedback-read'),
            lambda v: v.update(terminal=False), lambda v: v.update(succeeded=False),
            lambda v: v['outputs'].update(complete=1), lambda v: v['outputs'].update(provisional=True),
            lambda v: v['outputs'].update(unexpected=True), lambda v: v.update(unexpected=True)]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.engine.mutate = mutate
                self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_pending_and_terminal_unreadable_do_not_supply_outputs(self):
        self.engine.ready = False
        self.engine.status = 'running'
        waiting = self.dispatch()
        self.assertEqual(waiting['status'], 'waiting', waiting)
        self.assertFalse(waiting['workflow_result']['ready'])
        self.assertNotIn('complete', waiting)
        self.engine.status = 'canceled'
        blocked = self.dispatch()
        self.assertEqual(blocked['status'], 'blocked', blocked)
        self.assertNotIn('outputs', blocked['workflow_result'])
        self.assertNotIn('complete', blocked)
        self.assertEqual(self.engine.calls['start'], 1)


class AddressReentry(AddressCase):
    def test_uncertain_start_and_missing_original_are_lookup_only(self):
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = False
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = True
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_result_read_failure_retains_attempt_then_reenters_original(self):
        with patch.object(self.engine, 'read_workflow_result', side_effect=RuntimeError('unavailable')):
            self.refused(self.dispatch())
        self.assertTrue(derived_package.read(self.saved_path())['attempted'])
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_original_reentry_never_readmits_current_config_and_options_change_refuses(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        (self.repo / 'agents.yml').write_text('agent-runtime: replaced\n')
        with patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('fresh admission')):
            self.assertEqual(self.dispatch()['status'], 'complete')
        self.context['request']['inputs']['entry_inputs'] = {'options': {'additional_validation_commands': [['true']]}}
        self.refused(self.dispatch())
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_retained_address_request_and_capture_mutations_do_not_replace_original(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        path = self.saved_path(); raw = path.read_bytes()
        value = json.loads(raw); value['configured']['selected_runtime'] = 'replacement'
        path.write_bytes(admission.canonical(value))
        self.refused(self.dispatch())
        self.assertEqual(path.read_bytes(), admission.canonical(value))
        path.write_bytes(raw)
        self.request['instructions'] += ' changed'
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)


class AddressGenerated(AddressCase):
    def test_codex_host_dispatches_staged_runtime_and_preserves_original_address(self):
        self.generated('codex')

    def test_claude_host_dispatches_staged_runtime_and_preserves_original_address(self):
        self.generated('claude')

    def generated(self, host):
        read_fixture.FeedbackRead.generated_host(self, host)
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])
        context = self.base / ('context-' + host + '.json')
        context.write_bytes(admission.canonical(self.context))
        source = Path(__file__).resolve().parents[1]
        environment = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'XDG_STATE_HOME': str(self.state),
            'PYTHONPATH': os.pathsep.join((str(self.install / 'host'), str(source / 'tests'), str(source)))}
        code = ('import json,sys,cf_workflows.installed_workflows; from test_installed_feedback_address import generated_roundtrip; '
                'print(json.dumps(generated_roundtrip(sys.argv[1],json.load(open(sys.argv[2])),sys.argv[3],sys.argv[4])))')
        result = subprocess.run([sys.executable, '-B', '-c', code, str(self.install), str(context),
                                 str(self.repo), str(self.state)], env=environment, cwd=self.base,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value['runtime_sha256'], hashlib.sha256(Path(installed_workflows.__file__).read_bytes()).hexdigest())
        self.assertTrue(Path(value['runtime_origin']).is_relative_to(self.install / 'host'))
        self.assertEqual(value['workflow']['intent']['scope']['skill'], ENTRY)
        self.assertEqual(value['workflow']['intent']['inputs']['validation_commands'], [])
        self.assertEqual(value['first']['workflow_result']['outputs'], {'complete': True, 'provisional': False})


class AddressRecovery(AddressCase):
    def test_actual_audit_backup_archive_restore_keeps_original_lookup(self):
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        original = copy.deepcopy(self.engine.started[0]); before = self.engine.calls.copy()
        found = recovery.audit(self.state / 'cf-workflows')
        self.assertIn('installed_workflow', found['files'].values())
        backup = self.base / 'address-backup'
        recovery.backup(self.state, backup, install=self.install)
        recovery.audit(backup / 'state', archive=True)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.engine.calls, before)
        self.engine.found = False
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = True
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.started, [original])
        self.assertEqual(self.engine.calls['configured'], 1)

    def test_actual_recovery_refuses_receipt_and_workflow_substitutions(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        [receipt] = list((self.retained / 'packages').glob('*.json'))
        raw = receipt.read_bytes(); before = self.engine.calls.copy()
        mutations = [lambda v: v['identity'].update(workflow='workflows/feedback-read.yml'),
            lambda v: v['identity'].update(workflow='workflows/main.yml'),
            lambda v: v['identity'].update(skill='dk-pr-feedback-read'),
            lambda v: v['identity'].update(skill='unknown'),
            lambda v: v['identity'].update(host_digest='a' * 64),
            lambda v: v['identity'].update(digest='a' * 64)]
        for number, mutate in enumerate(mutations):
            value = json.loads(raw); mutate(value); receipt.write_bytes(admission.canonical(value))
            with self.subTest(mutation=mutate), self.assertRaises(recovery.RecoveryError):
                recovery.audit(self.state / 'cf-workflows')
            destination = self.base / ('refused-backup-' + str(number))
            with self.assertRaises(recovery.RecoveryError):
                recovery.backup(self.state, destination, install=self.install)
            self.assertFalse(destination.exists())
        receipt.write_bytes(raw); receipt.unlink()
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        receipt.write_bytes(raw)
        self.assertEqual(self.engine.calls, before)

    def test_archive_corrupt_package_refuses_before_restore_publication(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        backup = self.base / 'address-backup'
        recovery.backup(self.state, backup, install=self.install)
        [receipt] = list((backup / 'state/installed-sessions' / self.retained.name / 'packages').glob('*.json'))
        value = json.loads(receipt.read_bytes()); value['identity']['workflow'] = 'workflows/feedback-read.yml'
        receipt.write_bytes(admission.canonical(value))
        target = self.base / 'refused-restore'
        before = self.engine.calls.copy()
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(backup, target, install=self.install)
        self.assertFalse((target / 'cf-workflows').exists())
        self.assertEqual(self.engine.calls, before)
