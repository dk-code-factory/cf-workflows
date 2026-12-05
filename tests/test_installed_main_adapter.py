"""Fixed main public ingress with a fail-closed scripted engine; no runtime."""
from collections import Counter
import copy
import hashlib
import itertools
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_admission import Fixture
from test_installed_plans import report
import test_installed_workflows as feedback_fixture
from cf_workflows import (admission, derived_package, dk_pr_fix, installed_dispatch,
    installed_plans, installed_recovery, installed_workflows, package, recovery, runtime_package)


class MainEngine:
    def __init__(self, case):
        self.case, self.calls = case, Counter()
        self.started = []
        self.raise_start = False
        self.found = True
        self.status = 'succeeded'
        self.outputs = {'complete': True, 'ready': True, 'provisional': False, 'clean_review': True}
        self.ready = True
        self.mutate = None
        self.configured = {}
        self.pure_padding = 0

    def read_asset(self, name):
        return (self.case.install / name).read_bytes()

    def package_identity(self, *, root):
        files, _ = derived_package._files(Path(root))
        raw = (Path(root) / 'plugin.yaml').read_bytes()
        descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        return {'digest': admission.digest({name: [mode, hashlib.sha256(data).hexdigest()]
                    for name, (mode, data) in files.items()}), 'host_digest': '2' * 64,
                'name': descriptor['name'], 'version': descriptor['version'],
                'engine_version': descriptor['engine-version'], 'skill': 'dk-pr-fix',
                'workflow': 'workflows/main.yml'}

    def inspect_workflow_pure_v1(self, *, workflow):
        self.calls['pure'] += 1
        scope = workflow['intent']['scope']
        value = report(original_package_digest=scope['original_digest'],
            derived_package_digest=workflow['intent']['derived_digest'], host_digest=scope['host_digest'],
            request_digest=scope['request_digest'], workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            config_sha256=hashlib.sha256((self.case.repo / 'agents.yml').read_bytes()).hexdigest(),
            inputs_digest=installed_plans.inputs_digest(workflow['intent']['inputs']),
            boundaries=[{'coordinate': 'workflows/main.yml' + '/feedback/prepare',
                'kind': 'container', 'identity': '3' * 64, 'status': 'pending_execution_admission'}],
            occurrences=[])
        # Valid pending coordinates let boundary tests vary retained evidence
        # bytes independently of the unchanged production workflow/helpers.
        if self.pure_padding:
            value['boundaries'] += [{'coordinate': 'workflows/main.yml' + '/padding/' + str(i) + '/' + 'p' * n,
                'kind': 'container', 'identity': '3' * 64, 'status': 'pending_execution_admission'}
                for i, n in enumerate([3900] * (self.pure_padding // 3900) + [self.pure_padding % 3900]) if n]
        value['identity'] = admission.digest(value)
        return value

    def inspect_workflow(self, *, workflow):
        self.calls['configured'] += 1
        # Reservation already exists, before the first configured-engine call.
        [path] = list((self.case.retained / 'workflows').glob('*.json'))
        assert not derived_package.read(path)['attempted']
        return {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
                'selection_binding': 'actual-configured-runner', 'selected_role': 'selected',
                'selected_runtime': installed_plans.CODEX_RUNTIME, 'identity': '4' * 64, **self.configured}

    def projection(self, workflow):
        scope = workflow['intent']['scope']
        return {'version': 1, 'run_id': '5' * 32, 'status': self.status,
            'package': self.package_identity(root=workflow['intent']['derived_root']),
            'provenance': {'version': 1, 'request_id': scope['request_id'],
                'request_digest': scope['request_digest'], 'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': 'dk-pr-fix', 'purpose': 'workflow'}}

    def start_workflow(self, *, workflow):
        self.calls['start'] += 1
        self.started.append(copy.deepcopy(workflow))
        [path] = list((self.case.retained / 'workflows').glob('*.json'))
        saved = derived_package.read(path)
        assert type(saved['schema_version']) is int and saved['schema_version'] == 1
        assert saved['kind'] == 'installed_workflow_request' and 'version' not in saved
        assert saved['attempted'] and saved['workflow'] == workflow
        assert 'expected_pure_identity' in workflow and 'expected_identity' in workflow
        request = workflow['intent']['inputs']['request']
        assert any(self.case.state.rglob(Path(request).name))
        if self.raise_start:
            raise RuntimeError('lost POST acknowledgement')
        return self.projection(workflow)

    def lookup_workflow(self, *, workflow):
        self.calls['lookup'] += 1
        assert workflow == self.started[0]
        return {'found': True, 'retained': self.projection(workflow)} if self.found else {'found': False}

    def workflow_status(self, *, workflow, run_id):
        self.calls['status'] += 1
        return {'version': 1, 'workflow': self.projection(workflow),
            'plan_identity': workflow['expected_identity'],
            'terminal': self.status in ('succeeded', 'failed', 'canceled', 'skipped'),
            'succeeded': self.status == 'succeeded'}

    def read_workflow_result(self, *, workflow, run_id):
        self.calls['result'] += 1
        value = self.workflow_status(workflow=workflow, run_id=run_id)
        value['ready'] = self.ready
        if self.ready:
            value['outputs'] = copy.deepcopy(self.outputs)
        if self.mutate:
            self.mutate(value)
        return value

    def read_workflow_gates(self, *, workflow, run_id):
        self.calls['gates'] += 1
        return {'version': 1, 'session': self.projection(workflow),
                'plan_identity': workflow['expected_identity'], 'gates': []}


class MainCase(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.state = self.base / 'state'
        self.environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.engine = MainEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context = {'version': 1, 'skill': 'dk-pr-fix', 'scope': {
            'version': 1, 'skill': 'dk-pr-fix', 'request_id': 'original',
            'workspace': str(self.repo), 'original_root': str(self.install),
            'original_digest': identity['digest'], 'host_digest': identity['host_digest'], 'request_digest': '6' * 64},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                'request': self.request, 'deployment': self.deployment, 'configuration': None, 'phase': 'run'}}}
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])

    def dispatch(self):
        return installed_dispatch.dispatch(self.context, self.engine)

    def saved_path(self):
        [path] = list((self.retained / 'workflows').glob('*.json'))
        return path

    def refused(self, value):
        self.assertIn(value['status'], ('blocked', 'rejected'), value)

    def generated(self, host):
        feedback_fixture.FeedbackRead.generated_host(self, host)
        self.engine = MainEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context['scope'].update(original_digest=identity['digest'], host_digest=identity['host_digest'])
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])


    def custom_refusal(self, check):
        original = installed_workflows.MainTransport._check_prepared
        observed = []
        def checked(transport, record):
            # Successful preparation here proves file/digest/root/profile inputs
            # passed; refusal must come from this main-specific guard.
            check(record)
            observed.append(True)
            return original(transport, record)
        with patch.object(installed_workflows.MainTransport, '_check_prepared', checked), \
             patch('cf_workflows.semantic.assess', side_effect=AssertionError('semantic effect')), \
             patch.object(installed_workflows.MainTransport, 'validator_session',
                          side_effect=AssertionError('native effect')):
            result = self.dispatch()
        self.assertEqual(observed, [True], result)
        self.refused(result)
        error = result.get('admission', result)['error']
        self.assertEqual(error, {'path': 'custom',
            'message': 'the installed main preset accepts no custom inputs'})
        self.assertEqual(self.engine.calls, Counter())
        self.assertFalse(list(self.retained.glob('workflows/*.json')))


