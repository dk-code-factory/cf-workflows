"""Actual later source guards must survive the historical inverse composition."""
from pathlib import Path
import unittest

from repository_issue_original_inverse import original
import selected_current_continuation_inverse as continuation

ROOT=Path(__file__).resolve().parents[2]


class HistoricalComposition(unittest.TestCase):
    def test_admission_composition_refuses_changed_new_guard_and_unrelated_statement(self):
        name='cf_workflows/admission.py'
        raw=(ROOT/name).read_bytes()
        changed=raw.replace(b"if key == 'drafting' and isinstance(item, dict):",
                            b"if key == 'drafting':",1)
        self.assertNotEqual(changed,raw)
        for injury in (changed,raw+b'\npass\n'):
            with self.assertRaises(AssertionError):original(self,name,injury)

    def test_continuation_composition_refuses_changed_shared_guard_and_unrelated_statement(self):
        name='cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py'
        raw=(ROOT/name).read_bytes()
        changed=raw.replace(b'if "target" in plan:',b'if False:',1)
        self.assertNotEqual(changed,raw)
        for injury in (changed,raw+b'\npass\n'):
            with self.assertRaises(ValueError):continuation.restore(name,injury)

    def test_retained_audit_composition_refuses_changed_guard_and_unrelated_statement(self):
        from shared_source_inverse_composition import restore_current_audit
        name='cf_workflows/installed_selected_state.py'
        raw=(ROOT/name).read_bytes()
        changed=raw.replace(b'archive=False',b'archive=True',1)
        self.assertNotEqual(changed,raw)
        for injury in (changed,raw+b'\npass\n'):
            with self.assertRaises(ValueError):restore_current_audit(name,injury)
