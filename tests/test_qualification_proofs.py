"""Tiny synthetic claims only: no file, process, engine or qualification run."""
import copy
import unittest

from scripts import qualification_proofs as proofs


def expected_contract():
    return {'schema_version': 1, 'cohort': 'synthetic-test-cohort',
            'source': {'commit': 'a' * 40, 'tree': 'b' * 40, 'manifest_sha256': 'c' * 64},
            'engine': {'commit': 'd' * 40, 'fingerprint': 'e' * 64, 'version': 'synthetic'},
            'toolchain': {'cli_sha256': '1' * 64, 'controller_sha256': '2' * 64,
                          'harness_sha256': '3' * 64},
            'scenario': {'sha256': '4' * 64, 'helper_ids': ['helper-' + str(i) for i in range(57)],
                         'native_ids': ['task-' + str(i) for i in range(11)]}}


def reference(name):
    return {'path': 'synthetic/' + name + '.json', 'sha256': '5' * 64,
            'verification': 'external_unverified'}


def check(name):
    return {'outcome': 'passed', 'evidence': reference(name)}


def synthetic_lane(expected, phase, host):
    prefix = phase + '-' + host
    root = prefix + '-root'
    return {'schema_version': 1, 'kind': 'qualification_lane_claims', 'provenance': 'synthetic',
            'contract_sha256': proofs.contract_digest(expected), 'phase': phase, 'host': host,
            'outcome': 'passed',
            'isolation': {name: prefix + '-' + name for name in proofs.ISOLATION_FIELDS},
            'root': {'id': root, 'reentry': root, 'lookup': root, 'restart': root,
                     'engine_status': 'succeeded', 'terminal': True, 'application_complete': True,
                     'ready': True, 'root_elapsed_seconds': 120, 'host_elapsed_seconds': 150},
            'helpers': [{'identity': name, 'execution_key': prefix + '-' + name}
                        for name in expected['scenario']['helper_ids']],
            'native': [{'identity': name, 'claim': prefix + '-claim-' + name,
                        'agent': prefix + '-agent-' + name, 'session': prefix + '-session-' + name,
                        'state': 'complete'} for name in expected['scenario']['native_ids']],
            'checks': {name: check(name) for name in proofs.CHECKS},
            'cleanup': {'outcome': 'passed', 'errors': [], 'survivors': [], 'evidence': reference('cleanup')},
            'repeat_modules': {name: check(name) for name in proofs.REPEAT_MODULES} if phase == 'repeat' else {}}


