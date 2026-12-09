"""Tests that require the real agent-workflow engine."""
from test_installed_selected_controls_engine import *
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from cf_workflows import admission, dk_pr_fix, package, runtime_package
from scripts import run_test_pieces as runner
from tests.selected_cold_fixture import cold_fixture, digest, snapshot, finish_fixture
import test_installed_selected_controls_engine as _offline


def retain_controls(base, roots):
    """Capture only this A case's original bytes before its existing disposal."""
    base = Path(base)
    def read(path, maximum, *, private=False):
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, 'rb') as stream:
            first = os.fstat(stream.fileno())
            if (not stat.S_ISREG(first.st_mode) or first.st_nlink != 1 or
                    first.st_uid != os.getuid() or first.st_gid != os.getgid() or
                    (private and stat.S_IMODE(first.st_mode) != 0o600)):
                raise ValueError('cold capture requires original owned regular files')
            if first.st_size > maximum:
                raise ValueError('cold capture exceeds byte bound')
            raw = stream.read(maximum + 1)
            def identity(value):
                return (value.st_dev, value.st_ino, value.st_mode, value.st_uid, value.st_gid,
                        value.st_nlink, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
            if (len(raw) > maximum or identity(first) != identity(os.fstat(stream.fileno())) or
                    identity(first) != identity(path.lstat())):
                raise ValueError('cold capture original file changed or exceeds bound')
            return raw, stat.S_IMODE(first.st_mode)
    journal = base / 'selected-cold-operations.jsonl'
    raw_journal, _ = read(journal, 16 << 20, private=True)
    files, total, unique, locations, content = {}, 0, 0, {}, {}
    selected = dict(roots)
    for path in sorted(base.glob('command-*.stdout')) + sorted(base.glob('command-*.stderr')):
        selected['raw-' + path.name] = path
    for name, root in selected.items():
        root = Path(root)
        if root != root.resolve(strict=True) or not root.is_relative_to(base):
            raise ValueError('cold capture requires regular owned source roots')
        locations[name] = root.relative_to(base).as_posix()
        for path in [root, *sorted(root.rglob('*'))] if root.is_dir() else [root]:
            relative = path.relative_to(base).as_posix()
            if relative in files: continue
            if len(files) >= 4096:
                raise ValueError('cold source capture exceeds file bound')
            info = path.lstat()
            if (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_gid == os.getgid()):
                files[relative] = {'kind': 'directory', 'mode': stat.S_IMODE(info.st_mode)}
            elif stat.S_ISREG(info.st_mode):
                if info.st_size > (16 << 20) - total:
                    raise ValueError('cold capture exceeds logical byte bound')
                raw, mode = read(path, min(8 << 20, (16 << 20) - total))
                total += len(raw)
                key = digest(raw)
                row = {'kind': 'file', 'mode': mode, 'sha256': key, 'bytes': len(raw)}
                if key in content:
                    first, original = content[key]
                    if raw != original:
                        raise ValueError('cold capture content identity differs')
                    row['same_as'] = first
                else:
                    if len(raw) > (8 << 20) - unique:
                        raise ValueError('cold capture exceeds unique byte bound')
                    unique += len(raw)
                    content[key] = (relative, raw)
                    row['base64'] = base64.b64encode(raw).decode('ascii')
                files[relative] = row
            else:
                raise ValueError('cold capture requires original owned regular files')
    return {'operation_journal': {'relative': journal.name, 'sha256': digest(raw_journal),
                'bytes': len(raw_journal), 'base64': base64.b64encode(raw_journal).decode('ascii')},
            'retained_source_roots': locations, 'retained_source_bytes': files,
            'retained_source_total_bytes': total, 'retained_source_unique_bytes': unique}


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'requires an explicitly approved current engine artifact')
class SelectedControlsEngine(unittest.TestCase):
    def _case(self, host):
        requested_receipt = Path(os.environ['CF_SELECTED_CONTROLS_RECEIPT'])
        self.assertTrue(requested_receipt.is_absolute() and not requested_receipt.exists())
        self.assertFalse(requested_receipt.resolve().is_relative_to(Path(__file__).resolve().parents[2]))
        with cold_fixture(self, prefix='selected-cold-' + host + '-',
                receipt={'host': host, 'commands': [], 'qualification': 'cold-controls-only',
                         'configured_semantic_execution': None, 'native_consumption': None},
                directory=requested_receipt.parent) as owned:
            owned['destination'] = requested_receipt
            base, receipt, command = owned['base'], owned['receipt'], owned['command']
            work_end, prior_end = owned['work_end'], owned['prior_end']
            # Mandatory external exact-artifact binding. No source build,
            # fallback binary, historical pin or implicit execution opt-in.
            binding_path = Path(os.environ['CF_SELECTED_CONTROLS_BINDING'])
            self.assertTrue(binding_path.is_absolute())
            binding = json.loads(binding_path.read_bytes())
            self.assertEqual(set(binding), {'engine_commit', 'source_fingerprint', 'engine_sha256',
                                           'consumer_tree', 'test_source_sha256'})
            self.assertEqual(binding['engine_commit'], ENGINE_COMMIT)
            for name in ('source_fingerprint', 'engine_sha256', 'test_source_sha256'):
                self.assertRegex(binding[name], r'^[0-9a-f]{64}$')
            self.assertEqual(binding['test_source_sha256'], digest(Path(__file__).read_bytes()))
            cli = str(Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True))
            self.assertEqual(digest(Path(cli).read_bytes()), binding['engine_sha256'])
            tools = base / 'forbidden processes'
            tools.mkdir()
            marker = base / 'unexpected effect'
            for name in ('probe', 'codex', 'claude', 'node', 'gh', 'podman', 'docker', 'curl', 'wget'):
                path = tools / name
                path.write_text('#!/bin/sh\nprintf invoked >> ' + "'" + str(marker) + "'" + '\nexit 91\n')
                path.chmod(0o700)
            environment = {'PATH': str(tools), 'HOME': str(base / 'absent home'),
                'XDG_CONFIG_HOME': str(base / 'absent config'), 'XDG_STATE_HOME': str(base / 'owned state'),
                'TMPDIR': str(base), 'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
                'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable}
            owned['environment'] = environment

            source_root = Path(__file__).resolve().parents[2]
            git_environment = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
            git_environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
            tree = subprocess.run(['git', 'rev-parse', 'HEAD^{tree}'], cwd=source_root,
                env=git_environment, capture_output=True, check=True, text=True,
                timeout=min(2, work_end - time.monotonic())).stdout.strip()
            self.assertEqual(tree, binding['consumer_tree'])
            status = subprocess.run(['git', 'status', '--porcelain=v1'], cwd=source_root,
                env=git_environment, capture_output=True, check=True, text=True,
                timeout=min(2, work_end - time.monotonic())).stdout
            self.assertEqual(status, '', 'artifact binding requires clean exact consumer source')
            metadata = json.loads(command([cli, 'version'], base, 2))
            self.assertEqual((metadata['commit'], metadata['source_fingerprint'], metadata['dirty']),
                             (binding['engine_commit'], binding['source_fingerprint'], 'false'))
            source = runtime_package.stage(base / 'source')
            (source / 'host/main.py').write_text(HOST)
            dk_pr_fix.write_closure(source)
            staged = snapshot(source)
            output = base / 'generated'
            command([cli, 'plugin', 'build', '--target', host, '--output', str(output), str(source)], base, 12)
            self.assertEqual(snapshot(source), staged)
            install = base / 'relocated installed'
            shutil.copytree(output / 'cf-workflows/plugins/cf-workflows', install)
            descriptor = package.parse_descriptor((source / 'plugin.yaml').read_bytes())
            public = next(item for item in descriptor['skills'] if item['name'] == 'dk-pr-fix')
            expected_manifest = package.dispatcher_manifest(source, public, build_modes=True)
            self.assertEqual(json.loads((install / 'dispatchers/dk-pr-fix.json').read_bytes()), expected_manifest)
            repository = base / 'repository'
            skill_root = repository / 'supplied/lint'
            skill_root.mkdir(parents=True)
            body = b'---\nname: lint\ndescription: Review captured fixture material.\n---\nUse [rules](refs/rules.md).\n'
            (skill_root / 'refs').mkdir()
            (skill_root / 'SKILL.md').write_bytes(body)
            (skill_root / 'refs/rules.md').write_text('Only review; never change or publish.\n')
            files = {str(at.relative_to(skill_root)): digest(at.read_bytes()) for at in sorted(skill_root.rglob('*')) if at.is_file()}
            bridge = repository / 'bridge/bridge.mjs'
            bridge.parent.mkdir()
            bridge.write_text('throw new Error("cold controls must never execute a provider");\n')
            sdk = bridge.parent / 'node_modules/@anthropic-ai/claude-agent-sdk/package.json'
            sdk.parent.mkdir(parents=True)
            sdk.write_text('{"version":"0.3.332"}\n')
            (repository / 'agents.yml').write_text('agent-runtime: task\nagents:\n  task:\n'
                '    provider: codex-app-server\n    model: gpt-5.4\n    sandbox: read-only\n'
                '    command: ' + json.dumps(str(tools / 'probe')) + '\n    authentication: {mode: native, credential-file: absent-cold-native-auth-reference}\n'
                '  configuration-validator:\n    provider: claude-sdk\n    model: validator-model\n'
                '    bridge: bridge/bridge.mjs\n    tools: []\n    limits: {max-turns: 8}\n'
                '    authentication: {mode: native, credential-file: absent-auth.json}\n')
            request = {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'inspect',
                'request': {'pr': 'https://github.com/fixture/one-leaf/pull/17',
                    'instructions': 'Inspect the selected reviewer controls only.', 'authorizations': {}},
                'configuration': None, 'deployment': {'execution': {'mode': 'container',
                    'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                    'agents': {'task': {'provider': admission.CODEX_PROVIDER, 'execution': {'mode': 'local'}}}},
                'invocation': {'skills': [{'id': 'lint-skill', 'name': 'lint', 'root': 'repository',
                    'path': 'supplied/lint', 'model': 'gpt-5.4', 'sha256': admission.skill_digest(files),
                    'files': [{'path': name, 'sha256': value} for name, value in sorted(files.items())]}],
                    'options': {'tasks': [{'stage': 'reviews', 'reviewers': [[
                        {'task': 'review', 'skill': 'lint-skill'}, 'review']]}], 'finalizers': []}}}}
            document = base / 'request.json'
            document.write_text(json.dumps(request))
            before = [snapshot(install), snapshot(repository)]
            actual = json.loads(command([cli, 'plugin', 'dispatch', '--plugin-root', str(install),
                '--workspace', str(repository), '--request-id', 'selected-cold-' + host,
                '--request-file', str(document), 'dk-pr-fix'], repository, 45))
            self.assertEqual(actual['target_execution'], 'not_requested')
            self.assertEqual(actual['result']['preflight'], 'semantic_required')
            selected = actual['components'][0]['response']
            self.assertEqual(actual['components'][1]['response'], selected)
            self.assertEqual(actual['components'][1]['request']['expected_identity'], selected['identity'])
            self.assertEqual(selected['scoped']['skill_status'], 'admitted')
            self.assertRegex(selected['scoped']['skill_identity'], r'^[0-9a-f]{64}$')
            self.assertEqual(selected['effective_controls']['model'], 'gpt-5.4')
            self.assertEqual(selected['effective_controls']['native_tools'], [])
            self.assertEqual(selected['effective_controls']['broker_grants'], [])
            self.assertEqual(selected['execution_authority'], 'none')
            self.assertEqual(selected['task_payload'], 'not_validated')
            target = actual['target']
            [selected_binding] = target['manifest']['bindings'].values()
            self.assertEqual(selected['definition_sha256'], digest(
                (Path(target['root']) / selected_binding['role']).read_bytes()))
            self.assertEqual(selected['provenance']['original_component_file_sha256'],
                             digest((install / 'workflows/native.yml').read_bytes()))
            self.assertEqual(selected['provenance']['derived_component_file_sha256'],
                             digest((Path(target['root']) / 'workflows/native.yml').read_bytes()))
            self.assertEqual(selected['provenance']['config_sha256'], digest((repository / 'agents.yml').read_bytes()))
            self.assertEqual(actual['proposal']['target']['manifest_key'], target['manifest']['key'])
            self.assertEqual(actual['preparation']['prepared_digest'], actual['proposal']['prepared_digest'])
            self.assertEqual([item['binding']['definition'] for item in actual['plain']], ['reviewer', 'verifier'])
            self.assertTrue(all(item['report']['scoped']['skill_status'] == 'none' for item in actual['plain']))
            self.assertEqual(len(actual['pures']), 2)
            self.assertEqual([item['request']['purpose'] for item in actual['pures']], ['validation', 'clarification'])
            self.assertTrue(all(item['response']['selected_role'] == 'configuration-validator' for item in actual['pures']))
            self.assertEqual({item['name'] for item in actual['negatives']}, {'foreign_skill_directory',
                'wrong_component_source', 'wrong_selected_role', 'changed_configuration_expected_identity'})
            self.assertEqual(before, [snapshot(install), snapshot(repository)])
            self.assertFalse(marker.exists())
            self.assertFalse((repository / '.agent-workflow').exists())
            self.assertFalse((base / 'absent home').exists())
            self.assertFalse((base / 'absent config').exists())
            retained = Path(actual['retained_root'])
            self.assertTrue(retained.is_relative_to(base / 'owned state/cf-workflows/installed-sessions'))
            self.assertEqual({at.name for at in retained.iterdir()}, {'selected-targets', 'packages',
                'selected-preparations', 'selected-preparation-blobs', 'selected-proposals'})
            receipt.update(retain_controls(base, {'installed': install, 'derived': Path(actual['target']['root']),
                'workspace': repository, 'retained': retained}))
            receipt.update(binding=binding, engine_metadata=metadata, request=request, actual=actual,
                staged_source=staged, generated_manifest=expected_manifest, before=before,
                retained=snapshot(retained), source_workspace_unchanged=True,
                forbidden_processes=False, controller_state_created=False, success=True)
    def test_codex_host_selected_controls_and_plain_sibling_verifier(self):
        self._case('codex')

    def test_claude_host_selected_controls_and_plain_sibling_verifier(self):
        self._case('claude')