class MainAdmission(MainCase):
    def test_module_discovery_contains_only_each_local_test_once(self):
        module = sys.modules[__name__]
        def ids(suite):
            return [test.id() for child in suite for test in
                    (child if isinstance(child, unittest.TestSuite) else [child])]
        expected = sorted(cls(name).id() for cls in (MainAdmission, MainOriginal, MainResults, MainRecovery)
                          for name in unittest.defaultTestLoader.getTestCaseNames(cls))
        actual = ids(unittest.defaultTestLoader.loadTestsFromModule(module))
        self.assertEqual(sorted(actual), expected)
        self.assertTrue(all(count == 1 for count in Counter(actual).values()))
        # Loading, without running, the old TestCase exposure is a negative
        # control: the actual loader would collect all nineteen foreign tests.
        with patch.object(module, 'ForeignCase', feedback_fixture.FeedbackRead, create=True):
            exposed = ids(unittest.defaultTestLoader.loadTestsFromModule(module))
        foreign = unittest.defaultTestLoader.getTestCaseNames(feedback_fixture.FeedbackRead)
        self.assertEqual(len(foreign), 19)
        self.assertEqual(len(exposed), len(actual) + len(foreign))
        self.assertEqual(Counter(exposed) - Counter(actual), Counter(
            feedback_fixture.FeedbackRead(name).id() for name in foreign))

    def test_valid_selected_supplied_skill_public_refusal_and_isolated_main_guard(self):
        shutil.copytree(self.skills_root / 'lint', self.repo / 'provided/lint')
        supplied = self.skill(root='repository', path='provided/lint')
        self.context['request']['inputs']['invocation'] = {
            'skills': [supplied], 'options': {'tasks': [{'task': 'address-feedback', 'skill': 'lint-skill'}]}}
        self.deployment['agents']['selected']['execution'] = {'mode': 'local'}
        # Real structural resolution retains the selected skill/profile. The
        # existing prepare digest then refuses its set-valued profiles before
        # main's guard; do not pretend public dispatch reached that guard.
        transport = installed_workflows.MainTransport(self.context, self.engine, install=self.install,
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install}, retained_root=self.retained)
        prepared = admission._prepare(self.request, None,
            self.context['request']['inputs']['invocation'], self.deployment,
            dk_pr_fix.role_catalog(self.install),
            {'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install},
            read_asset=transport.read_asset)
        self.assertEqual(prepared['custom']['skills'], ['lint-skill'])
        self.assertEqual(prepared['skills']['lint-skill']['sha256'], supplied['sha256'])
        self.assertEqual(set(prepared['skills']['lint-skill']['files']), {'SKILL.md', 'refs/rules.md'})
        self.assertEqual(prepared['profiles'], {'selected': {admission.CODEX_SKILL_PROFILE}})
        with self.assertRaisesRegex(TypeError, 'not JSON serializable'):
            admission.canonical(prepared)
        # Isolated main guard, with the actual unresolved preparation record,
        # still refuses. This is not a public admitted or accepted plan.
        with self.assertRaisesRegex(admission.AdmissionError,
                'the installed main preset accepts no custom inputs'):
            transport._check_prepared(prepared)
        with patch('cf_workflows.semantic.assess', side_effect=AssertionError('semantic effect')), \
             patch.object(installed_workflows.MainTransport, 'validator_session',
                          side_effect=AssertionError('native effect')), \
             patch.object(installed_workflows.MainTransport, '_check_prepared',
                          side_effect=AssertionError('unexpected public main guard')):
            result = self.dispatch()
        self.refused(result)
        self.assertEqual(result['admission']['error'],
                         {'path': '$', 'message': 'malformed input: TypeError'})
        self.assertEqual(self.engine.calls, Counter())
        self.assertFalse(list(self.retained.glob('workflows/*.json')))

    def test_valid_resolved_prompt_resource_refuses_at_main_guard(self):
        self.write(self.repo, 'provided/prompt.md', 'Only inspect the specified change.\n')
        resource = self.resource('provided/prompt.md', root='repository')
        inputs = self.context['request']['inputs']
        inputs['configuration'] = self.configuration(resources=[resource])
        inputs['invocation'] = {'prompts': [{'id': 'resource-prompt', 'slot': 'additional',
            'resource': 'repository:provided/prompt.md'}]}
        def checked(record):
            self.assertEqual(record['resources']['repository:provided/prompt.md']['sha256'], resource['sha256'])
            self.assertEqual(record['custom']['prompts'], ['resource-prompt'])
            self.assertEqual(record['prompts'][0]['resources'], ['repository:provided/prompt.md'])
        self.custom_refusal(checked)

    def test_full_defaults_on_both_generated_host_captures(self):
        for host in ('codex', 'claude'):
            with self.subTest(host=host):
                self.generated(host)
                before = derived_package._files(self.install)[0]
                result = self.dispatch()
                self.assertEqual(result['status'], 'complete', result)
                inputs = self.engine.started[0]['intent']['inputs']
                for key in ('tasks', 'finalizers', 'reviewers', 'limits', 'turns'):
                    self.assertEqual(inputs[key], admission.DEFAULTS[key])
                self.assertEqual(len(inputs['tasks']), 9)
                self.assertEqual(len(inputs['finalizers']), 4)
                self.assertNotIn('assignment_contract', inputs)
                self.assertEqual(derived_package._files(self.install)[0], before)
                self.assertEqual(self.dispatch(), result)
                self.assertEqual(self.engine.calls['start'], 1)

    def test_existing_assignment_contract_is_preserved_without_default_injection(self):
        self.request['assignment_contract'] = 'cf-initial-assignment-v1'
        self.assertEqual(self.dispatch()['status'], 'complete')
        inputs = self.engine.started[0]['intent']['inputs']
        self.assertEqual(inputs['assignment_contract'], 'cf-initial-assignment-v1')
        self.assertNotIn('claim', inputs)
        self.assertNotIn('routing', inputs)
        self.request['assignment_contract'] = 'invented'
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_public_main_binding_and_all_original_workflow_bytes(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        workflow = self.engine.started[0]
        self.assertEqual(workflow['intent']['scope']['skill'], 'dk-pr-fix')
        derived = Path(workflow['intent']['derived_root'])
        for path in (self.install / 'workflows').rglob('*'):
            if path.is_file():
                self.assertEqual(path.read_bytes(), (derived / path.relative_to(self.install)).read_bytes())
        descriptor = json.loads((derived / 'plugin.yaml').read_bytes())
        [entry] = [x for x in descriptor['skills'] if x['name'] == 'dk-pr-fix']
        self.assertEqual(entry['workflow'], 'workflows/main.yml')

    def test_custom_and_foreign_entry_refuse_before_start(self):
        self.context['request']['inputs']['invocation'] = {'prompts': [{'id': 'custom',
            'slot': 'additional', 'text': 'New custom behavior.'}]}
        result = self.dispatch()
        self.refused(result)
        self.assertIn('custom', result.get('admission', result)['error']['path'])
        self.assertEqual(self.engine.calls['start'], 0)
        self.context['request']['inputs'].pop('invocation')
        for skill in ('dk-pr-review', 'dk-pr-feedback-reply'):
            self.context['skill'] = self.context['scope']['skill'] = skill
            result = self.dispatch()
            self.refused(result)
            self.assertEqual(result['error']['message'],
                'installed workflow execution supports only dk-pr-feedback-read, dk-pr-feedback-address and dk-pr-fix')
        self.assertEqual(self.engine.calls['start'], 0)

    def test_capture_change_refuses_before_reservation(self):
        original = self.engine.inspect_workflow_pure_v1
        def changed(**kwargs):
            result = original(**kwargs)
            if self.engine.calls['pure'] == 2:
                result['identity'] = 'f' * 64
            return result
        self.engine.inspect_workflow_pure_v1 = changed
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(list(self.retained.glob('workflows/*.json')))

    def test_configured_refusal_and_missing_result_port_do_not_stage(self):
        self.engine.configured = {'bound': False}
        with patch.object(dk_pr_fix, 'stage_request', side_effect=AssertionError('unexpected stage')):
            self.refused(self.dispatch())
        self.assertFalse(derived_package.read(self.saved_path())['attempted'])
        self.assertEqual(self.engine.calls['start'], 0)
        self.engine.read_workflow_result = None
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 0)


class MainOriginal(MainCase):
    def test_durable_reservation_and_content_request_precede_one_start(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        saved = derived_package.read(self.saved_path())
        self.assertTrue(saved['attempted'])
        self.assertEqual(saved['workflow'], self.engine.started[0])
        self.assertEqual(saved['configured']['identity'], saved['workflow']['expected_identity'])
        request = saved['workflow']['intent']['inputs']['request']
        [document] = list(self.state.rglob(Path(request).name))
        self.assertEqual(hashlib.sha256(document.read_bytes()).hexdigest(), Path(request).stem)
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['configured'], 1)

    def test_lost_acknowledgement_recovers_by_original_lookup(self):
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        saved = self.saved_path().read_bytes()
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.saved_path().read_bytes(), saved)
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['lookup'], 1)

    def test_missing_attempted_original_never_reopens_start(self):
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = False
        before = self.engine.calls.copy()
        for _ in range(2):
            self.assertTrue(self.dispatch()['uncertain'])
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['configured'], before['configured'])
        self.assertTrue(derived_package.read(self.saved_path())['attempted'])

    def test_original_reentry_precedes_mutable_preparation(self):
        first = self.dispatch()
        (self.repo / 'agents.yml').write_bytes(b'invalid changed current configuration')
        with patch.object(dk_pr_fix, 'preflight', side_effect=AssertionError('new preparation')), \
             patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('new capture')):
            self.assertEqual(self.dispatch(), first)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_original_binding_tampering_refuses_without_second_start(self):
        self.dispatch()
        path = self.saved_path()
        original = path.read_bytes()
        for key in ('request_inputs_digest', 'prepared_digest'):
            saved = json.loads(original)
            saved['binding'][key] = 'invalid'
            path.write_bytes(admission.canonical(saved))
            self.refused(self.dispatch())
        path.write_bytes(original)
        self.context['scope']['host_digest'] = 'e' * 64
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)


