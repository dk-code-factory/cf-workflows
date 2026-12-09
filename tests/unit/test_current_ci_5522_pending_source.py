"""Current source geometry only: no engine, image, workflow or native admission."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import current_ci_5522_component as component
from tests import public_entry_ci_fixture as fixture
from tests.current_ci_5522_original_component import CIRuntimeBoundary


class PendingCurrentSource(unittest.TestCase):
    def test_missing_actual_tuple_refuses_constructor_before_parent_or_image(self):
        pending = component.engine_binding()
        pending['bundle'] = None
        with patch.object(component, 'engine_binding', return_value=pending), \
             patch.object(CIRuntimeBoundary, '__init__') as parent, \
             patch.object(component, 'current_receipt') as image:
            with self.assertRaisesRegex(ValueError, 'artifacts missing'):
                component.CurrentCIRuntimeBoundary(self)
            parent.assert_not_called()
            image.assert_not_called()

    def test_actual_constructor_contract_chain_matches_current_product_before_engine(self):
        # This is the real public constructor contract chain, not a copied manifest.
        value = fixture.check_contract()
        self.assertFalse(value['runtime_qualified'])
        from cf_workflows import installed_plans
        self.assertEqual(installed_plans.CODEX_RUNTIME, 'codex-app-server@0.173.0')

    def test_private_hold_173_is_exact_single_literal_derivative_and_real_version_wire(self):
        path = component.current_hold_fixture()
        original = fixture.FIXTURE / 'hold_codex.py'
        self.assertEqual(path.read_bytes().replace(b"VERSION = '0.173.0'", b"VERSION = '0.172.0'"),
                         original.read_bytes())
        self.assertNotEqual(path, original)
        result = subprocess.run([sys.executable, '-B', str(path), '--version'],
            env={'PATH': os.defpath}, capture_output=True, timeout=2, check=True)
        self.assertEqual(result.stdout, b'codex-cli 0.173.0\n')
        self.assertEqual(result.stderr, b'')
        selected = component.CurrentCIRuntimeBoundary.__new__(component.CurrentCIRuntimeBoundary)
        self.assertEqual(selected.provider_fixture(), path)

    def test_private_hold_changed_original_or_derived_bytes_refuse(self):
        original = (fixture.FIXTURE / 'hold_codex.py').read_bytes()
        derived = component.current_hold_fixture().read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'hold_codex.py').write_bytes(original)
            target = root / 'hold_codex173.py'
            target.write_bytes(derived)
            with patch.object(fixture, 'FIXTURE', root), \
                 patch.object(component, 'MANIFEST', root / 'manifest.json'):
                self.assertEqual(component.current_hold_fixture(), target)
                target.write_bytes(derived + b'\n')
                with self.assertRaisesRegex(ValueError, 'derivative differs'):
                    component.current_hold_fixture()
                target.write_bytes(derived)
                (root / 'hold_codex.py').write_bytes(original + b'\n')
                with self.assertRaisesRegex(ValueError, 'original HOLD source differs'):
                    component.current_hold_fixture()
