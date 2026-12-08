"""Current selected-input rules with values, without compiler/journal setup.

The integration suite keeps actual produced capsules, consumer validation,
source changes, retained slot and receipt loss, and restored publications.
"""
import copy
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, derived_package, semantic
from cf_workflows import selected_current_inputs as current
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport, current_selected_binding
from cf_workflows.validator_binding import BindingError
from tests.test_claude_input_rules import CONFIG, DEFINITION_SHA, binding_values, prepared_value

CODEX_PROFILE = 'codex-app-server@0.173.0/local-skill-no-delegation-v1'
CLAUDE_PROFILE = 'claude-sdk@0.3.334/local-skill-v1'
CHILD_PROFILE = 'claude-sdk@0.3.334/sonnet46-one-read-child-v1'


def current_values(provider=admission.CODEX_PROVIDER, *, child=False):
    report, target, prepared = binding_values(child=child)
    prepared['runtime']['providers'] = {'task': provider}
    prepared['profiles'] = {'task': {CODEX_PROFILE if provider == admission.CODEX_PROVIDER else
                                   CHILD_PROFILE if child else CLAUDE_PROFILE}}
    report['selected_runtime'] = 'codex-app-server@0.173.0' if provider == admission.CODEX_PROVIDER else 'claude-sdk@0.3.334'
    return report, target, prepared


def transport_value():
    # Construction owns path admission; the current-producer identity rules only
    # need the exact type, original inputs and inspection flag.
    transport = object.__new__(current.CurrentInitialSelectedTransport)
    transport.inspect_only = False
    original = {'request': {'instructions': 'Review the original change.'}, 'configuration': None,
                'invocation': {'skills': [{'id': 'lint-skill', 'model': 'selected-model'}]},
                'deployment': {'agents': {'task': {'provider': admission.CODEX_PROVIDER}}}}
    transport.context = {'request': {'inputs': copy.deepcopy(original)}}
    transport._current_initial_inputs = None
    return transport, original


class CurrentInputRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('current input unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def bind(self, report, target, prepared):
        return current_selected_binding(report, target=target, config=CONFIG, selected_role='task',
                                        _definition_sha256=DEFINITION_SHA, _prepared=prepared)

    def assert_injury_refused(self, injury, *, child=False):
        report, target, prepared = current_values(admission.CLAUDE_PROVIDER if child else admission.CODEX_PROVIDER,
                                                  child=child)
        self.assertEqual(self.bind(report, target, prepared), report)
        injury(report)
        with self.assertRaises(BindingError):
            self.bind(report, target, prepared)

    def test_valid_current_binding_is_detached_for_each_supported_profile(self):
        for provider, child in ((admission.CODEX_PROVIDER, False), (admission.CLAUDE_PROVIDER, False),
                                (admission.CLAUDE_PROVIDER, True)):
            with self.subTest(provider=provider, child=child):
                report, target, prepared = current_values(provider, child=child)
                original = copy.deepcopy(report)
                result = self.bind(report, target, prepared)
                self.assertEqual(result, report)
                result['effective_controls']['native_tools'].append('Bash')
                self.assertEqual(report, original)
                self.assertEqual(result['execution_authority'], 'none')

    def test_legacy_component_report_cannot_admit_current_compiler(self):
        self.assert_injury_refused(lambda report: report.update(selected_runtime='codex-app-server@0.172.0'))

    def test_current_component_wrong_model_refuses_before_validator(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(model='foreign-model'))

    def test_declared_child_high_effort_is_not_substituted_for_dispatcher_empty_effort(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(effort='high'), child=True)

    def test_required_child_missing_read_refuses(self):
        self.assert_injury_refused(lambda report: report['effective_controls'].update(native_tools=[]), child=True)

    def test_ledger_refuses_before_both_original_plan_boundaries(self):
        transport, original = transport_value()
        transport._exact()
        # Only presence matters to this early guard; an actual SQLite ledger
        # would test the same branch while adding no evidence about the rule.
        ledger = object()
        with patch.object(acceptance, 'plan', side_effect=AssertionError('plan after current ledger')), \
                patch.object(SelectedSemanticTransport, 'structural_admission',
                             return_value={'preflight': 'admitted'}) as structural:
            self.assertEqual(semantic.admit(**original, roles={}, roots={}, transport=transport)['preflight'], 'admitted')
            structural.reset_mock()
            with self.assertRaises(admission.AdmissionError):
                semantic.admit(**original, roles={}, roots={}, transport=transport, ledger=ledger)
            with self.assertRaises(admission.AdmissionError):
                semantic.assess({}, {}, 'original', [], transport, ledger)
            structural.assert_not_called()

    def test_mixed_or_unsupported_profile_markers_cannot_select_replay(self):
        for profile in (CODEX_PROFILE, CLAUDE_PROFILE, CHILD_PROFILE):
            self.assertEqual(admission._selected_profile_epoch({'profiles': {'task': [profile]}}), 'current-initial')
        self.assertEqual(admission._selected_profile_epoch({'profiles': {'task': [admission.CODEX_SKILL_PROFILE]}}), 'legacy')
        for values in ([CODEX_PROFILE, admission.CLAUDE_SKILL_PROFILE],
                       ['codex-app-server@0.174.0/local-skill-no-delegation-v1']):
            with self.subTest(values=values), self.assertRaises(admission.AdmissionError):
                admission._selected_profile_epoch({'profiles': {'task': values}})

    def test_current_profile_selection_uses_actual_requested_provider_and_child_shape(self):
        for provider, child, profile in ((admission.CODEX_PROVIDER, False, CODEX_PROFILE),
                (admission.CLAUDE_PROVIDER, False, CLAUDE_PROFILE), (admission.CLAUDE_PROVIDER, True, CHILD_PROFILE)):
            with self.subTest(provider=provider, child=child):
                record = prepared_value(child=child)
                agent = {'provider': provider, 'execution': {'mode': 'local'}}
                self.assertEqual(admission._current_selected_skill_profiles(agent, list(record['skills'].values()), 'task'),
                                 {profile})
                report, target, current_record = current_values(provider, child=child)
                selected = derived_package._current_selected_plan(current_record)
                self.assertIs(selected[0], current_record)
                self.assertEqual(selected[2]['id'], 'lint-skill')
                current_record['profiles']['task'] = {admission.CODEX_SKILL_PROFILE}
                with self.assertRaisesRegex(ValueError, 'profile differs'):
                    derived_package._current_selected_plan(current_record)

    def test_foreign_subclass_and_handwritten_seal_refuse(self):
        transport, _ = transport_value()
        transport._exact()
        with self.assertRaises(BindingError):
            current.CurrentInitialSelectedInputs({})
        class Foreign(current.CurrentInitialSelectedTransport):
            pass
        foreign = object.__new__(Foreign)
        foreign.inspect_only = False
        with self.assertRaisesRegex(BindingError, 'exact original transport'):
            foreign.structural_admission()
        transport.inspect_only = True
        with self.assertRaisesRegex(BindingError, 'exact original transport'):
            transport._exact()

    def test_changed_or_revised_original_values_cannot_enter_initial_current_producer(self):
        transport, original = transport_value()
        original_record = copy.deepcopy(transport.context)
        with patch.object(SelectedSemanticTransport, 'structural_admission',
                          return_value={'preflight': 'admitted'}) as structural:
            self.assertEqual(transport.structural_admission(**original), {'preflight': 'admitted'})
            structural.assert_called_once_with(defaults=None, **original)
            structural.reset_mock()
            changed = copy.deepcopy(original)
            changed['invocation']['skills'][0]['model'] = 'different'
            for arguments, defaults in ((changed, None), (original, {})):
                with self.subTest(defaults=defaults), self.assertRaisesRegex(BindingError, 'original unrevised inputs'):
                    transport.structural_admission(defaults=defaults, **arguments)
            structural.assert_not_called()
        self.assertEqual(transport.context, original_record)
