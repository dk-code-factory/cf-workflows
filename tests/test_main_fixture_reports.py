"""Fast validation of synthetic full-main reports through actual helper acceptance."""
from pathlib import Path
from contextlib import contextmanager
import copy
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dk_pr_fix  # noqa: F401 (installed helper imports, as in the ported helper tests)
from prfix import app
from prfix.core import read_artifact
from prfix.prepare import prepare
import test_dk_pr_fix_continuation as continuation

from cf_workflows import admission
from tests.fixtures.main_workflow.reports import report
from tests.fixtures.main_workflow.github import GitHub, MERGE_REQUIREMENTS_QUERY
from tests import test_installed_main_engine as main_harness


class NativeReports(unittest.TestCase):
    setUp = continuation.Continuation.setUp
    ledger = continuation.Continuation.ledger
    handle = continuation.Continuation.handle
    plan_ref = continuation.Continuation.plan_ref

    def test_full_default_reports_finish_and_invalidate_only_on_real_findings(self):
        # Check the shipped declaration before the package gate starts either
        # hour-long root. Synthetic public frames alone can repeat a stale schema.
        declared = yaml.safe_load((main_harness.dk_pr_fix.INSTALL / 'workflows/main.yml').read_text())['on']['workflow_call']['outputs']
        paths = {'complete': 'complete', 'ready': 'ready', 'provisional': 'provisional.provisional',
                 'clean_review': 'clean_review', 'repository_drafting': 'repository_drafting'}
        self.assertEqual(declared, {name: {'value': '${{ jobs.completion.outputs.result.' + path + ' }}'}
                                    for name, path in paths.items()})
        projected = main_harness.declared_outputs({'complete': True, 'ready': True,
            'provisional': {'provisional': False}, 'clean_review': True})
        self.assertEqual(set(projected), set(declared))
        self.assertEqual(projected, {'complete': True, 'ready': True, 'provisional': False,
                                     'clean_review': True, 'repository_drafting': None})
        evidence = self.transport.evidence
        evidence['metadata'].update(mergeable=True, mergeable_state='clean')
        self.transport = GitHub({'pr': continuation.PR_URL, 'head': evidence['metadata']['head']['sha'],
                                 'evidence': evidence})
        request = {'pr': continuation.PR_URL, 'instructions': 'Inspect the full default fixture plan.',
                   'logical_run': 'full-default-report-contract', 'authorizations': {}}
        controls = {**{key: value for key, value in admission.DEFAULTS.items()
                      if key not in ('requirements', 'prohibitions')}, 'adapters': admission.BUNDLED_ADAPTERS,
                    'mode': 'fix', 'resources': []}
        prepared = prepare(self.root, request, controls, 'fixture-execution', self.transport, self.definitions)
        plan = read_artifact(self.root, prepared['plan'])
        ledger = self.ledger(plan)
        tasks = [task for task in plan['tasks'] if task['id'] != 'ci_repair']
        self.assertEqual(len(tasks), 11)
        address = next(task for task in tasks if task['skill'] == 'address-feedback')
        original_address = None
        for number, task in enumerate(tasks, 1):
            with self.subTest(skill=task['skill'], kind=task['kind']):
                claim = app.prepare_claim(self.root, self.transport, ledger, plan, {'task': task['id']})
                self.assertTrue(claim['invoke'])
                value = report(claim['task_input'], self.root)
                accepted = app.accept(self.root, self.transport, ledger, plan, {'claim': claim['claim'],
                    'agent': 'agent_' + format(number, '032x'), 'report': value, 'round': 0})
                self.assertTrue(accepted['complete'], accepted)
                if task == address:
                    original_address = app._current(ledger, app._snapshot(self.root, self.transport, plan), address)
                if task['id'] == 'finding_verification':
                    current = app._current(ledger, app._snapshot(self.root, self.transport, plan), address)
                    self.assertEqual(current['id'], original_address['id'])
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
        settled = self.handle('responses_settle', plan, {}, 'fixture-responses')
        self.assertTrue(settled['settled'], settled)
        self.handle('ci', plan, {}, 'fixture-ci')
        covered = self.handle('coverage', plan, {}, 'fixture-coverage')
        self.assertTrue(covered['complete'], covered)
        complete = self.handle('completion', plan, {}, 'fixture-completion')
        self.assertTrue(complete['complete'], complete)
        self.assertTrue(complete['ready'], complete)
        # A later actual finding must still invalidate the earlier fix and
        # verifier; only the empty verification above is semantically inert.
        later = {**next(task for task in tasks if task['kind'] == 'review'), 'id': 'later-review'}
        plan['tasks'].append(later)
        claim = app.prepare_claim(self.root, self.transport, ledger, plan, {'task': later['id']})
        value = report(claim['task_input'], self.root)
        value['findings'] = [{'id': 'later-defect', 'text': 'A later source defect.', 'sources': ['source']}]
        app.accept(self.root, self.transport, ledger, plan, {'claim': claim['claim'],
            'agent': 'agent_' + 'f' * 32, 'report': value, 'round': 0})
        snapshot = app._snapshot(self.root, self.transport, plan)
        for task in [address] + [task for task in tasks if task['id'] in ('finding_verification', 'finding_fix')]:
            self.assertIsNone(app._current(ledger, snapshot, task), task['id'])


class ControllerConfiguration(unittest.TestCase):
    workspace = main_harness.InstalledMainEngine.workspace

    def test_generated_workspace_retains_declared_controller_timeout(self):
        with tempfile.TemporaryDirectory(prefix='cf main controller config ') as directory:
            self.base = Path(directory)
            self.environment = {**os.environ, 'XDG_STATE_HOME': str(self.base / 'state')}
            workspace, _ = self.workspace('codex', self.base / 'installed')
            configured = yaml.safe_load((workspace / 'agents.yml').read_text())
            self.assertEqual(configured['controller']['run-timeout'], '2h')


