"""Current-alignment decisions over literal retained records and claim reads.

Only filesystem discovery, record opening and database reads are substituted.
The production gate, dependency bindings and review-outcome rules run directly.
"""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import dk_pr_fix as _helpers  # noqa: F401 (installed production import path)
from prfix import alignment as records, app, core

HEAD = 'a' * 40
EARLIER = 'b' * 40
PR = {'url': 'https://github.com/owner/repo/pull/7', 'number': 7}
REQUIREMENTS = {'requirements': 'c' * 64}
NEW_REQUIREMENTS = {'requirements': 'd' * 64}
CHANGES = 'Route retries through the shared scheduler.'


class MemoryRecords:
    """The storage-read port; dependency and binding methods are production rules."""
    _need = records.Records._need
    questionable = records.Records.questionable
    dependencies = records.Records.dependencies
    binding = records.Records.binding

    def __init__(self, retained, claims=None):
        self.retained = copy.deepcopy(retained)
        self.claims = copy.deepcopy(claims or {})
        self.closed = False

    def latest(self, key):
        return self.retained.get(key)

    def open_claim(self, key):
        return self.claims.get(key)

    def usage(self, name):
        return {'allowance': name, 'used': 1, 'limit': 4, 'exhausted': False}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True


def architecture():
    assessment, inventory, comparison, selection, interactions = [name + '@op1' for name in
        ('assessment', 'inventory', 'comparison:retry', 'selection:retry', 'interactions')]
    return {
        'assessment': {'reference': assessment, 'dependencies': {}, 'result': {'purpose': 'Bound retries.'}},
        'inventory': {'reference': inventory, 'dependencies': {'assessment': assessment},
                      'result': {'decisions': [{'id': 'retry', 'questionable': True}]}},
        'comparison:retry': {'reference': comparison,
                             'dependencies': {'assessment': assessment,
                                              'decision': records.digest({'id': 'retry', 'questionable': True})},
                             'result': {'solutions': [{'id': 'retain'}, {'id': 'scheduler'}]}},
        'selection:retry': {'reference': selection, 'dependencies': {'assessment': assessment, 'comparison': comparison},
                            'result': {'choice': 'scheduler'}},
        'interactions': {'reference': interactions, 'dependencies': {
            'assessment': assessment, 'inventory': inventory,
            'selections': {'retry': {'choice': 'scheduler', 'comparison': comparison}}},
            'result': {'compatible': True}}}


def retained(value='aligned', head=HEAD, verification=None):
    values = architecture()
    memory = MemoryRecords(values)
    dependencies, binding = memory.binding('alignment', inputs=REQUIREMENTS, head=head)
    values['alignment'] = {'reference': 'alignment@op1', 'head': head, 'dependencies': dependencies,
                           'binding': binding, 'result': {'alignment': value, 'reason': 'Current source comparison.'}}
    if value == 'mismatch':
        values['alignment']['result']['required_changes'] = CHANGES
    if verification:
        values['verification'] = {'reference': 'verification@op1', 'head': head,
                                  'dependencies': {'alignment': 'alignment@op1'},
                                  'result': {'disposition': verification, 'reason': 'Independent check.',
                                             'required_changes': CHANGES}}
    return values