class MainResults(MainCase):
    def test_readable_result_does_not_invent_application_readiness(self):
        self.engine.outputs['ready'] = False
        value = self.dispatch()
        self.assertEqual(value['status'], 'complete')
        self.assertTrue(value['workflow_result']['ready'])
        self.assertFalse(value['ready'])
        self.assertTrue(value['complete'])
        self.assertEqual(value['workflow_result']['outputs'], self.engine.outputs)

    def test_all_boolean_outputs_follow_existing_readiness_implication(self):
        self.dispatch()
        for values in itertools.product((False, True), repeat=4):
            outputs = dict(zip(('complete', 'ready', 'provisional', 'clean_review'), values))
            self.engine.outputs = outputs
            result = self.dispatch()
            valid = not outputs['ready'] or outputs['complete'] and outputs['clean_review'] and not outputs['provisional']
            with self.subTest(outputs=outputs):
                if valid:
                    self.assertEqual({k: result[k] for k in outputs}, outputs)
                else:
                    self.refused(result)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_pending_and_unreadable_terminal_have_no_application_fields(self):
        self.engine.ready = False
        for status in ('running', 'failed', 'canceled', 'succeeded'):
            self.engine.status = status
            result = self.dispatch()
            self.assertEqual(result['status'], 'waiting' if status == 'running' else 'blocked')
            self.assertNotIn('complete', result)
            self.assertNotIn('ready', result)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_untyped_extra_foreign_and_contradictory_results_refuse(self):
        self.dispatch()
        for mutate in (
            lambda v: v['outputs'].pop('ready'),
            lambda v: v['outputs'].update(ready=1),
            lambda v: v['outputs'].update(secret='not a declared output'),
            lambda v: v.update(succeeded=False),
            lambda v: v.update(terminal=False),
            lambda v: v['workflow'].update(run_id='f' * 32),
            lambda v: v.update(plan_identity='f' * 64),
            lambda v: v.update(ready=False),
        ):
            self.engine.mutate = mutate
            self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_result_exception_retains_attempt_and_request_claim_cannot_supply_outputs(self):
        original = self.engine.read_workflow_result
        self.engine.read_workflow_result = lambda **kwargs: (_ for _ in ()).throw(RuntimeError('unavailable'))
        self.refused(self.dispatch())
        self.assertTrue(derived_package.read(self.saved_path())['attempted'])
        self.engine.read_workflow_result = original
        self.engine.ready = False
        self.context['request']['inputs']['claim'] = {'complete': True, 'ready': True}
        self.refused(self.dispatch())
        self.context['request']['inputs'].pop('claim')
        value = self.dispatch()
        self.assertNotIn('complete', value)
        self.assertEqual(self.engine.calls['start'], 1)


