"""Public ISSUE adapter + real Git/O1/O2/Walk/ledgers; SCRIPTED engine/native ports.

No controller, provider or authentic session terminal query is qualified here.
"""
from collections import Counter
import copy
import errno
import hashlib
import json
import os
import multiprocessing
from pathlib import Path
import subprocess
import signal
import sys
import threading
import time
import shutil
import shlex
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from test_admission import Fixture
from test_installed_plans import report
from test_dk_pr_fix_alternatives import SCRIPT, comparison
from cf_workflows import admission, derived_package, installed_dispatch, installed_issue_journal, installed_plans
from cf_workflows import installed_issue_alternatives as public, installed_recovery, package, recovery, runtime_package
import dk_pr_fix as helper_setup  # noqa: F401
import action
from prfix import alternatives, issue_alternatives as issue, runtime_controls
from prfix.core import Ledger, digest, read_artifact, state_directory

EXECUTION = 'e' * 64


def assert_descendant_exited(case, pid, started):
    """Join the kernel exit observation inside the test's existing one second.

    SIGKILL delivery is not an exit wait for the shim's descendant. The capture
    runner joins its direct child; this observer retains the original Z/absent
    requirement and adds neither a kill nor another command allowance.
    """
    status = Path('/proc') / str(pid) / 'stat'
    while True:
        elapsed = time.monotonic() - started
        case.assertLess(elapsed, 1.0, 'descendant stayed live past the original observation ceiling')
        try:
            state = status.read_text().rsplit(')', 1)[1].split()[0]
        except FileNotFoundError:
            return
        except OSError as error:
            if error.errno == errno.ESRCH:
                return
            raise
        if state == 'Z':
            return
        time.sleep(min(.005, max(0, 1.0 - (time.monotonic() - started))))


