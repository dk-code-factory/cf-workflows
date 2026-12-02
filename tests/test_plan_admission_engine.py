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
SOURCE_FINGERPRINT = '9bc18af2d7e604912b7f0869b2e89cd09ce295e7413eddcca19419f43d3ad157'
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


class EngineFixtures(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'set CF_PLAN_ENGINE to the recorded pinned CLI')
    def test_recorded_cli_binds_parameterized_leaves_and_keeps_runtime_branches_pending(self):
        with tempfile.TemporaryDirectory(prefix='captured plan evidence ') as temp:
            base = Path(temp)
            home, workspace = base / 'absent home', base / 'absent workspace'
            environment = {'PATH': '', 'HOME': str(home), 'XDG_STATE_HOME': str(base / 'absent state'),
                           'PLAN_FIXTURE_TOKEN': 'synthetic-environment-value-never-a-credential'}
            def inspect(document, admitted, *, bound=None, pending=False):
                bound = admitted if bound is None else bound
                before = copy.deepcopy(document)
                completed = subprocess.run([os.environ['CF_PLAN_ENGINE'], 'plan-admission', '--request', '-'],
                    input=json.dumps(document), text=True, capture_output=True, timeout=30,
                    cwd=base, env=environment)
                self.assertEqual(completed.returncode == 0, bound, completed.stdout + completed.stderr)
                self.assertEqual(document, before)
                self.assertEqual(completed.stderr, '' if bound else 'plan-admission request is unadmitted\n')
                self.assertNotIn(environment['PLAN_FIXTURE_TOKEN'], completed.stdout)
                self.assertEqual(list(base.iterdir()), [], 'inspection must not initialize workspace, home or state')
                report = json.loads(completed.stdout)
                self.assertEqual((report['schema_version'], report['kind'], report['admitted']),
                                 (1, 'native-plan-admission', admitted))
                self.assertEqual((report['bound'], report['pending']), (bound, pending))
                self.assertEqual((report['execution_authority'], report['local_runtime'], report['live_conformance']),
                                 ('none', 'not_checked', 'not_checked'))
                self.assertEqual(report['engine_identity'], 'verified_from_build_metadata')
                self.assertEqual({key: report['build'][key] for key in ('commit', 'version', 'dirty', 'source_fingerprint')},
                    {'commit': build_check.TOOLCHAIN_COMMIT, 'version': '0.2.12', 'dirty': 'false',
                     'source_fingerprint': SOURCE_FINGERPRINT})
                return report
            positive = request(workspace)
            report = inspect(positive, True)
            self.assertRegex(report['identity'], r'^[0-9a-f]{64}$')
            self.assertEqual(report['config_digest'], hashlib.sha256(CONFIG).hexdigest())
            [occurrence] = report['occurrences']
            self.assertEqual((occurrence['role'], occurrence['model'], occurrence['status'], occurrence['skill']),
                             ('reader', 'reader-model', 'admitted', 'none'))
            self.assertEqual(occurrence['native_tools'], ['Read'])
            self.assertEqual(occurrence['broker_grants'], [])
            self.assertTrue(all(role['prerequisites'] == 'unverified' for role in report['roles']))
            self.assertEqual({entry['path']: entry['sha256'] for entry in report['sources']},
                {item['input']['Path']: hashlib.sha256(base64.b64decode(item['input']['Data'])).hexdigest()
                 for item in positive['sources']})
            self.assertEqual(inspect(positive, True), report)
            changed = copy.deepcopy(positive)
            definition = next(item['input'] for item in changed['sources']
                              if item['input']['Path'] == 'workflows/reviewer.yaml')
            definition['Data'] = base64.b64encode(base64.b64decode(definition['Data']).replace(
                b'Inspect captured material', b'Inspect changed captured material')).decode()
            altered = inspect(changed, True)
            self.assertNotEqual(altered['identity'], report['identity'])
            self.assertNotEqual(altered['occurrences'][0]['definition_digest'], occurrence['definition_digest'])
            selected_writer = copy.deepcopy(positive)
            config = next(item['input'] for item in selected_writer['sources'] if item['input']['Path'] == 'agents.yml')
            config['Data'] = base64.b64encode(CONFIG.replace(b'agent-runtime: reader', b'agent-runtime: writer')).decode()
            writer_report = inspect(selected_writer, True)
            [writer_occurrence] = writer_report['occurrences']
            self.assertEqual((writer_occurrence['role'], writer_occurrence['model'], writer_occurrence['native_tools']),
                             ('writer', 'writer-model', []))
            self.assertEqual(writer_occurrence['broker_grants'], [])
            self.assertNotEqual(writer_report['identity'], report['identity'])
            roles = {item['role']: item for item in writer_report['roles']}
            self.assertNotEqual(roles['reader']['identity'], roles['writer']['identity'])
            self.assertEqual(writer_occurrence['role_identity'], roles['writer']['identity'])
            self.assertEqual(inspect(positive, True), report)
            for workflow, definition, inputs, turns in [
                ('workflows/assess-validate.yml', 'workflows/validator/configuration-validator.yaml',
                 {'prompt': 'Synthetic proposal ${{ needs.private.outputs.value }}',
                  'input': {'sequence': 9007199254740993, 'nested': {'enabled': True}}}, 32),
                ('workflows/configure-explain.yml', 'workflows/agents/configuration.yaml',
                 {'prompt': 'Synthetic proposal', 'input': {}, 'model': '', 'turns': 8}, 8)]:
                with self.subTest(workflow=workflow):
                    extra = {name: (dk_pr_fix.INSTALL / name).read_bytes() for name in (workflow, definition)}
                    captured = request(workspace, workflow, extra, inputs)
                    resolved = inspect(captured, True)
                    [selected] = resolved['occurrences']
                    self.assertEqual((resolved['selected_role'], resolved['selected_runtime']),
                                     ('reader', 'claude-sdk@0.3.332'))
                    self.assertEqual((selected['status'], selected['model'], selected['turns'],
                                      selected['workspace'], selected['skill']),
                                     ('admitted', 'reader-model', turns, str(workspace), 'none'))
                    self.assertRegex(selected['controls_digest'], r'^[0-9a-f]{64}$')
                    self.assertEqual(selected['native_tools'], ['Read'])
                    sources = {item['path']: item['sha256'] for item in resolved['sources']}
                    self.assertEqual(sources[definition], hashlib.sha256(extra[definition]).hexdigest())
                    self.assertNotIn(inputs['prompt'], json.dumps(resolved))
                    if workflow == 'workflows/configure-explain.yml':
                        override = copy.deepcopy(captured)
                        override['inputs'].update(model='override-model', turns=4.0)
                        changed = inspect(override, True)
                        self.assertEqual((changed['occurrences'][0]['model'], changed['occurrences'][0]['turns']),
                                         ('override-model', 4))
                        self.assertNotEqual(changed['identity'], resolved['identity'])
                        override['inputs']['turns'] = 4.5
                        invalid = inspect(override, False)
                        self.assertNotIn('identity', invalid)
                        unresolved = request(workspace, workflow,
                            {**extra, workflow: extra[workflow].replace(b'model: ${{ inputs.model }}',
                                b'model: ${{ steps.previous.outputs.model }}')}, inputs)
                        unresolved['envelope'] = {'version': 1}
                        deferred = inspect(unresolved, False, bound=True, pending=True)
                        self.assertRegex(deferred['identity'], r'^[0-9a-f]{64}$')
                        self.assertEqual(deferred['occurrences'][0]['status'], 'pending')
                        self.assertNotIn('native_policy', deferred['occurrences'][0])
                        del unresolved['envelope']
                        rejected = inspect(unresolved, False)
                        self.assertNotIn('identity', rejected)
