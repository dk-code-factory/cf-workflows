"""Recorded-engine checks of the actual staged dk-config host route.

The local HTTP listener and executable sentinels reject every provider, helper
and network effect. These cases exercise generated Codex and Claude packages,
not a replacement dispatcher or provider, and establish no live qualification.
"""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest

from cf_workflows import admission, package, runtime_package
from scripts import check_package_build as build_check


def snapshot(root):
    """Exact files and permission bits, without following directory symlinks."""
    result = {}
    for path in sorted(root.rglob('*')):
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            result[path.relative_to(root).as_posix()] = (mode & 0o777, hashlib.sha256(path.read_bytes()).hexdigest())
        elif stat.S_ISDIR(mode):
            result[path.relative_to(root).as_posix()] = (mode & 0o777, None)
        else:
            raise AssertionError('unexpected nonregular fixture path: ' + str(path))
    return result


def read_only(root):
    # The engine binds every declared file/directory mode. Keep those recorded
    # modes intact, guarding only the unmanifested root directory. This portable
    # guard supplements exact before/after snapshots; it is not a read-only
    # mount or enforced write prohibition for a privileged test runner.
    root.chmod(0o555)


def writable(root):
    for directory, _, _ in os.walk(root):
        Path(directory).chmod(0o755)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
class InstalledDispatcherEngine(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='installed scoped admission ')
        self.base = Path(self.temp.name).resolve()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(writable, self.base)
        self.cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve())
        identity = json.loads(subprocess.run([self.cli, 'version'], check=True, capture_output=True,
                                            text=True, timeout=30).stdout)
        self.assertEqual(identity['commit'], build_check.TOOLCHAIN_COMMIT)
        self.assertEqual(identity['dirty'], 'false')
        self.assertRegex(identity['source_fingerprint'], r'^[0-9a-f]{64}$')
        self.network = []
        effects = self.network

        class RejectGateway(BaseHTTPRequestHandler):
            def do_POST(self):
                effects.append(self.path)
                self.send_error(503, 'fixture forbids provider calls')

            def do_GET(self):
                effects.append(self.path)
                self.send_error(503, 'fixture forbids provider calls')

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), RejectGateway)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.endpoint = 'http://127.0.0.1:' + str(self.server.server_port)
        self.tools = self.base / 'effect sentinels'
        self.tools.mkdir()
        self.marker = self.base / 'unexpected effect'
        for name in ('probe', 'node', 'codex', 'claude', 'gh', 'docker', 'podman', 'curl', 'wget'):
            path = self.tools / name
            path.write_text('#!/bin/sh\nprintf called >> ' + "'" + str(self.marker) + "'" + '\nexit 91\n')
            path.chmod(0o700)
        self.environment = {
            'PATH': str(self.tools), 'HOME': str(self.base / 'absent home'),
            'XDG_CONFIG_HOME': str(self.base / 'absent configuration'),
            'XDG_STATE_HOME': str(self.base / 'absent state'),
            'TMPDIR': str(self.base), 'LANG': 'C.UTF-8',
            'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable,
            'INSTALLED_FIXTURE_TOKEN': 'synthetic-private-value-no-live-credential',
        }

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.assertFalse(self.thread.is_alive())

    def installed(self, host):
        staged = runtime_package.stage(self.base / ('staged ' + host))
        output = self.base / ('built ' + host)
        completed = subprocess.run([self.cli, 'plugin', 'build', '--target', host, '--output', str(output),
                                    str(staged)], capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        generated = output / 'cf-workflows' / 'plugins' / 'cf-workflows'
        installed = self.base / ('relocated read only ' + host)
        shutil.copytree(generated, installed)
        read_only(installed)
        # Engine owns generated host records; the record must cover exactly the
        # staged source/dependency closure, with builder-normalized modes.
        descriptor = package.validate_descriptor(package.parse_descriptor((staged / 'plugin.yaml').read_bytes()))
        binding = next(skill for skill in descriptor['skills'] if skill['name'] == 'dk-config')
        expected = package.dispatcher_manifest(staged, binding, build_modes=True)
        self.assertEqual(json.loads((installed / 'dispatchers/dk-config.json').read_bytes()), expected)
        return installed

    def workspace(self, host, *, tools=()):
        workspace = self.base / ('target ' + host + ' ' + ('rejected' if tools else 'supported'))
        workspace.mkdir()
        bridge = workspace / 'bridge' / 'bridge.mjs'
        bridge.parent.mkdir()
        bridge.write_text('throw new Error("pure inspection must never execute this bridge");\n')
        sdk = bridge.parent / 'node_modules' / '@anthropic-ai' / 'claude-agent-sdk' / 'package.json'
        sdk.parent.mkdir(parents=True)
        sdk.write_text('{"version":"0.3.332"}\n')
        config = ('agent-runtime: native\nagents:\n  native:\n    provider: claude-sdk\n'
                  '    bridge: bridge/bridge.mjs\n    model: configured-model\n'
                  '    command: ' + json.dumps(str(self.tools / 'probe')) + '\n'
                  '    tools: ' + json.dumps(list(tools)) + '\n'
                  '    authentication: {mode: gateway, endpoint: ' + json.dumps(self.endpoint)
                  + ', credential-env: INSTALLED_FIXTURE_TOKEN}\n')
        (workspace / 'agents.yml').write_text(config)
        for name in ('json.py', 'pathlib.py', 'sitecustomize.py', 'engine_bootstrap.py'):
            (workspace / name).write_text('raise RuntimeError("hostile workspace import must stay isolated")\n')
        return workspace

    def request(self):
        original = 'Explain the saved configuration without changing it.'
        return {'inputs': {'mode': 'explain', 'prompt': original, 'model': '', 'turns': 8,
                           'input': {'schema_version': 1, 'request': {'repository': 'github.com/fixture/repository',
                                                                     'instructions': original},
                                     'deployment': {'controller': {'run-timeout': '2h'},
                                                    'execution': {'mode': 'container',
                                                                  'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                                                    'agents': {'native': {'provider': admission.CLAUDE_PROVIDER,
                                                                          'sandbox': 'read-only'}}},
                                     'configuration': None, 'phase': 'inspect'}}}

    def dispatch(self, installed, workspace, request, request_id, *, raw=None, duplicate=False, skill='dk-config'):
        document = self.base / (request_id + '.json')
        document.write_text(json.dumps(request) if raw is None else raw)
        before_install, before_workspace = snapshot(installed), snapshot(workspace)
        environment = {**self.environment, 'PYTHONPATH': str(workspace), 'PYTHONHOME': str(workspace)}
        completed = subprocess.run([self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed),
                                    '--workspace', str(workspace), '--request-id', request_id,
                                    '--request-file', str(document), skill],
                                   cwd=workspace, env=environment, capture_output=True, text=True, timeout=30)
        if duplicate:
            self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertIn('duplicate dispatcher JSON key', completed.stderr)
            self.assertEqual(completed.stdout, '')
        else:
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertNotIn(self.environment['INSTALLED_FIXTURE_TOKEN'], completed.stdout + completed.stderr)
        self.assertEqual(snapshot(installed), before_install, 'inspection changed read-only installed resources')
        self.assertEqual(snapshot(workspace), before_workspace, 'inspection initialized controller or suite state')
        self.assertFalse((workspace / '.agent-workflow').exists())
        for absent in ('absent home', 'absent configuration', 'absent state'):
            self.assertFalse((self.base / absent).exists(), absent)
        self.assertFalse(self.marker.exists(), 'inspection called a configured process/provider/helper')
        self.assertEqual(self.network, [], 'inspection contacted the configured gateway')
        return None if duplicate else json.loads(completed.stdout)

    def test_actual_public_dual_host_route_purely_inspects_the_scoped_configuration_leaf(self):
        for host in ('codex', 'claude'):
            with self.subTest(host=host):
                installed = self.installed(host)
                workspace = self.workspace(host)
                result = self.dispatch(installed, workspace, self.request(), 'pure-' + host)
                self.assertEqual(result['status'], 'inspected', result)
                self.assertEqual(result['session']['phase'], 'pure')
                plan = result['session']['plan']
                self.assertEqual((plan['version'], plan['kind'], plan['bound'], plan['pending'], plan['admitted']),
                                 (1, 'dispatcher-plan-pure-v1', True, False, True))
                self.assertEqual((plan['selection_binding'], plan['execution_authority'],
                                  plan['local_runtime'], plan['live_conformance']),
                                 ('captured-config-only', 'none', 'not_checked', 'not_checked'))
                self.assertEqual((plan['selected_role'], plan['selected_runtime']), ('native', 'claude-sdk@0.3.332'))
                self.assertEqual(plan['config_sha256'], hashlib.sha256((workspace / 'agents.yml').read_bytes()).hexdigest())
                for key in ('identity', 'sources_digest', 'inputs_digest', 'original_package_digest',
                            'derived_package_digest', 'host_digest', 'request_digest', 'workspace_digest'):
                    self.assertRegex(plan[key], r'^[0-9a-f]{64}$', key)
                [occurrence] = plan['occurrences']
                definition = installed / 'workflows/agents/configuration.yaml'
                self.assertEqual(occurrence['definition_sha256'], hashlib.sha256(definition.read_bytes()).hexdigest())
                self.assertEqual(occurrence['status'], 'admitted')
                for key in ('role_identity', 'definition_digest', 'controls_digest', 'output_digest'):
                    self.assertRegex(occurrence[key], r'^[0-9a-f]{64}$', key)
                self.assertEqual(occurrence['effective_controls']['native_tools'], [])
                self.assertEqual(occurrence['effective_controls']['broker_grants'], [])
                self.assertEqual(occurrence['effective_controls']['turns'], 8)
                encoded = json.dumps(plan)
                for private in (self.environment['INSTALLED_FIXTURE_TOKEN'], 'INSTALLED_FIXTURE_TOKEN',
                                self.endpoint, str(workspace), str(installed), self.request()['inputs']['prompt']):
                    self.assertNotIn(private, encoded)

    def test_custom_inspect_both_envelopes_and_hosts_has_no_durable_or_runtime_effects(self):
        for host in ('codex', 'claude'):
            installed = self.installed(host)
            workspace = self.workspace(host)
            request = self.request()
            request['inputs']['input']['invocation'] = {'prompts': [
                {'id': 'custom', 'slot': 'task', 'text': 'Explain the exact saved subject.'}]}
            result = self.dispatch(installed, workspace, request, 'custom-pure-' + host)
            self.assertEqual(result['status'], 'inspected', result)
            self.assertEqual(result['admission']['pending']['plan']['occurrences'][0]['definition_sha256'],
                             hashlib.sha256((installed / 'workflows/validator/configuration-validator.yaml').read_bytes()).hexdigest())
            versioned = {'inputs': {**request['inputs']['input'], 'kind': 'cf-workflows-admission'}}
            result = self.dispatch(installed, workspace, versioned, 'versioned-custom-pure-' + host)
            self.assertEqual(result['status'], 'inspected', result)
            self.assertEqual(result['target_execution'], 'not_requested')

    def test_duplicate_keys_reject_before_dispatch_and_valid_json_neighbors_still_inspect(self):
        for host in ('codex', 'claude'):
            installed = self.installed(host)
            workspace = self.workspace(host)
            request = self.request()
            raw = json.dumps(request)
            mutations = (
                ('root', raw[:-1] + ', "inputs": ' + json.dumps(request['inputs']) + '}'),
                ('nested', raw.replace('"schema_version": 1', '"schema_version": 2, "schema_version": 1', 1)),
                ('array', raw.replace('"configuration": null', '"configuration": [{"x": 1, "x": 2}]', 1)),
                ('escaped', raw.replace('"mode": "explain"', r'"mode": "change", "mo\u0064e": "explain"', 1)),
            )
            for kind, malformed in mutations:
                with self.subTest(host=host, duplicate=kind):
                    self.dispatch(installed, workspace, request, 'duplicate-' + kind + '-' + host,
                                  raw=malformed, duplicate=True)
            # Raw-byte provenance permits ordinary formatting and escaped names.
            valid = json.dumps(request, indent=2).replace('"mode"', r'"mo\u0064e"', 1) + '\n'
            result = self.dispatch(installed, workspace, request, 'valid-neighbor-' + host, raw=valid)
            self.assertEqual(result['status'], 'inspected', result)
            self.assertEqual(result['session']['plan']['request_digest'],
                             hashlib.sha256(valid.encode('utf-8')).hexdigest())

    def test_selected_broader_read_grant_rejects_without_controller_or_provider_effects(self):
        for host in ('codex', 'claude'):
            with self.subTest(host=host):
                installed = self.installed(host)
                workspace = self.workspace(host, tools=('Read', 'Bash'))
                result = self.dispatch(installed, workspace, self.request(), 'rejected-read-grant-' + host)
                self.assertEqual(result['status'], 'rejected', result)
                self.assertEqual(result['admission']['error']['path'], 'scoped_evidence.effective_controls', result)
                self.assertIn('structured-output formatting tool', result['admission']['error']['message'])

