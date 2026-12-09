"""Full-main fixture policies over literal reports, frames and reader/result ports."""
import copy
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import stat
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import dk_pr_fix  # noqa: F401: fixed original helper import bootstrap
from prfix import initial_candidate
from cf_workflows import admission
from tests.fixtures.main_workflow.reports import report
from tests.fixtures.main_workflow.github import GitHub, MERGE_REQUIREMENTS_QUERY
from tests import test_installed_main_engine_runtime as main_harness

PR_URL = 'https://github.com/owner/repo/pull/7'


class MemoryRules(unittest.TestCase):
    def setUp(self):
        for owner, name in ((Path, 'read_text'), (Path, 'read_bytes'),
                            (subprocess, 'Popen'), (sqlite3, 'connect')):
            self.enterContext(patch.object(owner, name, new=lambda *args, **kwargs: self.fail('unexpected I/O')))


class GitHubBoundary(MemoryRules):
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
        port = GitHub({'head': 'a' * 40, 'pr': PR_URL, 'evidence': {'metadata': {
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


class RootObservation(MemoryRules):
    def setUp(self):
        super().setUp()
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
            self.assertEqual(main_harness.InstalledMainEngine.observe_root(self, Path('/install'), Path('/workspace'), 'original', 20), value)
        self.dispatch.assert_called_once_with(Path('/install'), Path('/workspace'), 'original', deadline=20)
        sleep.assert_not_called()

    def test_first_terminal_observation_after_deadline_still_fails(self):
        self.dispatch = Mock(return_value=self.frame())
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=21):
            with self.assertRaisesRegex(AssertionError, '3600 seconds'):
                main_harness.InstalledMainEngine.observe_root(self, Path('/install'), Path('/workspace'), 'original', 20)

    def test_status_result_transition_keeps_original_root_without_restarting_deadline(self):
        complete = self.frame()
        self.dispatch = Mock(side_effect=[self.frame(running=True), self.frame(status_running=True), complete])
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=10), \
             patch('tests.test_installed_main_engine.time.sleep') as sleep:
            self.assertEqual(main_harness.InstalledMainEngine.observe_root(self, Path('/install'), Path('/workspace'), 'original', 20), complete)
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


class ReportArgumentRules(MemoryRules):
    def test_report_does_not_require_claim_or_invocation_routing(self):
        root = Path('/memory/workspace')
        assignment = {'claim': 'claim', 'invocation': 1,
                      'task': {'kind': 'scope', 'checklist': [{'id': 'scope'}]}}
        with patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda path:
                b'real evidence' if path == root / 'AGENTS.md' else self.fail(str(path))):
            expected = report(assignment, root)
            del assignment['claim'], assignment['invocation']
            self.assertEqual(report(assignment, root), expected)
        self.assertEqual(expected['evidence'][0]['sha256'], hashlib.sha256(b'real evidence').hexdigest())

    def test_native_reports_decode_and_verify_assigned_checklists_without_claims(self):
        from prfix import app
        root = Path('/memory/workspace')
        with patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda path:
                b'owned evidence' if path == root / 'AGENTS.md' else self.fail(str(path))), \
             patch.object(Path, 'is_symlink', return_value=False), \
             patch.object(Path, 'is_file', return_value=True), \
             patch.object(Path, 'stat', return_value=SimpleNamespace(st_size=14)):
            for kind in ('scope', 'review', 'verification', 'fix', 'decisions', 'reply', 'drafting'):
                with self.subTest(kind=kind):
                    assignment = {'task': {'kind': kind, 'checklist': [{'id': kind}]}}
                    if kind == 'drafting': assignment['drafting'] = {'entry': 'dk-pr-description'}
                    native = report(assignment, root)
                    decoded = app.decode_native_report(native)
                    self.assertTrue(app.verify_report(root, assignment['task'], decoded))
                    self.assertEqual(native['findings'], [])
                    self.assertEqual(decoded['checklist'][0]['id'], kind)
                    if kind == 'decisions': self.assertEqual(decoded['deliverables']['decisions']['questions'], [])
                    if kind == 'reply': self.assertEqual(decoded['deliverables']['feedback'], {'assessments': [], 'replies': []})
                    if kind == 'drafting': self.assertEqual(decoded['deliverables']['draft']['claims'][0]['sources'], ['diff'])
                    for fault in ('checklist', 'foreign-evidence', 'complete-type'):
                        injured = copy.deepcopy(decoded)
                        if fault == 'checklist': injured['checklist'][0]['id'] = 'unassigned'
                        if fault == 'foreign-evidence': injured['checklist'][0]['evidence'] = ['foreign']
                        if fault == 'complete-type': injured['complete'] = 1
                        with self.subTest(fault=fault), self.assertRaises(ValueError):
                            app.verify_report(root, assignment['task'], injured)
            with self.assertRaises(AssertionError):
                report({'task': {'kind': 'description', 'checklist': []}, 'drafting': {'entry': 'foreign'}}, root)

    def test_full_stage_contract_is_legacy_and_strict_only_accepts_ordinary_initial_tasks(self):
        task = {'id': 'review', 'kind': 'review', 'skill': 'review', 'writes': False,
                'checklist': [{'id': 'review'}]}
        plan = {'mode': 'fix', 'tasks': [task], 'stages': [{'kind': 'tasks'}]}
        self.assertEqual(initial_candidate.validate_plan(plan), 'legacy')
        plan['assignment_contract'] = task['assignment_contract'] = initial_candidate.CONTRACT
        self.assertEqual(initial_candidate.validate_plan(plan), initial_candidate.CONTRACT)
        for fault in ('ci', 'publication', 'writes', 'cacheable', 'no-tasks', 'mode', 'contract'):
            value = copy.deepcopy(plan)
            if fault in ('ci', 'publication'): value['stages'].append({'kind': fault})
            if fault == 'writes': value['tasks'][0]['writes'] = True
            if fault == 'cacheable': value['tasks'][0]['cacheable'] = False
            if fault == 'no-tasks': value['tasks'] = []
            if fault == 'mode': value['mode'] = 'review'
            if fault == 'contract': value['tasks'][0]['assignment_contract'] = 'legacy'
            with self.subTest(fault=fault), self.assertRaisesRegex(ValueError, 'only ordinary|differs from its plan'):
                initial_candidate.validate_plan(value)


