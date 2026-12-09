"""E1 projection only: genuine generated source, deterministic semantic ports.

No actual engine inspection, controller, provider or target workflow runs here.
"""
import copy
from pathlib import Path
import shutil
from unittest.mock import patch

from test_admission import Fixture
from test_selected_skill_target_runtime import GeneratedCase
from test_installed_selected_semantics_runtime import SelectedChecks
from cf_workflows import acceptance, admission, dk_pr_fix, semantic, skill_installation, skills
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport
from cf_workflows.validator_binding import BindingError


class ProjectionChecks:
    def assess(self, ledger=None):
        return semantic.admit(**SelectedChecks.arguments(self), transport=self.transport, ledger=ledger)

    def project(self, result, inputs=None, entry='workflows/main.yml'):
        if inputs is None:
            inputs = dk_pr_fix.workflow_projection(result['snapshot'])['inputs']
        return self.transport._selected_specialization(result, inputs=inputs, entry=entry)

    def preflight(self, ledger=None):
        return dk_pr_fix.preflight(request=self.request, configuration=None,
            invocation=self.prepared['prepared']['invocation'],
            deployment=self.skill_deployment(admission.CODEX_PROVIDER),
            repository=self.repo, install=self.install, transport=self.transport,
            roots={key: value for key, value in self.roots.items() if key not in ('repository',dk_pr_fix.INSTALL_ROOT)},
            home=self.base / 'state-home', ledger=ledger)

    def test_generated_preflight_projects_and_stages_only_original_private_request(self):
        SelectedChecks.setup_transport(self)
        result = self.preflight()
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual(result['semantic'], 'accepted')
        self.assertEqual(len(self.engine.started), 1)
        self.assertEqual(self.engine.started[0]['purpose'], 'validation')
        self.assertIn('selected_specialization', result)
        self.assertNotIn('specialization', result)
        selected = result['selected_specialization']
        self.assertEqual(selected['inputs'], result['inputs'])
        self.assertEqual(result['installation']['root'], selected['root'])
        self.assertFalse(result['installation']['certified'])
        before = copy.deepcopy(selected)
        with patch.object(skill_installation, 'stage', side_effect=AssertionError('legacy selected staging')):
            dk_pr_fix.stage_request(result)
            dk_pr_fix.stage_request(result)
        self.assertEqual(result['selected_specialization'], before)
        request = Path(result['state']['namespace']) / result['state']['request']
        self.assertEqual(request.read_bytes(), admission.canonical(result['state']['request_document']))
        self.assertFalse((self.transport.retained_root / 'workflows').exists())
        self.assertFalse((self.transport.retained_root / 'sessions').exists())

    def test_canonical_acceptance_reuse_keeps_original_native_evidence(self):
        SelectedChecks.setup_transport(self)
        ledger = acceptance.Ledger(self.base / 'acceptance.sqlite3')
        self.addCleanup(ledger.close)
        first = self.preflight(ledger)
        self.assertEqual(first['preflight'], 'admitted', first.get('error'))
        again = self.preflight(ledger)
        self.assertEqual(again['preflight'], 'admitted', again.get('error'))
        self.assertEqual(len(self.engine.started), 1)
        self.assertTrue(again['reuse']['reused'])
        self.assertEqual(first['selected_specialization'], again['selected_specialization'])
        self.assertEqual(first['admission']['evidence_refs'], again['admission']['evidence_refs'])


    def test_configuration_source_retained_package_and_input_drift_refuse(self):
        SelectedChecks.setup_transport(self)
        accepted = self.assess()
        self.assertEqual(accepted['preflight'], 'admitted', accepted.get('error'))
        selected = self.project(accepted)
        paths = [self.repo / 'agents.yml', self.install / 'workflows/native.yml',
                 Path(selected['root']) / 'workflows/native.yml', Path(selected['root']).with_suffix('.json')]
        for path in paths:
            original = path.read_bytes()
            if path.suffix == '.json':
                changed = admission.load_json(original)
                changed['inputs']['turns'] += 1
                path.write_bytes(admission.canonical(changed))
            else:
                path.write_bytes(original + b' ')
            with self.subTest(path=str(path)), self.assertRaises((BindingError, ValueError)):
                self.project(accepted)
            path.write_bytes(original)
        root = Path(selected['root'])
        [binding] = selected['manifest']['bindings'].values()
        role = root / binding['role']
        original_mode = role.stat().st_mode & 0o777
        role.chmod(0o755)
        with self.assertRaises(ValueError):
            self.project(accepted)
        role.chmod(original_mode)
        self.assertEqual(self.project(accepted), selected)
        shutil.rmtree(root)
        with patch.object(skill_installation, '_capture', side_effect=AssertionError('recapture')):
            with self.assertRaisesRegex(ValueError, 'missing'):
                self.project(accepted)
        self.assertEqual(len(self.engine.started), 1)

    def test_removed_original_skill_uses_retained_bytes_without_recapture(self):
        SelectedChecks.setup_transport(self)
        accepted = self.assess()
        selected = self.project(accepted)
        shutil.rmtree(self.skills_root)
        with patch.object(skill_installation, '_capture', side_effect=AssertionError('recapture')):
            self.assertEqual(self.project(accepted), selected)
        plan = skills.session_plan(accepted)
        self.assertEqual(len(plan['with_skills']), 1)
        self.assertEqual(plan['verification']['skills'], [])
        self.assertTrue(any(not occurrence['skills'] for occurrence in plan['occurrences']))
        self.assertEqual(len(self.engine.started), 1)

    def test_revised_or_refused_proposal_clears_every_inprocess_projection(self):
        SelectedChecks.setup_transport(self)
        original = self.assess()
        self.assertEqual(original['preflight'], 'admitted', original.get('error'))
        detached = copy.deepcopy(self.transport._selected_prepared)
        self.prepared['prepared']['invocation']['skills'][0]['model'] = 'gpt-5.4-mini'
        self.assertEqual(self.transport._selected_prepared, detached)
        revised = self.assess()
        self.assertEqual(revised['preflight'], 'admitted', revised.get('error'))
        with self.assertRaises(BindingError):
            self.project(original)
        self.project(revised)
        arguments = SelectedChecks.arguments(self)
        arguments['invocation'] = {'options': {'unknown': 1}}
        self.assertEqual(self.transport.structural_admission(**arguments)['preflight'], 'rejected')
        self.assertTrue(all(value is None for value in (self.transport._selected_prepared,
            self.transport._selected_target, self.transport._selected_structural, self.transport._selected_proof)))
        with self.assertRaises(BindingError):
            self.project(revised)

    def test_clarification_removal_keeps_unresolved_default_boundary(self):
        SelectedChecks.setup_transport(self)
        self.engine.verdict.update(verdict='needs_clarification', uncertainties=[{'id': 'u1',
            'paths': ['invocation.skills[0]'], 'question': 'Use this exact skill?'}])
        pending = self.preflight()
        self.assertEqual(pending['preflight'], 'waiting', pending.get('error'))
        [gate] = self.engine.gates.values()
        assignment = self.engine.started[0]['intent']['inputs']['input']['assignment']
        [skill] = assignment['input']['custom']['skills'].values()
        gate.update(state='accepted', answer={'answer_id': 'remove-1', 'evidence_id': gate['evidence_id'],
            'value': {'action': 'remove', 'paths': skill['references']}})
        revised = self.preflight()
        self.assertEqual(revised['preflight'], 'blocked', revised.get('error'))
        self.assertNotIn('selected_specialization', revised)
        self.assertIsNone(self.transport._selected_prepared)
        self.assertIsNone(self.transport._selected_target)
        self.assertIsNone(self.transport._selected_proof)
        self.assertEqual(len(self.engine.started), 2)

    def test_selected_projection_refusal_cannot_fall_back_to_legacy(self):
        SelectedChecks.setup_transport(self)
        with patch.object(SelectedSemanticTransport, '_selected_specialization',
                          side_effect=BindingError('selected refusal')), patch.object(
                skill_installation, 'prepare', side_effect=AssertionError('legacy fallback')):
            result = self.preflight()
        self.assertEqual(result['preflight'], 'rejected')
        self.assertEqual(result['error'], {'path': 'custom.skills', 'message': 'selected refusal'})
        self.assertNotIn('specialization', result)
        self.assertNotIn('selected_specialization', result)






def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
