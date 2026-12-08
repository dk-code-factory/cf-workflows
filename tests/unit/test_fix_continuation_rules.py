"""Continuation, occurrence identity and completion decisions with memory inputs."""
from contextlib import nullcontext
import copy
import importlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helper path only)
import action
from prfix import app
from prfix.core import Ledger, continuations

compiler = importlib.import_module('prfix.prepare')
PR_URL = 'https://github.com/owner/repo/pull/7'
AUTH = {'request_id': 'continue-1', 'instruction': 'Continue this occurrence once.', 'source': 'chat:7'}


def grant(**changes):
    return {'name': 'occurrence:reader', 'amount': 1, 'authorization': dict(AUTH), **changes}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('continuation rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class OccurrenceRules(IsolatedRules):
    def compile(self, tasks=(), finalizers=(), **controls):
        adapters = {name: {'kind': kind, 'definition': 'leaf', 'writes': False,
                           'assignment': 'Perform the selected ' + name + ' task.'}
                    for name, kind in (('read-feedback', 'inspection'), ('summarize', 'description'),
                                       ('assess-scope', 'scope'), ('inspect-commits', 'inspection'))}
        values = {'tasks': list(tasks), 'finalizers': list(finalizers), 'reviewers': [], 'resources': [],
                  'adapters': adapters, 'turns': 8, 'limits': {'review_cycles': 1}, **controls}
        # These are the compiler's external asset/capture/storage ports. Selection
        # parsing, occurrence identity, option validation and plan construction run unchanged.
        with patch.object(Path, 'resolve', lambda path, **kwargs: path), \
                patch.object(compiler, 'state_directory'), patch.object(compiler, 'Ledger'), \
                patch.object(compiler, '_helper_manifest', return_value={}), \
                patch('prfix.capture.capture', return_value={'head': 'a' * 40}), \
                patch('prfix.capture.resource_digests', return_value={}), \
                patch.object(compiler, 'artifact', side_effect=lambda root, plan: plan):
            return compiler.prepare(Path('/unit/repository'),
                {'pr': PR_URL, 'instructions': 'Fix the selected issue.', 'authorizations': {}},
                values, 'execution', provider=Mock(),
                definitions={role: b'name: literal\ninstructions: Perform the task.\n'
                             for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')})['plan']

    def test_reordering_and_unrelated_insertions_preserve_each_repeated_occurrence(self):
        first = self.compile(['read-feedback', 'summarize', 'summarize'], ['summarize'])
        reordered = self.compile(['summarize', ['read-feedback', 'assess-scope'], 'summarize'], ['summarize'])
        for skill in ('read-feedback', 'summarize'):
            before = [task['id'] for task in first['tasks'] if task['skill'] == skill]
            after = [task['id'] for task in reordered['tasks'] if task['skill'] == skill]
            self.assertEqual(before, after)
            self.assertEqual(len(set(before)), len(before))
        self.assertEqual(len([task for task in first['tasks'] if task['skill'] == 'summarize']), 3)

    def test_instructions_options_and_phase_bind_occurrences_but_aliases_keep_identity(self):
        original = self.compile(['read-feedback'])['tasks'][0]['id']
        alias = self.compile(['dk-workflows:dk-pr-feedback-read'])['tasks'][0]['id']
        self.assertEqual(original, alias)
        for call in ({'task': 'read-feedback', 'instructions': 'Inspect the migration.'},
                     {'task': 'read-feedback', 'options': {'scope': 'migration'}}):
            with self.subTest(call=call):
                self.assertNotEqual(self.compile([call])['tasks'][0]['id'], original)
        self.assertNotEqual(self.compile(finalizers=['read-feedback'])['tasks'][0]['id'], original)

    def test_empty_task_and_finalizer_selections_compile_without_implicit_review(self):
        for name, tasks, finalizers, count in (('empty', [], [], 0), ('custom', ['summarize'], [], 1),
                                              ('finalizer', [], ['inspect-commits'], 1)):
            with self.subTest(plan=name):
                plan = self.compile(tasks, finalizers)
                self.assertEqual(len(plan['tasks']), count)
                self.assertFalse(any(task['kind'] in ('review', 'verification') for task in plan['tasks']))


class ContinuationRules(IsolatedRules):
    def test_valid_grants_preserve_input_order_and_identical_replays(self):
        second = grant(name='occurrence:other', amount=10,
                       authorization={**AUTH, 'request_id': 'continue-2'})
        values = [grant(), second, grant()]
        self.assertEqual(continuations(values), values)
        self.assertEqual(continuations([]), [])
        self.assertEqual(len(continuations([grant()] * 64)), 64)

    def test_invalid_shapes_authority_and_amounts_are_rejected_without_storage(self):
        for value in (None, {}, [grant()] * 65, [None], [{**grant(), 'extra': True}],
                      [dict(name='reader', amount=1)], [grant(name='')],
                      [grant(authorization={})], [grant(authorization={**AUTH, 'source': ''})],
                      *([grant(amount=amount)] for amount in (0, 11, -1, True, 1.0, '1'))):
            with self.subTest(value=value), self.assertRaises(ValueError):
                continuations(value)

    def test_conflicting_replay_and_mismatched_authorization_identity_fail_before_writes(self):
        with self.assertRaisesRegex(ValueError, 'identity conflict'):
            continuations([grant(), grant(amount=2)])
        ledger = object.__new__(Ledger)
        ledger.extend_many = Mock(return_value=[grant()])
        self.assertEqual(ledger.extend(AUTH['request_id'], 'occurrence:reader', 1, AUTH), grant())
        ledger.extend_many.assert_called_once_with([grant()])
        ledger.extend_many.reset_mock()
        with self.assertRaisesRegex(ValueError, 'identity differs'):
            ledger.extend('another-request', 'occurrence:reader', 1, AUTH)
        ledger.extend_many.assert_not_called()


class SupersessionRules(IsolatedRules):
    def ledger(self):
        ledger = Mock(spec=['reserve', 'transaction', 'db'])
        ledger.transaction.return_value = nullcontext()
        return ledger

    def test_writers_never_supersede_an_unfinished_original(self):
        ledger = self.ledger()
        with self.assertRaisesRegex(ValueError, 'resume its originating engine execution$'):
            app.supersede(ledger, {'id': 'writer', 'writes': True}, 'original-claim')
        ledger.reserve.assert_not_called()
        ledger.transaction.assert_not_called()
        ledger.db.execute.assert_not_called()
        # The same rule admits a read-only replacement through the retained-grant port.
        app.supersede(ledger, {'id': 'reader', 'writes': False}, 'original-claim')
        ledger.reserve.assert_called_once_with('occurrence:reader', 'original-claim', 0)
        ledger.transaction.assert_called_once_with()
        ledger.db.execute.assert_called_once_with(
            "UPDATE claims SET state='superseded' WHERE id=? AND state IN ('claimed','incomplete')",
            ('original-claim',))

    def test_exhausted_grants_explain_continuation_and_other_errors_propagate(self):
        ledger = self.ledger()
        for error, message in ((ValueError('allowance exhausted'), 'grant an explicit continuation'),
                               (ValueError('corrupt reservation identity'), 'corrupt reservation identity')):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, message):
                ledger.reserve.side_effect = error
                app.supersede(ledger, {'id': 'reader', 'writes': False}, 'claim')
        ledger.transaction.assert_not_called()
        ledger.db.execute.assert_not_called()


class CompletionRules(IsolatedRules):
    def test_complete_selected_work_can_settle_without_merge_readiness(self):
        result = {'complete': True, 'ready': False, 'provisional': {'provisional': False},
                  'missing': [], 'unresolved': [], 'blockers': ['independent review is not selected']}
        self.assertTrue(action._completion_settled(result))
        result['complete'] = False
        self.assertFalse(action._completion_settled(result))

    def test_only_settled_provisional_or_alignment_analysis_can_end_an_incomplete_plan(self):
        result = {'complete': False, 'ready': False, 'missing': [], 'unresolved': [],
                  'provisional': {'provisional': True}, 'withheld': ['head-bound-work']}
        self.assertTrue(action._completion_settled(result))
        aligned = {**result, 'provisional': {'provisional': False}, 'withheld': ['current_alignment']}
        self.assertTrue(action._completion_settled(aligned))
        for changes in ({'missing': ['selected-analysis']}, {'unresolved': ['finding']},
                        {'provisional': {'provisional': False}}):
            with self.subTest(changes=changes):
                self.assertFalse(action._completion_settled({**result, **changes}))
        no_analysis = copy.deepcopy(result)
        del no_analysis['missing']
        self.assertFalse(action._completion_settled(no_analysis))