class ScriptedEngine:
    def __init__(self, case):
        self.case, self.calls, self.started = case, Counter(), []
        self.lost_ack, self.found = False, True
        self.pause_after = None
        self.outputs = None

    def read_asset(self, name):
        return (self.case.install / name).read_bytes()

    def package_identity(self, *, root):
        files, _ = derived_package._files(Path(root))
        raw = (Path(root) / 'plugin.yaml').read_bytes()
        descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        [selected] = [item for item in descriptor['skills'] if item['name'] == self.case.entry]
        return {'digest': admission.digest({name: [mode, hashlib.sha256(data).hexdigest()]
            for name, (mode, data) in files.items()}), 'host_digest': '2' * 64,
            'name': descriptor['name'], 'version': descriptor['version'], 'engine_version': descriptor['engine-version'],
            'skill': self.case.entry, 'workflow': selected['workflow']}

    def inspect_workflow_pure_v1(self, *, workflow):
        self.calls['pure'] += 1
        scope = workflow['intent']['scope']
        value = report(original_package_digest=scope['original_digest'],
            derived_package_digest=workflow['intent']['derived_digest'], host_digest=scope['host_digest'],
            request_digest=scope['request_digest'], workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            config_sha256=hashlib.sha256((self.case.repo / 'agents.yml').read_bytes()).hexdigest(),
            inputs_digest=installed_plans.inputs_digest(workflow['intent']['inputs']),
            boundaries=[{'coordinate': public.WORKFLOW + '/prepare/prepare', 'kind': 'container',
                'identity': '3' * 64, 'status': 'pending_execution_admission'}], occurrences=[])
        value['identity'] = admission.digest(value)
        return value

    def inspect_workflow(self, *, workflow):
        self.calls['configured'] += 1
        pointer = json.loads(next(self.case.state.rglob('workflows/*.json')).read_bytes())
        original = installed_issue_journal._H.read(pointer['namespace'], pointer['attempt_ref'])
        self.case.assertFalse(original['attempted'])
        return {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
                'selection_binding': 'actual-configured-runner', 'selected_role': 'selected',
                'selected_runtime': installed_plans.CODEX_RUNTIME, 'identity': '4' * 64}

    def projection(self, workflow):
        scope = workflow['intent']['scope']
        return {'version': 1, 'run_id': '5' * 32, 'status': 'succeeded' if self.outputs is not None else 'running',
            'package': self.package_identity(root=workflow['intent']['derived_root']),
            'provenance': {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': self.case.entry, 'purpose': 'workflow'}}

    def start_workflow(self, *, workflow):
        self.calls['start'] += 1
        self.started.append(copy.deepcopy(workflow))
        pointer = json.loads(next(self.case.state.rglob('workflows/*.json')).read_bytes())
        original = installed_issue_journal._H.read(pointer['namespace'], pointer['attempt_ref'])
        self.case.assertTrue(original['attempted'])
        self.case.assertEqual(original['workflow'], workflow)
        self.case.original = original
        self.case.execute_helpers(workflow)
        if self.lost_ack:
            raise RuntimeError('SCRIPTED lost start acknowledgement after original work')
        return self.projection(workflow)

    def lookup_workflow(self, *, workflow):
        self.calls['lookup'] += 1
        self.case.assertEqual(workflow, self.started[0])
        return {'found': True, 'retained': self.projection(workflow)} if self.found else {'found': False}

    def workflow_status(self, *, workflow, run_id):
        return {'version': 1, 'workflow': self.projection(workflow), 'plan_identity': workflow['expected_identity'],
                'terminal': self.outputs is not None, 'succeeded': self.outputs is not None}

    def read_workflow_result(self, *, workflow, run_id):
        return {**self.workflow_status(workflow=workflow, run_id=run_id), 'ready': self.outputs is not None,
                **({'outputs': copy.deepcopy(self.outputs)} if self.outputs is not None else {})}

    def read_workflow_gates(self, *, workflow, run_id):
        return {'version': 1, 'session': self.projection(workflow),
                'plan_identity': workflow['expected_identity'], 'gates': []}


class PublicFixture(Fixture):
    entry = 'dk-issue-alternatives'
    current_disposal_root = False

    def setUp(self):
        super().setUp()
        self.state = self.base / 'state'
        env = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        env.start(); self.addCleanup(env.stop)
        if self.current_disposal_root:
            self.install = runtime_package.stage(self.base / 'installed')
        else:
            # Original analysis/restore fixtures still return the original four
            # outputs. They must consume that exact root, not omit a current
            # disposal result from the authored five-output workflow.
            from issue_public_reader_source import historical_source
            with historical_source() as source:
                self.install = runtime_package.stage(self.base / 'installed', source=source)
        (self.repo / 'code.py').write_text('value = 1\n')
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        for key, value in (('user.name', 'Issue fixture'), ('user.email', 'issue@example.invalid'), ('commit.gpgsign', 'false')):
            subprocess.run(['git', '-C', str(self.repo), 'config', key, value], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-qm', 'Original issue input'], check=True)
        self.request = {'repository': 'github.com/owner/repo', 'instructions': 'Compare the complete original issue.',
                        'logical_run': 'public_original_issue', 'authorizations': {}}
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.engine = ScriptedEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context = {'version': 1, 'skill': self.entry, 'scope': {'version': 1, 'skill': self.entry,
            'request_id': 'original-public', 'workspace': str(self.repo), 'original_root': str(self.install),
            'original_digest': identity['digest'], 'host_digest': identity['host_digest'], 'request_digest': '6' * 64},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission', 'request': self.request,
                'deployment': self.deployment, 'configuration': None, 'phase': 'run',
                'entry_inputs': {'requirements': [{'source': 'issue:27', 'text': 'Solve the entire issue.'}]}}}}
        if self.entry == 'dk-alternatives-review':
            self.context['request']['inputs']['entry_inputs']['route'] = 'whole-problem'
        self.native, self.helper_calls = 0, 0

    def dispatch(self):
        return installed_dispatch.dispatch(self.context, self.engine)

    def execute_helpers(self, workflow):
        namespace = self.original['issue']['namespace']
        self.environment = patch.dict(os.environ, {'CF_WORKFLOWS_STATE': namespace})
        self.environment.start(); self.addCleanup(self.environment.stop)
        inputs = workflow['intent']['inputs']
        request = json.loads((Path(namespace) / inputs['request']).read_bytes())
        self.assertEqual(set(request), {'repository', 'instructions', 'logical_run', 'authorizations'})
        controls = {key: copy.deepcopy(inputs[key]) for key in ('tasks', 'finalizers', 'reviewers', 'adapters',
            'limits', 'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns')}
        controls.update(mode='review', entry=self.entry, permissions={}, assignment_contract='legacy')
        prepared = issue.prepare_issue(self.repo, request, controls, EXECUTION)
        self.reference = prepared['plan']; self.plan = read_artifact(self.repo, self.reference)
        self.task = self.plan['tasks'][0]['id']
        projection = self.engine.projection(workflow)
        self.current = {'version': 1, 'phase': 'execute', 'runtime_owner': {'run_id': 'b' * 32, 'generation': 2},
            'root_run_id': projection['run_id'], 'native_plan_identity': workflow['expected_identity'],
            'package': projection['package'], 'provenance': projection['provenance']}
        self.invoke('issue_alternatives_bind_owner', task=False, owner_nonce=self.original['issue']['nonce'])
        self.drive()

    def drive(self):
        script = dict(SCRIPT)
        def issue_comparison(task):
            value = comparison(task)
            value['solutions'] = [s for s in value['solutions'] if s['kind'] != 'pr']
            return value
        script['comparison'] = issue_comparison
        for _ in range(40):
            step = self.invoke('alternatives_next')['result']['output']
            if step['settled']:
                terminal = self.invoke('alternatives_status', key='terminal')['result']['output']
                self.engine.outputs = {'complete': terminal['complete'], 'ready': False, 'provisional': False,
                                       'analysis': terminal['terminal']}
                return
            self.assertFalse(step['ask'])
            self.native += 1
            task = step['task_input']
            accepted = self.invoke('alternatives_accept', claim=step['claim'], status='succeeded',
                agent='agent_' + format(self.native, '032x'),
                report={'stage': step['stage'], 'result': json.dumps(script[task['mode']](task))})
            self.assertTrue(accepted['result']['output']['accepted'], accepted)
            if self.engine.pause_after == self.native:
                return
        self.fail('original full Walk did not settle')

    def invoke(self, operation, *, phase='execute', task=True, key=None, **inputs):
        self.helper_calls += 1
        context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
            'attempt_id': 'original-helper', 'attempt': 1, 'generation': 1,
            'operation_key': key or 'public-helper-' + str(self.helper_calls), 'execution_fingerprint': EXECUTION}
        original_action = {'workflow': 'workflows/helper.yml', **{k: v for k, v in context.items()
                           if k not in ('operation_key', 'execution_fingerprint')}}
        envelope = {'protocol': 'action-v1', 'phase': phase, 'context': context,
            'runtime_owner': self.current['runtime_owner'],
            'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'f' * 64},
            'input': {'operation': operation, 'payload': {'plan': self.reference,
                **({'task': self.task} if task else {}), **inputs}}}
        def rpc(descriptor, query, deadline):
            self.assertEqual(query, {'operation': 'get_current_run'})
            if getattr(self, 'caller_end_ns', None) is not None:
                self.assertLessEqual(deadline * 1_000_000_000, self.caller_end_ns)
                if getattr(self, 'deadline_reads', None) is not None:
                    self.deadline_reads.append((phase, deadline, self.caller_end_ns))
            return {**copy.deepcopy(self.current), 'phase': phase, 'original_action': original_action}
        if getattr(self, 'caller_end_ns', None) is not None:
            envelope['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
                'end_ns': self.caller_end_ns, 'scope': {'phase': phase,
                    'context': {k: v for k, v in context.items() if k not in ('execution_fingerprint', 'credential_refs')},
                    'runtime_owner': copy.deepcopy(self.current['runtime_owner'])}}
        if getattr(self, 'mutate_envelope', None) is not None:
            self.mutate_envelope(envelope)
        with patch.object(action, 'GitHub', side_effect=AssertionError('PR provider forbidden')), \
                patch.object(runtime_controls, '_rpc', side_effect=rpc):
            return action.handle('invoke', envelope, self.repo)


