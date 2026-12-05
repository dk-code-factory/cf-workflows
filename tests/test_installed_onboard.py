"""Public onboarding bridge with file-backed subjects and scripted engine ports.

Generated-host cases build source only with CF_PLAN_ENGINE; all plan, controller,
policy and native results remain explicitly scripted and confer no qualification.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_installed_configuration import Engine
from test_installed_dispatch import ClosedEngine
from cf_workflows import (acceptance, admission, configuration, configuration_binding, derived_package,
    dk_pr_fix, installed_configuration, installed_dispatch, installed_recovery, package, recovery,
    runtime_package, writes)


def checked_report(task):
    inventory = task['context']['inventory']['sources']
    return {'sources': [{'path': source['path'], 'status': 'inspected' if source['status'] == 'inspected'
                        else 'uninspected'} for source in inventory],
            'rules': [{'text': source['path'] + ' guidance', 'source': source['path'], 'line': 1, 'scope': '.',
                       'authority': 'selected repository rule' if source['selection'] == 'selected' else 'evidence only'}
                      for source in inventory if source['status'] == 'inspected'],
            'facts': [{'fact': 'Documented guidance.', 'source': 'AGENTS.md', 'line': 1, 'documented': True}],
            'configuration': [{'path': path, 'status': 'active'} for path in task['context']['configuration']['paths']],
            'conflicts': [], 'gaps': [], 'outcome': 'Saved configuration and sources inspected.'}


class OnboardEngine(Engine):
    def __init__(self, install):
        super().__init__()
        self.install, self.skill = install, 'dk-repo-onboard'
        self.outputs = [checked_report]
        self.pure_mutation = None
        self.result_mutation = None
        self.result_failure = False

    def read_asset(self, name):
        self.calls['read_asset'] += 1
        path = self.install / name
        if path.is_file():
            return path.read_bytes()
        raise AssertionError('unexpected asset: ' + name)

    def assert_role(self, envelope, name):
        # Initial structural capture selects the actual configured role. Final
        # capture and all effectful ports must explicitly carry that same role.
        if envelope['correlation_key'] != 'cf-config-structural':
            assert envelope['native_role'] == name

    def inspect_plan_pure_v1(self, *, session):
        result = super().inspect_plan_pure_v1(session=session)
        if self.pure_mutation:
            self.pure_mutation(result)
        return result

    def session_result(self, *, session, run_id):
        if self.result_failure:
            self.result_failure = False
            raise OSError('lost result response')
        result = super().session_result(session=session, run_id=run_id)
        if self.result_mutation:
            self.result_mutation(result)
        return result


class OnboardFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.workspace = self.base / 'workspace'
        self.workspace.mkdir()
        (self.workspace / 'AGENTS.md').write_text('Preserve original intent.\n')
        (self.workspace / 'sub').mkdir()
        (self.workspace / 'sub/AGENTS.md').write_text('Evidence for subdirectory.\n')
        self.env = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / 'state'),
                                         'XDG_CONFIG_HOME': str(self.base / 'config')})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.install = runtime_package.stage(self.base / 'installed')
        self.engine = OnboardEngine(self.install)
        self.document = configuration.empty_configuration()
        self.document['scopes'] = [{'id': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
            'options': {'tasks': ['address-feedback']}, 'permissions': {'push': True}, 'skills': [],
            'preferences': [], 'prompts': []}]
        self.store = writes.FileStore(acceptance.locations()['configuration'])
        self.store.path.parent.mkdir(parents=True)
        self.store.write(None, self.document)
        self.original = self.store.path.read_bytes()

    def context(self, request_id='original'):
        payload = {'schema_version': 1, 'request': {'repository': 'github.com/owner/repo',
                    'instructions': 'Onboard this repository.'},
            'deployment': {'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'z-claude': {'provider': admission.CLAUDE_PROVIDER}}}, 'configuration': None}
        inputs = {'mode': 'onboard', 'prompt': payload['request']['instructions'], 'model': 'reader-model',
                  'turns': 8, 'input': payload}
        return {'version': 1, 'skill': 'dk-repo-onboard', 'request': {'inputs': inputs}, 'scope': {'version': 1,
            'skill': 'dk-repo-onboard', 'request_id': request_id, 'workspace': str(self.workspace),
            'original_root': str(self.install), 'host_digest': '2' * 64,
            'original_digest': self.engine.package_identity(root=str(self.install))['digest'],
            'request_digest': admission.digest(inputs)}}

    def dispatch(self, context=None):
        return installed_dispatch.dispatch(context or self.context(), self.engine)

    def retained(self):
        return next((self.base / 'state/cf-workflows/installed-sessions').iterdir())

    def assert_positive(self, result):
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(result['report']['outcome']['authority'], 'none')
        self.assertEqual(result['report']['outcome']['saved'], [])
        self.assertEqual({s['selection'] for s in result['report']['sources']}, {'selected', 'unselected'})
        self.assertTrue(result['report']['configuration'])
        current = self.engine.tasks[-1]['context']['configuration']
        self.assertEqual(current['values']['options.tasks']['value'], ['address-feedback'])
        self.assertTrue(current['values']['permissions.push']['value'])
        self.assertFalse(any(p['effective'] for p in result['admission']['snapshot']['permissions'].values()))
        task = self.engine.tasks[-1]
        self.assertEqual((task['skill'], task['mode'], task['agent']),
                         ('cf-workflows:dk-repo-onboard', 'onboard', 'z-claude'))
        self.assertEqual(task['native'], {'model': 'reader-model'})
        self.assertEqual(task['instructions'], 'Onboard this repository.')
        self.assertEqual([t['adapter'] for t in result['admission']['snapshot']['plan']['tasks']], ['onboard-repository'])
        run = next(iter(self.engine.runs.values()))
        session = run['session']
        self.assertEqual((session['purpose'], session['result_workflow'], session['result_job'], session['result_step']),
                         ('configuration', 'workflows/configure-onboard.yml', 'onboard', 'session'))
        self.assertEqual(session['intent']['inputs']['prompt'], configuration_binding.PROMPTS['onboard'])
        self.assertEqual(session['intent']['inputs']['input']['files']['repository:AGENTS.md'],
                         'Preserve original intent.\n')
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        self.assertEqual(self.engine.calls['configured_configuration'], 1)
        self.assertEqual(self.store.path.read_bytes(), self.original)
        self.assertFalse(acceptance.locations()['ledger'].exists())
        self.assertFalse((self.retained() / 'semantic').exists())
        self.assertEqual({p.name for p in self.retained().iterdir()},
                         {'outer-request.json', 'outer-request.lock', 'packages', 'sessions'})
        record = derived_package.read(next((self.retained() / 'sessions').glob('*.json')))
        self.assertTrue(record['attempted'])
        self.assertEqual(record['session'], session)


class InstalledOnboard(OnboardFixture, unittest.TestCase):
    def test_public_route_reads_saved_subject_and_embeds_discovered_sources(self):
        before = {str(path): (path.stat().st_mode, path.read_bytes())
                  for root in (self.install, self.workspace) for path in root.rglob('*') if path.is_file()}
        with patch.object(installed_configuration.ConfigurationStore, 'write', side_effect=AssertionError('write')):
            result = self.dispatch()
        self.assert_positive(result)
        after = {str(path): (path.stat().st_mode, path.read_bytes())
                 for root in (self.install, self.workspace) for path in root.rglob('*') if path.is_file()}
        self.assertEqual(after, before)

    def test_declared_default_mode_and_empty_model_use_installed_selection(self):
        context = self.context()
        del context['request']['inputs']['mode']
        context['request']['inputs']['model'] = ''
        self.assertEqual(self.dispatch(context)['status'], 'complete')
        self.assertEqual(self.engine.tasks[-1]['native'], {})

    def test_invalid_saved_configuration_is_a_gap_without_repair(self):
        self.store.path.write_text('{"schema_version":999}')
        before = self.store.path.read_bytes()
        result = self.dispatch()
        self.assertEqual(result['status'], 'incomplete', result)
        self.assertTrue(any(g['subject'] == 'configuration' for g in result['report']['gaps']))
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_incomplete_report_preserves_uninspected_source(self):
        def incomplete(task):
            output = checked_report(task)
            output['sources'][1]['status'] = 'uninspected'
            output['rules'] = [r for r in output['rules'] if r['source'] != output['sources'][1]['path']]
            return output
        self.engine.outputs = [incomplete]
        result = self.dispatch()
        self.assertEqual(result['status'], 'incomplete', result)
        self.assertTrue(result['report']['gaps'])

    def test_inspect_is_pure_and_retains_no_request_or_report(self):
        context = self.context()
        context['request']['inputs']['input']['phase'] = 'inspect'
        result = self.dispatch(context)
        self.assertEqual(result['status'], 'inspected', result)
        self.assertFalse((self.base / 'state').exists())
        self.assertEqual(self.engine.calls['start_configuration'], 0)
        self.assertEqual(self.engine.calls['configured_configuration'], 0)
        self.assertNotIn('report', result)

    def test_invalid_envelopes_reject_before_engine_or_state_effects(self):
        for mutate in (
            lambda c: c.update(version=True), lambda c: c.update(skill='other'),
            lambda c: c['scope'].update(skill='dk-config'),
            lambda c: c['request']['inputs'].update(mode='explain'),
            lambda c: c['request']['inputs'].update(prompt='Changed.'),
            lambda c: c['request']['inputs'].update(turns=9),
            lambda c: c['request']['inputs'].update(model=None),
            lambda c: c['request']['inputs'].update(model='not a model'),
            lambda c: c['request']['inputs'].update(effort='high'),
            lambda c: c['request']['inputs']['input'].update(configuration={}),
            lambda c: c['request']['inputs']['input'].update(configuration_path='/secret'),
            lambda c: c['request']['inputs']['input'].update(invocation={'options': {}}),
            lambda c: c['request']['inputs']['input'].update(invocation={'prompts': [{'text': 'custom'}]}),
            lambda c: c['request']['inputs']['input']['request'].update(authorizations={'push': {'request_id': 'grant', 'instruction': 'Push explicitly.', 'source': 'user'}}),
        ):
            context = self.context()
            mutate(context)
            result = installed_dispatch.dispatch(context, ClosedEngine())
            self.assertEqual(result['status'], 'rejected', result)
            self.assertFalse((self.base / 'state').exists())

    def test_pure_coordinate_policy_controls_and_role_are_bound(self):
        mutations = (
            lambda r: r['occurrences'][0].update(coordinate='workflows/configure-explain.yml/jobs/explain/steps/1'),
            lambda r: r['occurrences'][0].update(definition_sha256='f' * 64),
            lambda r: r['occurrences'][0]['effective_controls'].update(turns=9),
            lambda r: r['occurrences'][0]['effective_controls'].update(model='foreign'),
            lambda r: r['occurrences'][0]['effective_controls'].update(native_tools=['Read']),
            lambda r: r['occurrences'][0]['effective_controls'].update(broker_grants=['shell']),
            lambda r: r['occurrences'][0]['runtime_policy'].update(mode='write'),
            lambda r: r.update(selected_role='other'), lambda r: r.update(selected_runtime='foreign'))
        for index, mutate in enumerate(mutations):
            self.engine.pure_mutation = mutate
            result = self.dispatch(self.context('pure-' + str(index)))
            self.assertIn(result['status'], ('rejected', 'blocked'), result)
            self.assertEqual(self.engine.calls['start_configuration'], 0)

    def test_foreign_result_identity_policy_or_runtime_never_becomes_report(self):
        mutations = (
            lambda r: r.update(plan_identity='f' * 64), lambda r: r['session'].update(run_id='foreign'),
            lambda r: r.update(selected_role='other'), lambda r: r.update(definition_sha256='f' * 64),
            lambda r: r.update(model='foreign'), lambda r: r.update(task_attempt_id='foreign'),
            lambda r: r.update(invocation_id='foreign'), lambda r: r.update(agent='foreign'),
            lambda r: r['policy'].update(native_role='other'), lambda r: r.pop('policy'),
            lambda r: r['policy']['grant'].update(native_tools=['Read']))
        for index, mutate in enumerate(mutations):
            self.engine = OnboardEngine(self.install)
            self.engine.result_mutation = mutate
            result = self.dispatch(self.context('result-' + str(index)))
            self.assertEqual(result['status'], 'blocked', result)
            self.assertNotIn('report', result)

    def test_fabricated_authority_source_upgrade_and_citation_are_rejected(self):
        for index, mutate in enumerate((
            lambda o: o['rules'][-1].update(authority='selected repository rule'),
            lambda o: o['rules'][0].update(line=999),
            lambda o: o['configuration'].append({'path': '/unknown', 'status': 'active'}),
            lambda o: o['sources'].append({'path': 'unknown', 'status': 'inspected'}))):
            def output(task, mutate=mutate):
                report = checked_report(task)
                mutate(report)
                return report
            self.engine = OnboardEngine(self.install)
            self.engine.outputs = [output]
            result = self.dispatch(self.context('report-' + str(index)))
            self.assertEqual(result['status'], 'blocked', result)
            self.assertNotIn('report', result)

    def test_uncertain_start_pending_and_lost_result_reopen_original_only(self):
        context = self.context()
        self.engine.lose.add('configuration')
        self.assertEqual(self.dispatch(context)['status'], 'waiting')
        claim = next(iter(self.engine.runs))
        self.engine.hidden.add(claim)
        self.assertEqual(self.dispatch(context)['status'], 'waiting')
        self.engine.hidden.clear()
        self.engine.result_pending.add('configuration')
        self.assertEqual(self.dispatch(context)['status'], 'waiting')
        self.engine.result_pending.clear()
        self.engine.result_failure = True
        self.assertEqual(self.dispatch(context)['status'], 'blocked')
        self.assertEqual(self.dispatch(context)['status'], 'complete')
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        self.assertEqual(self.engine.calls['configured_configuration'], 1)

    def test_changed_subject_source_model_scope_and_missing_package_hold_original(self):
        context = self.context()
        self.engine.lose.add('configuration')
        self.assertEqual(self.dispatch(context)['status'], 'waiting')
        self.store.path.write_text('{"schema_version":999}')
        self.assertEqual(self.dispatch(context)['status'], 'blocked')
        self.store.path.write_bytes(self.original)
        source = self.workspace / 'AGENTS.md'
        source.write_text('Changed source.\n')
        self.assertEqual(self.dispatch(context)['status'], 'blocked')
        source.write_text('Preserve original intent.\n')
        changed = copy.deepcopy(context)
        changed['request']['inputs']['model'] = 'other-model'
        self.assertEqual(self.dispatch(changed)['status'], 'rejected')
        changed = copy.deepcopy(context)
        changed['scope']['request_digest'] = 'e' * 64
        self.assertEqual(self.dispatch(changed)['status'], 'blocked')
        tree = next(p for p in (self.retained() / 'packages').iterdir() if p.is_dir())
        shutil.rmtree(tree)
        self.assertEqual(self.dispatch(context)['status'], 'blocked')
        self.assertFalse(tree.exists())
        self.assertEqual(self.engine.calls['start_configuration'], 1)

    def test_concurrent_callers_share_one_target_and_failed_original_never_restarts(self):
        context = self.context()
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.dispatch(context))) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual([r['status'] for r in results], ['complete', 'complete'])
        self.engine.result_mutation = lambda r: r['session'].update(status='failed')
        self.assertEqual(self.dispatch(context)['status'], 'blocked')
        self.assertEqual(self.engine.calls['start_configuration'], 1)

    def test_unreadable_subject_remains_a_gap_and_unsafe_state_is_held(self):
        with patch.object(installed_configuration.ConfigurationStore, 'read', side_effect=OSError('unreadable')):
            result = self.dispatch()
        self.assertEqual(result['status'], 'incomplete', result)
        self.assertTrue(any('unreadable' in gap['impact'] for gap in result['report']['gaps']))
        self.assertEqual(self.store.path.read_bytes(), self.original)
        with patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.workspace / 'config')}):
            result = installed_dispatch.dispatch(self.context('unsafe-state'), ClosedEngine())
        self.assertEqual(result['status'], 'blocked', result)
        self.assertFalse((self.workspace / 'config').exists())

    def late_unsafe_state(self, stage):
        for subject in ('configuration', 'sidecar'):
            for kind in ('symlink', 'directory', 'hardlink'):
                with self.subTest(stage=stage, subject=subject, kind=kind):
                    path = self.store.path if subject == 'configuration' else self.store.path.with_name(
                        self.store.path.name + '.lock')
                    outside = self.base / ('late-' + stage + '-' + subject + '-' + kind)
                    outside.write_bytes(self.original)
                    self.engine = OnboardEngine(self.install)
                    mutated = False
                    def make_unsafe(*args):
                        nonlocal mutated
                        if mutated:
                            return
                        mutated = True
                        path.unlink(missing_ok=True)
                        if kind == 'symlink':
                            path.symlink_to(outside)
                        elif kind == 'directory':
                            path.mkdir()
                        else:
                            os.link(outside, path)
                    context = self.context('late-' + stage + '-' + subject + '-' + kind)
                    try:
                        if stage == 'preflight':
                            self.engine.pure_mutation = make_unsafe
                            result = self.dispatch(context)
                        else:
                            original_discover = configuration.discover
                            def discover(*args, **kwargs):
                                inventory = original_discover(*args, **kwargs)
                                make_unsafe()
                                return inventory
                            with patch.object(configuration, 'discover', side_effect=discover):
                                result = self.dispatch(context)
                        self.assertTrue(mutated)
                        self.assertEqual(self.engine.calls['start_configuration'], 0)
                        self.assertEqual(self.engine.calls['configured_configuration'], 0)
                        self.assertEqual(result['status'], 'blocked', result)
                        self.assertNotIn('report', result)
                        self.assertEqual(self.engine.calls['start_validation'], 0)
                        self.assertEqual(self.engine.calls['start_clarification'], 0)
                        self.assertEqual(outside.read_bytes(), self.original)
                    finally:
                        if path.is_dir() and not path.is_symlink():
                            path.rmdir()
                        else:
                            path.unlink(missing_ok=True)
                        if subject == 'configuration':
                            path.write_bytes(self.original)
                        outside.unlink()

    def test_unsafe_canonical_state_introduced_during_preflight_blocks_before_start(self):
        self.late_unsafe_state('preflight')

    def test_unsafe_canonical_state_introduced_during_discovery_blocks_before_start(self):
        self.late_unsafe_state('discovery')

    def test_changed_source_and_oversized_mailbox_stop_before_configured_start(self):
        original = configuration_binding.session_inputs
        def changed(task, roots):
            (self.workspace / 'AGENTS.md').write_text('Changed after discovery.\n')
            return original(task, roots)
        with patch.object(configuration_binding, 'session_inputs', side_effect=changed):
            result = self.dispatch()
        self.assertEqual(result['status'], 'blocked', result)
        self.assertEqual(self.engine.calls['configured_configuration'], 0)
        (self.workspace / 'AGENTS.md').write_text('x' * (1 << 20))
        result = self.dispatch(self.context('mailbox'))
        self.assertEqual(result['status'], 'blocked', result)
        self.assertEqual(self.engine.calls['configured_configuration'], 0)
        self.assertEqual(self.engine.calls['start_configuration'], 0)

    def test_unsafe_source_cannot_be_upgraded_and_installation_definition_is_exact(self):
        outside = self.base / 'outside'
        outside.write_text('Outside guidance.\n')
        (self.workspace / 'sub/AGENTS.md').unlink()
        (self.workspace / 'sub/AGENTS.md').symlink_to(outside)
        def upgrade(task):
            report = checked_report(task)
            for source in report['sources']:
                source['status'] = 'inspected'
            return report
        self.engine.outputs = [upgrade]
        result = self.dispatch()
        self.assertEqual(result['status'], 'blocked', result)
        definition = self.install / configuration_binding.DEFINITION
        definition.write_text(definition.read_text() + '# altered\n')
        result = self.dispatch(self.context('altered-installation'))
        self.assertEqual(result['status'], 'rejected', result)
        self.assertEqual(self.engine.calls['start_configuration'], 1)

    def test_missing_original_start_acknowledgement_never_restarts(self):
        context = self.context()
        with patch.object(self.engine, 'start_session', side_effect=OSError('lost before acknowledgement')) as start:
            self.assertEqual(self.dispatch(context)['status'], 'waiting')
            self.assertEqual(self.dispatch(context)['status'], 'waiting')
            self.assertEqual(start.call_count, 1)
        self.assertEqual(self.dispatch(context)['status'], 'waiting')
        self.assertEqual(self.engine.calls['start_configuration'], 0)
        self.assertGreaterEqual(self.engine.calls['lookup_configuration'], 2)

    def test_generic_admission_run_remains_an_explicit_refusal(self):
        context = self.context()
        context['request']['inputs'] = {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'run',
            **context['request']['inputs']['input']}
        result = installed_dispatch.dispatch(context, ClosedEngine())
        self.assertEqual(result['status'], 'rejected', result)
        self.assertFalse((self.base / 'state').exists())
        context['request']['inputs']['phase'] = 'inspect'
        context['request']['inputs']['entry_inputs'] = {'controls': {'model': 'reader-model'}}
        result = self.dispatch(context)
        self.assertEqual((result['status'], result['target_execution']), ('admitted', 'not_requested'), result)
        self.assertNotIn('report', result)
        self.assertEqual(self.engine.calls['start_configuration'], 0)
        self.assertFalse((self.base / 'state').exists())

    def test_backup_restore_pending_onboard_is_lookup_only_and_rejects_foreign_slots(self):
        context = self.context()
        self.engine.lose.add('configuration')
        self.assertEqual(self.dispatch(context)['status'], 'waiting')
        retained = self.retained()
        installed_recovery.audit(retained)
        backup = self.base / 'backup'
        recovery.backup(self.base / 'state', backup, install=self.install)
        shutil.rmtree(self.base / 'state')
        recovery.restore(backup, self.base / 'state', install=self.install)
        self.assertEqual(self.dispatch(context)['status'], 'complete')
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        record = derived_package.read(next((self.retained() / 'sessions').glob('*.json')))
        for purpose, workflow, job, step in (
                ('configuration', 'workflows/configure-explain.yml', 'explain', 'session'),
                ('configuration', 'workflows/configure-change.yml', 'change', 'session'),
                ('validation', 'workflows/assess-validate.yml', 'validate', 'validator'),
                ('clarification', 'workflows/assess-clarify.yml', 'clarify', 'question')):
            forged = {**record['session'], 'purpose': purpose, 'result_workflow': workflow,
                      'result_job': job, 'result_step': step}
            with self.assertRaises((ValueError, admission.AdmissionError)):
                installed_recovery.session(forged, True, self.retained())


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'source-only generated fixture needs pinned CLI')
class GeneratedOnboard(OnboardFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.fixtures.cleanup)
        base = Path(cls.fixtures.name)
        staged = runtime_package.stage(base / 'stage')
        cli = Path(os.environ['CF_PLAN_ENGINE']).resolve()
        if hashlib.sha256(cli.read_bytes()).hexdigest() != 'edfec0879ac8bf108de0c9757e642ef0db8283ba0da3b0156e1549f956f303a7':
            raise AssertionError('fixture generation requires the authorized old engine artifact')
        cls.generated = {}
        for host in ('codex', 'claude'):
            output = base / host
            completed = subprocess.run([str(cli), 'plugin', 'build', '--target', host, '--output', str(output),
                                        str(staged)], capture_output=True, text=True, timeout=12)
            if completed.returncode:
                raise AssertionError(completed.stdout + completed.stderr)
            cls.generated[host] = output / 'cf-workflows/plugins/cf-workflows'
            binding = next(s for s in package.check(staged)['descriptor']['skills'] if s['name'] == 'dk-repo-onboard')
            expected = package.dispatcher_manifest(staged, binding, build_modes=True)
            actual = json.loads((cls.generated[host] / 'dispatchers/dk-repo-onboard.json').read_bytes())
            if actual != expected:
                raise AssertionError('generated dispatcher must bind this exact staged candidate')

    def generated_positive(self, host):
        shutil.rmtree(self.install)
        shutil.copytree(self.generated[host], self.install)
        self.engine = OnboardEngine(self.install)
        # Load the generated host's own captured package, independently of the
        # source package already imported by the test harness/scripted ports.
        original_modules = {name: value for name, value in sys.modules.copy().items()
                            if name == 'cf_workflows' or name.startswith('cf_workflows.')}
        for name in original_modules:
            del sys.modules[name]
        sys.path.insert(0, str(self.install / 'host'))
        try:
            dispatch = runpy.run_path(str(self.install / 'host/main.py'))['dispatch']
            self.assertEqual(Path(dispatch.__code__.co_filename),
                             self.install / 'host/cf_workflows/installed_dispatch.py')
            self.assert_positive(dispatch(self.context(), self.engine))
        finally:
            sys.path.pop(0)
            for name in list(sys.modules):
                if name == 'cf_workflows' or name.startswith('cf_workflows.'):
                    del sys.modules[name]
            sys.modules.update(original_modules)

    def test_codex_generated_public_onboard_dispatch(self):
        self.generated_positive('codex')

    def test_claude_generated_public_onboard_dispatch(self):
        self.generated_positive('claude')


if __name__ == '__main__':
    unittest.main()
