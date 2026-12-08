"""Acceptance receipt rules consume literal original shard outcomes without rerunning tests."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from scripts import check_acceptance as checker, run_test_pieces as runner
from scripts import test_piece_catalog as catalog, test_piece_summary as summary, unit_ci_shards as unit

ROOT = Path('/virtual/repository')
SOURCE = {'commit': 'a' * 40, 'fingerprint': 'b' * 64}
MINOR, VERSION, RUN, ATTEMPT = '3.13', '3.13.0 (original CI interpreter)', '123', '1'
REFS = [f'test_fixture.Cases.test_{i}' for i in range(8)]
PIECES = [{'id': f'fixture-{i}', 'tier': 'unit' if i < 4 else 'integration', 'selectors': [reference],
           'timeout_seconds': 5, 'requires_engine': False} for i, reference in enumerate(REFS)]
DOCUMENT = {'schema_version': 1, 'pieces': PIECES}
INDEX = {reference: {'tier': piece['tier'], 'requires_engine': False} for reference, piece in zip(REFS, PIECES)}
CATALOG_BYTES = json.dumps(DOCUMENT, sort_keys=True).encode()
CATALOG_SHA = hashlib.sha256(CATALOG_BYTES).hexdigest()


def reports():
    """Literal public results; production assignment and verifier bind all four original shards."""
    result = {}
    for tier in ('unit', 'integration'):
        pieces = [copy.deepcopy(piece) for piece in PIECES if piece['tier'] == tier]
        receipts = []
        for shard, part in enumerate(unit.partition(pieces)):
            assignment = unit.assignment(pieces, shard, MINOR, RUN, ATTEMPT, copy.deepcopy(SOURCE), CATALOG_SHA)
            public = {'format': summary.FORMAT, 'run_id': assignment['run_id'], 'context_unchanged': True,
                      'source_unchanged': True, 'duration_seconds': 0.01, 'outcome': 'passed',
                      'source': copy.deepcopy(SOURCE), 'python': {'executable': '/virtual/python3.13', 'version': VERSION},
                      'configuration_sha256': 'c' * 64, 'pieces': []}
            for piece in part:
                public['pieces'].append({'id': piece['id'], 'tier': piece['tier'], 'selectors': list(piece['selectors']),
                    'outcome': 'passed', 'exit_code': 0, 'duration_seconds': 0.01, 'error_count': 0,
                    'tests': [{'id': piece['selectors'][0], 'outcome': 'passed', 'duration_seconds': 0.01}]})
            envelope = {**assignment, 'configuration_sha256': public['configuration_sha256'],
                        'outcomes_sha256': unit.digest(public), 'outcome': 'passed'}
            receipts.append((envelope, public))
        result[tier] = unit.verify_union(receipts, pieces, {piece['selectors'][0] for piece in pieces},
                                        MINOR, RUN, ATTEMPT, copy.deepcopy(SOURCE), CATALOG_SHA)
    return result


class AcceptanceReceiptRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('acceptance CI rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        # The loader supplies an already validated parsed catalog/index snapshot.
        # Validation and every receipt/union/acceptance rule still run for real.
        self.document, self.index = copy.deepcopy(DOCUMENT), copy.deepcopy(INDEX)
        catalog.validate(self.document, self.index)
        self.reports = reports()

    def consume(self, ids=REFS[:4], report=None, *, integration=None, minor=MINOR, run=RUN, attempt=ATTEMPT,
                observed_source=None, interpreter=VERSION):
        def read(path):
            if path == ROOT / 'tests/pieces.json':
                return CATALOG_BYTES
            raise AssertionError('unconfigured byte port: ' + str(path))
        source_results = [copy.deepcopy(SOURCE), copy.deepcopy(SOURCE)] if observed_source is None else observed_source
        with patch.object(checker, 'ROOT', ROOT), \
             patch.object(catalog, 'load_with_index', return_value=(self.document, self.index)), \
             patch.object(runner, 'source_identity', side_effect=source_results), \
             patch.object(Path, 'read_bytes', read), \
             patch.object(checker.sys, 'version_info', (3, 13, 0)), \
             patch.object(checker.sys, 'version', interpreter), \
             patch.object(runner, 'run_pieces', side_effect=AssertionError('acceptance reran tests')):
            return checker.unit_receipt_outcomes(ids, self.reports['unit'] if report is None else report,
                integration_report=integration, minor=minor, run=run, attempt=attempt)

    def test_each_original_unit_and_integration_pass_is_reused_without_execution(self):
        before = copy.deepcopy(self.reports)
        self.assertEqual(self.consume(), (dict.fromkeys(REFS[:4], 'passed'), sorted(REFS[:4])))
        self.assertEqual(self.consume(REFS, integration=self.reports['integration']),
                         (dict.fromkeys(REFS, 'passed'), sorted(REFS)))
        self.assertEqual(self.reports, before)

    def test_integration_references_need_their_own_original_tier_union(self):
        with self.assertRaises(ValueError):
            self.consume(REFS)
        for foreign in (self.reports['unit'], {**self.reports['integration'], 'run': '124'}):
            with self.subTest(format=foreign['format']), self.assertRaises(ValueError):
                self.consume(REFS, integration=foreign)

    def test_missing_duplicate_skipped_and_inconsistent_shard_evidence_is_rejected(self):
        for injury in ('missing', 'duplicate', 'skip', 'aggregate', 'source', 'catalog', 'run', 'attempt',
                       'interpreter', 'unknown-reference'):
            changed = copy.deepcopy(self.reports['unit'])
            required, run, attempt = REFS[:4], RUN, ATTEMPT
            if injury == 'missing': changed['shards'].pop()
            elif injury == 'duplicate': changed['shards'][1] = copy.deepcopy(changed['shards'][0])
            elif injury == 'skip':
                row = changed['shards'][0]
                row['outcomes']['pieces'][0]['tests'][0]['outcome'] = 'skipped'
                row['assignment']['outcomes_sha256'] = unit.digest(row['outcomes'])
            elif injury == 'aggregate': changed['pieces'].pop()
            elif injury == 'source': changed['source']['fingerprint'] = '0' * 64
            elif injury == 'catalog': changed['catalog_sha256'] = '0' * 64
            elif injury == 'run': run = '124'
            elif injury == 'attempt': attempt = '2'
            elif injury == 'interpreter':
                for row in changed['shards']:
                    row['outcomes']['python']['version'] = MINOR + '.foreign'
                    row['assignment']['outcomes_sha256'] = unit.digest(row['outcomes'])
            else: required = REFS[:4] + ['test_fixture.Cases.test_absent']
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                self.consume(required, changed, run=run, attempt=attempt)

    def test_receipt_envelopes_and_original_shard_rows_have_closed_shapes(self):
        for change in (lambda v: v.update(shards=None), lambda v: v['shards'][0].update(extra='foreign'),
                       lambda v: v['shards'][0]['assignment'].update(extra='foreign'),
                       lambda v: v['shards'][0]['outcomes']['pieces'][0]['tests'][0].update(extra='foreign')):
            value = copy.deepcopy(self.reports['unit'])
            change(value)
            with self.assertRaises(ValueError):
                self.consume(report=value)

    def test_acceptance_interpreter_and_source_must_still_match_the_original(self):
        with self.assertRaisesRegex(ValueError, 'Python minor'):
            self.consume(minor='3.11')
        with self.assertRaisesRegex(ValueError, 'original unit interpreter'):
            self.consume(interpreter=VERSION + ' changed')
        with self.assertRaisesRegex(ValueError, 'source changed'):
            self.consume(observed_source=[SOURCE, {**SOURCE, 'fingerprint': '0' * 64}])

    def test_ci_assignment_rejects_unsupported_coordinates_without_any_source_access(self):
        pieces = [copy.deepcopy(piece) for piece in PIECES[:4]]
        for minor in ('3.11', '3.13'):
            self.assertEqual(unit.assignment(pieces, 0, minor, RUN, ATTEMPT, SOURCE, CATALOG_SHA)['python_minor'], minor)
        for shard, minor, run, attempt in ((True, MINOR, RUN, ATTEMPT), (4, MINOR, RUN, ATTEMPT),
                                           (0, '3.14', RUN, ATTEMPT), (0, MINOR, '0', ATTEMPT),
                                           (0, MINOR, RUN, '0')):
            with self.subTest(shard=shard, minor=minor, run=run, attempt=attempt), \
                 self.assertRaisesRegex(ValueError, 'fixed CI coordinates required'):
                unit.assignment(pieces, shard, minor, run, attempt, SOURCE, CATALOG_SHA)


if __name__ == '__main__':
    unittest.main()