class PublicIssue(PublicFixture):
    def test_public_path_runs_original_full_walk_and_retains_disposal_hold(self):
        outcome = self.dispatch()
        self.assertEqual(outcome['status'], 'complete', outcome)
        self.assertEqual(self.native, 5)
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(outcome['disposal']['status'], 'held')
        self.assertFalse(outcome['ready'])
        terminal = read_artifact(self.repo, outcome['analysis'])
        self.assertEqual(len(terminal['attempts']), 5)
        self.assertTrue((state_directory(self.repo) / 'issue-assessments').is_dir())
        with self.assertRaisesRegex(ValueError, 'terminal handles are not qualified'):
            self.invoke('issue_alternatives_dispose', status='artifacts/' + '0' * 64 + '.json')
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM operations WHERE kind='issue_assessment_disposition'").fetchone()[0], 0)
        self.assertEqual(self.dispatch(), outcome)
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured'], self.native), (1, 1, 5))
        installed_recovery.audit(next((self.state / 'cf-workflows/installed-sessions').iterdir()),
            issue_namespaces={hashlib.sha256(str(self.repo).encode()).hexdigest(): Path(self.original['issue']['namespace'])})

    def test_completed_public_original_backup_restore_reuses_all_original_evidence(self):
        first = self.dispatch()
        self.assertEqual(first['status'], 'complete', first)
        namespace = Path(self.original['issue']['namespace'])
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            before = list(ledger.db.iterdump())
        terminal = (namespace / first['analysis']).read_bytes()
        original = copy.deepcopy(self.original)
        backup = self.base / 'backup'
        manifest = recovery.backup(self.state, backup, install=self.install)
        self.assertTrue(any('issue-original-attempts/' in name for name in manifest['files']))
        recovery.verify(backup)
        shutil.rmtree(self.state)
        with patch.object(issue, 'capture', side_effect=AssertionError('restore cannot recapture repository')):
            report = recovery.restore(backup, self.state, install=self.install)
        self.assertEqual(report['blocked'], [])
        self.assertEqual((namespace / first['analysis']).read_bytes(), terminal)
        self.assertEqual(self.dispatch(), first)
        self.assertEqual(self.original, original)
        self.assertEqual((self.engine.calls['start'], self.native), (1, 5))
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual([line for line in ledger.db.iterdump() if "'issue_assessment_restore'" not in line], before)

    def test_lost_response_preserves_one_original_and_completed_work_before_lookup(self):
        self.engine.lost_ack = True
        lost = self.dispatch()
        self.assertTrue(lost['uncertain'], lost)
        original = copy.deepcopy(self.original)
        native = self.native
        self.engine.found = False
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = True
        # Mutable deployment and config are deliberately unusable on restore;
        # reentry must read the original attempted capture before preparation.
        (self.repo / 'agents.yml').write_text('invalid current configuration; original lookup only\n')
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.native, native)
        self.assertEqual(self.original, original)

    def test_root_projects_the_genuine_terminal_object_through_the_original_child_output(self):
        import yaml
        root = package.ROOT / 'workflows'
        child = yaml.safe_load((root / 'alternatives.yml').read_bytes())
        workflow = yaml.safe_load((root / 'issue-alternatives-repository.yml').read_bytes())
        self.assertEqual(child['on']['workflow_call']['outputs']['status']['value'],
                         '${{ jobs.status.outputs.result.status }}')
        self.assertEqual(child['on']['workflow_call']['outputs']['result']['value'],
                         '${{ jobs.status.outputs.result }}')
        observed = self.dispatch()
        self.assertEqual(observed['status'], 'complete', observed)
        terminal = self.invoke('alternatives_status', key='terminal')['result']['output']
        exposed = {'status': terminal['status'], 'result': terminal}
        outputs = workflow['on']['workflow_call']['outputs']
        for name, field in (('complete', 'complete'), ('analysis', 'terminal')):
            self.assertEqual(outputs[name]['value'], '${{ jobs.analysis.outputs.result.' + field + ' }}')
            self.assertEqual(observed[name], exposed['result'][field])
        self.assertIsInstance(exposed['status'], str)