class MainRecovery(MainCase):
    def test_backup_restore_reopens_original_without_backup_engine_effects(self):
        first = self.dispatch()
        before = self.engine.calls.copy()
        backup = self.base / 'backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        self.assertEqual(self.engine.calls, before)
        self.assertEqual(self.dispatch(), first)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_changed_current_installation_keeps_retained_original(self):
        first = self.dispatch()
        leaf = self.install / 'workflows/agents/leaf.yaml'
        leaf.write_bytes(leaf.read_bytes() + b'\n# current installation changed\n')
        self.assertEqual(self.dispatch(), first)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_main_feedback_scope_substitution_refuses_recovery(self):
        self.dispatch()
        path = self.saved_path()
        original = path.read_bytes()
        for mutate in (
            lambda v: v['binding']['identity'].update(skill='dk-pr-feedback-read'),
            lambda v: v['binding']['identity'].update(workflow='workflows/feedback-read.yml'),
            lambda v: v['workflow']['intent']['scope'].update(skill='dk-config'),
        ):
            value = json.loads(original)
            mutate(value)
            path.write_bytes(admission.canonical(value))
            with self.assertRaises(ValueError):
                recovery.audit(self.state / 'cf-workflows')
        path.write_bytes(original)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_valid_receipt_identity_substitution_reaches_full_capture_comparison(self):
        self.dispatch()
        before = self.engine.calls.copy()
        [receipt] = list((self.retained / 'packages').glob('*.json'))
        original = receipt.read_bytes()
        value = json.loads(original)
        # Keep schema, key, workflow, scope and digest valid. A different exact
        # version reaches the full receipt/capture comparison after digest match.
        value['identity']['version'] = '9.9.9'
        self.assertTrue(package._exact_version(value['identity']['version']))
        receipt.write_bytes(admission.canonical(value))
        try:
            with self.assertRaisesRegex(ValueError, '^workflow capture differs from original package receipt$'):
                installed_recovery.audit(self.retained)
            self.assertEqual(self.engine.calls, before)
        finally:
            receipt.write_bytes(original)
        installed_recovery.audit(self.retained)
        self.assertEqual(self.engine.calls, before)

    def test_archive_foreign_owned_suffix_refuses_before_original_traversal(self):
        self.dispatch()
        before = self.engine.calls.copy()
        archived = self.base / 'archived' / self.retained.name
        shutil.copytree(self.retained, archived)
        installed_recovery.audit(archived, archive=True)
        record_path = archived / 'workflows' / self.saved_path().name
        value = json.loads(record_path.read_bytes())
        original = Path(value['workflow']['intent']['derived_root'])
        foreign = original.parent.parent.with_name('f' * 64) / 'packages' / original.name
        self.assertNotEqual(foreign.parent.parent.name, self.retained.name)
        for workflow in (value['workflow'], value['binding']['workflow']):
            workflow['intent']['derived_root'] = str(foreign)
        record_path.write_bytes(admission.canonical(value))
        with self.assertRaisesRegex(admission.AdmissionError,
                'workflow derived root differs from its owned package'):
            installed_recovery.audit(archived, archive=True)
        self.assertEqual(self.engine.calls, before)
        self.assertFalse(foreign.exists())

    def test_archive_does_not_follow_original_paths_and_missing_package_is_hold(self):
        self.dispatch()
        backup = self.base / 'backup'
        recovery.backup(self.state, backup, install=self.install)
        # Archived workspace references are data, not paths recovery may read.
        old_workspace = self.repo
        self.repo.rename(self.base / 'unavailable-original-workspace')
        shutil.rmtree(self.state)
        self.assertFalse(old_workspace.exists())
        recovery.restore(backup, self.state, install=self.install)
        original = Path(self.engine.started[0]['intent']['derived_root'])
        shutil.rmtree(original)
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertFalse(original.exists())

    def test_record_byte_bound_refuses_before_stage_and_configured_payload_is_whitelisted(self):
        self.engine.pure_padding = 1000000
        with patch.object(dk_pr_fix, 'stage_request', side_effect=AssertionError('oversized stage')):
            self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['configured'], 0)
        self.assertEqual(self.engine.calls['start'], 0)
        self.engine.pure_padding = 0
        self.engine.configured = {'unused_report_payload': 'x' * (1 << 20)}
        self.assertEqual(self.dispatch()['status'], 'complete')
        saved = derived_package.read(self.saved_path())
        self.assertNotIn('unused_report_payload', saved['configured'])
        self.assertLess(self.saved_path().stat().st_size, 1 << 20)

    def test_attempted_record_overflow_keeps_original_unattempted(self):
        self.engine.configured = {'bound': False}
        self.refused(self.dispatch())
        path = self.saved_path()
        saved = path.read_bytes()
        maximum = len(admission.canonical(json.loads(saved)))
        self.engine.configured = {}
        from cf_workflows import installed_workflow_state
        with patch.object(installed_workflow_state, 'MAX_RECORD_BYTES', maximum + 1), \
             patch.object(dk_pr_fix, 'stage_request', side_effect=AssertionError('attempt overflow stage')):
            self.refused(self.dispatch())
        self.assertEqual(path.read_bytes(), saved)
        self.assertFalse(derived_package.read(path)['attempted'])
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)