class GitHubBoundary(unittest.TestCase):
    def test_linked_issue_identity_is_the_actual_fixture_repository(self):
        from prfix.decisions import ISSUE_QUERY
        head = 'b' * 40
        url = 'https://github.com/fixture/repository/pull/9'
        port = GitHub({'head': head, 'pr': url, 'evidence': {'metadata': {
            'head': {'sha': head}, 'base': {'repo': {'full_name': 'fixture/repository'}}, 'number': 9}}})
        value = port.request('POST', 'graphql', {'query': ISSUE_QUERY,
            'variables': {'owner': 'fixture', 'name': 'repository', 'number': 9}})
        repository = value['data']['repository']
        self.assertEqual(repository['nameWithOwner'], 'fixture/repository')
        self.assertEqual(repository['pullRequest']['url'], url)
        self.assertEqual(repository['pullRequest']['number'], 9)
        self.assertEqual(repository['pullRequest']['headRefOid'], head)
        for variables in ({'owner': 'owner', 'name': 'repo', 'number': 9},
                          {'owner': 'fixture', 'name': 'repository', 'number': 7}):
            with self.assertRaises(AssertionError):
                port.request('POST', 'graphql', {'query': ISSUE_QUERY, 'variables': variables})

    def test_unconfigured_queries_variables_and_effects_reject(self):
        port = GitHub({'head': 'a' * 40, 'pr': continuation.PR_URL, 'evidence': {'metadata': {
            'base': {'repo': {'full_name': 'owner/repo'}}, 'number': 7}}})
        for method, path, body in [('POST', 'graphql', {'query': 'mutation{mergePullRequest}', 'variables': {}}),
                                   ('POST', 'graphql', {'query': 'query{viewer{login}}', 'variables': {}}),
                                   ('POST', 'graphql', {'query': MERGE_REQUIREMENTS_QUERY, 'variables': {
                                       'owner': 'owner', 'name': 'repo', 'number': 8, 'cursor': None}}),
                                   ('PUT', 'repos/owner/repo/pulls/7/merge', {})]:
            with self.subTest(method=method, path=path, body=body), self.assertRaises(AssertionError):
                port.request(method, path, body)
        with self.assertRaisesRegex(AssertionError, 'unconfigured GitHub effect'):
            port.publish()


