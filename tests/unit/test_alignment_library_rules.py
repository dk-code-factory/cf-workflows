"""Library alignment validation and dependency rules over literal values and record reads."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import alignment

HEAD, OLD = 'a' * 40, 'b' * 40
PR = {'url': 'https://github.com/owner/repo/pull/7', 'number': 7}
REQUEST = {'id': 'r1', 'source': 'chat:r1', 'instruction': 'Compare the retry design again.',
           'skill': alignment.DIRECT_SKILL, 'origin': 'user'}
FINDING = {'id': 'F1', 'pr': PR['url'], 'head': HEAD, 'fingerprint': 'f' * 64,
           'session': 'reviewer-1', 'text': 'Retries ignore the deadline.'}
VERIFICATION = {'finding': 'F1', 'head': HEAD, 'fingerprint': 'f' * 64,
                'disposition': 'confirmed', 'session': 'verifier-1'}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('alignment library rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class PartialComments(RuleCase):
    def check(self, finding=None, verification=None, *, current=True, permissions=None, publications=()):
        return alignment.partial_comment(FINDING if finding is None else finding,
            VERIFICATION if verification is None else verification,
            snapshot={'pr': PR, 'head': HEAD, 'identities': {'current': current, 'pin': HEAD}},
            permissions={'post_findings': {'effective': True}} if permissions is None else permissions,
            publications=publications)

    def test_provisional_identity_blocks_until_reconciled(self):
        self.assertEqual(self.check(current=False)['reasons'], ['provisional'])
        self.assertEqual(self.check(), {'finding': 'F1', 'eligible': True, 'event': 'COMMENT', 'reasons': [],
                                        'clean_review': False, 'approve': False, 'ready': False})

    def test_each_own_check_withholds_the_finding(self):
        cases = {
            'other_pr': ({**FINDING, 'pr': 'https://github.com/owner/repo/pull/8'}, None, None, ()),
            'stale_head': ({**FINDING, 'head': OLD}, {**VERIFICATION, 'head': OLD}, None, ()),
            'stale_verification': (None, {**VERIFICATION, 'fingerprint': 'e' * 64}, None, ()),
            'unverified': (None, {**VERIFICATION, 'disposition': 'uncertain'}, None, ()),
            'not_independent': (None, {**VERIFICATION, 'session': 'reviewer-1'}, None, ()),
            'permission': (None, None, {'post_findings': {'effective': False}}, ()),
            'uncertain_publication': (None, None, None, [{'findings': ['F1'], 'state': 'pending'}]),
            'already_prepared': (None, None, None, [{'findings': ['F1'], 'state': 'prepared'}]),
            'already_applied': (None, None, None, [{'findings': ['F1'], 'state': 'applied'}]),
        }
        for reason, (finding, verification, permissions, publications) in cases.items():
            with self.subTest(reason=reason):
                result = self.check(finding, verification, permissions=permissions, publications=publications)
                self.assertEqual(result['reasons'], [reason])
                self.assertFalse(result['eligible'])
                self.assertFalse(result['clean_review'])
        self.assertTrue(self.check(publications=[{'findings': ['F1'], 'state': 'not_applied'},
                                                {'findings': ['F2'], 'state': 'pending'}])['eligible'])

    def test_finding_and_verification_shapes_and_independent_identity_are_required(self):
        for finding, verification in (([], VERIFICATION), (FINDING, None), (FINDING, [])):
            with self.subTest(finding=finding, verification=verification):
                with self.assertRaisesRegex(alignment.AlignmentError, 'objects'):
                    alignment.partial_comment(finding, verification, snapshot={}, permissions={})
        for changes in ({'finding': 'F2'}, {'head': OLD}, {'session': None}, {'session': ''}):
            self.assertFalse(self.check(verification={**VERIFICATION, **changes})['eligible'])
        for permissions in ({}, {'post_findings': True}, {'post_findings': {'effective': 1}}):
            self.assertEqual(self.check(permissions=permissions)['reasons'], ['permission'])
        self.assertTrue(self.check(finding={**FINDING, 'pr': PR['url'].upper()})['eligible'])


class ValueRules(RuleCase):
    def test_only_exact_direct_user_requests_authorize_reanalysis(self):
        self.assertEqual(alignment.direct_request(copy.deepcopy(REQUEST)), REQUEST)
        for value in (None, [], {**REQUEST, 'origin': 'agent'},
                      {**REQUEST, 'skill': 'cf-workflows:dk-pr-alternatives'},
                      {**REQUEST, 'extra': True}, {key: value for key, value in REQUEST.items() if key != 'source'}):
            with self.subTest(value=value):
                with self.assertRaises(alignment.AuthorizationRequired):
                    alignment.direct_request(value)
        for field in ('id', 'source', 'instruction'):
            for invalid in ('', '  ', None, 'bad\0text'):
                with self.assertRaises(alignment.AlignmentError):
                    alignment.direct_request({**REQUEST, field: invalid})

    def test_stage_keys_require_stable_decisions_only_where_applicable(self):
        for stage in alignment.STAGES:
            if stage in ('comparison', 'selection'):
                self.assertEqual(alignment.key(stage, 'retry_1'), stage + ':retry_1')
                for invalid in (None, '', '../retry', 'has space', 'a' * 101):
                    with self.assertRaisesRegex(alignment.AlignmentError, 'stable decision ID'):
                        alignment.key(stage, invalid)
            else:
                self.assertEqual(alignment.key(stage), stage)
                with self.assertRaisesRegex(alignment.AlignmentError, 'only comparison and selection'):
                    alignment.key(stage, 'retry')
        with self.assertRaisesRegex(alignment.AlignmentError, 'unknown'):
            alignment.key('unknown')

    def test_heads_require_full_sha1_or_sha256_object_ids(self):
        for valid in ('a' * 40, '0' * 64):
            self.assertEqual(alignment._head(valid), valid)
        for invalid in ('main', 'a' * 39, 'a' * 41, 'a' * 63, 'A' * 40, None):
            with self.assertRaisesRegex(alignment.AlignmentError, 'full object ID'):
                alignment._head(invalid)

    def test_record_paths_hash_run_text_and_separate_scopes(self):
        logical_run = '../../some run'
        name = hashlib.sha256(logical_run.encode()).hexdigest()
        self.assertEqual(alignment.ledger_path('/state', logical_run), Path('/state/runs') / (name + '.alignment.sqlite'))
        self.assertEqual(alignment.ledger_path('/state', logical_run, 'whole-problem'),
                         Path('/state/runs') / (name + '.whole-problem.alignment.sqlite'))
        with self.assertRaisesRegex(alignment.AlignmentError, 'scope'):
            alignment.ledger_path('/state', logical_run, 'unknown')
        with self.assertRaises(alignment.AlignmentError):
            alignment.ledger_path('/state', '')
        self.assertEqual(alignment.pr_run(PR['url']), alignment.pr_run(PR['url'].upper()))
        self.assertNotEqual(alignment.pr_run(PR['url']), alignment.pr_run(PR['url'] + '8'))


class ResultRules(RuleCase):
    def test_valid_native_results_cover_every_stage(self):
        valid = {'assessment': {'purpose': 'Bound retries.'},
                 'inventory': {'decisions': [{'id': 'retry', 'questionable': True}, {'id': 'cache', 'questionable': False}]},
                 'comparison': {'solutions': [{'id': 'retain'}]}, 'selection': {'choice': None},
                 'interactions': {'compatible': False}, 'alignment': {'alignment': 'aligned', 'reason': 'Current.'},
                 'verification': {'disposition': 'rejected', 'reason': 'Independent.'}}
        for stage, value in valid.items():
            self.assertEqual(alignment._validate(stage, value), value)
        for value in ('aligned', 'uncertain', 'mismatch'):
            result = {'alignment': value, 'reason': 'Current.', 'required_changes': 'Use shared scheduling.'}
            self.assertEqual(alignment._validate('alignment', result), result)
        for disposition in ('confirmed', 'rejected', 'uncertain'):
            result = {'disposition': disposition, 'reason': 'Independent.', 'required_changes': 'Use shared scheduling.'}
            self.assertEqual(alignment._validate('verification', result), result)

    def test_inventory_requires_unique_stable_decisions_and_boolean_questionability(self):
        for decisions in (None, {}, [{'id': 'retry', 'questionable': True}] * 2,
                          [{'id': '../retry', 'questionable': True}], [None],
                          [{'id': 'retry', 'questionable': 1}], [{'id': 'retry'}]):
            with self.subTest(decisions=decisions):
                with self.assertRaises(alignment.AlignmentError):
                    alignment._validate('inventory', {'decisions': decisions})
        self.assertEqual(alignment._validate('inventory', {'decisions': []}), {'decisions': []})

    def test_comparison_selection_and_interactions_require_declared_result_fields(self):
        invalid = {'comparison': ({}, {'solutions': []}, {'solutions': [None]}, {'solutions': [{'id': 1}]}),
                   'selection': ({}, {'choice': 1}),
                   'interactions': ({}, {'compatible': 1}, {'compatible': 'true'})}
        for stage, cases in invalid.items():
            for result in cases:
                with self.subTest(stage=stage, result=result):
                    with self.assertRaises(alignment.AlignmentError):
                        alignment._validate(stage, result)
        self.assertEqual(alignment._validate('selection', {'choice': 'retain'}), {'choice': 'retain'})

    def test_alignment_and_verification_require_reasons_and_confirmed_change_text(self):
        for stage, field, choice in (('alignment', 'alignment', 'mismatch'),
                                     ('verification', 'disposition', 'confirmed')):
            for result in ({}, {field: 'unknown', 'reason': 'Checked.'}, {field: choice},
                           {field: choice, 'reason': ' '}, {field: choice, 'reason': 'Checked.'},
                           {field: choice, 'reason': 'Checked.', 'required_changes': ''}):
                with self.subTest(stage=stage, result=result):
                    with self.assertRaises(alignment.AlignmentError):
                        alignment._validate(stage, result)
        for stage in alignment.STAGES:
            with self.assertRaisesRegex(alignment.AlignmentError, 'object'):
                alignment._validate(stage, [])


class ReadRecords:
    """Only latest-record reads are replaced; production rules run directly."""
    _need = alignment.Records._need
    questionable = alignment.Records.questionable
    dependencies = alignment.Records.dependencies
    binding = alignment.Records.binding
    def __init__(self, retained):
        self.retained = copy.deepcopy(retained)

    def latest(self, stage_key):
        return self.retained.get(stage_key)


def retained():
    return {'assessment': {'reference': 'assessment@op1', 'result': {'purpose': 'Bound retries.'}},
            'inventory': {'reference': 'inventory@op2', 'result': {'decisions': [
                {'id': 'retry', 'questionable': True}, {'id': 'cache', 'questionable': False}]}},
            'comparison:retry': {'reference': 'comparison:retry@op3', 'result': {'solutions': [{'id': 'retain'}]}},
            'selection:retry': {'reference': 'selection:retry@op4', 'result': {'choice': 'retain'},
                                'dependencies': {'comparison': 'comparison:retry@op3'}},
            'interactions': {'reference': 'interactions@op5', 'result': {'compatible': True}},
            'alignment': {'reference': 'alignment@op6', 'result': {'alignment': 'mismatch'}}}


class DependencyRules(RuleCase):
    def test_missing_upstream_stages_block_and_only_questionable_decisions_are_compared(self):
        with self.assertRaisesRegex(alignment.AlignmentError, 'assessment must complete first'):
            ReadRecords({}).dependencies('inventory')
        records = ReadRecords(retained())
        self.assertEqual(records.questionable(), ['retry'])
        for decision in ('cache', 'unknown'):
            with self.assertRaisesRegex(alignment.AlignmentError, 'questionable inventoried decision'):
                records.dependencies('comparison', decision)
        self.assertEqual(records.dependencies('selection', 'retry'),
                         {'assessment': 'assessment@op1', 'comparison': 'comparison:retry@op3'})

    def test_sibling_inventory_changes_do_not_rebind_an_existing_comparison(self):
        records = ReadRecords(retained())
        original = records.binding('comparison', 'retry', inputs={}, head=HEAD)
        records.retained['inventory']['result']['decisions'].append({'id': 'storage', 'questionable': True})
        self.assertEqual(records.binding('comparison', 'retry', inputs={}, head=OLD), original)
        records.retained['inventory']['result']['decisions'][0]['reason'] = 'New guidance.'
        self.assertNotEqual(records.binding('comparison', 'retry', inputs={}, head=HEAD), original)

    def test_unsettled_choices_incompatible_interactions_and_nonmismatches_block_dependents(self):
        records = ReadRecords(retained())
        self.assertEqual(records.dependencies('interactions')['selections'],
                         {'retry': {'choice': 'retain', 'comparison': 'comparison:retry@op3'}})
        records.retained['selection:retry']['result']['choice'] = None
        with self.assertRaisesRegex(alignment.AlignmentError, 'no settled choice'):
            records.dependencies('interactions')
        records.retained['interactions']['result']['compatible'] = False
        with self.assertRaisesRegex(alignment.AlignmentError, 'incompatible'):
            records.dependencies('alignment')
        records.retained['alignment']['result']['alignment'] = 'aligned'
        with self.assertRaisesRegex(alignment.AlignmentError, 'requires a mismatch'):
            records.dependencies('verification')
        records.retained['alignment']['result']['alignment'] = 'mismatch'
        self.assertEqual(records.dependencies('verification'), {'alignment': 'alignment@op6'})

    def test_only_current_stage_bindings_include_head_and_verification_has_no_extra_inputs(self):
        records = ReadRecords(retained())
        self.assertEqual(records.binding('assessment', inputs={}, head=HEAD),
                         records.binding('assessment', inputs={}, head=OLD))
        self.assertNotEqual(records.binding('alignment', inputs={}, head=HEAD),
                            records.binding('alignment', inputs={}, head=OLD))
        for inputs in (None, [], {'ticket': 7}, {1: 'a'}):
            with self.assertRaisesRegex(alignment.AlignmentError, 'mapping of names'):
                records.binding('alignment', inputs=inputs, head=HEAD)
        with self.assertRaisesRegex(alignment.AlignmentError, 'only its alignment'):
            records.binding('verification', inputs={'ticket': 'digest'}, head=HEAD)
        self.assertTrue(records.binding('verification', inputs={}, head=HEAD)[1])


class AdoptionRules(RuleCase):
    def test_invalid_shared_origins_fail_before_transaction_or_reservation(self):
        ledger = alignment.Ledger.__new__(alignment.Ledger)
        ledger.scope, ledger.pr = 'whole-problem', PR
        origin = {'scope': 'branch', 'operation': 'op-assessment', 'session': 'session-original',
                  'result': {'purpose': 'Bound retries.'}}
        for stage, value in (('inventory', origin), ('assessment', {**origin, 'scope': 'whole-problem'}),
                             ('assessment', {**origin, 'operation': alignment.SHARED_PREFIX + 'branch:op'}),
                             ('assessment', {**origin, 'result': None}),
                             ('assessment', {**origin, 'session': ''})):
            with self.subTest(stage=stage, value=value):
                with self.assertRaises(alignment.AlignmentError):
                    ledger.adopt(stage, inputs={}, head=HEAD, origin=value)
        ledger.pr = None
        with self.assertRaisesRegex(alignment.AlignmentError, 'only records of a PR'):
            ledger.adopt('assessment', inputs={}, head=HEAD, origin=origin)


if __name__ == '__main__':
    unittest.main()
