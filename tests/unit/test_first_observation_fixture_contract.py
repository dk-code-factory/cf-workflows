"""Finite plaintext probe controls; synthetic envelopes grant no engine authority."""
import copy
import json
import os
from pathlib import Path
import subprocess
import socket
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
import importlib.util

from tests import test_first_observation_controller_runtime as controller_fixture

FIXTURE = controller_fixture.FIXTURE


class PlaintextProbeContract(unittest.TestCase):

    def test_actual_stage_frontmatter_descriptor_and_captured_dispatcher_manifest(self):
        from cf_workflows import package
        with tempfile.TemporaryDirectory() as directory:
            project = controller_fixture.stage_probe(Path(directory) / 'project')
            descriptor = package.parse_descriptor((project / 'plugin.yaml').read_bytes())
            skill, = descriptor['skills']
            self.assertEqual(package.skill_metadata((project / skill['path']).read_bytes(), skill['path'])['name'],
                             skill['name'])
            self.assertEqual(skill['workflow'], 'workflows/probe.yml')
            self.assertEqual(descriptor['engine-version'], '0.2.20')
            manifest = package.dispatcher_manifest(project, skill, build_modes=True)
            self.assertTrue(manifest)
            prefix = 'host/'
            for path in (project / 'host').rglob('*.py'):
                relative = path.relative_to(project).as_posix()
                compile(path.read_bytes(), 'captured:' + relative, 'exec')
                parts = relative[len(prefix):-3].split('/')
                if parts[-1] == '__init__': parts.pop()
                self.assertTrue(parts and all(part.isidentifier() for part in parts), relative)
            self.assertFalse((project / 'host/cf_workflows/workflows').exists())
            self.assertTrue((project / 'host/cf_workflows/_retained_helper_sources.py').is_file())
            retained = b'\n'.join(path.read_bytes() for path in project.rglob('*') if path.is_file())
            retained += str(project).encode()
            self.assertIn(b'probe', retained)  # The first attempt's account ID collided.
            for value in controller_fixture.SYNTHETIC_AUTH['tokens'].values():
                self.assertNotIn(value.encode(), retained)
            self.assertEqual((project / 'host/main.py').read_bytes(), (FIXTURE / 'host.py').read_bytes())
            self.assertEqual((project / 'workflows/probe.yml').read_bytes(), (FIXTURE / 'probe.yml').read_bytes())
            self.assertIn(b'caller-deadline: original-context-v1', (project / skill['workflow']).read_bytes())
            (project / skill['path']).write_text('missing frontmatter')
            with self.assertRaises(package.PackageError):
                package.skill_metadata((project / skill['path']).read_bytes(), skill['path'])

    def test_actual_probe_host_uses_product_initial_and_terminal_output_contract(self):
        spec = importlib.util.spec_from_file_location('first_probe_host', FIXTURE / 'host.py')
        host = importlib.util.module_from_spec(spec); spec.loader.exec_module(host)
        from cf_workflows.installed_workflows import CIObservationTransport
        self.assertIs(host.CIObservationTransport, CIObservationTransport)

    def test_finite_real_loader_preflight_cannot_save_or_start_an_original(self):
        spec = importlib.util.spec_from_file_location('first_probe_preflight', FIXTURE / 'host.py')
        host = importlib.util.module_from_spec(spec); spec.loader.exec_module(host)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = dict(scope=dict(original_root=directory,workspace=directory),
                           request={'inputs':{},'operation':'preflight'})
            engine = SimpleNamespace(package_identity=lambda **kw:{'digest':'original'},
                inspect_workflow_pure_v1=lambda **kw:{'identity':'pure','bound':True},
                inspect_workflow=lambda **kw:{'identity':'configured','bound':True})
            self.assertEqual(host.dispatch(context,engine),dict(preflight=True,pure_bound=True,
                configured_bound=True,attempted=False))
            self.assertFalse((root/'probe-original.json').exists())

    def test_real_task_state_socket_path_fits_private_directory(self):
        with tempfile.TemporaryDirectory(prefix='cf-fo-', dir='/tmp') as directory:
            root = Path(directory)
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)
            path = controller_fixture.validate_task_state_temp_path(root)
            path.parent.mkdir(mode=0o700)
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(str(path))
                self.assertTrue(path.is_socket())
            path.unlink(); path.parent.rmdir()




    def invoke(self, root, request):
        return subprocess.run([sys.executable, '-I', '-B', str(FIXTURE / 'helper.py'),
            str(root / 'spec.json'), 'probe', '/unused-synthetic-socket'], input=json.dumps(request).encode(),
            env={'PATH': os.defpath}, capture_output=True, timeout=2)

    def test_closed_helper_phases_release_guard_and_deadline_refusals(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'spec.json').write_text(json.dumps(dict(workspace=directory, log=str(root / 'log'))))
            (root / 'spec.json').chmod(0o600); (root / 'log').touch(mode=0o600)
            (root / 'probe-release.json').write_text('{"release":"original"}')
            (root / 'probe-release.json').chmod(0o600)
            owner = {'run_id': 'original', 'generation': 1}
            for phase in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'):
                request = dict(phase=phase, runtime_owner=owner, context={'run_id': 'original'})
                request['caller_deadline'] = dict(version=1, clock='linux-clock-monotonic-v1',
                    end_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+1_000_000_000,
                    scope=dict(phase=phase, runtime_owner=owner))
                result = self.invoke(root, request)
                self.assertEqual(result.returncode, 0, result.stderr)
                observed = json.loads(result.stdout)
                self.assertEqual(observed['phase'], phase)
                self.assertEqual(observed['capabilities'], ['bindings', 'execute', 'validate_checkpoint', 'reconcile'])
                self.assertEqual(observed['read_only_phases'], ['bindings', 'validate_checkpoint', 'reconcile'])
            retained = (root / 'log').read_bytes()
            self.assertEqual(len(retained.splitlines()), 4)
            self.assertNotIn(b'task_state', retained)
            for injury in ('expired', 'foreign-phase', 'foreign-owner'):
                bad = copy.deepcopy(request)
                if injury == 'expired': bad['caller_deadline']['end_ns'] = 1
                elif injury == 'foreign-phase': bad['caller_deadline']['scope']['phase'] = 'foreign'
                else: bad['caller_deadline']['scope']['runtime_owner'] = {'run_id': 'foreign'}
                self.assertNotEqual(self.invoke(root, bad).returncode, 0)

    def test_unknown_release_and_linked_or_public_spec_refuse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); spec = root / 'spec.json'
            spec.write_text(json.dumps(dict(workspace=directory, log=str(root / 'log')))); spec.chmod(0o600)
            (root / 'log').touch(mode=0o600)
            release = root / 'probe-release.json'; release.write_text('{"release":"foreign"}'); release.chmod(0o600)
            owner = {'run_id': 'original', 'generation': 1}
            request = dict(phase='execute', runtime_owner=owner, context={})
            request['caller_deadline'] = dict(end_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+1_000_000_000,
                scope=dict(phase='execute', runtime_owner=owner))
            self.assertNotEqual(self.invoke(root, request).returncode, 0)
            spec.chmod(0o644)
            self.assertNotEqual(self.invoke(root, request).returncode, 0)
            spec.chmod(0o600); os.link(spec, root / 'hardlink')
            self.assertNotEqual(self.invoke(root, request).returncode, 0)