class RootObservation(unittest.TestCase):
    observe_root = main_harness.InstalledMainEngine.observe_root

    def setUp(self):
        self.binding = {'identity': {'name': 'cf-workflows', 'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml'},
            'scope': {'request_id': 'original', 'request_digest': 'a' * 64, 'workspace': '/workspace',
                'original_digest': 'b' * 64, 'host_digest': 'd' * 64}, 'configured_identity': 'e' * 64}
        self.original_binding = Mock(return_value=self.binding)

    def frame(self, *, running=False, status_running=False):
        scope = self.binding['scope']
        projection = {'version': 1, 'run_id': 'c' * 32, 'status': 'running' if running else 'succeeded',
            'package': self.binding['identity'], 'provenance': {'version': 1, 'request_id': scope['request_id'],
                'request_digest': scope['request_digest'], 'workspace_digest': main_harness.hashlib.sha256(b'/workspace').hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': 'dk-pr-fix', 'purpose': 'workflow'}}
        status = {'version': 1, 'workflow': projection, 'plan_identity': self.binding['configured_identity'],
                  'terminal': not running, 'succeeded': not running}
        result = {**copy.deepcopy(status), 'ready': not running}
        if status_running:
            status = copy.deepcopy(status); status['workflow']['status'] = 'running'
            status.update(terminal=False, succeeded=False)
        value = {'status': 'waiting' if running else 'complete', 'run_id': 'c' * 32,
            'target_execution': 'requested', 'engine_status': status, 'workflow_result': result}
        if not running:
            result['outputs'] = {'complete': True, 'ready': True, 'provisional': False, 'clean_review': True}
            value.update(result['outputs'])
            result['outputs']['repository_drafting'] = None
        return value

    def test_first_dispatch_may_already_be_complete_without_another_poll(self):
        value = self.frame()
        self.dispatch = Mock(return_value=value)
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=10), \
             patch('tests.test_installed_main_engine.time.sleep') as sleep:
            self.assertEqual(self.observe_root(Path('/install'), Path('/workspace'), 'original', 20), value)
        self.dispatch.assert_called_once_with(Path('/install'), Path('/workspace'), 'original', deadline=20)
        sleep.assert_not_called()

    def test_first_terminal_observation_after_deadline_still_fails(self):
        self.dispatch = Mock(return_value=self.frame())
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=21):
            with self.assertRaisesRegex(AssertionError, '3600 seconds'):
                self.observe_root(Path('/install'), Path('/workspace'), 'original', 20)

    def test_status_result_transition_keeps_original_root_without_restarting_deadline(self):
        complete = self.frame()
        self.dispatch = Mock(side_effect=[self.frame(running=True), self.frame(status_running=True), complete])
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=10), \
             patch('tests.test_installed_main_engine.time.sleep') as sleep:
            self.assertEqual(self.observe_root(Path('/install'), Path('/workspace'), 'original', 20), complete)
        self.assertEqual(self.dispatch.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertTrue(all(c.kwargs['deadline'] == 20 for c in self.dispatch.call_args_list))

    def test_foreign_root_plan_package_and_provenance_refuse(self):
        for field in ('run', 'plan', 'package', 'provenance'):
            value = self.frame(); item = value['workflow_result']
            if field == 'run': item['workflow']['run_id'] = 'f' * 32
            if field == 'plan': item['plan_identity'] = 'f' * 64
            if field == 'package': item['workflow']['package'] = {'skill': 'foreign'}
            if field == 'provenance': item['workflow']['provenance']['request_digest'] = 'f' * 64
            with self.subTest(field=field), self.assertRaises(AssertionError):
                main_harness.observe_value(self, value, self.binding, 'c' * 32)

    def test_unreadable_failed_unready_or_malformed_outputs_do_not_qualify(self):
        for fault in ('unreadable', 'failed', 'app-unready', 'missing', 'extra', 'nonbool',
                      'drafting-proof', 'drafting-leak', 'missing-drafting'):
            value = self.frame(); result = value['workflow_result']
            if fault == 'unreadable': result['ready'] = False; result.pop('outputs'); value['status'] = 'blocked'
            if fault == 'failed': result.update(succeeded=False); result['workflow']['status'] = 'failed'
            if fault == 'app-unready': result['outputs']['ready'] = value['ready'] = False
            if fault == 'missing': result['outputs'].pop('clean_review')
            if fault == 'extra': result['outputs']['invented'] = True
            if fault == 'nonbool': result['outputs']['ready'] = 1
            if fault == 'drafting-proof': result['outputs']['repository_drafting'] = {'proof': 'foreign'}
            if fault == 'drafting-leak': value['repository_drafting'] = None
            if fault == 'missing-drafting': result['outputs'].pop('repository_drafting')
            with self.subTest(fault=fault), self.assertRaises(AssertionError):
                main_harness.observe_value(self, value, self.binding, 'c' * 32)


class FixtureBindings(unittest.TestCase):
    def test_report_does_not_require_claim_or_invocation_routing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); (root / 'AGENTS.md').write_text('real evidence')
            assignment = {'claim': 'claim', 'invocation': 1,
                'task': {'kind': 'scope', 'checklist': [{'id': 'scope'}]}}
            expected = report(assignment, root)
            del assignment['claim'], assignment['invocation']
            self.assertEqual(report(assignment, root), expected)

    def test_complete_default_plan_keeps_legacy_and_rejects_strict_full_stages(self):
        from prfix import initial_candidate
        from prfix import prepare as preparation
        controls = {**{key: copy.deepcopy(value) for key, value in admission.DEFAULTS.items()
                       if key not in ('requirements', 'prohibitions')},
                    'adapters': admission.BUNDLED_ADAPTERS, 'mode': 'fix', 'resources': []}
        request = {'pr': continuation.PR_URL, 'instructions': 'Inspect the complete default plan.',
                   'logical_run': 'default-parser-contract', 'authorizations': {}}
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(preparation, '_validate_commit_identity'), \
             patch('prfix.capture.capture', return_value={'fixture': 'no Git process'}) as capture, \
             patch.object(main_harness.subprocess, 'Popen') as spawn:
            root = Path(directory) / 'target'; root.mkdir()
            state = Path(directory) / 'state'; state.mkdir()
            from prfix.core import state_directory
            # Only checkout/capture I/O is stubbed: task/stage/default/definition
            # parsing and real retained artifact production all run unchanged.
            with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(state)}):
                state_directory(root, create=True)
                prepared = prepare(root, request, controls, 'fixture-execution', provider=Mock())
                plan = read_artifact(root, prepared['plan'])
            self.assertEqual(initial_candidate.validate_plan(plan), 'legacy')
            self.assertEqual(len(plan['tasks']), 12)
            self.assertEqual(len([task for task in plan['tasks'] if task['id'] != 'ci_repair']), 11)
            self.assertIn('publication', {stage['kind'] for stage in plan['stages']})
            self.assertIn('ci', {stage['kind'] for stage in plan['stages']})
            self.assertEqual(set(plan['definitions']), {'leaf', 'reviewer', 'verifier', 'fixer', 'audience'})
            self.assertEqual(controls['tasks'], admission.DEFAULTS['tasks'])
            self.assertEqual(controls['finalizers'], admission.DEFAULTS['finalizers'])
            capture.reset_mock()
            with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(state)}), \
                 self.assertRaisesRegex(ValueError, 'only ordinary'):
                prepare(root, request,
                        {**controls, 'assignment_contract': initial_candidate.CONTRACT}, 'fixture-execution')
            capture.assert_not_called()
            spawn.assert_not_called()

    def test_qualify_refuses_independent_completion_artifact_disagreement(self):
        # Synthetic retained records exercise qualify itself without helper,
        # provider or controller execution; they are not runtime evidence.
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory); state = base / 'state'; workspace = base / 'workspace'
            artifacts = state / 'artifacts'; artifacts.mkdir(parents=True)
            runs = state / 'runs'; runs.mkdir()
            native_path = workspace / '.git/cf-fixture'; native_path.mkdir(parents=True)
            plan = {'execution_fingerprint': 'fixture-execution', 'stages': [],
                    'tasks': [{'id': 'finding_verification' if n == 1 else 'task_' + str(n),
                               'kind': 'review' if n == 0 else 'scope'} for n in range(11)]}
            (artifacts / 'plan.json').write_text(json.dumps(plan))
            calls = []
            for operation, count in main_harness.EXPECTED_HELPERS.items():
                for _ in range(count):
                    payload = {'controls': {key: admission.DEFAULTS[key]
                               for key in ('tasks', 'finalizers', 'reviewers', 'limits')}} if operation == 'prepare' else {}
                    calls.append({'phase': 'execute', 'operation': 'invoke',
                        'input': {'operation': operation, 'payload': payload},
                        'context': {'operation_key': str(len(calls)), 'execution_fingerprint': 'fixture-execution'}})
            log = base / 'helpers.jsonl'; log.write_text('\n'.join(json.dumps(call) for call in calls))
            spec = base / 'spec.json'; spec.write_text(json.dumps({'state': str(state), 'log': str(log)}))
            frames = []
            for n, task in enumerate(plan['tasks']):
                methods = [('initialize', {}), ('initialized', {}), ('thread/start', {'approvalPolicy': 'never'}),
                           ('turn/start', {'input': [{'text': 'Prompt\n\nTask input (JSON):\n' +
                              json.dumps({'task': task, 'findings': []})}]})]
                for name in ('repo-skill', 'user-skill'):
                    methods.extend([('skills/list', {}), ('skills/config/write',
                        {'path': str(workspace / name / 'SKILL.md'), 'enabled': False})])
                frames.extend({'pid': n, 'method': method, 'params': params} for method, params in methods)
            (native_path / 'native.jsonl').write_text('\n'.join(json.dumps(frame) for frame in frames))
            ledger = runs / ('a' * 64 + '.sqlite')
            with sqlite3.connect(ledger) as db:
                db.executescript('CREATE TABLE claims(task,state,agent); CREATE TABLE report_rejections(x);'
                    'CREATE TABLE publication_effects(x); CREATE TABLE operations(kind,state,result);')
                db.executemany('INSERT INTO claims VALUES (?,?,?)',
                    [(task['id'], 'complete', 'agent_' + format(n, '032x')) for n, task in enumerate(plan['tasks'])])
            complete = {'complete': True, 'ready': True, 'provisional': {'provisional': False}, 'clean_review': True}
            def retain_completion():
                artifact = {'result': {'output': complete}}
                name = main_harness.hashlib.sha256(admission.canonical(artifact)).hexdigest() + '.json'
                (artifacts / name).write_text(json.dumps(artifact))
                with sqlite3.connect(ledger) as db:
                    db.execute('DELETE FROM operations')
                    db.execute('INSERT INTO operations VALUES (?,?,?)', ('completion', 'complete', 'artifacts/' + name))
            retain_completion()
            outputs = {'complete': True, 'ready': True, 'provisional': False, 'clean_review': True}
            public = {**outputs, 'workflow_result': {'outputs': {**outputs, 'repository_drafting': None}}}
            self.base = base
            qualify = main_harness.InstalledMainEngine.qualify
            qualify(self, 'codex', workspace, spec, 'c' * 32, public)
            # Both sources remain individually well formed and complete. Only
            # the independently retained application's provisional result differs.
            complete['provisional']['provisional'] = True; retain_completion()
            with self.assertRaises(AssertionError): qualify(self, 'codex', workspace, spec, 'c' * 32, public)
            complete['provisional']['provisional'] = False; retain_completion()
            public['provisional'] = True
            with self.assertRaises(AssertionError): qualify(self, 'codex', workspace, spec, 'c' * 32, public)

    def test_short_socket_cache_does_not_inherit_long_TMPDIR(self):
        # Exercise setup's real short-root allocation without running a CLI/controller.
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {'TMPDIR': str(Path(directory) / ('long' * 35))}):
            short = main_harness.short_root()
            self.addCleanup(short.cleanup)
            path = Path(short.name) / ('cache/agent-workflow/sockets/' + 'a' * 24 + '.sock')
            self.assertLess(len(str(path).encode()), 100)

    def test_missing_pidfd_capability_refuses_before_any_fixture_spawn(self):
        with patch.object(main_harness.os, 'pidfd_open', None, create=True), \
             patch.object(main_harness.subprocess, 'Popen') as spawn:
            fixture = main_harness.InstalledMainEngine('test_codex_full_default_main_original_root')
            with self.assertRaisesRegex(RuntimeError, 'before spawning'): fixture.setUp()
            # No base is supplied: removing spawn's capability precondition
            # would proceed into setup instead of producing this exact refusal.
            cleanup = MainCleanup('test_same_receipt_with_foreign_socket_peer_is_protected')
            with self.assertRaisesRegex(RuntimeError, 'before spawning'): cleanup.spawn('not-started')
            spawn.assert_not_called()


