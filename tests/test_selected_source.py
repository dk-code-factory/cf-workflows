"""Finite selected graph reconstruction; scripted semantic admission only."""
import copy
import importlib
import json
import shutil

from cf_workflows import dk_pr_fix, selected_control_component
from test_admission import Fixture
from test_skill_installation import Specialization
from test_native_control_projection import ProjectionSource


class SelectedSource(Fixture):
    prepared = Specialization.prepared
    helpers = ProjectionSource.helpers

    def setUp(self):
        super().setUp()
        self.install = self.base / 'installed source'
        shutil.copytree(dk_pr_fix.INSTALL, self.install)
        self.home = self.base / 'state home'

    def component(self, *, children=None, tasks=None):
        prepared = self.prepared(children=children, tasks=tasks)
        self.assertEqual(prepared['preflight'], 'admitted', prepared.get('error'))
        dk_pr_fix.stage_request(prepared)
        output = self.base / 'controlled-selected'
        selected_control_component.stage(prepared, output)
        from scripts.check_selected_component_contract import check
        self.assertEqual(check(output)['execution_authority'], 'none')
        _, _, controls, _ = self.helpers(output)
        reader = importlib.import_module(controls.__package__ + '.selected_source')
        return prepared, output, controls, reader

    def test_original_selected_graph_and_complete_forwarding_reconstruct_without_external_source(self):
        prepared, output, controls, reader = self.component()
        before = dk_pr_fix.closure_digests(prepared['specialization']['root'])
        contract, selected = reader.validate(controls._files(output))
        self.assertEqual(len(selected), 1)
        native = json.loads((output / 'workflows/native.yml').read_bytes())
        self.assertEqual(selected[0]['selection']['resources'], ['refs/rules.md'])
        self.assertNotIn('skill', native['jobs']['initial']['steps'][0]['with'])
        self.assertEqual(contract['sessions']['verification']['definition'], 'verifier')
        self.assertEqual(native['step-definitions']['retained-helper']['step']['caller-deadline'], 'original-context-v1')
        self.assertEqual(before, dk_pr_fix.closure_digests(prepared['specialization']['root']))

    def test_required_read_child_and_shared_skill_occurrences_reconstruct(self):
        child = {'name': 'review', 'prompt': 'Inspect rules.', 'description': 'Inspect rules',
                 'resources': ['refs/rules.md']}
        tasks = [{'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint-skill'},
                  {'task': 'review', 'skill': 'lint-skill'}, 'review']]}]
        _, output, controls, reader = self.component(children=[child], tasks=tasks)
        contract, selected = reader.validate(controls._files(output))
        self.assertEqual(len(selected), 2)
        self.assertEqual(len(contract['sessions']['verification']['sources']), 2)
        self.assertEqual(selected[0]['selection']['evidence']['children'], ['review'])
        self.assertEqual(selected[0]['selection']['children'][0]['tools'], ['Read'])

    def test_rehashed_source_graph_binding_and_deadline_injuries_refuse(self):
        _, output, controls, reader = self.component()
        files = controls._files(output)
        for injury in ('child', 'sibling', 'metadata', 'definition', 'source', 'deadline', 'foreign'):
            changed = copy.deepcopy(files)
            contract = json.loads(changed[reader.CONTRACT][1])
            if injury in ('child', 'metadata'):
                if injury == 'child': contract['sessions']['occurrences'][0]['evidence']['children'] = []
                else: contract['inputs']['supplied_bindings'] = {}
                # Anchor/outer closure repairs must not make a foreign binding valid.
                if injury == 'child': contract['sessions']['occurrences'][0]['selection']['resources'] = []
                contract['anchor'] = controls.digest({k:v for k,v in contract.items() if k != 'anchor'})
                changed[reader.CONTRACT] = (0o644, controls.canonical(contract))
            elif injury in ('sibling', 'deadline'):
                native = json.loads(changed['workflows/native.yml'][1])
                if injury == 'sibling': native['jobs']['initial']['steps'][0]['with']['model'] = 'foreign'
                else: del native['step-definitions']['retained-helper']['step']['caller-deadline']
                changed['workflows/native.yml'] = (0o644, reader._json(native))
            elif injury == 'definition':
                path = next(path for path in changed if path.startswith('workflows/agents/supplied_'))
                changed[path] = (changed[path][0], changed[path][1] + b'\n')
            elif injury == 'source':
                path = next(path for path in changed if path.startswith(reader.ORIGINALS + 'source/'))
                changed[path] = (0o644, changed[path][1] + b'\n')
            else: changed['foreign.json'] = (0o644, b'{}')
            closure = json.loads(changed['closure.json'][1])
            closure['files'] = {p:reader._sha(raw) for p, (_,raw) in changed.items() if p != 'closure.json'}
            changed['closure.json'] = (changed['closure.json'][0], reader._json(closure))
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                reader.validate(changed)

    def test_original_task_limit_stays_within_closed_source_response_bound(self):
        tasks = [{'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint-skill'}] * 38]}]
        _, output, controls, reader = self.component(tasks=tasks)
        from test_retained_source import RetainedReader
        self.source, self.module = output, importlib.import_module(controls.__package__ + '.selected_runtime')
        self.rc = reader.rc
        self.actions = self.base / 'actions'; self.actions.mkdir()
        for relative in ('helpers', 'agents', 'native.yml'):
            source = output / 'workflows' / relative
            if source.is_dir(): shutil.copytree(source, self.actions / relative)
            else: shutil.copyfile(source, self.actions / relative)
        for path in self.actions.rglob('*'):
            if path.is_file(): path.chmod(0o555 if path.stat().st_mode & 0o111 else 0o444)
        _, proof, _ = RetainedReader.proof(self)
        # Leave room for the real journal's longer identities/current-run
        # metadata. The engine still owns and enforces its exact 1 MiB cap.
        raw = json.dumps(proof, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()
        self.assertLessEqual(len(raw), reader.rc.MAX_BYTES - (16 << 10))
        print(json.dumps({'kind': 'cf-selected-source-bound-component-v1', 'selected_occurrences': 38,
            'scripted_current_run': True, 'source_response_bytes': len(raw),
            'existing_response_cap_bytes': reader.rc.MAX_BYTES, 'reserved_metadata_bytes': 16 << 10}))
