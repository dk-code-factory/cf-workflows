"""Cross-entry diagnostics cannot replace caller identity or execution proof."""
import copy
import hashlib
import unittest

from cf_workflows import admission, entry_inspection, installed_plans, scoped_admission
from tests.test_installed_plans import report


class EntryInspection(unittest.TestCase):
    def setUp(self):
        self.scope = {'version': 1, 'request_id': 'original', 'request_digest': '1' * 64,
            'original_digest': '2' * 64, 'host_digest': '3' * 64, 'workspace': '/disposable', 'skill': 'dk-config'}
        self.catalog = [{'name': 'dk-config', 'path': 'skills/dk-config/SKILL.md', 'workflow': 'workflows/config.yml'},
            {'name': 'dk-pr-fix', 'path': 'skills/dk-pr-fix/SKILL.md', 'workflow': 'workflows/main.yml'}]
        self.expected = {key: '1' * 64 for key in scoped_admission.SCOPE_FIELDS}
        plan = report(kind='dispatcher-entry-structural-plan-v1', selection_binding='captured-cross-entry-inspection-only')
        plan.pop('identity')
        self.report = {'version': 1, 'kind': 'dispatcher-entry-plan-pure-v1', 'identity': 'a' * 64,
            'status': 'pending', 'caller_digest': entry_inspection.caller_digest(self.scope),
            'caller_skill': 'dk-config', 'entry': 'dk-pr-fix', 'target_digest': 'b' * 64,
            'catalog_digest': entry_inspection.catalog_digest(self.catalog), 'plan': plan}

    def check(self, value=None, **updates):
        return entry_inspection.evidence(self.report if value is None else value,
            **{'caller_scope': self.scope, 'catalog': self.catalog, 'entry': 'dk-pr-fix',
               'scope': self.expected, 'config_sha256': '1' * 64, 'inputs_sha256': '1' * 64,
               'providers': {'selected': admission.CODEX_PROVIDER}, 'workflow': 'workflows/main.yml', **updates})

    def test_pending_and_unsupported_remain_diagnostic_evidence(self):
        bound = self.check()
        self.assertFalse(bound['plan']['admitted'])
        self.assertEqual(bound['plan']['execution_authority'], 'none')
        unsupported = copy.deepcopy(self.report)
        unsupported.update(status='unsupported')
        unsupported['plan'].update(bound=False, diagnostics=['unknown_catalog_control'])
        self.assertEqual(self.check(unsupported), unsupported)
        with self.assertRaises(admission.AdmissionError):
            installed_plans.evidence(self.report['plan'], scope=self.expected, config_sha256='1' * 64,
                inputs_sha256='1' * 64, providers={'selected': admission.CODEX_PROVIDER}, workflow='workflows/main.yml')

    def test_foreign_scope_catalog_source_inputs_and_proof_domain_reject(self):
        mutations = [lambda x: x.update(version=True), lambda x: x.update(status='structurally_admitted'),
            lambda x: x.update(caller_digest='f' * 64), lambda x: x.update(caller_skill='dk-pr-fix'),
            lambda x: x.update(entry='dk-config'), lambda x: x.update(catalog_digest='f' * 64),
            lambda x: x.update(target_digest='bad'), lambda x: x.update(identity=''),
            lambda x: x['plan'].update(kind='dispatcher-plan-pure-v1'),
            lambda x: x['plan'].update(identity='a' * 64),
            lambda x: x['plan'].update(selection_binding='actual-configured-runner'),
            lambda x: x['plan'].update(inputs_digest='f' * 64),
            lambda x: x['plan'].update(config_sha256='f' * 64),
            lambda x: x['plan'].update(original_package_digest='f' * 64),
            lambda x: x['plan'].update(execution_authority='start'),
            lambda x: x['plan']['occurrences'].append(copy.deepcopy(x['plan']['occurrences'][0]))]
        for mutation in mutations:
            value = copy.deepcopy(self.report)
            mutation(value)
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                self.check(value)
        catalog = copy.deepcopy(self.catalog)
        catalog[0]['workflow'] = 'workflows/native.yml'
        with self.assertRaises(admission.AdmissionError):
            self.check(catalog=catalog)

    def test_original_caller_digest_matches_pinned_go_struct_and_is_detached(self):
        raw = ('{"version":1,"request_id":"original","request_digest":"' + '1' * 64 +
            '","workspace_digest":"' + hashlib.sha256(b'/disposable').hexdigest() +
            '","source_digest":"' + '2' * 64 + '","host_digest":"' + '3' * 64 + '","skill":"dk-config"}').encode()
        self.assertEqual(entry_inspection.caller_digest(self.scope), hashlib.sha256(entry_inspection.DOMAIN + raw).hexdigest())
        bound = self.check()
        self.report['plan']['diagnostics'] = ['mutated']
        self.assertNotIn('diagnostics', bound['plan'])
