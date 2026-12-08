"""Pure new-contract tests, genuine local preparation; no dispatch/acceptance proof."""
import copy
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import admission, derived_package, dk_pr_fix
from test_dk_pr_fix_runtime import PreflightFixture


class Definitions(PreflightFixture):
    def record(self, agents):
        selected = ['review' if agent is None else {'task':'review','agent':agent} for agent in agents]
        result = admission.prepare(request=self.request, configuration=None,
            invocation={'options':{'tasks':[{'stage':'reviews'}], 'finalizers':[], 'reviewers':selected}},
            deployment=self.deployment, roles=dk_pr_fix.role_catalog(self.clean),
            roots={'repository':self.repo, dk_pr_fix.INSTALL_ROOT:self.clean})
        self.assertEqual(result['preflight'], 'prepared', result)
        self.assertEqual(result['structural'], 'pending')
        self.assertEqual(len(result['prepared']['tasks']), len(agents))
        return result['prepared']

    def source(self):
        return derived_package._files(self.clean)[0]

    def test_actual_role_lines_and_literal_efforts_preserve_original_graph(self):
        files = self.source()
        before = copy.deepcopy(files)
        record = self.record([{'reasoning_effort':e} for e in ('low','high')])
        saved = copy.deepcopy(record)
        result = derived_package._native_control_assets(record, files)
        base = files['workflows/agents/reviewer.yaml'][1]
        self.assertEqual(len(result['bindings']), 2)
        self.assertEqual(set(result['definitions']) & set(dk_pr_fix.ROLES), set(dk_pr_fix.ROLES))
        for task, occurrence in zip(record['tasks'], result['bindings']):
            self.assertEqual(set(occurrence), {'task','native_control'})
            self.assertEqual(occurrence['task'], task['id'])
            binding = occurrence['native_control']
            self.assertEqual(set(binding), {'version','binding','base_role','base_sha256','requested',
                                            'selector','definition_path','definition_sha256'})
            effort = task['agent']['reasoning_effort']
            self.assertEqual(binding['requested'], task['agent'])
            expected_key = {'base_role':'reviewer', 'base_sha256':hashlib.sha256(base).hexdigest(),
                            'requested':task['agent']}
            self.assertEqual(binding['binding'], hashlib.sha256(admission.canonical(expected_key)).hexdigest())
            if effort == 'high':
                self.assertEqual(binding['selector'], 'reviewer')
                self.assertEqual(binding['definition_path'], 'workflows/agents/reviewer.yaml')
                self.assertNotIn(binding['definition_path'], result['assets'])
                data = base
            else:
                self.assertEqual(binding['selector'], 'controlled_'+binding['binding'][:20])
                mode, data = result['assets'][binding['definition_path']]
                self.assertEqual(mode, 0o644)
            expected = base.replace(b'reasoning-effort: "high"\n',
                                    ('reasoning-effort: '+json.dumps(effort)+'\n').encode())
            self.assertEqual(data, expected)
            self.assertEqual(binding['definition_sha256'], hashlib.sha256(data).hexdigest())
            admission.role_definition(data, 'actual derived role')
        original = json.loads(files['skill-graph.json'][1])['workflows/native.yml']['document']
        actual = json.loads(result['assets']['workflows/native.yml'][1])
        changed = copy.deepcopy(original)
        changed['jobs']['initial']['steps'][0]['with']['agent']['definitions'] = result['definitions']
        self.assertEqual(actual, changed)
        for role in dk_pr_fix.ROLES:
            self.assertEqual(files[dk_pr_fix.ROLES[role]], before[dk_pr_fix.ROLES[role]])
        self.assertFalse(result['manifest']['execution_authority'])
        self.assertEqual(result['manifest']['assets'], derived_package._records(result['assets']))
        self.assertEqual(result['manifest']['source_files'], derived_package._records(files))
        self.assertEqual(files, before)
        self.assertEqual(record, saved)


    def test_actual_prepared_model_line_and_missing_effort_append_are_preserved(self):
        path = self.clean / 'workflows/agents/reviewer.yaml'
        original = path.read_bytes()
        changed = original.replace(b'reasoning-effort: "high"\n', b'model: "original-role-model"\n')
        path.write_bytes(changed)
        dk_pr_fix.write_closure(self.clean)
        record = self.record([{'model':'separate-requested-model', 'reasoning_effort':'none'}])
        result = derived_package._native_control_assets(record, self.source())
        [occurrence] = result['bindings']
        self.assertEqual(occurrence['task'], record['tasks'][0]['id'])
        binding = occurrence['native_control']
        data = result['assets'][binding['definition_path']][1]
        self.assertEqual(data, changed + b'reasoning-effort: "none"\n')
        self.assertIn(b'model: "original-role-model"\n', data)
        self.assertNotIn(b'separate-requested-model', data)
        self.assertEqual(binding['requested'], record['tasks'][0]['agent'])
        self.assertEqual(binding['base_sha256'], hashlib.sha256(changed).hexdigest())
