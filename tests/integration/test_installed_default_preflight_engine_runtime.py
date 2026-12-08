"""Tests that require the real agent-workflow engine."""
from test_installed_default_preflight_engine import *
import base64
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
import unittest
from cf_workflows import admission, dk_pr_fix, package, runtime_package
from scripts import check_package_build as build_check
from tests.selected_cold_fixture import cold_fixture, digest, snapshot
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT
import test_installed_default_preflight_engine as _offline


def request():
    return {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'inspect',
        'request': {'pr': 'https://github.com/fixture/one-leaf/pull/17',
            'instructions': 'Inspect the complete default fix graph without executing it.',
            'authorizations': {}}, 'configuration': None, 'invocation': None,
        'deployment': {'execution': {'mode': 'container',
            'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
            'agents': {'task': {'provider': admission.CODEX_PROVIDER,
                'sandbox': 'read-only', 'execution': {'mode': 'local'}}}}}}


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and
                     os.environ.get('CF_DEFAULT_PREFLIGHT_BINDING') and
                     os.environ.get('CF_DEFAULT_PREFLIGHT_RECEIPT'),
                     'requires a separately approved exact cold engine artifact')
class DefaultPreflightEngine(unittest.TestCase):
    def _case(self, host):
        destination = Path(os.environ['CF_DEFAULT_PREFLIGHT_RECEIPT'])
        receipt = {'host': host, 'commands': [], 'qualification': 'default-structural-preflight-only',
            'configured_inspection': None, 'semantic_validator': None, 'target_execution': None,
            'whole_main_readiness': None}
        with cold_fixture(self, prefix='default-cold-' + host + '-', receipt=receipt,
                          directory=destination.parent) as owned:
            base, command = owned['base'], owned['command']
            binding_path = Path(os.environ['CF_DEFAULT_PREFLIGHT_BINDING'])
            self.assertTrue(binding_path.is_absolute())
            binding = json.loads(binding_path.read_bytes())
            self.assertEqual(set(binding), {'engine_commit', 'source_fingerprint', 'engine_sha256',
                'consumer_tree', 'test_source_sha256', 'cold_fixture_sha256'})
            self.assertEqual(binding['engine_commit'], build_check.TOOLCHAIN_COMMIT)
            self.assertEqual(binding['source_fingerprint'], SOURCE_FINGERPRINT)
            for name in ('source_fingerprint', 'engine_sha256', 'test_source_sha256', 'cold_fixture_sha256'):
                self.assertRegex(binding[name], r'^[0-9a-f]{64}$')
            self.assertRegex(binding['consumer_tree'], r'^[0-9a-f]{40}$')
            self.assertEqual(binding['test_source_sha256'], digest(Path(__file__).read_bytes()))
            self.assertEqual(binding['cold_fixture_sha256'], digest(
                (Path(__file__).parents[1] / 'selected_cold_fixture.py').read_bytes()))
            cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True))
            self.assertEqual(digest(Path(cli).read_bytes()), binding['engine_sha256'])
            self.assertTrue(destination.is_absolute() and not destination.exists())
            self.assertFalse(destination.resolve().is_relative_to(Path(__file__).resolve().parents[2]))
            self.assertFalse(destination.resolve().is_relative_to(base))
            owned['destination'] = destination
            tools = base / 'forbidden processes'
            tools.mkdir()
            marker = base / 'unexpected effect'
            for name in ('probe', 'codex', 'claude', 'node', 'gh', 'podman', 'docker', 'curl', 'wget'):
                path = tools / name
                path.write_text('#!/bin/sh\nprintf invoked >> ' + "'" + str(marker) + "'" + '\nexit 91\n')
                path.chmod(0o700)
            owned['environment'] = {'PATH': str(tools), 'HOME': str(base / 'absent home'),
                'XDG_CONFIG_HOME': str(base / 'absent configuration'),
                'XDG_STATE_HOME': str(base / 'owned state'), 'TMPDIR': str(base),
                'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
                'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable}
            # Read-only Git binds this exact consumer before any artifact command.
            source_root = Path(__file__).resolve().parents[2]
            git_environment = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
            git_environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
            for arguments, expected in ((['rev-parse', 'HEAD^{tree}'], binding['consumer_tree']),
                                         (['status', '--porcelain=v1'], '')):
                remaining = min(owned['work_end'], owned['prior_end'] or owned['work_end']) - time.monotonic()
                self.assertGreater(remaining, 0)
                actual = subprocess.run(['git', *arguments], cwd=source_root, env=git_environment,
                    capture_output=True, text=True, check=True, timeout=min(2, remaining)).stdout.strip()
                self.assertEqual(actual, expected)
            metadata = json.loads(command([cli, 'version'], base, 2))
            self.assertEqual((metadata['commit'], metadata['source_fingerprint'], metadata['dirty']),
                (build_check.TOOLCHAIN_COMMIT, SOURCE_FINGERPRINT, 'false'))
            source = runtime_package.stage(base / 'source')
            (source / 'host/main.py').write_text(HOST)
            dk_pr_fix.write_closure(source)
            staged = snapshot(source)
            generated = base / 'generated'
            command([cli, 'plugin', 'build', '--target', host, '--output', str(generated), str(source)], base, 12)
            self.assertEqual(snapshot(source), staged)
            install = base / 'relocated installation'
            shutil.copytree(generated / 'cf-workflows/plugins/cf-workflows', install)
            descriptor = package.parse_descriptor((source / 'plugin.yaml').read_bytes())
            binding_entry = next(item for item in descriptor['skills'] if item['name'] == 'dk-pr-fix')
            self.assertEqual(json.loads((install / 'dispatchers/dk-pr-fix.json').read_bytes()),
                package.dispatcher_manifest(source, binding_entry, build_modes=True))
            self.assertEqual(package.parse_descriptor((install / 'plugin.yaml').read_bytes())['hosts'], [host])
            self.assertEqual((install / 'workflows/main.yml').read_bytes(),
                             (source / 'workflows/main.yml').read_bytes())
            repository = base / 'repository'
            repository.mkdir()
            (repository / 'agents.yml').write_text('agent-runtime: task\nagents:\n  task:\n'
                '    provider: codex-app-server\n    model: gpt-5.4\n    sandbox: read-only\n'
                '    command: ' + json.dumps(str(tools / 'probe')) + '\n'
                '    authentication: {mode: native}\n')
            document = base / 'request.json'
            document.write_text(json.dumps(request()))
            before = [snapshot(install), snapshot(repository)]
            actual = json.loads(command([cli, 'plugin', 'dispatch', '--plugin-root', str(install),
                '--workspace', str(repository), '--request-id', 'default-cold-' + host,
                '--request-file', str(document), 'dk-pr-fix'], repository, 45))
            self.assertEqual(actual['result']['preflight'], 'admitted')
            self.assertEqual(actual['result']['structural'], 'accepted')
            self.assertIsNone(actual['result']['semantic'])
            self.assertFalse(actual['deferred_ledger_opened'])
            self.assertEqual(actual['target_execution'], 'not_requested')
            self.assertEqual(actual['whole_main_readiness'], 'not_checked')
            self.assertEqual({item['operation'] for item in actual['calls']},
                {'read_asset', 'package_identity', 'inspect_workflow_pure_v1'})
            self.assertEqual(actual['pures'][0]['response'], actual['pures'][1]['response'])
            pure = actual['pures'][0]['response']
            self.assertEqual((pure['bound'], pure['pending'], pure['admitted']), (True, True, False))
            self.assertEqual(pure['execution_authority'], 'none')
            self.assertTrue(pure['boundaries'])
            self.assertEqual(before, [snapshot(install), snapshot(repository)])
            self.assertFalse(marker.exists())
            self.assertFalse((repository / '.agent-workflow').exists())
            self.assertFalse(list((base / 'owned state').rglob('configuration.sqlite3')))
            self.assertFalse(list((base / 'owned state').rglob('sessions.sqlite3')))
            self.assertTrue(all(not (base / name).exists() for name in ('absent home', 'absent configuration')))
            journal = base/'default-cold-operations.jsonl'
            raw_journal = journal.read_bytes()
            self.assertTrue(stat.S_ISREG(journal.lstat().st_mode) and journal.stat().st_nlink == 1)
            self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
            receipt.update(success=True, result=actual, binding=binding, engine=metadata,
                operation_journal={'relative':journal.name, 'sha256':digest(raw_journal),
                    'base64':base64.b64encode(raw_journal).decode()},
                helper_sha256=binding['cold_fixture_sha256'], test_source_sha256=binding['test_source_sha256'],
                host_driver_sha256=digest(HOST.encode()), input_sha256=digest(document.read_bytes()),
                main_workflow_sha256=digest((source / 'workflows/main.yml').read_bytes()))

    def test_codex_no_custom_original_main_preflight(self):
        self._case('codex')

    def test_claude_no_custom_original_main_preflight(self):
        self._case('claude')