def snapshot():
    return {'pr': PR, 'head': HEAD, 'author_id': 1, 'actor_id': 1, 'head_repository': 'github.com/owner/repo',
            'head_branch': 'fix', 'target_branch': 'main', 'target_tree': 'target', 'base_tree': 'base',
            'local_tree': 'current', 'diff': 'diff', 'discussion': 'discussion', 'instructions': 'instructions',
            'settings': 'settings', 'identities': {'current': True, 'pin': HEAD}}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('alignment rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class GateRules(RuleCase):
    def test_unsettled_architecture_names_only_the_next_required_stage(self):
        values = architecture()
        ordered = list(values)
        for index, key in enumerate(ordered):
            memory = MemoryRecords({ident: values[ident] for ident in ordered[:index]})
            result = records.gate(memory, head=HEAD, inputs=None)
            stage, _, decision = key.partition(':')
            with self.subTest(key=key):
                self.assertEqual(result['outcome'], 'analysis_required')
                self.assertEqual(result['next'], {'stage': stage, 'decision': decision or None})
                self.assertFalse(result['authorization_required'] or result['release'] or result['ready'])
        memory = MemoryRecords(architecture())
        self.assertEqual(records.gate(memory, head=HEAD, inputs=None)['outcome'], 'alignment_required')

    def test_choice_and_interaction_failures_never_release_review(self):
        values = architecture()
        values['selection:retry']['result']['choice'] = None
        pending = records.gate(MemoryRecords(values), head=HEAD, inputs=None)
        self.assertEqual((pending['outcome'], pending['next']['decision']), ('choice_pending', 'retry'))
        values = architecture()
        values['interactions']['result']['compatible'] = False
        blocked = records.gate(MemoryRecords(values), head=HEAD, inputs=None)
        self.assertEqual(blocked['outcome'], 'interactions_blocked')
        self.assertFalse(blocked['release'] or blocked['clean_review'])

    def test_a_later_head_refreshes_alignment_and_keeps_earlier_conclusions_as_context(self):
        memory = MemoryRecords(retained('mismatch', EARLIER, 'confirmed'))
        before = copy.deepcopy(memory.retained)
        result = records.gate(memory, head=HEAD, inputs=None, account='run1')
        self.assertEqual((result['outcome'], result['reason']), ('alignment_required', 'later_head'))
        self.assertEqual(result['context'], ['alignment@op1', 'verification@op1'])
        self.assertEqual(result['next'], {'stage': 'alignment', 'decision': None})
        self.assertEqual(result['allowance']['allowance'], 'alignment:run1')
        self.assertEqual(memory.retained, before)

    def test_new_evidence_refreshes_uncertain_alignment_before_a_clean_review(self):
        memory = MemoryRecords(retained('uncertain'))
        uncertain = records.gate(memory, head=HEAD, inputs=REQUIREMENTS)
        self.assertEqual((uncertain['outcome'], uncertain['refresh']), ('alignment_uncertain', 'new_evidence'))
        updated = records.gate(memory, head=HEAD, inputs=NEW_REQUIREMENTS)
        self.assertEqual((updated['outcome'], updated['reason']), ('alignment_required', 'new_evidence'))
        # The installed caller owns no requirements capture: it keeps the
        # retained requirements until the alternatives entry refreshes them.
        self.assertEqual(records.gate(memory, head=HEAD, inputs=None)['outcome'], 'alignment_uncertain')
        self.assertFalse(uncertain['release'] or uncertain['clean_review'] or uncertain['ready'])
        self.assertTrue(records.gate(MemoryRecords(retained()), head=HEAD, inputs=None)['release'])

    def test_only_a_claim_matching_the_current_alignment_can_resume(self):
        memory = MemoryRecords(retained(head=EARLIER))
        dependencies, binding = memory.binding('alignment', inputs=REQUIREMENTS, head=HEAD)
        memory.claims['alignment'] = {'operation': 'pending1', 'head': HEAD, 'dependencies': dependencies, 'binding': binding}
        for inputs in (None, REQUIREMENTS):
            self.assertEqual(records.gate(memory, head=HEAD, inputs=inputs)['next']['resume'], 'pending1')
        memory.claims['alignment']['head'] = EARLIER
        self.assertNotIn('resume', records.gate(memory, head=HEAD, inputs=None)['next'])
        self.assertNotIn('resume', records.gate(memory, head=HEAD, inputs=NEW_REQUIREMENTS)['next'])

    def test_independent_mismatch_dispositions_release_or_withhold_review(self):
        for disposition, outcome, release in (('confirmed', 'mismatch_verified', False),
                                              ('uncertain', 'alignment_blocked', False),
                                              ('rejected', 'released', True)):
            result = records.gate(MemoryRecords(retained('mismatch', verification=disposition)), head=HEAD, inputs=None)
            with self.subTest(disposition=disposition):
                self.assertEqual((result['outcome'], result['release']), (outcome, release))
                self.assertFalse(result['clean_review'] or result['ready'])
        pending = records.gate(MemoryRecords(retained('mismatch')), head=HEAD, inputs=None)
        self.assertEqual(pending['next'], {'stage': 'verification', 'decision': None})

    def test_a_rejection_receipt_matches_exactly_the_current_verified_changes(self):
        memory = MemoryRecords(retained('mismatch', verification='confirmed'))
        receipt = {'head': HEAD, 'event': 'REQUEST_CHANGES', 'body': CHANGES, 'comments': [], 'intent': 'receipt1'}
        result = records.gate(memory, head=HEAD, inputs=None, receipts=[receipt])
        self.assertEqual((result['outcome'], result['complete'], result['ordinary_review_complete']),
                         ('alternatives_rejected', True, False))
        for changed in ({'body': 'Other changes.'}, {'event': 'COMMENT'}, {'comments': [{'body': 'Extra.'}]}):
            with self.subTest(changed=changed), self.assertRaisesRegex(records.AlignmentError, 'exactly'):
                records.gate(memory, head=HEAD, inputs=None, receipts=[{**receipt, **changed}])
        self.assertEqual(records.gate(memory, head=HEAD, inputs=None, receipts=[{**receipt, 'head': EARLIER}])
                         ['outcome'], 'mismatch_verified')


class InstalledGateRules(RuleCase):
    def gate(self, memory, tasks=None, current=True, exists=True):
        plan = {'pr': PR, 'logical_run': 'review-run', 'tasks': tasks if tasks is not None else [{'kind': 'review'}]}
        captured = snapshot()
        captured['identities']['current'] = current
        with patch.object(core, 'state_directory', return_value=Path('/unit/state')), \
                patch('os.path.lexists', return_value=exists), \
                patch.object(records.Records, 'open', return_value=memory) as reader:
            result = app.alignment_gate(Path('/unit/repository'), plan, captured)
        return result, reader

    def test_no_retained_analysis_is_ungated_and_never_opens_or_creates_a_record(self):
        result, reader = self.gate(None, exists=False)
        self.assertEqual((result['outcome'], result['retained'], result['gated']), ('no_analysis', False, False))
        self.assertIsNone(result['release'])
        self.assertFalse(result['clean_review'] or result['ready'])
        reader.assert_not_called()

    def test_retained_analysis_gates_selected_reviews_without_becoming_review_or_readiness(self):
        memory = MemoryRecords(retained('mismatch', verification='confirmed'))
        result, reader = self.gate(memory)
        self.assertEqual((result['outcome'], result['gated'], result['retained']), ('mismatch_verified', True, True))
        self.assertTrue(memory.closed)
        reader.assert_called_once()
        fixing, _ = self.gate(MemoryRecords(retained('mismatch', verification='confirmed')), tasks=[{'kind': 'fix'}])
        self.assertFalse(fixing['gated'])
        released, _ = self.gate(MemoryRecords(retained()), current=False)
        self.assertEqual((released['outcome'], released['provisional'], released['gated']), ('released', True, False))
        self.assertFalse(released['clean_review'] or released['ready'])


class ClaimRows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class ReviewRules(RuleCase):
    def test_current_alignment_controls_review_completeness_independently_of_finding_verification(self):
        plan = {'tasks': [{'id': name, 'kind': kind, 'skill': name, 'required': True, 'resources': []}
                          for name, kind in (('review', 'review'), ('verify', 'verification'))]}
        captured = snapshot()
        # The SQL result port supplies two accepted claims and no finding
        # submissions. Fingerprinting and current-claim selection stay real.
        def execute(query, parameters=()):
            if query.startswith('SELECT * FROM claims WHERE task=?'):
                return ClaimRows([{'id': 'claim-' + parameters[0], 'agent': 'agent-' + parameters[0],
                                   'coverage': parameters[1]}])
            if query.startswith('SELECT s.claim_id'):
                return ClaimRows([])
            raise AssertionError('unexpected claim read: ' + query)
        ledger = SimpleNamespace(root=Path('/unit/repository'), db=SimpleNamespace(execute=execute))
        for gated in (True, False):
            gate = {'outcome': 'alignment_uncertain' if gated else 'released', 'gated': gated}
            result = app.review_outcome(ledger, plan, captured, [], {}, [], gate)
            with self.subTest(gated=gated):
                self.assertEqual((result['outcome'], result['clean_review'], result['partial']),
                                 ('incomplete', False, True) if gated else ('clean', True, False))
                self.assertFalse(result['approve'] or result['ready'])
            finding = {'id': 'finding1'}
            result = app.review_outcome(ledger, plan, captured, [finding], {'finding1': 'confirmed'}, [], gate)
            self.assertEqual((result['outcome'], result['findings']['confirmed']), ('findings', ['finding1']))
            self.assertFalse(result['clean_review'])
            self.assertEqual(result['partial'], gated)