class ControllerRules(MemoryRules):
    def test_missing_pidfd_capability_refuses_before_any_fixture_spawn(self):
        with patch.object(main_harness.os, 'pidfd_open', Mock(), create=True), \
             patch.object(main_harness.signal, 'pidfd_send_signal', Mock(), create=True):
            main_harness.require_pidfd()
        for owner, name in ((main_harness.os, 'pidfd_open'), (main_harness.signal, 'pidfd_send_signal')):
            with self.subTest(name=name), patch.object(owner, name, None, create=True), \
                 self.assertRaisesRegex(RuntimeError, 'before spawning'):
                main_harness.require_pidfd()

    def test_missing_or_wrong_fresh_archive_refuses_before_Go(self):
        with patch.object(main_harness.build_check, 'source_fingerprint', side_effect=ValueError('missing fresh archive')), \
             patch.object(main_harness.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'missing fresh'):
                main_harness.build_controller(Path('/engine'), Path('/memory/work'), cli='/unused')
            run.assert_not_called()
        with patch.object(main_harness.build_check, 'source_fingerprint', return_value='wrong'), \
             patch.object(main_harness.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'fingerprint'):
                main_harness.build_controller(Path('/engine'), Path('/memory/work'), cli='/unused')
            run.assert_not_called()
        with patch.object(main_harness.build_check, 'source_fingerprint', return_value=main_harness.SOURCE_FINGERPRINT), \
             patch.object(main_harness.shutil, 'which', return_value=None), \
             self.assertRaisesRegex(ValueError, 'requires a Go compiler'):
            main_harness.build_controller(Path('/engine'), Path('/memory/work'), cli='/unused')

    def test_controller_identity_binds_both_overlay_sources_cli_and_binary(self):
        cli, binary = Path('/memory/cli'), Path('/memory/controller')
        bodies = {cli: b'cli', binary: b'controller', **{main_harness.FIXTURES / name: name.encode()
                  for name in ('controller.go', 'controller_test.go')}}
        with patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda path: bodies[path]):
            before = main_harness.controller_identity(cli, binary)
            self.assertEqual(set(before['fixture_sources']), {'controller.go', 'controller_test.go'})
            for path in bodies:
                original = bodies[path]; bodies[path] += b' changed'
                with self.subTest(path=str(path)):
                    self.assertNotEqual(main_harness.controller_identity(cli, binary), before)
                bodies[path] = original
            self.assertEqual(before['cli_sha256'], hashlib.sha256(b'cli').hexdigest())

    def test_trusted_receipt_pin_schema_and_source_identity_before_version_process(self):
        cli, binary = Path('/memory/cli'), Path('/memory/controller')
        bodies = {cli: b'cli', binary: b'controller', **{main_harness.FIXTURES / name: name.encode()
                  for name in ('controller.go', 'controller_test.go')}}
        with patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda path: bodies[path]):
            identity = main_harness.controller_identity(cli, binary)
        receipt = {**identity, 'compiler': {'settings': {'GOVERSION': 'go-fixture'},
                   'tools': dict.fromkeys(('go', 'compile', 'link'), 'a' * 64)},
                   'flags': '-fixture', 'environment_sha256': 'b' * 64}
        raw = json.dumps(receipt).encode()
        for fault in ('valid', 'empty-pin', 'malformed-pin', 'uppercase-pin', 'wrong-pin',
                      'settings', 'tools', 'flags', 'environment_sha256', 'binary_sha256', 'raw-whitespace',
                      'source', 'extra-field', 'missing-tool', 'tool-hash'):
            with self.subTest(fault=fault):
                value = copy.deepcopy(receipt)
                pin = hashlib.sha256(raw).hexdigest()
                selected_raw = raw
                if fault == 'empty-pin': pin = ''
                if fault == 'malformed-pin': pin = 'not-a-hash'
                if fault == 'uppercase-pin': pin = pin.upper()
                if fault == 'wrong-pin': pin = 'd' * 64
                if fault == 'settings': value['compiler']['settings']['GOVERSION'] = 'other'
                if fault == 'tools': value['compiler']['tools']['compile'] = 'c' * 64
                if fault in ('flags', 'environment_sha256', 'binary_sha256'): value[fault] = 'c' * 64
                if fault == 'raw-whitespace': selected_raw += b'\n'
                if fault == 'source': value['fixture_sources']['controller.go'] = 'c' * 64
                if fault == 'extra-field': value['unrecognized'] = True
                if fault == 'missing-tool': del value['compiler']['tools']['link']
                if fault == 'tool-hash': value['compiler']['tools']['compile'] = 'bad'
                if fault not in ('valid', 'raw-whitespace') and value != receipt:
                    selected_raw = json.dumps(value).encode()
                # Re-pin structural injuries to reach their actual schema/source rule.
                if fault in ('source', 'extra-field', 'missing-tool', 'tool-hash'):
                    pin = hashlib.sha256(selected_raw).hexdigest()
                receiver = SimpleNamespace(addCleanup=Mock(), **{name: getattr(self, name)
                    for name in ('assertTrue', 'assertEqual', 'assertLess')})
                class ReachedVersion(BaseException): pass
                files = {**bodies, binary.with_suffix('.json'): selected_raw}
                with patch.dict(os.environ, {'CF_PLAN_ENGINE': str(cli), 'CF_MAIN_CONTROLLER': str(binary),
                         'CF_MAIN_CONTROLLER_RECEIPT_SHA256': pin}, clear=True), \
                     patch.object(main_harness.os, 'pidfd_open', Mock(), create=True), \
                     patch.object(main_harness.signal, 'pidfd_send_signal', Mock(), create=True), \
                     patch.object(main_harness.tempfile, 'TemporaryDirectory', return_value=SimpleNamespace(name='/memory/setup', cleanup=lambda: None)), \
                     patch.object(Path, 'resolve', autospec=True, side_effect=lambda path: path), \
                     patch.object(Path, 'read_bytes', autospec=True, side_effect=lambda path: files[path]), \
                     patch.object(main_harness.subprocess, 'run', side_effect=ReachedVersion) as run:
                    if fault == 'valid':
                        with self.assertRaises(ReachedVersion): main_harness.InstalledMainEngine.setUp(receiver)
                        self.assertEqual(run.call_args.args[0], [str(cli), 'version'])
                    else:
                        with self.assertRaises(AssertionError): main_harness.InstalledMainEngine.setUp(receiver)
                        run.assert_not_called()


