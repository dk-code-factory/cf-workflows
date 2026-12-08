"""Continuation request validation and declared-input projection with literal values."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix
import tests.dk_pr_fix  # Installed helper paths only; no repository fixture setup.
from prfix import core, preparation
import importlib
prepare_module = importlib.import_module('prfix.prepare')

PR = 'https://github.com/owner/repo/pull/7'
AUTH = {'request_id': 'original', 'instruction': 'Continue the selected work once.', 'source': 'chat:7'}
REQUEST = {'pr': PR, 'instructions': '  Fix the selected issue exactly.\n', 'logical_run': 'literal-forwarded'}


def grant(name='review_cycles', ident='original', amount=1):
    return {'name': name, 'amount': amount, 'authorization': {**AUTH, 'request_id': ident}}


def malformed_batches():
    valid = grant(ident='first')
    return [None, False, {}, [valid] * 65, *([valid, last] for last in (
        {**grant(ident='second'), 'amount': True},
        {**grant(ident='second'), 'authorization': {**AUTH, 'source': ''}},
        {**grant(ident='second'), 'extra': 'unknown'}, grant('different-name', 'first')))]


def snapshot(request):
    return {'request': admission.resolve_request(request),
        'permissions': {name: {'effective': False} for name in admission.ACTIONS},
        'options': {key: {'value': value} for key, value in {
            'tasks': ['assess-scope'], 'finalizers': [], 'reviewers': [], 'ci': {},
            'merge_method': 'squash', 'accounts': [], 'settings': {}, 'turns': {},
            'requirements': [], 'prohibitions': []}.items()},
        'prompts': [], 'preferences': [], 'limits': {'max_tasks': 8},
        'plan': {'tasks': [{'adapter': 'assess-scope'}]},
        'adapters': {'assess-scope': {'kind': 'inspection', 'writes': False, 'assignment': 'Inspect.',
            'definition': 'leaf', 'checklist': [], 'resources': [], 'history': False,
            'head_sensitive': True, 'cacheable': False}}}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('continuation rule attempted I/O: ' + target)))


class PublicContinuationRules(RuleCase):
    def test_public_admission_and_projection_forward_only_explicit_grants(self):
        baseline = snapshot(REQUEST)
        default = dk_pr_fix.workflow_projection(baseline)
        self.assertNotIn('continuations', baseline['request'])
        self.assertNotIn('continuations', default['request_document'])
        grants = [grant('review_cycles', 'more-review'), grant('ci-rerun:head', 'more-ci', 2)]
        grants.append(copy.deepcopy(grants[0]))
        selected = snapshot({**REQUEST, 'continuations': grants})
        projection = dk_pr_fix.workflow_projection(selected)
        self.assertEqual(selected['request']['continuations'], grants)
        self.assertEqual(projection['request_document']['continuations'], grants)
        self.assertEqual({key: value for key, value in projection['request_document'].items() if key != 'continuations'},
                         default['request_document'])
        self.assertEqual({key: value for key, value in projection['inputs'].items() if key != 'request'},
                         {key: value for key, value in default['inputs'].items() if key != 'request'})
        self.assertEqual(projection['request_reference'], 'requests/' + hashlib.sha256(
            admission.canonical(projection['request_document'])).hexdigest() + '.json')
        self.assertNotEqual(projection['request_reference'], default['request_reference'])
        self.assertNotEqual(admission.digest(selected), admission.digest(baseline))
        empty = dk_pr_fix.workflow_projection(snapshot({**REQUEST, 'continuations': []}))
        self.assertEqual(empty['request_document']['continuations'], [])
        self.assertEqual(empty['request_document']['instructions'], REQUEST['instructions'])
        self.assertNotEqual(empty['request_reference'], default['request_reference'])
        self.assertEqual(REQUEST, {'pr': PR, 'instructions': '  Fix the selected issue exactly.\n', 'logical_run': 'literal-forwarded'})

    def test_public_malformed_later_grant_is_rejected_before_capabilities(self):
        self.assertEqual(admission.resolve_request({**REQUEST, 'continuations': [grant()]})['continuations'], [grant()])
        for values in malformed_batches():
            with self.subTest(continuations=values), self.assertRaises(admission.AdmissionError) as raised:
                admission.resolve_request({**REQUEST, 'continuations': values})
            self.assertTrue(raised.exception.path.startswith('request.continuations'))

    def test_public_and_private_grant_types_limits_and_replay_order_agree(self):
        for values in ([], [grant()], [grant(), grant('other', 'second', 10), grant()], [grant()] * 64):
            with self.subTest(count=len(values)):
                original = copy.deepcopy(values)
                self.assertEqual(admission.resolve_request({**REQUEST, 'continuations': values})['continuations'], values)
                self.assertEqual(core.continuations(values), values)
                self.assertIs(preparation.validate_request({**REQUEST, 'continuations': values})['continuations'], values)
                self.assertEqual(values, original)
        for amount in (0, -1, 11, False, 1.0, '1', None):
            values = [grant(ident='first'), grant(ident='later', amount=amount)]
            with self.subTest(amount=amount), self.assertRaises(admission.AdmissionError) as raised:
                admission.resolve_request({**REQUEST, 'continuations': values})
            self.assertEqual(raised.exception.path, 'request.continuations[1].amount')
            with self.assertRaisesRegex(ValueError, 'continuation amount'):
                preparation.validate_request({**REQUEST, 'continuations': values})


class IdentityReached(BaseException):
    pass


class PrivateRequestRules(RuleCase):
    def test_private_snapshot_validation_rejects_the_complete_malformed_batch_before_storage(self):
        positive = {**REQUEST, 'continuations': [grant(), grant(ident='second')]}
        self.assertIs(preparation.validate_request(positive), positive)
        for values in malformed_batches():
            with self.subTest(continuations=values), self.assertRaises(ValueError):
                preparation.validate_request({**REQUEST, 'continuations': values})
        self.assertNotIn('continuations', preparation.validate_request(copy.deepcopy(REQUEST)))

    def test_direct_prepare_refuses_malformed_grants_before_pr_and_plan_reads(self):
        root = Path('/literal/repository')
        def resolved(path, *, strict):
            self.assertEqual(path, root)
            self.assertIs(strict, True)
            return path
        with patch.object(Path, 'resolve', resolved), \
                patch.object(prepare_module, 'identity', side_effect=IdentityReached) as identity:
            for values in malformed_batches():
                with self.subTest(continuations=values), self.assertRaises(ValueError):
                    prepare_module.prepare(root, {**REQUEST, 'continuations': values}, {}, 'literal-execution')
            identity.assert_not_called()
            with self.assertRaises(IdentityReached):
                prepare_module.prepare(root, {**REQUEST, 'continuations': [grant()]}, {}, 'literal-execution')
            identity.assert_called_once_with(PR)