class QualificationClaims(unittest.TestCase):
    def setUp(self):
        self.expected = expected_contract()
        self.lanes = [synthetic_lane(self.expected, phase, host) for phase, host in sorted(proofs.LANES)]

    def reject(self, lanes, message):
        with self.assertRaisesRegex(proofs.ProofError, message):
            proofs.aggregate(lanes, self.expected)

    def test_complete_cohort_is_only_synthetic_claim_consistency(self):
        result = proofs.aggregate(self.lanes, self.expected)
        self.assertEqual(result['status'], 'consistent')
        self.assertEqual(result['provenance'], 'synthetic')
        self.assertEqual(result['evidence_verification'], 'not_performed')
        self.assertEqual({(row['phase'], row['host']) for row in result['lanes']}, proofs.LANES)
        self.assertNotIn('qualified', result)
        self.assertNotIn('ready', result)
        self.assertNotIn('passed', result.values())

    def test_external_claims_do_not_verify_external_evidence(self):
        for lane in self.lanes:
            lane['provenance'] = 'external'
        result = proofs.aggregate(self.lanes, self.expected)
        self.assertEqual(result['evidence_verification'], 'not_performed')
        self.assertEqual(result['status'], 'consistent')

    def test_order_is_irrelevant_and_inputs_are_not_mutated(self):
        before = copy.deepcopy((self.lanes, self.expected))
        result = proofs.aggregate(self.lanes, self.expected)
        self.assertEqual(proofs.aggregate(list(reversed(self.lanes)), self.expected), result)
        self.assertEqual((self.lanes, self.expected), before)

    def test_each_summary_binds_the_entire_individual_claim_document(self):
        first = proofs.aggregate(self.lanes, self.expected)
        self.lanes[0]['checks']['target_diff']['evidence']['sha256'] = '6' * 64
        second = proofs.aggregate(self.lanes, self.expected)
        self.assertNotEqual(first['lanes'][0]['claims_sha256'], second['lanes'][0]['claims_sha256'])
        self.assertEqual(first['lanes'][1:], second['lanes'][1:])

    def test_missing_extra_duplicate_lanes_cannot_stand_in_for_coverage(self):
        for lanes in (self.lanes[:-1], self.lanes + [self.lanes[0]], [self.lanes[0]] * 4):
            with self.subTest(length=len(lanes)):
                self.reject(lanes, 'four independent lanes|duplicate lane')

    def test_unknown_lane_rejects(self):
        for field, value in (('host', 'other'), ('phase', 'cached'), ('host', ['codex'])):
            with self.subTest(field=field, value=value):
                lanes = copy.deepcopy(self.lanes)
                lanes[0][field] = value
                self.reject(lanes, 'unknown lane')

    def test_all_expected_identities_and_cohort_are_bound(self):
        paths = (('cohort',), ('source', 'commit'), ('source', 'tree'), ('source', 'manifest_sha256'),
                 ('engine', 'commit'), ('engine', 'fingerprint'), ('engine', 'version'),
                 ('toolchain', 'cli_sha256'), ('toolchain', 'controller_sha256'),
                 ('toolchain', 'harness_sha256'), ('scenario', 'sha256'))
        for path in paths:
            with self.subTest(path=path):
                expected = copy.deepcopy(self.expected)
                cursor = expected
                for key in path[:-1]:
                    cursor = cursor[key]
                original = cursor[path[-1]]
                cursor[path[-1]] = 'f' * len(original)
                with self.assertRaisesRegex(proofs.ProofError, 'stale or mismatched'):
                    proofs.aggregate(self.lanes, expected)

    def test_rebinding_contract_cannot_hide_equal_count_wrong_helper_set(self):
        self.expected['scenario']['helper_ids'][0] = 'different-helper'
        for lane in self.lanes:
            lane['contract_sha256'] = proofs.contract_digest(self.expected)
        self.reject(self.lanes, 'missing/extra helper')

    def test_rebinding_contract_cannot_hide_equal_count_wrong_native_set(self):
        self.expected['scenario']['native_ids'][0] = 'different-task'
        for lane in self.lanes:
            lane['contract_sha256'] = proofs.contract_digest(self.expected)
        self.reject(self.lanes, 'missing/extra native')

    def test_contract_requires_distinct_exact_identity_sets(self):
        for key in ('helper_ids', 'native_ids'):
            for alteration in ('missing', 'duplicate'):
                with self.subTest(key=key, alteration=alteration):
                    expected = copy.deepcopy(self.expected)
                    values = expected['scenario'][key]
                    if alteration == 'missing':
                        values.pop()
                    else:
                        values[0] = values[1]
                    with self.assertRaisesRegex(proofs.ProofError, 'wrong count|duplicate identity'):
                        proofs.aggregate(self.lanes, expected)

    def test_wrong_version_unknown_fields_and_missing_fields_reject(self):
        for target in ('contract', 'lane'):
            for alteration in ('version', 'unknown', 'missing'):
                with self.subTest(target=target, alteration=alteration):
                    expected, lanes = copy.deepcopy((self.expected, self.lanes))
                    value = expected if target == 'contract' else lanes[0]
                    if alteration == 'version':
                        value['schema_version'] = True
                    elif alteration == 'unknown':
                        value['ignored_success'] = True
                    else:
                        del value['schema_version']
                    with self.assertRaises(proofs.ProofError):
                        proofs.aggregate(lanes, expected)

    def test_failed_skipped_missing_or_timed_out_lane_rejects(self):
        for outcome in ('failed', 'skipped', 'missing', 'timeout', True):
            with self.subTest(outcome=outcome):
                lanes = copy.deepcopy(self.lanes)
                lanes[0]['outcome'] = outcome
                self.reject(lanes, 'lane did not pass')

    def test_every_host_repeat_owes_all_checks_individually(self):
        for index in range(4):
            for name in proofs.CHECKS:
                with self.subTest(lane=index, check=name):
                    lanes = copy.deepcopy(self.lanes)
                    lanes[index]['checks'][name]['outcome'] = 'skipped'
                    self.reject(lanes, 'required check did not pass')

    def test_missing_required_check_rejects(self):
        del self.lanes[0]['checks']['discovery_isolation']
        self.reject(self.lanes, 'checks: unexpected or missing')

    def test_raw_evidence_reference_is_required_but_never_trusted(self):
        cases = ({}, {'path': 'x', 'sha256': 'bad', 'verification': 'external_unverified'},
                 {'path': '../escape', 'sha256': '5' * 64, 'verification': 'external_unverified'},
                 {'path': '/absolute', 'sha256': '5' * 64, 'verification': 'external_unverified'},
                 {'path': 'x', 'sha256': '5' * 64, 'verification': 'verified'})
        for value in cases:
            with self.subTest(value=value):
                lanes = copy.deepcopy(self.lanes)
                lanes[0]['checks']['helper_ledger']['evidence'] = value
                self.reject(lanes, 'evidence|digest')

    def test_root_identity_cannot_change_during_lifecycle(self):
        for field in ('reentry', 'lookup', 'restart'):
            with self.subTest(field=field):
                lanes = copy.deepcopy(self.lanes)
                lanes[0]['root'][field] = 'replacement-root'
                self.reject(lanes, 'changed the original root')

    def test_engine_success_alone_cannot_supply_completion_or_readiness(self):
        for field in ('terminal', 'application_complete', 'ready'):
            for value in (False, None, 1):
                with self.subTest(field=field, value=value):
                    lanes = copy.deepcopy(self.lanes)
                    lanes[0]['root'][field] = value
                    self.reject(lanes, 'completion or readiness missing')

    def test_cleanup_cancellation_is_not_natural_engine_success(self):
        self.lanes[0]['root']['engine_status'] = 'needs_attention'
        self.reject(self.lanes, 'completion or readiness missing')

    def test_absolute_observation_bounds_include_terminal_result(self):
        for field, bound in (('root_elapsed_seconds', 3600), ('host_elapsed_seconds', 3780)):
            for value in (bound, bound + 0.001, 10 ** 1000, -1, float('nan'), float('inf'), True, '120'):
                with self.subTest(field=field, value=value):
                    lanes = copy.deepcopy(self.lanes)
                    lanes[0]['root'][field] = value
                    self.reject(lanes, 'observation bound')

    def test_host_duration_cannot_be_less_than_its_root(self):
        self.lanes[0]['root']['host_elapsed_seconds'] = 119
        self.reject(self.lanes, 'inconsistent observation durations')

    def test_missing_extra_or_substituted_helper_does_not_cancel(self):
        for alteration in ('missing', 'extra', 'substitute', 'duplicate'):
            with self.subTest(alteration=alteration):
                lanes = copy.deepcopy(self.lanes)
                helpers = lanes[0]['helpers']
                if alteration == 'missing':
                    helpers.pop()
                elif alteration == 'extra':
                    helpers.append(copy.deepcopy(helpers[0]))
                else:
                    helpers[0]['identity'] = 'unselected-helper' if alteration == 'substitute' else helpers[1]['identity']
                self.reject(lanes, 'helper count|missing/extra helper')

    def test_repeated_helper_execution_key_rejects(self):
        self.lanes[0]['helpers'][0]['execution_key'] = self.lanes[0]['helpers'][1]['execution_key']
        self.reject(self.lanes, 'repeated execution key')

    def test_missing_extra_or_substituted_native_does_not_cancel(self):
        for alteration in ('missing', 'extra', 'substitute', 'duplicate'):
            with self.subTest(alteration=alteration):
                lanes = copy.deepcopy(self.lanes)
                native = lanes[0]['native']
                if alteration == 'missing':
                    native.pop()
                elif alteration == 'extra':
                    native.append(copy.deepcopy(native[0]))
                else:
                    native[0]['identity'] = 'unselected-task' if alteration == 'substitute' else native[1]['identity']
                self.reject(lanes, 'native count|missing/extra native')

    def test_all_native_claims_must_be_complete_and_distinct(self):
        for field in ('state', 'claim', 'agent', 'session'):
            with self.subTest(field=field):
                lanes = copy.deepcopy(self.lanes)
                lanes[0]['native'][0][field] = 'claimed' if field == 'state' else lanes[0]['native'][1][field]
                self.reject(lanes, 'claim incomplete|repeated claim/agent/session')

    def test_blank_native_agent_cannot_count_as_distinct_completed_claim(self):
        self.lanes[0]['native'][0]['agent'] = ''
        self.reject(self.lanes, 'expected nonempty text')

    def test_cleanup_errors_survivors_and_missing_receipt_reject(self):
        for field, value in (('outcome', 'failed'), ('errors', ['grace expired']),
                             ('survivors', ['owned-controller']), ('evidence', {})):
            with self.subTest(field=field):
                lanes = copy.deepcopy(self.lanes)
                lanes[0]['cleanup'][field] = value
                self.reject(lanes, 'cleanup lost or failed|external evidence reference')

    def test_repeat_requires_every_original_selector_without_skips(self):
        for name in proofs.REPEAT_MODULES:
            for alteration in ('missing', 'skipped'):
                with self.subTest(name=name, alteration=alteration):
                    lanes = copy.deepcopy(self.lanes)
                    repeat = next(lane for lane in lanes if lane['phase'] == 'repeat')
                    if alteration == 'missing':
                        del repeat['repeat_modules'][name]
                    else:
                        repeat['repeat_modules'][name]['outcome'] = 'skipped'
                    self.reject(lanes, 'repeat modules|check did not pass')

    def test_ordinary_cannot_borrow_repeat_evidence(self):
        self.lanes[0]['repeat_modules'] = {name: check(name) for name in proofs.REPEAT_MODULES}
        self.reject(self.lanes, 'repeat modules')

    def test_independent_lanes_cannot_reuse_build_state_workspace_or_events(self):
        for field in proofs.ISOLATION_FIELDS:
            with self.subTest(field=field):
                lanes = copy.deepcopy(self.lanes)
                lanes[1]['isolation'][field] = lanes[0]['isolation'][field]
                self.reject(lanes, 'isolation identity reused')

    def test_independent_lanes_cannot_reuse_original_root(self):
        for field in ('id', 'reentry', 'lookup', 'restart'):
            self.lanes[1]['root'][field] = self.lanes[0]['root']['id']
        self.reject(self.lanes, 'original root reused')

    def reject_cross_lane_reuse(self, collection, field):
        for source in range(4):
            for target in range(source + 1, 4):
                with self.subTest(source=source, target=target, field=field):
                    lanes = copy.deepcopy(self.lanes)
                    lanes[target][collection][0][field] = lanes[source][collection][0][field]
                    self.reject(lanes, 'reused across lanes: ' + field)

    def test_helper_execution_keys_cannot_be_reused_across_lanes(self):
        self.reject_cross_lane_reuse('helpers', 'execution_key')

    def test_native_claims_cannot_be_reused_across_lanes(self):
        self.reject_cross_lane_reuse('native', 'claim')

    def test_native_agents_cannot_be_reused_across_lanes(self):
        self.reject_cross_lane_reuse('native', 'agent')

    def test_native_sessions_cannot_be_reused_across_lanes(self):
        self.reject_cross_lane_reuse('native', 'session')

    def test_repeat_cannot_copy_complete_ordinary_execution_records(self):
        self.lanes[2]['helpers'] = copy.deepcopy(self.lanes[0]['helpers'])
        self.lanes[2]['native'] = copy.deepcopy(self.lanes[0]['native'])
        self.reject(self.lanes, 'reused across lanes')

    def test_synthetic_and_external_documents_cannot_be_mixed(self):
        self.lanes[0]['provenance'] = 'external'
        self.reject(self.lanes, 'cannot be mixed')

    def test_schema_errors_are_explicit_not_key_or_type_errors(self):
        for value in (None, [], 'passed', 1):
            with self.subTest(value=value):
                lanes = copy.deepcopy(self.lanes)
                lanes[0] = value
                self.reject(lanes, 'unexpected or missing fields')


if __name__ == '__main__':
    unittest.main()