class ProcessIdentityRules(MemoryRules):
    def test_proc_identity_permission_failure_still_surfaces(self):
        with patch.object(Path, 'read_text', side_effect=PermissionError(13, 'controlled permission failure')), \
             self.assertRaises(PermissionError):
            main_harness.process_identity(42)

    def test_process_identity_parses_final_parenthesis_and_ignores_gone_tasks(self):
        tail = ['S', '1', '2', '42'] + ['0'] * 15 + ['12345']
        raw = '42 (process ) name) ' + ' '.join(tail)
        with patch.object(Path, 'read_text', autospec=True, side_effect=lambda path:
                raw if path == Path('/proc/42/stat') else self.fail(str(path))), \
             patch.object(Path, 'stat', return_value=SimpleNamespace(st_uid=1000)):
            self.assertEqual(main_harness.process_identity(42), (42, 12345, 42, 1000))
        for missing in (FileNotFoundError(), ProcessLookupError()):
            with self.subTest(error=type(missing).__name__), patch.object(Path, 'read_text', side_effect=missing):
                self.assertIsNone(main_harness.process_identity(42))

    def test_signal_receipt_refuses_changed_birth_and_closes_pidfd(self):
        identity = (42, 12345, 42, 1000)
        for current in (identity, None, (42, 12346, 42, 1000)):
            with self.subTest(current=current), \
                 patch.object(main_harness.os, 'pidfd_open', return_value=17, create=True) as opened, \
                 patch.object(main_harness.os, 'close') as closed, \
                 patch.object(main_harness.signal, 'pidfd_send_signal', create=True) as sent, \
                 patch.object(main_harness, 'process_identity', return_value=current):
                if current not in (identity, None):
                    with self.assertRaisesRegex(AssertionError, 'identity changed'):
                        main_harness.signal_owned(identity, signal.SIGTERM)
                else:
                    main_harness.signal_owned(identity, signal.SIGTERM)
                opened.assert_called_once_with(42)
                closed.assert_called_once_with(17)
                if current == identity: sent.assert_called_once_with(17, signal.SIGTERM)
                else: sent.assert_not_called()

    def test_address_identity_requires_regular_owned_coordinate_bytes(self):
        path = Path('/memory/controller.address')
        with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_mode=stat.S_IFREG, st_dev=1, st_ino=2, st_uid=1000)), \
             patch.object(Path, 'read_bytes', return_value=b'/memory/socket'):
            self.assertEqual(main_harness.address_identity(path), (1, 2, 1000, hashlib.sha256(b'/memory/socket').hexdigest()))
        with patch.object(Path, 'lstat', side_effect=FileNotFoundError()):
            self.assertIsNone(main_harness.address_identity(path))
        with patch.object(Path, 'lstat', return_value=SimpleNamespace(st_mode=stat.S_IFLNK)), \
             self.assertRaisesRegex(AssertionError, 'not a regular file'):
            main_harness.address_identity(path)


