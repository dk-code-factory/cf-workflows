"""Installed policy projection and applied-assessment identity rules over memory ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix as _helpers  # noqa: F401 (installed production helper import path)
from cf_workflows import splitting as library
from prfix import splitting
from prfix.core import canonical

PR = 'https://github.com/owner/repo/pull/7'
TASK = {'id': 'split-task', 'kind': 'task', 'skill': 'assess-scope', 'splitting': 'dk-pr-split',
        'prompts': [{'id': 'policy', 'slot': 'cleanup', 'text': 'Explain every boundary.'}],
        'policy': {'requirements': ['Preserve authors.']}, 'required': True}


def evidence():
    claim = {'id': 'claim-1', 'state': 'complete', 'agent': 'agent-1', 'task': TASK['id'],
             'coverage': 'coverage-1', 'assignment': 'assignment-1', 'report': 'report-1'}
    report = {'deliverables': {'split': {'outcome': 'keep'}}}
    return {'claim': claim, 'assignment': {'claim': claim['id'], 'task': copy.deepcopy(TASK)},
            'wrapper': {'claim': claim['id'], 'agent': claim['agent'], 'report': report},
            'accepted': {'task': claim['task'], 'kind': TASK['kind'], 'agent': claim['agent'],
                         'fingerprint': claim['coverage'], 'report': canonical(report).decode()},
            'operation': {'claim': claim['id'], 'coverage': claim['coverage']}}


def applied_coverage(records, task=None):
    ledger = Mock(spec=['root', 'db'])
    ledger.root = Path('/unit/repository')
    ledger.db = Mock(spec=['execute'])
    def execute(query, args):
        if query == 'SELECT * FROM claims WHERE id=?' and args == ('claim-1',):
            return Mock(spec=['fetchone'], fetchone=Mock(return_value=records['claim']))
        if query == 'SELECT * FROM accepted_reports WHERE reference=?' and args == ('report-1',):
            return Mock(spec=['fetchone'], fetchone=Mock(return_value=records['accepted']))
        raise AssertionError('undeclared record query: ' + query)
    ledger.db.execute.side_effect = execute
    def read(root, reference):
        if root != ledger.root or reference not in ('assignment-1', 'report-1'):
            raise AssertionError('undeclared artifact reference')
        return copy.deepcopy(records['assignment' if reference == 'assignment-1' else 'wrapper'])
    with patch.object(splitting, 'read_artifact', side_effect=read):
        return splitting._applied_coverage(ledger, task or copy.deepcopy(TASK), records['operation'])


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('split policy rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class PolicyProjectionRules(IsolatedRules):
    def test_final_admitted_policy_text_is_never_replaced_by_original_option(self):
        for final in (['Preserve every author.'], [], ['Original policy.', 'Assess every commit.']):
            projected = {'preflight': 'admitted', 'inputs': {'settings': {}},
                         'snapshot': {'permissions': {'push': {'effective': False}}}}
            if final:
                projected['inputs']['prompts'] = [{'id': 'policy-' + str(n), 'slot': 'cleanup',
                    'target': 'inspect-commits', 'text': text} for n, text in enumerate(final)]
            original = copy.deepcopy(projected)
            with self.subTest(final=final), patch.object(library.dk_pr_fix, 'preflight', return_value=projected) as port:
                result = library.installed('dk-commit-split', request={'pr': PR}, configuration=None,
                    deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]),
                    options={'policy': {'prompt': 'Original policy.'}})
            self.assertEqual([p['text'] for p in result['inputs'].get('prompts', [])], final)
            self.assertEqual(result['inputs'].get('prompts'), original['inputs'].get('prompts'))
            self.assertNotIn('splitting', result['inputs']['settings'])
            self.assertEqual(port.call_args.kwargs['invocation']['prompts'], [{
                'id': 'commit-policy', 'slot': 'cleanup', 'target': 'inspect-commits', 'text': 'Original policy.'}])

    def test_null_policy_has_no_prompt_and_unsupported_authority_or_raw_settings_refuse(self):
        forwarded = {'preflight': 'admitted', 'inputs': {'settings': {}},
                     'snapshot': {'permissions': {'push': {'effective': False}}}}
        with patch.object(library.dk_pr_fix, 'preflight', return_value=forwarded) as port:
            result = library.installed('dk-commit-split', request={'pr': PR}, configuration=None,
                deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]), options={'policy': None})
            self.assertNotIn('prompts', result['inputs'])
            self.assertNotIn('splitting', result['inputs']['settings'])
            self.assertIsNone(port.call_args.kwargs['invocation'])
            port.reset_mock()
            for extra, path in (({'options': {'policy': {'skill': 'fixture:policy'}}}, 'options.policy'),
                                ({'invocation': {'prompts': []}}, 'invocation'),
                                ({'options': {'surprise': True}}, 'options.surprise')):
                with self.subTest(path=path):
                    result = library.installed('dk-commit-split', request={'pr': PR}, configuration=None,
                        deployment={}, repository=Path('/unit/repository'), transport=Mock(spec=[]), **extra)
                    self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
            port.assert_not_called()
        self.assertIsNone(splitting.settings({}, 'dk-commit-split')[0]['policy'])
        for value in (None, {'prompt': 'Unassessed raw policy.'}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'policy'):
                splitting.settings({'settings': {'splitting': {'dk-commit-split': {'policy': value}}}},
                                   'dk-commit-split')


class AppliedCoverageRules(IsolatedRules):
    def test_reuse_requires_same_governing_task_but_required_does_not_change_analysis(self):
        self.assertEqual(applied_coverage(evidence()), 'coverage-1')
        task = copy.deepcopy(TASK)
        task['required'] = False
        self.assertEqual(applied_coverage(evidence(), task), 'coverage-1')
        for key, value in (('prompts', [{'id': 'policy', 'slot': 'cleanup', 'text': 'Preserve complete series.'}]),
                           ('policy', {'requirements': ['Explain ownership.']}), ('kind', 'review'),
                           ('skill', 'inspect-commits')):
            task = copy.deepcopy(TASK)
            task[key] = value
            with self.subTest(key=key):
                self.assertIsNone(applied_coverage(evidence(), task))

    def test_original_complete_claim_and_matching_assignment_are_required(self):
        mutations = [lambda r: r.update(claim=None), lambda r: r['claim'].update(state='running'),
            lambda r: r['claim'].update(agent=None), lambda r: r['claim'].update(task='foreign-task'),
            lambda r: r['claim'].update(coverage='foreign-coverage'),
            lambda r: r['assignment'].update(claim='foreign-claim'),
            lambda r: r['assignment'].update(task=None),
            lambda r: r['assignment']['task'].update(id='foreign-task')]
        self.assertEqual(applied_coverage(evidence()), 'coverage-1')
        for mutate in mutations:
            records = evidence()
            mutate(records)
            with self.subTest(records=records), self.assertRaisesRegex(ValueError, 'original'):
                applied_coverage(records)

    def test_original_agent_report_and_accepted_fingerprint_must_agree(self):
        mutations = [lambda r: r['wrapper'].update(claim='foreign-claim'),
            lambda r: r['wrapper'].update(agent='foreign-agent'), lambda r: r.update(accepted=None),
            lambda r: r['accepted'].update(task='foreign-task'), lambda r: r['accepted'].update(kind='review'),
            lambda r: r['accepted'].update(agent='foreign-agent'),
            lambda r: r['accepted'].update(fingerprint='foreign-coverage'),
            lambda r: r['wrapper'].update(report={'deliverables': {}})]
        self.assertEqual(applied_coverage(evidence()), 'coverage-1')
        for mutate in mutations:
            records = evidence()
            mutate(records)
            with self.subTest(records=records), self.assertRaisesRegex(ValueError, 'original agent report'):
                applied_coverage(records)
