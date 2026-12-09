"""Checkpoint proof decisions execute real guards over literal retained read ports."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helper import path only)
import action
from prfix import repository_drafting, publishing


class PublicationCheckpointRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('publication checkpoint rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/repository')
        self.plan = {'logical_run': 'publication-literal'}
        self.inputs = {'id': 'publication-original'}
        self.ident, self.fingerprint = 'a' * 64, 'b' * 64
        self.checkpoint = {'output': {'id': self.inputs['id'], 'receipt': {'kind': 'reply', 'result': {'id': 70}}},
            'evidence': {'operation': self.ident, 'input': self.fingerprint,
                         'publication_proof': {'original': 'proof'}}}
        self.producer = 'agent_' + '1' * 32
        self.audience = 'agent_' + '2' * 32
        self.report = {'audience': {'fingerprint': 'c' * 64, 'suitable': True}}
        self.wrapper = {'intent': self.inputs['id'], 'agent': self.audience, 'report': copy.deepcopy(self.report)}
        self.saved = {'id': self.inputs['id'], 'fingerprint': 'c' * 64, 'intent': {'sources': ['report:producer']}}
        self.current_effect = True
        self.events = []
        self.publisher = Mock(spec=['_load', 'validate'])
        self.publisher._load.return_value = self.saved
        def current(ident, receipt):
            self.events.append('current effect')
            return self.current_effect
        self.publisher.validate.side_effect = current
        self.ledger = Mock(spec=['db'])
        def row(sql, args):
            if "kind='audience'" in sql:
                value = {'agent': self.audience, 'reference': 'report:audience', 'fingerprint': 'c' * 64,
                         'report': json.dumps(self.report)}
            else:
                self.assertEqual(args, ('report:producer',))
                value = {'agent': self.producer}
            return Mock(fetchone=lambda: value)
        self.ledger.db.execute.side_effect = row
        factory = patch.object(publishing, '_publication', return_value=self.publisher)
        self.factory = factory.start()
        self.addCleanup(factory.stop)
        artifact = patch.object(publishing, 'read_artifact', side_effect=lambda root, ref: copy.deepcopy(self.wrapper))
        artifact.start(); self.addCleanup(artifact.stop)

    def validate(self, checkpoint=None, *, plan=None, local=None):
        checkpoint = copy.deepcopy(self.checkpoint if checkpoint is None else checkpoint)
        record = {'result': copy.deepcopy(checkpoint), 'operation': self.ident, 'input': self.fingerprint}
        if local is None:
            local = Mock(side_effect=AssertionError('unexpected local target checkpoint'))
        # Only persisted artifact/current publication readers and the target's own
        # checker are ports. Both action and publishing checkpoint guards run.
        with patch.object(action, 'read_artifact', return_value=record), \
                patch('prfix.repository_drafting.checkpoint', local):
            return action._validate_checkpoint('publication_execute', self.root, None, self.ledger,
                self.plan if plan is None else plan, self.inputs, self.ident, self.fingerprint, checkpoint)

    def test_proof_and_artifact_checkpoints_each_refresh_the_effect_once_per_call(self):
        for representation in ('publication_proof', 'artifact'):
            checkpoint = copy.deepcopy(self.checkpoint)
            if representation == 'artifact':
                checkpoint['evidence'].pop('publication_proof')
                checkpoint['evidence']['artifact'] = 'artifact:operation'
            self.publisher.validate.reset_mock()
            with self.subTest(representation=representation):
                self.assertIs(self.validate(checkpoint)['valid'], True)
                self.assertEqual(self.publisher.validate.call_count, 1)
                self.assertIs(self.validate(checkpoint)['valid'], True)
                self.assertEqual(self.publisher.validate.call_count, 2)
        self.assertEqual(self.events, ['current effect'] * 4)

    def test_false_current_effect_check_is_not_repeated_or_accepted(self):
        self.current_effect = False
        self.assertIs(self.validate()['valid'], False)
        self.publisher.validate.assert_called_once_with(self.inputs['id'], self.checkpoint['output']['receipt'])

    def test_foreign_operation_and_input_evidence_refuse_before_remote_observation(self):
        for field in ('operation', 'input'):
            checkpoint = copy.deepcopy(self.checkpoint)
            checkpoint['evidence'][field] = '0' * 64
            with self.subTest(field=field):
                self.assertIs(self.validate(checkpoint)['valid'], False)
        self.factory.assert_not_called()
        self.publisher.validate.assert_not_called()

    def test_publication_proof_current_validation_precedes_local_target_checkpoint(self):
        local = Mock(side_effect=lambda *args: self.events.append('local target') or True)
        target = repository_drafting.target({'repository': 'github.com/owner/repo',
            'instructions': 'Retain the original checkpoint proof.'})
        self.assertIs(self.validate(plan={**self.plan, 'target': target}, local=local)['valid'], True)
        self.assertEqual(self.events, ['current effect', 'local target'])
        self.publisher.validate.assert_called_once()
        self.events.clear(); self.publisher.validate.reset_mock(); local.reset_mock()
        self.current_effect = False
        self.assertIs(self.validate(plan={**self.plan, 'target': target}, local=local)['valid'], False)
        self.assertEqual(self.events, ['current effect'])
        self.publisher.validate.assert_called_once()
        local.assert_not_called()

    def test_output_identity_receipt_and_retained_audience_are_checked_before_the_effect(self):
        output = self.checkpoint['output']
        for inputs, value in ((self.inputs, None), (self.inputs, {**output, 'id': 'foreign'}),
                              ({**self.inputs, 'receipt': {'id': 'other'}}, output)):
            with self.subTest(inputs=inputs, value=value):
                self.assertFalse(publishing.validate_operation(self.root, None, self.ledger, self.plan, inputs, value))
        self.factory.assert_not_called()
        self.wrapper['intent'] = 'foreign-operation'
        self.assertFalse(publishing.validate_operation(self.root, None, self.ledger, self.plan, self.inputs, output))
        self.publisher.validate.assert_not_called()
        self.wrapper['intent'] = self.inputs['id']
        self.assertTrue(publishing.validate_operation(self.root, None, self.ledger, self.plan, self.inputs, output))
        self.publisher.validate.assert_called_once()