class MemoryOutput:
    def __init__(self, files, name='/memory/output'):
        self.files, self.name = files, name
    def __truediv__(self, name): return MemoryOutput(self.files, self.name + '/' + name)
    def write_text(self, value): self.files[self.name] = value


class MemoryRows:
    def __init__(self, rows): self.rows = rows
    def __iter__(self): return iter(self.rows)
    def fetchone(self): return self.rows[0]
    def fetchall(self): return self.rows


class QualificationRules(MemoryRules):
    def literal_inputs(self):
        workspace, state = Path('/memory/workspace'), Path('/memory/state')
        plan = {'execution_fingerprint': 'fixture-execution', 'stages': [],
                'tasks': [{'id': 'finding_verification' if n == 1 else 'task_' + str(n),
                           'kind': 'review' if n == 0 else 'scope'} for n in range(11)]}
        calls = []
        for operation, count in main_harness.EXPECTED_HELPERS.items():
            for _ in range(count):
                payload = {'controls': {key: admission.DEFAULTS[key] for key in
                           ('tasks', 'finalizers', 'reviewers', 'limits')}} if operation == 'prepare' else {}
                calls.append({'phase': 'execute', 'operation': 'invoke',
                    'input': {'operation': operation, 'payload': payload},
                    'context': {'operation_key': str(len(calls)), 'execution_fingerprint': 'fixture-execution'}})
        frames, claims = [], []
        for number, task in enumerate(plan['tasks']):
            methods = [('initialize', {}), ('initialized', {}), ('thread/start', {'approvalPolicy': 'never'}),
                       ('turn/start', {'input': [{'text': 'Prompt\n\nTask input (JSON):\n' + json.dumps({'task': task, 'findings': []})}]})]
            for name in ('repo-skill', 'user-skill'):
                methods.extend([('skills/list', {}), ('skills/config/write',
                    {'path': str(workspace / name / 'SKILL.md'), 'enabled': False})])
            frames.extend({'pid': number, 'method': method, 'params': params} for method, params in methods)
            claims.append((task['id'], 'complete', 'agent_' + format(number, '032x')))
        complete = {'complete': True, 'ready': True, 'provisional': {'provisional': False}, 'clean_review': True}
        outputs = main_harness.declared_outputs(complete)
        public = {key: value for key, value in outputs.items() if key != 'repository_drafting'}
        public['workflow_result'] = {'outputs': outputs}
        return workspace, state, plan, calls, frames, claims, complete, public

    def test_qualify_binds_independent_completion_helpers_sessions_claims_and_public_outputs(self):
        for fault in ('valid', 'application-provisional', 'public-provisional', 'hash', 'replayed-key',
                      'fingerprint', 'controls', 'native-findings', 'permission', 'skill-control',
                      'claim-state', 'same-agent', 'report-rejection', 'publication-effect', 'incomplete-operation'):
            with self.subTest(fault=fault):
                workspace, state, plan, calls, frames, claims, complete, public = self.literal_inputs()
                if fault == 'application-provisional': complete['provisional']['provisional'] = True
                if fault == 'public-provisional': public['provisional'] = True
                if fault == 'replayed-key': calls[1]['context']['operation_key'] = calls[0]['context']['operation_key']
                if fault == 'fingerprint': calls[0]['context']['execution_fingerprint'] = 'foreign'
                if fault == 'controls':
                    preparation = next(call for call in calls if call['input']['operation'] == 'prepare')
                    preparation['input']['payload']['controls'] = dict(preparation['input']['payload']['controls'], tasks=[])
                if fault == 'native-findings':
                    frame = next(frame for frame in frames if frame['method'] == 'turn/start')
                    frame['params']['input'][0]['text'] = frame['params']['input'][0]['text'].replace('"findings": []', '"findings": ["foreign"]')
                if fault == 'permission': next(frame for frame in frames if frame['method'] == 'thread/start')['params']['approvalPolicy'] = 'on-request'
                if fault == 'skill-control': next(frame for frame in frames if frame['method'] == 'skills/config/write')['params']['enabled'] = True
                if fault == 'claim-state': claims[0] = (claims[0][0], 'running', claims[0][2])
                if fault == 'same-agent': claims[1] = (claims[1][0], claims[1][1], claims[0][2])
                artifact = {'result': {'output': complete}}
                filename = ('f' * 64 if fault == 'hash' else hashlib.sha256(admission.canonical(artifact)).hexdigest()) + '.json'
                artifact_path = state / 'artifacts' / filename
                documents = {Path('/memory/spec.json'): json.dumps({'state': str(state), 'log': '/memory/helpers.jsonl'}),
                    Path('/memory/helpers.jsonl'): '\n'.join(json.dumps(call) for call in calls),
                    state / 'artifacts/plan.json': json.dumps(plan), artifact_path: json.dumps(artifact),
                    workspace / '.git/cf-fixture/native.jsonl': '\n'.join(json.dumps(frame) for frame in frames)}
                def query(sql):
                    if sql == 'SELECT task,state,agent FROM claims': return MemoryRows(claims)
                    if sql == "SELECT result FROM operations WHERE kind='completion'": return MemoryRows([('artifacts/' + filename,)])
                    counts = {'SELECT count(*) FROM report_rejections': fault == 'report-rejection',
                              'SELECT count(*) FROM publication_effects': fault == 'publication-effect',
                              "SELECT count(*) FROM operations WHERE state!='complete'": fault == 'incomplete-operation'}
                    return MemoryRows([(int(counts[sql]),)])
                database = SimpleNamespace(execute=query, close=Mock())
                def paths(path, pattern):
                    if path == state / 'artifacts' and pattern == '*.json': return [state / 'artifacts/plan.json', artifact_path]
                    if path == state / 'runs' and pattern == '*.sqlite': return [state / 'runs' / ('a' * 64 + '.sqlite')]
                    raise AssertionError((path, pattern))
                output = {}
                self.base = MemoryOutput(output)
                with patch.object(Path, 'read_text', autospec=True, side_effect=lambda path: documents[path]), \
                     patch.object(Path, 'glob', autospec=True, side_effect=paths), \
                     patch.object(main_harness.sqlite3, 'connect', return_value=database):
                    if fault == 'valid':
                        result = main_harness.InstalledMainEngine.qualify(self, 'codex', workspace, Path('/memory/spec.json'), 'c' * 32, public)
                        self.assertEqual(result['native_sessions'], 11)
                        self.assertEqual(result['helper_executions'], 57)
                        self.assertIn('/memory/output/qualification codex.json', output)
                    else:
                        with self.assertRaises(AssertionError):
                            main_harness.InstalledMainEngine.qualify(self, 'codex', workspace, Path('/memory/spec.json'), 'c' * 32, public)
                        self.assertEqual(output, {})
                queried = fault in ('valid', 'application-provisional', 'public-provisional', 'hash',
                    'claim-state', 'same-agent', 'report-rejection', 'publication-effect', 'incomplete-operation')
                if queried:
                    database.close.assert_called_once()
                else:
                    database.close.assert_not_called()
