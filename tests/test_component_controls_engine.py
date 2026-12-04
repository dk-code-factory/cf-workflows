"""One cold baseline-controls RPC through a genuinely generated host package.

Host-package generation is bounded separately; no Go build or workflow runs.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from cf_workflows import admission, dk_pr_fix, package, runtime_package
from scripts.check_package_build import TOOLCHAIN_COMMIT
from tests.test_plan_admission_engine import SOURCE_FINGERPRINT

HOST = '''from cf_workflows.installed_dispatch import dispatch as canonical_dispatch

def dispatch(context, engine):
    calls, components = [], []
    class ColdOnly:
        def read_asset(self, name):
            if name not in ('host/cf_workflows/source-installation.json',
                            'host/cf_workflows/bootstrap/configuration-validator.toml'):
                raise AssertionError('unexpected captured asset: ' + name)
            calls.append('read_asset:' + name)
            return engine.read_asset(name)
        def package_identity(self, **kw):
            calls.append('package_identity')
            return engine.package_identity(**kw)
        def inspect_plan_pure_v1(self, **kw):
            calls.append('inspect_plan_pure_v1')
            return engine.inspect_plan_pure_v1(**kw)
        def inspect_component_controls_v1(self, **kw):
            calls.append('inspect_component_controls_v1')
            result = engine.inspect_component_controls_v1(**kw)
            components.append({'request': kw, 'response': result})
            return result
        def __getattr__(self, name):
            raise AssertionError('forbidden engine operation: ' + name)
    result = canonical_dispatch(context, ColdOnly())
    return {'result': result, 'calls': calls, 'components': components}
'''


def snapshot(root):
    return {path.relative_to(root).as_posix(): [stat.S_IMODE(path.stat().st_mode),
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None]
            for path in sorted(root.rglob('*'))}


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the pinned CLI')
class ComponentControlsEngine(unittest.TestCase):
    def test_captured_feedback_leaf_controls_without_execution(self):
        started = time.monotonic()
        cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True))
        with tempfile.TemporaryDirectory(prefix='baseline controls RPC ') as temporary:
            base = Path(temporary)
            source = runtime_package.stage(base / 'captured source')
            # Instrument engine calls around the canonical ingress, without
            # substituting workflow files, reports or the engine's RPC results.
            (source / 'host/main.py').write_text(HOST)
            dk_pr_fix.write_closure(source)
            repository = base / 'repository'
            repository.mkdir()
            tools = base / 'forbidden processes'
            tools.mkdir()
            marker = base / 'unexpected process'
            for name in ('codex', 'claude', 'node', 'gh', 'docker', 'podman', 'curl', 'wget', 'probe'):
                path = tools / name
                path.write_text('#!/bin/sh\nprintf invoked >> ' + "'" + str(marker) + "'" + '\nexit 91\n')
                path.chmod(0o700)
            (repository / 'agents.yml').write_text('agent-runtime: selected\nagents:\n  selected:\n'
                '    provider: codex-app-server\n    sandbox: workspace-write\n    model: configured-codex\n'
                '    command: ' + json.dumps(str(tools / 'probe')) + '\n'
                '    authentication: {mode: native, credential-file: absent-auth.json}\n')
            scratch = base / 'scratch'
            scratch.mkdir()
            environment = {'PATH': str(tools), 'HOME': str(base / 'absent home'),
                'XDG_STATE_HOME': str(base / 'absent state'), 'XDG_CONFIG_HOME': str(base / 'absent config'),
                'TMPDIR': str(scratch), 'LANG': 'C.UTF-8', 'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable}
            metadata = json.loads(subprocess.run([cli, 'version'], capture_output=True, text=True, check=True,
                                                env=environment, timeout=10).stdout)
            self.assertEqual((metadata['commit'], metadata['dirty'], metadata['source_fingerprint']),
                             (TOOLCHAIN_COMMIT, 'false', SOURCE_FINGERPRINT))
            staged = source
            original_source = snapshot(staged)
            generated = base / 'generated'
            build_command = [cli, 'plugin', 'build', '--target', 'codex', '--output', str(generated), str(staged)]
            build_started = time.monotonic()
            built = subprocess.run(build_command, env=environment, capture_output=True, text=True, timeout=12)
            build_elapsed = time.monotonic() - build_started
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            self.assertEqual(snapshot(staged), original_source, 'host generation changed source bytes')
            source = base / 'relocated installed'
            shutil.copytree(generated / 'cf-workflows/plugins/cf-workflows', source)
            descriptor = package.parse_descriptor((staged / 'plugin.yaml').read_bytes())
            binding = next(item for item in descriptor['skills'] if item['name'] == 'dk-pr-feedback-read')
            manifest = source / 'dispatchers/dk-pr-feedback-read.json'
            expected_manifest = package.dispatcher_manifest(staged, binding, build_modes=True)
            self.assertEqual(json.loads(manifest.read_bytes()), expected_manifest)
            source.chmod(0o555)
            request = {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                'request': {'pr': 'https://github.com/fixture/repository/pull/7',
                            'instructions': 'Inspect the captured feedback-read leaf controls only.'},
                'deployment': {'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                    'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'workspace-write'}}},
                'configuration': None, 'phase': 'inspect', 'component_controls': True}}
            document = base / 'request.json'
            document.write_text(json.dumps(request))
            before = [snapshot(source), snapshot(repository)]
            rpc_started = time.monotonic()
            completed = subprocess.run([cli, 'plugin', 'dispatch', '--plugin-root', str(source), '--workspace', str(repository),
                '--request-id', 'baseline-component', '--request-file', str(document), 'dk-pr-feedback-read'],
                cwd=repository, env=environment, capture_output=True, text=True, timeout=60)
            elapsed = time.monotonic() - rpc_started
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            actual = json.loads(completed.stdout)
            self.assertEqual(actual['result']['status'], 'inspected', actual)
            admitted = actual['result']['admission']
            self.assertEqual(admitted['component_controls']['status'], 'inspected', actual)
            self.assertEqual(admitted['plan']['kind'], 'dispatcher-plan-pure-v1')
            self.assertEqual(admitted['execution_authority'], 'none')
            self.assertEqual(actual['result']['target_execution'], 'not_requested')
            self.assertEqual(actual['calls'].count('inspect_component_controls_v1'), 1)
            self.assertEqual(actual['calls'].count('inspect_plan_pure_v1'), 2)
            self.assertEqual(len(actual['components']), 1)
            proof = admitted['component_controls']['evidence']
            self.assertEqual(proof['scoped']['skill_status'], 'none')
            self.assertEqual(proof['definition_sha256'], hashlib.sha256((source / 'workflows/agents/leaf.yaml').read_bytes()).hexdigest())
            self.assertEqual(proof['provenance']['config_sha256'], hashlib.sha256((repository / 'agents.yml').read_bytes()).hexdigest())
            self.assertEqual(before, [snapshot(source), snapshot(repository)])
            self.assertFalse(marker.exists())
            for name in ('absent home', 'absent state', 'absent config'):
                self.assertFalse((base / name).exists(), name)
            self.assertFalse((repository / '.agent-workflow').exists())
            receipt = {'engine_sha256': hashlib.sha256(Path(cli).read_bytes()).hexdigest(), 'engine_metadata': metadata,
                'request': request, 'actual': actual, 'dispatch_seconds': elapsed,
                'host_generation_command': build_command, 'host_generation_seconds': build_elapsed,
                'host_manifest': expected_manifest, 'host_manifest_sha256': hashlib.sha256(manifest.read_bytes()).hexdigest(),
                'staged_source_digest': admission.digest(original_source), 'installed_source_digest': admission.digest(before[0]),
                'test_seconds': time.monotonic() - started, 'package_and_workspace_unchanged': True,
                'forbidden_processes': False, 'controller_state_created': False}
            retained = os.environ.get('COMPONENT_CONTROLS_RECEIPT')
            if retained:
                destination = Path(retained)
                self.assertTrue(destination.is_absolute() and not destination.is_relative_to(Path(__file__).resolve().parents[1]))
                with destination.open('x') as stream:
                    json.dump(receipt, stream, indent=2)
                    stream.write('\n')