class ControllerBuild(unittest.TestCase):
    def refuse_setup(self, cli, binary, pin, message):
        environment = {'CF_PLAN_ENGINE': str(cli), 'CF_MAIN_CONTROLLER': str(binary),
                       'CF_MAIN_CONTROLLER_RECEIPT_SHA256': pin}
        fixture = main_harness.InstalledMainEngine('test_codex_full_default_main_original_root')
        with patch.dict(os.environ, environment), \
             patch.object(main_harness.os, 'pidfd_open', Mock(side_effect=AssertionError('unexpected pidfd open')), create=True), \
             patch.object(main_harness.signal, 'pidfd_send_signal', Mock(side_effect=AssertionError('unexpected signal')), create=True), \
             patch.object(main_harness.subprocess, 'run') as command, \
             patch.object(main_harness.subprocess, 'Popen') as spawn:
            try:
                with self.assertRaisesRegex(AssertionError, message): fixture.setUp()
            finally:
                fixture.doCleanups()
            command.assert_not_called(); spawn.assert_not_called()

    def controller_files(self, root):
        cli = root / 'cli'; cli.write_bytes(b'cli')
        binary = root / 'controller'; binary.write_bytes(b'controller')
        receipt = {**main_harness.controller_identity(cli, binary),
            'compiler': {'settings': {'GOVERSION': 'go-fixture', 'GOTOOLDIR': '/trusted/tools'},
                         'tools': dict.fromkeys(('go', 'compile', 'link'), 'a' * 64)},
            'flags': '-fixture-flags', 'environment_sha256': 'b' * 64}
        binary.with_suffix('.json').write_text(json.dumps(receipt))
        return cli, binary, receipt

    def test_changed_either_Go_source_reaches_actual_setup_receipt_refusal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); fixtures = root / 'fixture'; fixtures.mkdir()
            for name in ('controller.go', 'controller_test.go'):
                (fixtures / name).write_bytes((main_harness.FIXTURES / name).read_bytes())
            with patch.object(main_harness, 'FIXTURES', fixtures):
                cli, binary, _ = self.controller_files(root)
                pin = main_harness.hashlib.sha256(binary.with_suffix('.json').read_bytes()).hexdigest()
                for name in ('controller.go', 'controller_test.go'):
                    path = fixtures / name; original = path.read_bytes()
                    with self.subTest(source=name):
                        path.write_bytes(original + b'\n// changed fixture source\n')
                        self.refuse_setup(cli, binary, pin, '!=')
                        path.write_bytes(original)

    def test_full_trusted_receipt_pin_refuses_provenance_and_raw_byte_changes_before_spawn(self):
        with tempfile.TemporaryDirectory() as directory:
            cli, binary, receipt = self.controller_files(Path(directory))
            path = binary.with_suffix('.json'); original = path.read_bytes()
            pin = main_harness.hashlib.sha256(original).hexdigest()
            for field in ('settings', 'tools', 'flags', 'environment_sha256', 'binary_sha256', 'raw-whitespace'):
                value = copy.deepcopy(receipt)
                if field == 'settings': value['compiler']['settings']['GOVERSION'] = 'go-other'
                elif field == 'tools': value['compiler']['tools']['compile'] = 'c' * 64
                elif field == 'raw-whitespace': pass
                else: value[field] = 'c' * 64
                with self.subTest(field=field):
                    path.write_bytes(json.dumps(value).encode() + (b'\n' if field == 'raw-whitespace' else b''))
                    self.refuse_setup(cli, binary, pin, 'differs from trusted build receipt')
            path.write_bytes(original)
            for value in ('', 'not-a-hash', pin.upper(), 'd' * 64):
                with self.subTest(pin=value):
                    self.refuse_setup(cli, binary, value,
                        'differs from trusted build receipt' if value == 'd' * 64 else 'independently supplied')

    def test_missing_or_wrong_fresh_archive_refuses_before_Go(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            with patch.object(main_harness.build_check, 'source_fingerprint', side_effect=ValueError('missing fresh archive')), \
                 patch.object(main_harness.subprocess, 'run') as run:
                with self.assertRaisesRegex(ValueError, 'missing fresh'): main_harness.build_controller(Path('/engine'), work, cli='/unused')
                run.assert_not_called()
            with patch.object(main_harness.build_check, 'source_fingerprint', return_value='wrong'), \
                 patch.object(main_harness.subprocess, 'run') as run:
                with self.assertRaisesRegex(ValueError, 'fingerprint'): main_harness.build_controller(Path('/engine'), work, cli='/unused')
                run.assert_not_called()

    def test_failed_compilation_removes_only_owned_overlay_and_rechecks_source(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory); (work / 'agent-workflow source/cmd').mkdir(parents=True)
            protected = work / 'agent-workflow source/cmd/other'; protected.mkdir(); (protected / 'source').write_text('protected')
            import subprocess
            with patch.object(main_harness.build_check, 'source_fingerprint', return_value=main_harness.SOURCE_FINGERPRINT) as fingerprint, \
                 patch.object(main_harness, 'compiler_identity', return_value={}), \
                 patch.object(main_harness.shutil, 'which', return_value=sys.executable), \
                 patch.object(main_harness.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, b'', b'compiler failure')):
                with self.assertRaisesRegex(ValueError, 'compiler failure'): main_harness.build_controller(Path('/engine'), work, cli='/unused')
            self.assertEqual(fingerprint.call_count, 2)
            self.assertFalse((work / 'agent-workflow source/cmd/cf-main-fixture').exists())
            self.assertEqual((protected / 'source').read_text(), 'protected')

    def test_controller_identity_binds_both_overlay_sources_cli_and_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            cli = Path(directory) / 'cli'; cli.write_bytes(b'cli')
            binary = Path(directory) / 'controller'; binary.write_bytes(b'controller')
            before = main_harness.controller_identity(cli, binary)
            self.assertEqual(set(before['fixture_sources']), {'controller.go', 'controller_test.go'})
            cli.write_bytes(b'other cli'); self.assertNotEqual(main_harness.controller_identity(cli, binary), before)
            cli.write_bytes(b'cli'); binary.write_bytes(b'other controller')
            self.assertNotEqual(main_harness.controller_identity(cli, binary), before)


