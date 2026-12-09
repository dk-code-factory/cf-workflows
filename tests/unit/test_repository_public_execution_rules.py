"""Public repository execution decisions use literal caller and output records."""
import copy
from pathlib import Path
import os
import sys
import time
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, installed_drafting, installed_workflows


def proof():
    return {'version': 1, 'kind': 'repository-drafting-public-proof-v1',
        'plan': 'artifacts/' + 'a' * 64 + '.json', 'completion_operation': 'b' * 64,
        'plan_fingerprint': 'c' * 64, 'logical_run': 'public_original',
        'target_digest': 'd' * 64, 'input_digest': 'e' * 64,
        'reports': ['artifacts/' + 'f' * 64 + '.json']}


def transport():
    value = object.__new__(installed_workflows.RepositoryDraftingTransport)
    scope = {'version': 1, 'request_id': 'original-request', 'request_digest': '1' * 64,
        'skill': 'dk-commit-message', 'workspace': '/unit/workspace',
        'original_root': '/unit/install', 'original_digest': '2' * 64, 'host_digest': '3' * 64}
    value.context = {'skill': scope['skill'], 'scope': scope,
        'package_digest': scope['original_digest'], 'host_digest': scope['host_digest']}
    value._caller_deadline = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
        'end_ns': 2_000_000_000, 'scope': copy.deepcopy(scope)}
    return value


class RepositoryPublicExecutionRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('public execution rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_caller_deadline_shape_scope_and_expiry_refuse_before_resume_execute_or_reader(self):
        good = transport()
        with patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000):
            self.assertEqual(good.caller_end_ns(), 2_000_000_000)
            self.assertEqual(installed_drafting.check_proof(proof()), proof())
            for injury in ('missing', 'expired', 'foreign', 'type'):
                port = transport()
                if injury == 'missing': port._caller_deadline = None
                elif injury == 'expired': port._caller_deadline['end_ns'] = 1
                elif injury == 'foreign': port._caller_deadline['scope']['request_id'] = 'foreign'
                else: port._caller_deadline['end_ns'] = True
                for operation in (port.resume, lambda: port.execute({}),
                                  lambda: installed_drafting.current_draft(port, proof())):
                    with self.subTest(injury=injury, operation=operation), self.assertRaises(admission.AdmissionError) as caught:
                        operation()
                    self.assertTrue(caught.exception.path.startswith('caller_deadline'))

    def test_both_reader_families_refuse_expired_authority_before_capture_or_child(self):
        from cf_workflows import installed_repository_issue as issue
        for kind in ('draft', 'issue'):
            value = proof()
            if kind == 'issue':
                value.update(kind='repository-issue-public-proof-v1', publications=[])
            port = transport()
            port._caller_deadline['end_ns'] = 1
            with patch.object(installed_drafting, '_reader_process', side_effect=AssertionError('child start')), \
                 patch.object(issue, '_reader_process', side_effect=AssertionError('issue child start')):
                with self.subTest(kind=kind), self.assertRaises(admission.AdmissionError) as caught:
                    (installed_drafting.current_draft if kind == 'draft' else issue.current_issue)(port, value)
                self.assertEqual(caught.exception.path, 'caller_deadline')

    def test_common_reader_bounds_envelopes_environment_and_final_source_checks(self):
        from cf_workflows import dk_pr_fix, derived_package
        for family in ('drafting', 'issue'):
            port = Mock()
            port.caller_end_ns.return_value = 123456789
            root, workspace = Path('/unit/install'), Path('/unit/workspace')
            helper = 'repository_' + family + '_read.py'
            reader = object.__new__(installed_drafting._CapturedReader)
            reader.transport, reader.root, reader.workspace = port, root, workspace
            reader.workflow = {'intent': {'inputs': {'request': 'requests/' + 'a' * 64 + '.json'}}}
            reader.before = ({'workflows/helpers/' + helper: (0o644, b'fixed')}, set())
            reader.identity, reader.config = {'original': True}, b'config'
            kind = 'repository-' + family + '-reader-v1'
            process = Mock(return_value=admission.canonical({'version': 1, 'kind': kind,
                'result': {'SCRIPTED': True}, 'landlock_abi': 3}))
            with patch.object(dk_pr_fix, 'state_namespace', return_value=Path('/unit/state')), \
                 patch.dict('os.environ', {'PYTHONPATH': '/foreign', 'GH_TOKEN': 'secret'}, clear=True):
                self.assertEqual(reader.read(helper, kind, proof(), 'github.com/owner/repo', process=process),
                                 {'SCRIPTED': True})
                argv, payload = process.call_args.args
                options = process.call_args.kwargs
                self.assertEqual(argv[-1], str(root / 'workflows/helpers' / helper))
                self.assertEqual(admission.load_json(payload), {'version': 1, 'kind': kind,
                    'request': reader.workflow['intent']['inputs']['request'], 'proof': proof()})
                self.assertEqual(options['end_ns'], 123456789)
                self.assertNotIn('PYTHONPATH', options['environment'])
                self.assertNotIn('GH_TOKEN', options['environment'])
                process.reset_mock()
                reader.workflow['intent']['inputs']['request'] = 'x' * (1 << 20)
                with self.assertRaisesRegex(admission.AdmissionError, 'reader input exceeds bound'):
                    reader.read(helper, kind, proof(), 'github.com/owner/repo', process=process)
                process.assert_not_called()
            port.engine.package_identity.return_value = reader.identity
            with patch.object(derived_package, '_files', return_value=reader.before), \
                 patch.object(admission, 'read_file', return_value=reader.config):
                reader.finish()
            with patch.object(derived_package, '_files', return_value=({}, set())), \
                 patch.object(admission, 'read_file', return_value=reader.config):
                with self.subTest(family=family), self.assertRaisesRegex(admission.AdmissionError,
                        'captured original source changed during read'):
                    reader.finish()

    def test_repository_outputs_reject_readiness_types_and_incomplete_proofs_before_reader(self):
        port = transport()
        base = {'complete': True, 'ready': False, 'provisional': False, 'repository_drafting': proof()}
        with patch.object(installed_drafting, 'current_draft') as read:
            for change in ({'ready': True}, {'ready': 0}, {'complete': 1}, {'provisional': 0},
                           {'provisional': True}, {'complete': False}):
                outputs = {**base, **change}
                with self.subTest(change=change), self.assertRaises(admission.AdmissionError):
                    port._outputs({'outputs': outputs})
            for outputs in (None, {}, {**base, 'local_draft': {'title': 'injected'}}):
                with self.subTest(outputs=outputs), self.assertRaises(admission.AdmissionError):
                    port._outputs({'outputs': outputs})
            read.assert_not_called()
            for provisional in (False, True):
                incomplete = {'complete': False, 'ready': False, 'provisional': provisional,
                              'repository_drafting': None}
                self.assertEqual(port._outputs({'outputs': incomplete}),
                    {key: incomplete[key] for key in ('complete', 'ready', 'provisional')})
            read.assert_not_called()
            stop = BaseException('completed proof reached original reader dependency')
            read.side_effect = stop
            with self.assertRaises(BaseException) as reached:
                port._outputs({'outputs': base})
            self.assertIs(reached.exception, stop)
            read.assert_called_once_with(port, base['repository_drafting'])

    def test_proof_coordinates_are_closed_and_typed_before_any_caller_or_source_read(self):
        port = Mock(spec=['caller_end_ns'])
        self.assertEqual(installed_drafting.check_proof(proof()), proof())
        changes = ({'version': True}, {'kind': 'foreign'}, {'plan': '/requested/file'},
            {'completion_operation': 'foreign'}, {'plan_fingerprint': 'F' * 64},
            {'logical_run': '../foreign'}, {'target_digest': None}, {'input_digest': 1},
            {'reports': []}, {'reports': proof()['reports'] * 2}, {'reports': ['../report']},
            {'local_draft': {'title': 'injected'}})
        for change in changes:
            with self.subTest(change=change), self.assertRaises(admission.AdmissionError):
                installed_drafting.current_draft(port, {**proof(), **change})
        port.caller_end_ns.assert_not_called()
    def test_selector_refusal_precedes_child_and_expired_setup_cannot_launch(self):
        import selectors
        import subprocess
        with patch.object(selectors,'DefaultSelector',side_effect=OSError('selector unavailable')), \
                patch.object(subprocess,'Popen',side_effect=AssertionError('child before setup')):
            with self.assertRaisesRegex(OSError,'selector unavailable'):
                installed_drafting._reader_process([sys.executable,'-c','pass'],b'{}',workspace=os.getcwd(),
                    environment={'PATH':os.defpath},end_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+1_000_000_000)
        closed = []
        class Spent:
            def close(self):closed.append(True)
        with patch.object(selectors,'DefaultSelector',return_value=Spent()), \
                patch('time.clock_gettime_ns',side_effect=[1,2_000_000_000]), \
                patch.object(subprocess,'Popen',side_effect=AssertionError('expired setup launch')):
            with self.assertRaises(TimeoutError):
                installed_drafting._reader_process([sys.executable,'-c','pass'],b'{}',workspace=os.getcwd(),
                    environment={'PATH':os.defpath},end_ns=1_000_000_000)
        self.assertEqual(closed,[True])
