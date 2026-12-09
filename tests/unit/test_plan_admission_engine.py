"""Read-only captured-plan qualification on recorded development source; no runtime support claim."""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import dk_pr_fix
from scripts import check_package_build as build_check

# Calculated from every tracked byte/mode at the exact development source pin.
SOURCE_FINGERPRINT = 'b0141e3b4871aacea41e3991c6d75676dabc114a52b608493617095286c9d697'
CONFIG = b'''agent-runtime: reader
agents:
  reader:
    provider: claude-sdk
    bridge: bridge/bridge.mjs
    model: reader-model
    tools: [Read, Bash]
    authentication: {mode: native, credential-env: PLAN_FIXTURE_TOKEN}
  writer:
    provider: claude-sdk
    bridge: bridge/bridge.mjs
    model: writer-model
    tools: [Write]
    authentication: {mode: native, credential-env: PLAN_FIXTURE_TOKEN}
'''


def request(workspace, workflow='workflows/main.yml', extra=None, inputs=None):
    sources = {'agents.yml': CONFIG,
        'workflows/main.yml': b'jobs: {review: {steps: [{uses: agent/run, with: {agent: reviewer.yaml, prompt: Review}}]}}\n',
        'workflows/reviewer.yaml': b'name: reviewer\ndescription: Review\ninstructions: Inspect captured material\ntool-policy: read-only\n',
        'bridge/bridge.mjs': b'// Captured only; never executed.\n',
        'bridge/node_modules/@anthropic-ai/claude-agent-sdk/package.json': b'{"version":"0.3.332"}'}
    sources.update(extra or {})
    return {'schema_version': 1, 'config': 'agents.yml', 'workflow': workflow,
            'workspace': str(workspace), 'workspace_classification': 'nonsecret',
            'inputs_classification': 'nonsecret', 'inputs': inputs or {},
            'sources': [{'classification': 'nonsecret', 'input': {'Path': name, 'Mode': 0o644,
                        'Data': base64.b64encode(data).decode()}} for name, data in sorted(sources.items())]}


class SourceFingerprint(unittest.TestCase):
    def test_exact_archive_binds_bytes_modes_and_paths_without_reading_checkout_edits(self):
        with tempfile.TemporaryDirectory(prefix='plan source fingerprint ') as temp:
            base = Path(temp)
            repo, source = base / 'repository', base / 'archive'
            repo.mkdir()
            def git(*args):
                return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True,
                                      timeout=30).stdout
            git('init', '-q')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            for name, data in [('a.txt', b'alpha\n'), ('z.txt', b'omega\n'), ('run.sh', b'#!/bin/sh\nexit 0\n')]:
                (repo / name).write_bytes(data)
            (repo / 'run.sh').chmod(0o755)
            git('add', '.')
            git('commit', '-qm', 'Fixture source')
            commit = git('rev-parse', 'HEAD').decode().strip()
            shutil.copytree(repo, source, ignore=shutil.ignore_patterns('.git'))
            # This is the pinned upstream release_lib index-order recipe.
            expected = hashlib.sha256()
            for entry in sorted(git('ls-files', '--stage', '-z').split(b'\0')):
                if entry:
                    metadata, name = entry.split(b'\t', 1)
                    mode = metadata.split()[0]
                    expected.update(mode + b'\0' + name + b'\0' + (source / name.decode()).read_bytes() + b'\0')
            original = build_check.source_fingerprint(repo, commit, source)
            self.assertEqual(original, expected.hexdigest())
            (repo / 'a.txt').write_bytes(b'dirty checkout is not archived source\n')
            self.assertEqual(build_check.source_fingerprint(repo, commit, source), original)
            for fault in ('bytes', 'mode', 'group_execute', 'other_execute', 'extra', 'missing'):
                with self.subTest(fault=fault):
                    trial = base / fault
                    shutil.copytree(source, trial)
                    if fault == 'bytes':
                        (trial / 'a.txt').write_bytes(b'changed\n')
                    elif fault == 'mode':
                        (trial / 'run.sh').chmod(0o644)
                    elif fault == 'group_execute':
                        (trial / 'a.txt').chmod(0o654)
                    elif fault == 'other_execute':
                        (trial / 'a.txt').chmod(0o645)
                    elif fault == 'extra':
                        (trial / 'extra').write_bytes(b'undeclared\n')
                    else:
                        (trial / 'a.txt').unlink()
                    with self.assertRaises(build_check.BuildCheckError):
                        build_check.source_fingerprint(repo, commit, trial)

            real_run = subprocess.run
            def changed_build(argv, **kwargs):
                if argv[0] != 'go':
                    return real_run(argv, **kwargs)
                flags = argv[argv.index('-ldflags') + 1]
                self.assertIn('Commit=' + commit, flags)
                self.assertIn('Dirty=false', flags)
                self.assertIn('SourceFingerprint=' + original, flags)
                (Path(kwargs['cwd']) / 'a.txt').write_bytes(b'build changed a tracked input\n')
                return subprocess.CompletedProcess(argv, 0, b'', b'')
            work = base / 'build work'
            work.mkdir()
            with patch.object(build_check.subprocess, 'run', side_effect=changed_build):
                with self.assertRaisesRegex(build_check.BuildCheckError, 'bytes or mode differ'):
                    build_check.build_cli(repo, work, commit)




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