class MainCleanup(unittest.TestCase):
    """Real isolated processes exercise failures without running a workflow."""

    def setUp(self):
        self.temporary = main_harness.short_root()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.base.chmod(0o700)

    @contextmanager
    def retained_proc_observation(self, process, observed, victim):
        """Retain finite facts before unittest's backstop, preserving the failure."""
        primary = None
        try:
            current = main_harness.process_identity(process.pid)
            ownership = 'absent' if current is None else 'exact' if current == process.cf_owner else 'changed'
        except OSError:
            ownership = 'unavailable'
        try:
            yield
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                self.retain_proc_observation(process, observed, victim, ownership, primary)
            except BaseException as diagnostic_error:
                if primary is None:
                    raise
                primary.add_note('bounded proc cleanup diagnostic failed: ' + type(diagnostic_error).__name__)

    def retain_proc_observation(self, process, observed, victim, ownership, primary):
        from scripts import unit_ci_shards as unit
        destination = os.environ.get('CF_PR212_DIAGNOSTIC_ROOT')
        if destination is None:
            return
        # The original stopped-witness fixture exclusively creates its own
        # directory. This fixed sibling preserves that ownership contract.
        destination = Path(destination).parent / 'unit-main-proc-diagnostic'
        destination.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (destination.is_symlink() or any(parent.is_symlink() for parent in destination.parents) or
                destination.stat().st_uid != os.getuid() or destination.stat().st_mode & 0o777 != 0o700):
            raise ValueError('owned proc diagnostic directory required')
        record = {'format': unit.PROC_FORMAT, 'selector': unit.PROC_TEST,
            'run_id': os.environ.get('CF_TEST_PIECE_RUN_ID', ''),
            'source_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'ownership_before': ownership, 'procfd_observed': bool(observed),
            'victim_reaped': victim.returncode is not None,
            'stop_outcome': 'passed' if primary is None else 'failed' if isinstance(primary, AssertionError) else 'error',
            'receipt_status': 'missing', 'error_categories': [], 'stages': [],
            'survivors': 'unknown', 'owner_receipt_match': False}
        receipt = self.base / ('cleanup ' + str(process.pid) + '.json')
        if receipt.exists():
            try:
                data = receipt.read_bytes()
                if len(data) > 16384:
                    raise ValueError('bounded cleanup receipt required')
                last = json.loads(data)[-1]
                record.update(receipt_status='present', owner_receipt_match=last['owner'] == list(process.cf_owner),
                    survivors='none' if last['survivors'] == [] else 'present' if isinstance(last['survivors'], list) else 'unknown')
                categories = {'controller PID identity changed; refusing signals': 'identity',
                    'process identity changed; refusing signal': 'identity',
                    'controller address identity changed; refusing stop request': 'address_identity',
                    'controller socket peer identity changed; refusing stop request': 'peer_identity',
                    'controller stop request failed': 'stop_response',
                    'controller graceful shutdown exceeded bound': 'graceful_bound',
                    'owned controller or descendants survived bounded cleanup': 'survivors',
                    'controller address remains after bounded cleanup': 'stale_address',
                    'controller socket remains after bounded cleanup': 'stale_socket'}
                for error in last['errors']:
                    match = re.match(r'^\[Errno (2|3|13|32|104)\](?: |$)', error) if isinstance(error, str) else None
                    record['error_categories'].append(categories.get(error, 'errno_' + match[1] if match else 'other'))
                for stage in last['stages']:
                    if 'stop_response' in stage:
                        record['stages'].append('shutdown_ok' if stage['stop_response'].startswith('HTTP/1.0 200 ') else 'shutdown_failed')
                    if stage.get('signal') in (main_harness.signal.SIGTERM, main_harness.signal.SIGKILL):
                        record['stages'].append('term' if stage['signal'] == main_harness.signal.SIGTERM else 'kill')
                record['error_categories'] = sorted(set(record['error_categories']))
                record['stages'] = list(dict.fromkeys(record['stages']))
            except (OSError, ValueError, TypeError, KeyError, IndexError):
                record.update(receipt_status='invalid', error_categories=[], stages=[],
                    survivors='unknown', owner_receipt_match=False)
        unit.proc_diagnostic(record, record['run_id'], record['source_sha256'])
        unit.write(destination / unit.PROC_FILE, record)

    def spawn(self, name, *, hang=False, child=False, early_exit=False, shutdown_exit_delay=0):
        main_harness.require_pidfd()
        import subprocess
        import time
        workspace = self.base / name
        state = workspace / '.agent-workflow'
        state.mkdir(parents=True)
        script = r'''
import os, pathlib, signal, socket, subprocess, sys, time
state = pathlib.Path(sys.argv[1])
child = sys.argv[3] == 'True'
if sys.argv[2] == 'True':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if child:
    descendant = subprocess.Popen([sys.executable, '-c', 'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(120)'], process_group=0)
if sys.argv[4] == 'True':
    (state / 'descendant.pid').write_text(str(descendant.pid))
    sys.stderr.write('controlled owner startup failure\n')
    sys.stderr.flush()
    raise SystemExit(23)
sock = socket.socket(socket.AF_UNIX)
sock.bind(str(state / 'socket'))
sock.listen()
publication = state / 'controller.address.pending'
publication.write_text(str(state / 'socket'))
publication.replace(state / 'controller.address')
while True:
    connection, _ = sock.accept()
    if connection.recv(4096):
        break
    connection.close()
(state / 'requests').write_text('shutdown')
connection.sendall(b'HTTP/1.0 200 OK\r\nContent-Length: 18\r\n\r\n{"stopping":true}\n')
connection.close()
if sys.argv[2] == 'True':
    time.sleep(120)
else:
    if float(sys.argv[5]):
        time.sleep(float(sys.argv[5]))
    (state / 'controller.address').unlink()
    (state / 'socket').unlink()
sock.close()
'''
        process = subprocess.Popen([sys.executable, '-c', script, str(state), str(hang), str(child), str(early_exit), str(shutdown_exit_delay)],
            start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        owner = main_harness.process_identity(process.pid)
        process.cf_owner = owner
        process.cf_address = None
        process.cf_socket = state / 'socket'
        def release():
            # Test backstop uses the unmodified birth receipt, even when the
            # test deliberately corrupts its cleanup argument.
            for identity in main_harness.session_processes(owner):
                main_harness.signal_owned(identity, main_harness.signal.SIGKILL)
            process.wait(timeout=2)
            process.stderr.close()
        self.addCleanup(release)
        deadline = time.monotonic() + 2
        while not (state / 'controller.address').exists():
            # A descendant can retain this pipe after the owner exits. Never
            # wait for EOF while reporting the primary startup failure.
            code = process.poll()
            self.assertIsNone(code, 'fixture owner exited before publishing controller address; returncode=' + str(code))
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.005)
        process.cf_address = main_harness.address_identity(state / 'controller.address')
        return workspace, process

    def stop(self, workspace, process, *, shutdown_timeout=.05):
        main_harness.InstalledMainEngine.stop_controller(self, workspace, process,
            shutdown_timeout=shutdown_timeout, fallback_timeout=.05)

    def test_long_inherited_TMPDIR_keeps_actual_socket_short_and_private(self):
        import select
        import stat
        long_parent = self.base / ('inherited-' + 'x' * 160)
        long_parent.mkdir()
        fixture = MainCleanup('test_normal_stop_reaps_owner_without_cleanup_error')
        self.addCleanup(fixture.doCleanups)
        with patch.dict(os.environ, {'TMPDIR': str(long_parent)}), patch.object(tempfile, 'tempdir', None):
            fixture.setUp()
            self.assertEqual(fixture.base.parent, Path('/tmp'))
            self.assertEqual(stat.S_IMODE(fixture.base.stat().st_mode), 0o700)
            self.assertNotEqual(fixture.base, self.base)
            workspace, process = fixture.spawn('foreign-peer')
        address = workspace / '.agent-workflow/socket'
        self.assertLessEqual(len(os.fsencode(address)), 107)
        self.assertTrue(address.exists())
        descriptor = os.pidfd_open(process.pid)
        try:
            self.assertEqual(main_harness.process_identity(process.pid), process.cf_owner)
            fixture.stop(workspace, process)
            self.assertEqual(select.select([descriptor], [], [], 1)[0], [descriptor])
            self.assertTrue(fixture.doCleanups())
            self.assertFalse(fixture.base.exists())
        finally:
            os.close(descriptor)

    def test_early_owner_exit_with_inherited_stderr_is_bounded_and_cleans_owned_descendant(self):
        import select
        import time
        fixture = MainCleanup('test_normal_stop_reaps_owner_without_cleanup_error')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        created = []
        original = main_harness.subprocess.Popen
        def retain(*args, **kwargs):
            process = original(*args, **kwargs)
            created.append(process)
            return process
        started = time.monotonic()
        with patch.object(main_harness.subprocess, 'Popen', side_effect=retain), \
             self.assertRaisesRegex(AssertionError, 'fixture owner exited.*returncode=23'):
            fixture.spawn('early', child=True, early_exit=True)
        self.assertLess(time.monotonic() - started, 2)
        [process] = created
        descendant = int((fixture.base / 'early/.agent-workflow/descendant.pid').read_text())
        [identity] = [item for item in main_harness.session_processes(process.cf_owner) if item[0] == descendant]
        descriptor = os.pidfd_open(descendant)
        try:
            self.assertEqual(main_harness.process_identity(descendant), identity)
            self.assertEqual(select.select([descriptor], [], [], 0)[0], [])
            os.set_blocking(process.stderr.fileno(), False)
            self.assertIn(b'controlled owner startup failure', os.read(process.stderr.fileno(), 4096))
            # The exited owner's pipe still has a live writer; an ordinary
            # stderr.read() here would block until the descendant exits.
            with self.assertRaises(BlockingIOError):
                os.read(process.stderr.fileno(), 4096)
            self.assertTrue(fixture.doCleanups())
            self.assertEqual(select.select([descriptor], [], [], 1)[0], [descriptor])
            self.assertEqual(main_harness.session_processes(process.cf_owner), [])
            self.assertEqual(process.returncode, 23)
            self.assertFalse(fixture.base.exists())
        finally:
            os.close(descriptor)

    def test_normal_stop_reaps_owner_without_cleanup_error(self):
        workspace, process = self.spawn('normal', shutdown_exit_delay=.1)
        state = workspace / '.agent-workflow'
        self.assertEqual(main_harness.process_identity(process.pid), process.cf_owner)
        self.assertTrue((state / 'controller.address').exists())
        self.assertTrue((state / 'socket').exists())
        # Normal exit has scheduling headroom; deliberate hangs retain 50ms.
        self.stop(workspace, process, shutdown_timeout=1)
        self.assertIsNotNone(process.poll())
        self.assertEqual(main_harness.session_processes(process.cf_owner), [])
        self.assertEqual((state / 'requests').read_text(), 'shutdown')
        self.assertFalse((state / 'controller.address').exists())
        self.assertFalse((state / 'socket').exists())

    def test_unrelated_process_exits_after_proc_stat_open_without_aborting_normal_stop(self):
        import subprocess
        workspace, process = self.spawn('normal-proc-exit', shutdown_exit_delay=.1)
        victim = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], start_new_session=True)
        self.addCleanup(lambda: victim.poll() is not None or (victim.kill(), victim.wait(timeout=1)))
        target = Path('/proc') / str(victim.pid) / 'stat'
        original, observed = Path.open, []
        def opened(path, *args, **kwargs):
            stream = original(path, *args, **kwargs)
            if path == target and not observed:
                observed.append(str(path))
                # A real proc fd outlives the task; its next read raises ESRCH,
                # rather than the ENOENT already handled by the original fixture.
                victim.terminate(); victim.wait(timeout=1)
            return stream
        with self.retained_proc_observation(process, observed, victim):
            with patch.object(Path, 'open', opened):
                self.stop(workspace, process, shutdown_timeout=1)
            self.assertEqual(observed, [str(target)])
            self.assertEqual((workspace / '.agent-workflow/requests').read_text(), 'shutdown')
            self.assertFalse((workspace / '.agent-workflow/controller.address').exists())
            self.assertFalse((workspace / '.agent-workflow/socket').exists())
            self.assertEqual(main_harness.session_processes(process.cf_owner), [])
            diagnostics = json.loads((self.base / ('cleanup ' + str(process.pid) + '.json')).read_bytes())
            self.assertEqual(diagnostics[-1]['errors'], [])

    def test_owned_session_member_exits_after_second_proc_stat_open(self):
        import subprocess
        victim = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
        self.addCleanup(lambda: victim.poll() is not None or (victim.kill(), victim.wait(timeout=1)))
        owner = main_harness.process_identity(os.getpid())
        self.assertEqual(main_harness.process_identity(victim.pid)[2:], owner[2:])
        target = Path('/proc') / str(victim.pid) / 'stat'
        original, observed = Path.open, []
        def opened(path, *args, **kwargs):
            stream = original(path, *args, **kwargs)
            if path == target:
                observed.append(str(path))
                if len(observed) == 2:
                    # Freeze the second stat read after identity matched. No
                    # signal is sent to any process by session_processes itself.
                    victim.terminate(); victim.wait(timeout=1)
            return stream
        with patch.object(Path, 'open', opened):
            members = main_harness.session_processes(owner)
        self.assertEqual(observed, [str(target), str(target)])
        self.assertIn(owner, members)
        self.assertFalse(any(member[0] == victim.pid for member in members))

    def test_proc_identity_permission_failure_still_surfaces(self):
        target = Path('/proc') / str(os.getpid()) / 'stat'
        original = Path.open
        def denied(path, *args, **kwargs):
            if path == target:
                raise PermissionError(13, 'controlled permission failure')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', denied), self.assertRaises(PermissionError):
            main_harness.process_identity(os.getpid())

    def test_graceful_timeout_kills_owned_descendant_and_retains_stale_address(self):
        workspace, process = self.spawn('blocked', hang=True, child=True)
        protected_workspace, protected = self.spawn('protected')
        descendants = [identity for identity in main_harness.session_processes(process.cf_owner)
                       if identity[0] != process.pid]
        self.assertTrue(descendants)
        self.assertTrue(all(os.getpgid(identity[0]) != process.pid for identity in descendants))
        with self.assertRaisesRegex(AssertionError, 'graceful shutdown exceeded bound.*address remains'):
            self.stop(workspace, process)
        self.assertEqual(main_harness.session_processes(process.cf_owner), [])
        self.assertTrue((workspace / '.agent-workflow/controller.address').exists())
        self.assertIsNone(protected.poll())
        self.assertFalse((protected_workspace / '.agent-workflow/requests').exists())

    def test_failed_fallback_is_explicit_and_bounded(self):
        import time
        workspace, process = self.spawn('survivor', hang=True)
        started = time.monotonic()
        with patch.object(main_harness, 'signal_owned'):
            with self.assertRaisesRegex(AssertionError, 'survived bounded cleanup'):
                self.stop(workspace, process)
        self.assertLess(time.monotonic() - started, 1)
        self.assertIsNone(process.poll())

    def test_changed_receipt_does_not_send_shutdown_to_replacement(self):
        workspace, process = self.spawn('old')
        replacement_workspace, replacement = self.spawn('replacement')
        address = workspace / '.agent-workflow/controller.address'
        address.write_text((replacement_workspace / '.agent-workflow/controller.address').read_text())
        with self.assertRaisesRegex(AssertionError, 'address identity changed'):
            self.stop(workspace, process)
        self.assertIsNone(replacement.poll())
        self.assertFalse((replacement_workspace / '.agent-workflow/requests').exists())
        self.assertTrue(address.exists())

    def test_same_receipt_with_foreign_socket_peer_is_protected(self):
        workspace, process = self.spawn('socket-owner')
        replacement_workspace, replacement = self.spawn('foreign-peer')
        address = workspace / '.agent-workflow/controller.address'
        address.write_text((replacement_workspace / '.agent-workflow/controller.address').read_text())
        process.cf_address = main_harness.address_identity(address)
        with self.assertRaisesRegex(AssertionError, 'socket peer identity changed'):
            self.stop(workspace, process)
        self.assertIsNone(replacement.poll())
        # accept may have returned, but no shutdown request crossed the peer check.
        request = replacement_workspace / '.agent-workflow/requests'
        self.assertFalse(request.exists() and request.read_text() == 'shutdown')

    def test_delayed_address_publication_still_reaches_real_foreign_peer_refusal(self):
        import subprocess
        import time
        original_popen, original_spawn = subprocess.Popen, self.spawn
        delayed, returned = [], []
        publication = "publication.write_text(str(state / 'socket'))"
        def launch(argv, *args, **kwargs):
            if isinstance(argv, list) and len(argv) > 3 and argv[1] == '-c' and str(argv[3]).endswith('/foreign-peer/.agent-workflow'):
                argv = list(argv)
                self.assertEqual(argv[2].count(publication), 1)
                # Delay only after the real owned temporary file is complete.
                # The published locator must remain absent during this window.
                argv[2] = argv[2].replace(publication, publication + "\n" +
                    "import json\n" +
                    "(state / 'publication-started.json').write_text(json.dumps({'started_ns': time.monotonic_ns(), " +
                    "'published': (state / 'controller.address').exists(), 'pending': publication.read_text()}))\n" +
                    "time.sleep(.030)")
                delayed.append(Path(argv[3]))
            return original_popen(argv, *args, **kwargs)
        def spawn(name, **kwargs):
            workspace, process = original_spawn(name, **kwargs)
            if name == 'foreign-peer':
                returned.append((time.monotonic_ns(), workspace, process))
            return workspace, process
        with patch('subprocess.Popen', side_effect=launch), patch.object(self, 'spawn', spawn):
            # Keep the actual peer credentials, refusal and no-shutdown checks.
            self.test_same_receipt_with_foreign_socket_peer_is_protected()
        self.assertEqual(len(delayed), 1); self.assertEqual(len(returned), 1)
        returned_ns, workspace, process = returned[0]
        state = workspace / '.agent-workflow'
        observed = json.loads((state / 'publication-started.json').read_bytes())
        self.assertFalse(observed['published'])
        self.assertEqual(observed['pending'], str(state / 'socket'))
        self.assertGreaterEqual(returned_ns - observed['started_ns'], 30_000_000)
        self.assertEqual((state / 'controller.address').read_text(), str(state / 'socket'))
        self.assertFalse((state / 'controller.address.pending').exists())
        self.assertIsNone(process.poll())

    def test_birth_mismatch_refuses_all_signals_and_preserves_primary_failure(self):
        workspace, process = self.spawn('birth')
        process.cf_owner = (process.cf_owner[0], process.cf_owner[1] - 1, *process.cf_owner[2:])
        failed = unittest.FunctionTestCase(lambda: self.fail('original 3600 observation failure'))
        failed.addCleanup(self.stop, workspace, process)
        outcome = unittest.TestResult()
        failed.run(outcome)
        self.assertEqual(len(outcome.failures), 2)
        self.assertIn('original 3600 observation failure', outcome.failures[0][1])
        self.assertIn('PID identity changed', outcome.failures[1][1])
        self.assertIsNone(process.poll())
        self.assertFalse((workspace / '.agent-workflow/requests').exists())