class PublicCompatibility(PublicFixture):
    entry = 'dk-alternatives-review'

    def test_own_entry_whole_problem_delegate_original_walk_and_reentry(self):
        first = self.dispatch()
        self.assertEqual(first['status'], 'complete', first)
        self.assertEqual(self.plan['tasks'][0]['alternatives']['entry'], self.entry)
        self.assertEqual(self.plan['tasks'][0]['alternatives']['delegate'], 'dk-issue-alternatives')
        self.assertEqual(self.dispatch(), first)
        self.assertEqual(self.engine.calls['start'], 1)


class PublicRecoveryAdmission(PublicFixture):
    def test_original_owned_assessment_tables_classifier_and_purposes_are_complete(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        namespace = Path(self.original['issue']['namespace'])
        [path] = (namespace / 'issue-assessments').glob('*/issue.alignment.sqlite')
        prefix = 'mounted/' + hashlib.sha256(str(self.repo).encode()).hexdigest() + '/'
        relative = prefix + path.relative_to(namespace).as_posix()
        self.assertEqual(recovery.classify(relative), ('store', 'issue_assessment'))
        self.assertEqual(recovery.check_store(path, 'issue_assessment'), 1)
        with closing(sqlite3.connect(path)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                      if not row[0].startswith('sqlite_')}
        self.assertEqual(tables, set(recovery.STORES['issue_assessment'].tables))
        self.assertTrue(all(recovery.STORES['issue_assessment'].tables.values()))

    def test_assessment_requires_original_bound_owner_and_repository_subject(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        namespace = Path(self.original['issue']['namespace'])
        [path] = (namespace / 'issue-assessments').glob('*/issue.alignment.sqlite')
        with closing(sqlite3.connect(path)) as db:
            db.execute("UPDATE meta SET value='repository:github.com/foreign/repo' WHERE key='subject'")
            db.commit()
        with self.assertRaisesRegex(recovery.RecoveryError, 'metadata'):
            recovery.backup(self.state, self.base / 'invalid-subject', install=self.install)

    def test_uncertain_original_owner_and_unowned_scratch_cannot_be_adopted(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        namespace = Path(self.original['issue']['namespace'])
        with Ledger(self.repo, self.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind='issue_original_owner'")
        with self.assertRaisesRegex(recovery.RecoveryError, 'owner'):
            recovery.backup(self.state, self.base / 'invalid-owner', install=self.install)

    def test_extra_assessment_table_and_nonprivate_directory_refuse_retention(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        namespace = Path(self.original['issue']['namespace'])
        [path] = (namespace / 'issue-assessments').glob('*/issue.alignment.sqlite')
        path.parent.chmod(0o755)
        with self.assertRaisesRegex(recovery.RecoveryError, 'private'):
            recovery.backup(self.state, self.base / 'unsafe-directory', install=self.install)
        path.parent.chmod(0o700)
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE foreign_data (value TEXT)')
            db.commit()
        with self.assertRaisesRegex(recovery.RecoveryError, 'unjustified'):
            recovery.backup(self.state, self.base / 'invalid-schema', install=self.install)


class PublicPartialRecovery(PublicFixture):
    def test_partial_original_restore_resumes_writer_without_repeating_completed_stages(self):
        self.engine.pause_after = 2
        first = self.dispatch()
        self.assertEqual(first['status'], 'waiting', first)
        self.assertEqual(self.native, 2)
        namespace = Path(self.original['issue']['namespace'])
        original = copy.deepcopy(self.original)
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            original_marker = dict(ledger.db.execute("SELECT * FROM operations WHERE kind='issue_assessment_owner'").fetchone())
        with Ledger(self.repo, self.plan['logical_run'], None) as ledger:
            deadline = ledger.deadline('original-caller-window', 600)
            ledger.reserve('original-allowance', 'original-charge', 3)
            original_deadlines = [tuple(row) for row in ledger.db.execute('SELECT * FROM deadlines')]
            original_reservations = [tuple(row) for row in ledger.db.execute('SELECT * FROM reservations')]
        backup = self.base / 'partial-backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(dict(ledger.db.execute("SELECT * FROM operations WHERE kind='issue_assessment_owner'").fetchone()), original_marker)
            [row] = ledger.db.execute("SELECT result FROM operations WHERE kind='issue_assessment_restore'").fetchall()
            proof = read_artifact(self.repo, row[0])
            self.assertIsNone(proof['previous'])
            self.assertEqual(read_artifact(self.repo, proof['marker']), read_artifact(self.repo, original_marker['result']))
        self.engine.pause_after = None
        self.drive()
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual((self.engine.calls['start'], self.native), (1, 5))
        self.assertEqual(self.original, original)
        terminal = read_artifact(self.repo, self.engine.outputs['analysis'])
        self.assertEqual(len(terminal['attempts']), 5)
        self.assertEqual(self.plan['limits'], original['workflow']['intent']['inputs']['limits'])
        with Ledger(self.repo, self.plan['logical_run'], None) as ledger:
            self.assertEqual(ledger.deadline('original-caller-window', 6000), deadline)
            self.assertEqual([tuple(row) for row in ledger.db.execute('SELECT * FROM deadlines')], original_deadlines)
            self.assertEqual([tuple(row) for row in ledger.db.execute('SELECT * FROM reservations')], original_reservations)

    def test_repeated_verified_restore_appends_one_authority_chain_and_preserves_open_claim(self):
        self.engine.pause_after = 1
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        claim = self.invoke('alternatives_next')['result']['output']['claim']
        for number in range(2):
            backup = self.base / ('repeat-backup-' + str(number))
            recovery.backup(self.state, backup, install=self.install)
            shutil.rmtree(self.state)
            report = recovery.restore(backup, self.state, install=self.install)
            [run] = report['runs'].values()
            self.assertTrue(any(operation.startswith('issue-assessment:') for operation in run['operations']))
            step = self.invoke('alternatives_next')['result']['output']
            self.assertEqual(step['claim'], claim)
            self.assertEqual(self.native, 1)
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM operations WHERE kind='issue_assessment_restore'").fetchone()[0], 2)
        self.engine.pause_after = None
        self.drive()
        self.assertEqual(self.native, 5)
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_copied_directories_without_suite_restore_authority_cannot_resume(self):
        self.engine.pause_after = 2
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        previous = self.base / 'manual-copy-source'
        self.state.rename(previous)
        shutil.copytree(previous, self.state)
        with self.assertRaisesRegex(ValueError, 'restore authority'):
            self.invoke('alternatives_next')
        self.assertEqual((self.native, self.engine.calls['start']), (2, 1))

    def test_restore_proof_cannot_substitute_another_physical_directory_or_root(self):
        self.engine.pause_after = 2
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        backup = self.base / 'proof-backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        original_root = self.current['root_run_id']
        self.current['root_run_id'] = '9' * 32
        with self.assertRaises(ValueError): self.invoke('alternatives_next')
        self.current['root_run_id'] = original_root
        namespace = Path(self.original['issue']['namespace'])
        [directory] = (namespace / 'issue-assessments').glob('*')
        saved = directory.with_name('saved-original')
        directory.rename(saved)
        shutil.copytree(saved, directory)
        # Bytes and the verified restore row are unchanged; its physical target is not.
        with self.assertRaisesRegex(ValueError, 'restore authority'):
            self.invoke('alternatives_next')
        self.assertEqual(self.native, 2)

    def test_lost_helper_uncertainty_is_retained_and_restore_operation_is_not_public(self):
        self.engine.pause_after = 2
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        with patch.object(alternatives, 'next_step', side_effect=OSError('original effect uncertain')):
            with self.assertRaises(OSError): self.invoke('alternatives_next', key='uncertain-original')
        backup = self.base / 'uncertain-backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        report = recovery.restore(backup, self.state, install=self.install)
        [run] = report['runs'].values()
        self.assertTrue(run['operations'])
        self.assertEqual(self.invoke('alternatives_next', key='uncertain-original', phase='reconcile')['outcome'], 'unknown')
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            self.invoke('alternatives_next', key='uncertain-original')
        with self.assertRaises(ValueError): self.invoke('issue_assessment_restore', parent=[1, 2, 3, 448])
        self.assertEqual((self.native, self.engine.calls['start']), (2, 1))

    def test_restore_failure_before_authority_publication_rolls_back_all_targets(self):
        from cf_workflows import issue_assessment_recovery
        self.engine.pause_after = 2
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        backup = self.base / 'failed-restore-backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        with patch.object(issue_assessment_recovery._CODEC, 'current', side_effect=ValueError('authority failed')):
            with self.assertRaisesRegex(ValueError, 'authority failed'):
                recovery.restore(backup, self.state, install=self.install)
        self.assertFalse((self.state / 'cf-workflows').exists())
        self.assertFalse(Path(self.original['issue']['namespace']).exists())
        recovery.verify(backup)
        recovery.restore(backup, self.state, install=self.install)
        self.engine.pause_after = None
        self.drive()
        self.assertEqual(self.native, 5)

    def test_uncertain_restore_journal_cannot_authorize_a_writer(self):
        self.engine.pause_after = 2
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        backup = self.base / 'uncertain-authority-backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        with Ledger(self.repo, self.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind='issue_assessment_restore'")
        with self.assertRaisesRegex(ValueError, 'restore'):
            self.invoke('alternatives_next')
        with self.assertRaisesRegex(recovery.RecoveryError, 'restore'):
            recovery.backup(self.state, self.base / 'invalid-authority', install=self.install)

    def test_uncertain_restore_journal_refuses_reused_original_directory_identities(self):
        self.engine.pause_after = 2
        self.assertEqual(self.dispatch()['status'], 'waiting')
        backup = self.base / 'reused-authority-backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        with Ledger(self.repo, self.plan['logical_run'], None) as ledger:
            marker = ledger.db.execute("SELECT result FROM operations WHERE kind='issue_assessment_owner'").fetchone()
            historical = read_artifact(self.repo, marker[0])
            with ledger.transaction():
                changed = ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind='issue_assessment_restore'").rowcount
            self.assertEqual(changed, 1)
        namespace = Path(self.original['issue']['namespace'])
        directory = namespace / historical['path']
        original = issue._directory
        identities = {original(os.stat(directory.parent)): tuple(historical['parent']),
                      original(os.stat(directory)): tuple(historical['directory'])}
        # Apply the same physical observation to held and named directories.
        with patch.object(issue, '_directory', side_effect=lambda value: identities.get(original(value), original(value))):
            with self.assertRaisesRegex(ValueError, 'restore'):
                self.invoke('alternatives_next')
        self.assertEqual((self.native, self.engine.calls['start']), (2, 1))

    def test_original_directory_without_restore_history_remains_authorized(self):
        self.engine.pause_after = 2
        self.assertEqual(self.dispatch()['status'], 'waiting')
        self.assertTrue(self.invoke('alternatives_next')['result']['output']['claim'])
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM operations WHERE kind='issue_assessment_restore'").fetchone()[0], 0)
        self.assertEqual((self.native, self.engine.calls['start']), (2, 1))

    def test_valid_restore_authority_accepts_original_physical_directory_identities(self):
        from cf_workflows import issue_assessment_recovery
        self.engine.pause_after = 2
        self.assertEqual(self.dispatch()['status'], 'waiting')
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            marker = ledger.db.execute("SELECT result FROM operations WHERE kind='issue_assessment_owner'").fetchone()
            historical = read_artifact(self.repo, marker[0])
        backup = self.base / 'same-identities-backup'
        recovery.backup(self.state, backup, install=self.install)
        namespace = Path(self.original['issue']['namespace'])
        preserved = self.base / 'preserved-original-parent'
        (namespace / 'issue-assessments').rename(preserved)
        shutil.rmtree(self.state)
        restore_stage = issue_assessment_recovery.restore_stage
        calls = []
        def preserve_directories(staged, *args, **kwargs):
            parent = Path(staged) / 'issue-assessments'
            original_directory = preserved / historical['key']
            staged_directory = parent / historical['key']
            for path in original_directory.iterdir(): path.unlink()
            for path in staged_directory.iterdir(): path.rename(original_directory / path.name)
            shutil.rmtree(parent)
            preserved.rename(parent)
            calls.append(str(staged))
            # The genuine writer rechecks both copied store hashes before issuing
            # its normal complete proof for these retained physical directories.
            return restore_stage(staged, *args, **kwargs)
        with patch.object(issue_assessment_recovery, 'restore_stage', side_effect=preserve_directories):
            recovery.restore(backup, self.state, install=self.install)
        self.assertEqual(len(calls), 1)
        directory = namespace / historical['path']
        self.assertEqual(issue._directory(os.stat(directory.parent)), tuple(historical['parent']))
        self.assertEqual(issue._directory(os.stat(directory)), tuple(historical['directory']))
        self.assertTrue(self.invoke('alternatives_next')['result']['output']['claim'])
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            [row] = ledger.db.execute("SELECT state,result FROM operations WHERE kind='issue_assessment_restore'").fetchall()
            proof = read_artifact(self.repo, row['result'])
            self.assertEqual(row['state'], 'complete')
            self.assertEqual((proof['parent'], proof['directory']), (historical['parent'], historical['directory']))
        self.assertEqual((self.native, self.engine.calls['start']), (2, 1))

    def test_restored_writer_holds_terminal_gate_while_public_disposal_is_held(self):
        self.engine.pause_after = 2
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        backup = self.base / 'writer-race-backup'
        recovery.backup(self.state, backup, install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        # Public disposal refuses before a writable gate; a terminal status
        # contender must serialize with the active restored assessment writer.
        writer_parent, writer_child = multiprocessing.Pipe()
        disposer_parent, disposer_child = multiprocessing.Pipe()
        for connection in (writer_parent, writer_child, disposer_parent, disposer_child):
            self.addCleanup(connection.close)
        original = alternatives.next_step
        def held_next(*args, **kwargs):
            writer_child.send(('writing', None))
            writer_child.recv()
            return original(*args, **kwargs)
        def writer():
            opened = []
            original_open = alternatives.issue_ledger
            def record(*args, **kwargs):
                value = original_open(*args, **kwargs)
                opened.append(value)
                return value
            try:
                with patch.object(alternatives, 'issue_ledger', side_effect=record), \
                        patch.object(alternatives, 'next_step', side_effect=held_next):
                    self.invoke('alternatives_next', key='restored-active-writer')
                for value in opened:
                    with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed'):
                        value.db.execute('SELECT 1')
                writer_child.send(('closed', len(opened)))
            except BaseException as error:
                writer_child.send(('error', repr(error)))
            finally:
                writer_child.close()
        def disposer():
            try:
                disposer_child.send(('started', None))
                self.invoke('alternatives_status', key='restored-status-contender')
                disposer_child.send(('unexpected_status', None))
            except (ValueError, FileNotFoundError) as error:
                disposer_child.send(('held', type(error).__name__))
            except BaseException as error:
                disposer_child.send(('error', repr(error)))
            finally:
                disposer_child.close()
        context = multiprocessing.get_context('fork')
        processes = [context.Process(target=writer), context.Process(target=disposer)]
        def reap():
            for process in processes:
                if process.pid is not None:
                    process.join(.1)
                    if process.is_alive(): process.terminate(); process.join(2)
                    process.close()
        self.addCleanup(reap)
        processes[0].start()
        self.assertTrue(writer_parent.poll(3))
        self.assertEqual(writer_parent.recv(), ('writing', None))
        with self.assertRaisesRegex(ValueError, 'terminal handles are not qualified'):
            self.invoke('issue_alternatives_dispose', key='active-disposal-refusal',
                status='artifacts/' + '0' * 64 + '.json')
        processes[1].start()
        self.assertTrue(disposer_parent.poll(3))
        self.assertEqual(disposer_parent.recv(), ('started', None))
        self.assertFalse(disposer_parent.poll(.05), 'terminal status raced the restored active writer')
        writer_parent.send('finish the original writer')
        self.assertTrue(writer_parent.poll(3))
        self.assertEqual(writer_parent.recv(), ('closed', 1))
        self.assertTrue(disposer_parent.poll(3))
        self.assertEqual(disposer_parent.recv()[0], 'held')
        for process in processes:
            process.join(3)
            self.assertEqual(process.exitcode, 0)
        namespace = Path(self.original['issue']['namespace'])
        self.assertEqual(len(list((namespace / 'issue-assessments').glob('*/issue.alignment.sqlite'))), 1)
        self.assertEqual((self.native, self.engine.calls['start']), (2, 1))


class IssueCallerDeadline(PublicFixture):
    def test_private_carrier_clips_every_authenticated_read_and_stays_out_of_payload(self):
        from prfix import issue_deadline
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertIsNone(issue_deadline.end())
        workflow = self.engine.started[0]
        derived = Path(workflow['intent']['derived_root'])
        original = (self.install / 'workflows/helper.yml').read_bytes()
        self.assertNotIn(b'caller-deadline:', original)
        self.assertEqual((derived / 'retained-source/issue-original-helper.yml').read_bytes(), original)
        self.assertIn(b'caller-deadline: original-context-v1', (derived / 'workflows/helper.yml').read_bytes())
        self.assertNotIn('caller_deadline', workflow['intent']['inputs'])
        self.assertEqual(self.native, 5)
        # Full Walk setup precedes this finite read protocol's original end.
        # All four phases below share that one carrier without renewal.
        self.deadline_reads = []
        envelopes = []
        def private(envelope):
            self.assertNotIn('caller_deadline', envelope['input']['payload'])
            envelopes.append((envelope['phase'], envelope['caller_deadline']['end_ns']))
        self.mutate_envelope = private
        self.caller_end_ns = time.monotonic_ns() + 4_000_000_000
        original_end = self.caller_end_ns
        self.assertTrue(self.invoke('alternatives_status', key='terminal')['result']['output']['complete'])
        self.assertIsNone(issue_deadline.end())
        self.assertEqual(self.invoke('alternatives_status', key='terminal', phase='reconcile')['outcome'], 'completed')
        self.assertIsNone(issue_deadline.end())
        self.assertIn('bindings', self.invoke('alternatives_status', key='terminal', phase='bindings'))
        self.assertIsNone(issue_deadline.end())
        self.assertFalse(self.invoke('alternatives_status', key='terminal', phase='validate_checkpoint')['valid'])
        self.assertIsNone(issue_deadline.end())
        phases = ['execute', 'reconcile', 'bindings', 'validate_checkpoint']
        self.assertEqual(envelopes, [(phase, original_end) for phase in phases])
        self.assertEqual({phase for phase, _, _ in self.deadline_reads}, set(phases))
        for phase, deadline, end in self.deadline_reads:
            self.assertEqual(end, original_end)
            self.assertLessEqual(deadline * 1_000_000_000, original_end, phase)

    def test_full_walk_setup_delay_precedes_the_original_read_end(self):
        dispatch = self.dispatch
        delayed = []
        def setup():
            value = dispatch()
            started = time.monotonic_ns()
            setup_end = started + 4_010_000_000
            while (remaining := setup_end - time.monotonic_ns()) > 0:
                threading.Event().wait(remaining / 1_000_000_000)
            delayed.append(time.monotonic_ns() - started)
            return value
        with patch.object(self, 'dispatch', side_effect=setup):
            self.test_private_carrier_clips_every_authenticated_read_and_stays_out_of_payload()
        self.assertEqual(len(delayed), 1)
        self.assertGreaterEqual(delayed[0], 4_010_000_000)

    def test_git_descendants_are_terminated_within_the_existing_original_caller_end(self):
        from prfix import issue_deadline
        self.engine.pause_after = 1
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        # Capture creates a child Git shim which spawns a child of its own.
        # The existing capture runner must kill their process group at expiry.
        binary = self.base / 'bin'; binary.mkdir()
        pidfile = self.base / 'descendant-pid'
        script = binary / 'git'
        # A shell builtin publishes the real child PID without cold Python
        # interpreter/subprocess imports consuming the original150ms command end.
        script.write_text("#!/bin/sh\nsleep 20 &\nprintf '%s\\n' \"$!\" > "
            + shlex.quote(str(pidfile)) + '\nwait\n')
        script.chmod(0o755)
        # Filesystem setup grants no command authority and must finish before
        # capturing this helper call's unchanged original150ms end.
        self.caller_end_ns = time.monotonic_ns() + 150_000_000
        started = time.monotonic()
        with patch.dict(os.environ, {'PATH': str(binary) + ':' + os.environ['PATH']}):
            with self.assertRaises(TimeoutError): self.invoke('alternatives_next')
        pid = int(pidfile.read_text())
        assert_descendant_exited(self, pid, started)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIsNone(issue_deadline.end())

    def test_git_fixture_setup_delay_precedes_the_original_command_end(self):
        # The actual command and descendant still run with only150ms. Delay
        # only this fixture's real chmod; do not replace production clocks,
        # capture, Popen, PID evidence, group termination or exit observation.
        chmod = Path.chmod
        delayed = []
        def setup(path, *args, **kwargs):
            if path != self.base / 'bin/git':
                return chmod(path, *args, **kwargs)
            self.assertNotIn('caller_end_ns', self.__dict__, 'command end captured before filesystem setup')
            started = time.monotonic_ns()
            value = chmod(path, *args, **kwargs)
            setup_end = started + 150_000_000
            while (remaining := setup_end - time.monotonic_ns()) > 0:
                threading.Event().wait(remaining / 1_000_000_000)
            self.assertNotIn('caller_end_ns', self.__dict__, 'filesystem setup consumed command authority')
            delayed.append(time.monotonic_ns() - started)
            return value
        with patch.object(Path, 'chmod', setup):
            self.test_git_descendants_are_terminated_within_the_existing_original_caller_end()
        self.assertEqual(len(delayed), 1)
        self.assertGreaterEqual(delayed[0], 150_000_000)

    def test_sqlite_wait_uses_original_end_and_cannot_renew_it(self):
        self.engine.pause_after = 1
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        namespace = Path(self.original['issue']['namespace'])
        path = namespace / 'runs' / (hashlib.sha256(self.plan['logical_run'].encode()).hexdigest() + '.sqlite')
        with closing(sqlite3.connect(path, isolation_level=None)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            self.caller_end_ns = time.monotonic_ns() + 100_000_000
            started = time.monotonic()
            with self.assertRaises((TimeoutError, sqlite3.OperationalError)):
                self.invoke('alternatives_next')
            self.assertLess(time.monotonic() - started, .8)
            writer.rollback()
        with self.assertRaises((TimeoutError, ValueError)):
            self.invoke('alternatives_next')

    def test_expiry_rolls_back_the_helper_result_and_retains_original_uncertainty(self):
        self.engine.pause_after = 1
        self.assertEqual((outcome := self.dispatch())['status'], 'waiting', outcome)
        self.caller_end_ns = time.monotonic_ns() + 180_000_000
        original = alternatives.next_step
        def delayed(*args, **kwargs):
            value = original(*args, **kwargs)
            time.sleep(.19)
            return value
        with patch.object(alternatives, 'next_step', side_effect=delayed):
            with self.assertRaises((TimeoutError, runtime_controls.RuntimeUnavailable)):
                self.invoke('alternatives_next', key='deadline-original-uncertainty')
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            rows = ledger.db.execute("SELECT state FROM operations WHERE kind='alternatives_next' ORDER BY rowid").fetchall()
            self.assertEqual(rows[-1][0], 'uncertain')
        # No second allowance or original start can be minted by this expiry.
        self.assertEqual((self.native, self.engine.calls['start']), (1, 1))


class RelocatedHost(unittest.TestCase):
    def test_relocated_host_imports_original_procedure_from_the_shipped_closure(self):
        self.install = runtime_package.stage(Path(self.enterContext(tempfile.TemporaryDirectory())) / 'installed')
        script = """import sys
sys.dont_write_bytecode = True
sys.path[:] = [sys.argv[1]] + [p for p in sys.path if 'cf-issue-' not in p and '/tests' not in p]
from cf_workflows import installed_issue_alternatives, issue_assessment_recovery
assert installed_issue_alternatives.WORKFLOW.endswith('issue-alternatives-repository.yml')
assert issue_assessment_recovery._CODEC.PROOF == 'issue-assessment-restore-v1'
"""
        completed = subprocess.run([__import__('sys').executable, '-I', '-B', '-c', script,
            str(self.install / 'host')], capture_output=True, timeout=5)
        self.assertEqual(completed.returncode, 0, completed.stderr.decode())


class DescendantObservation(unittest.TestCase):
    def test_descendant_exit_during_proc_read_is_gone_and_other_errors_propagate(self):
        child = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(20)'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        status = Path('/proc') / str(child.pid) / 'stat'
        original_read = Path.read_text
        errors = []
        def exit_before_read(path, *args, **kwargs):
            if path != status:
                return original_read(path, *args, **kwargs)
            with path.open('r') as stream:
                child.kill(); child.wait(timeout=1)
                try:
                    return stream.read()
                except OSError as error:
                    errors.append(error.errno)
                    raise
        try:
            with patch.object(Path, 'read_text', exit_before_read):
                assert_descendant_exited(self, child.pid, time.monotonic())
            self.assertEqual(errors, [errno.ESRCH])
            self.assertEqual(child.returncode, -signal.SIGKILL)
        finally:
            if child.poll() is None: child.kill()
            child.wait(timeout=1)
        for number in (errno.EACCES, errno.EIO):
            error = OSError(number, os.strerror(number))
            with self.subTest(errno=number), patch.object(Path, 'read_text', side_effect=error):
                with self.assertRaises(OSError) as raised:
                    assert_descendant_exited(self, child.pid, time.monotonic())
                self.assertIs(raised.exception, error)

    def test_descendant_exit_observer_joins_actual_sigkill_and_refuses_a_still_live_process(self):
        # Observe an actual live process before a separate owned thread sends
        # its one SIGKILL. No synthetic proc state or replacement Z is supplied.
        child = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(20)'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        observed, first_live = [], threading.Event()
        status = Path('/proc') / str(child.pid) / 'stat'
        original_read = Path.read_text
        def read(path, *args, **kwargs):
            value = original_read(path, *args, **kwargs)
            if path == status:
                observed.append(value.rsplit(')', 1)[1].split()[0])
                first_live.set()
            return value
        def kill_after_observation():
            if first_live.wait(1):
                os.kill(child.pid, signal.SIGKILL)
        killer = threading.Thread(target=kill_after_observation)
        killer.start()
        try:
            started = time.monotonic()
            with patch.object(Path, 'read_text', read):
                assert_descendant_exited(self, child.pid, started)
            self.assertLess(time.monotonic() - started, 1.0)
            self.assertTrue(observed and observed[0] != 'Z')
            self.assertEqual(observed[-1], 'Z')
        finally:
            first_live.set(); killer.join(1)
            if child.poll() is None: child.kill()
            child.wait(timeout=1)
        self.assertFalse(killer.is_alive())
        self.assertEqual(child.returncode, -signal.SIGKILL)

        # The same original one-second ceiling must still reject a live child.
        child = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(20)'],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with self.assertRaisesRegex(AssertionError, 'original observation ceiling'):
                assert_descendant_exited(self, child.pid, time.monotonic())
            self.assertIsNone(child.poll())
        finally:
            child.kill(); child.wait(timeout=1)
