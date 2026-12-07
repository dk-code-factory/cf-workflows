"""Plugin descriptor, declared resource closure, package build comparison and honest inventory status.

Every case checks disposable copies of the plugin root, including read-only
copies under paths with spaces. The build comparison runs against a scripted
fake toolchain whose unconfigured commands fail; with CF_AGENT_WORKFLOW set to
a local agent-workflow clone it also builds the real CLI from the pinned,
unreleased source commit. Its opt-in full-main gate executes real Python helpers
through a deterministic boundary. No live providers, credentials or GitHub operations run; these
results do not certify any engine, host, package or release.
"""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unicodedata
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cf_workflows import dk_pr_fix, package  # noqa: E402

SPEC = importlib.util.spec_from_file_location('check_package_build', ROOT / 'scripts/check_package_build.py')
build_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_check)

DESCRIPTOR = (package.ROOT / package.DESCRIPTOR).read_text()


def copy_root(destination):
    shutil.copytree(package.ROOT, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    return destination


def read_only(root):
    for directory, names, files in os.walk(root):
        for name in files:
            os.chmod(Path(directory) / name, 0o444)
        os.chmod(directory, 0o555)


def writable(root):
    for directory, names, files in os.walk(root):
        os.chmod(directory, 0o755)


def regenerate(root):
    dk_pr_fix.write_closure(root)


class Descriptor(unittest.TestCase):
    def test_source_descriptor_lists_both_hosts_and_its_own_version(self):
        descriptor = package.validate_descriptor(package.parse_descriptor(DESCRIPTOR.encode()))
        self.assertEqual(descriptor['hosts'], ['codex', 'claude'])
        self.assertEqual(descriptor['skills'], [{'name': 'dk-pr-fix', 'path': 'skills/dk-pr-fix/SKILL.md',
                                                 'workflow': 'workflows/main.yml'},
                                                {'name': 'dk-pr-review', 'path': 'skills/dk-pr-review/SKILL.md',
                                                 'workflow': 'workflows/review.yml'},
                                                {'name': 'dk-pr-iter', 'path': 'skills/dk-pr-iter/SKILL.md',
                                                 'workflow': 'workflows/iter.yml'}]
                         + [{'name': f'dk-pr-feedback-{part}', 'path': f'skills/dk-pr-feedback-{part}/SKILL.md',
                             'workflow': f'workflows/feedback-{part}.yml'} for part in ('read', 'address', 'reply')]
                         + [{'name': name, 'path': f'skills/{name}/SKILL.md', 'workflow': f'workflows/{entry}.yml'}
                            for name, entry in (('dk-pr-publish', 'publish'), ('dk-pr-review-post', 'review-post'),
                                                ('dk-plain-english', 'plain-english'),
                                                ('dk-asd-ste100', 'asd-ste100'),
                                                ('dk-pr-decisions', 'decisions'),
                                                ('dk-pr-reviewers-run', 'reviewers-run'),
                                                ('dk-code-simplify', 'code-simplify'),
                                                ('dk-pr-approvers', 'approvers'),
                                                ('dk-pr-description', 'description'),
                                                ('dk-commit-message', 'commit-message'), ('dk-issue', 'issue'),
                                                ('dk-commit-split', 'commit-split'), ('dk-pr-split', 'pr-split'),
                                                ('dk-repo-onboard', 'onboard'), ('dk-config', 'config'),
                                                ('dk-preferences', 'preferences'),
                                                ('dk-ci', 'ci'), ('dk-ci-approve', 'ci-approve'),
                                                ('dk-ci-flakes', 'flakes'),
                                                ('dk-issue-alternatives', 'issue-alternatives'),
                                                ('dk-pr-alternatives', 'pr-alternatives'),
                                                ('dk-alternatives-review', 'alternatives-review'),
                                                ('dk-pr-review-alternatives', 'pr-review-alternatives'))])
        # Plugin and engine versions are independent bindings.
        self.assertNotEqual(descriptor['version'], descriptor['engine-version'])

    def test_invalid_descriptors_reject(self):
        cases = {
            'unknown field': DESCRIPTOR + 'launcher: scripts/run\n',
            'duplicate key': DESCRIPTOR + 'name: other\n',
            'version range': DESCRIPTOR.replace('engine-version: 0.2.15', 'engine-version: ^0.2.15'),
            'v prefix': DESCRIPTOR.replace('engine-version: 0.2.15', 'engine-version: v0.2.15'),
            'leading zero prerelease': DESCRIPTOR.replace('version: 0.1.1', 'version: 0.1.0-01'),
            'one host': DESCRIPTOR.replace('[codex, claude]', '[codex]'),
            'unknown host': DESCRIPTOR.replace('[codex, claude]', '[codex, claude, cursor]'),
            'duplicate host': DESCRIPTOR.replace('[codex, claude]', '[codex, codex]'),
            'integer host': DESCRIPTOR.replace('[codex, claude]', '[codex, 1]'),
            'escaping workflow': DESCRIPTOR.replace('workflow: workflows/main.yml', 'workflow: ../main.yml'),
            'remote workflow': DESCRIPTOR.replace('workflow: workflows/main.yml', 'workflow: o/r/main.yml@v1'),
            'skill path': DESCRIPTOR.replace('skills/dk-pr-fix/SKILL.md', 'skills/dk-pr-fix/README.md'),
            'absolute resource': DESCRIPTOR + '  - /etc/passwd\n',
            'whole root': DESCRIPTOR + '  - .\n',
            'expression': DESCRIPTOR + '  - ${{ inputs.x }}\n',
            'anchor': DESCRIPTOR.replace('name: cf-workflows', 'name: &n cf-workflows'),
            'tab': DESCRIPTOR.replace('  - LICENSE', '\t- LICENSE'),
            'extra skill field': DESCRIPTOR.replace('    workflow: workflows/main.yml',
                                                    '    workflow: workflows/main.yml\n    host: codex'),
            'schema': DESCRIPTOR.replace('schema-version: 1', 'schema-version: 2'),
            'root workflow': DESCRIPTOR.replace('workflow: workflows/main.yml', 'workflow: main.yml'),
            'empty component': DESCRIPTOR.replace('workflow: workflows/main.yml', 'workflow: workflows//main.yml'),
            'duplicate skill': DESCRIPTOR.replace('resources:', '  - name: dk-pr-fix\n    path: skills/x/SKILL.md\n'
                                                  '    workflow: workflows/x.yml\nresources:'),
        }
        for name, text in cases.items():
            with self.subTest(name), self.assertRaises(package.PackageError):
                package.validate_descriptor(package.parse_descriptor(text.encode()))


class HostDispatcherDescriptor(unittest.TestCase):
    def descriptor(self, declaration):
        return DESCRIPTOR.replace('    workflow: workflows/config.yml\n',
                                  '    workflow: workflows/config.yml\n' + declaration)

    def test_optional_protocol_one_flow_and_block_dependencies(self):
        for dependencies in ('      dependencies: [host/library, host/data/settings.json]\n',
                             '      dependencies:\n        - host/library\n        - host/data/settings.json\n'):
            text = self.descriptor('    host-dispatcher:\n      protocol-version: 1\n'
                                   '      entrypoint: host/main.py\n' + dependencies)
            parsed = package.validate_descriptor(package.parse_descriptor(text.encode()))
            selected = next(skill for skill in parsed['skills'] if skill['name'] == 'dk-config')
            self.assertEqual(selected['host-dispatcher'], {
                'protocol-version': 1, 'entrypoint': 'host/main.py',
                'dependencies': ['host/library', 'host/data/settings.json']})
            self.assertTrue(all('host-dispatcher' not in skill for skill in parsed['skills']
                                if skill['name'] != 'dk-config'))
        text = self.descriptor('    host-dispatcher:\n      protocol-version: 1\n'
                               '      entrypoint: host/main.py\n')
        parsed = package.validate_descriptor(package.parse_descriptor(text.encode()))
        self.assertNotIn('dependencies', next(skill for skill in parsed['skills']
                                             if skill['name'] == 'dk-config')['host-dispatcher'])

    def test_shared_builder_four_space_sequences_and_nested_host_mapping(self):
        # Exact yaml.v3 indentation emitted by the recorded upstream builder.
        text = b'''schema-version: 1
name: cf-workflows
version: 0.1.1
engine-version: 0.2.15
hosts:
    - codex
    - claude
skills:
    - name: dk-config
      path: skills/dk-config/SKILL.md
      workflow: workflows/config.yml
      host-dispatcher:
        protocol-version: 1
        entrypoint: host/main.py
        dependencies:
            - host/cf_workflows
resources:
    - LICENSE
'''
        descriptor = package.validate_descriptor(package.parse_descriptor(text))
        self.assertEqual(descriptor['skills'][0]['host-dispatcher'], {
            'protocol-version': 1, 'entrypoint': 'host/main.py', 'dependencies': ['host/cf_workflows']})
        self.assertEqual(descriptor['hosts'], ['codex', 'claude'])
        self.assertEqual(descriptor['resources'], ['LICENSE'])
        for altered in (text.replace(b'    - claude', b'  - claude'),
                        text.replace(b'            - host/cf_workflows', b'          - host/cf_workflows')):
            with self.subTest(altered=altered), self.assertRaises(package.PackageError):
                package.parse_descriptor(altered)

    def test_invalid_protocol_declarations_reject(self):
        valid = {'protocol-version': 1, 'entrypoint': 'host/main.py', 'dependencies': ['host/library']}
        cases = {
            'protocol': {**valid, 'protocol-version': 2},
            'bool protocol': {**valid, 'protocol-version': True},
            'missing protocol': {'entrypoint': 'host/main.py'},
            'missing entry': {'protocol-version': 1},
            'unknown field': {**valid, 'command': 'python3'},
            'invented module root': {**valid, 'module-root': 'host'},
            'absolute entry': {**valid, 'entrypoint': '/host/main.py'},
            'alias entry': {**valid, 'entrypoint': './host/main.py'},
            'empty component': {**valid, 'entrypoint': 'host//main.py'},
            'traversal': {**valid, 'dependencies': ['host/../library']},
            'expression': {**valid, 'entrypoint': '${{ inputs.path }}.py'},
            'shell entry': {**valid, 'entrypoint': 'host/main.sh'},
            'root dependency': {**valid, 'dependencies': ['.']},
            'descriptor dependency': {**valid, 'dependencies': ['plugin.yaml']},
            'duplicate entry': {**valid, 'dependencies': ['host/main.py']},
            'duplicate dependency': {**valid, 'dependencies': ['host/library', 'host/library']},
            'mapping dependencies': {**valid, 'dependencies': {'host/library': True}},
            'numeric dependency': {**valid, 'dependencies': [1]},
        }
        for name, value in cases.items():
            with self.subTest(name), self.assertRaises(package.PackageError):
                descriptor = package.parse_descriptor(DESCRIPTOR.encode())
                descriptor['skills'][0]['host-dispatcher'] = value
                package.validate_descriptor(descriptor)

    def test_duplicate_nested_fields_reject(self):
        for declaration in ('    host-dispatcher:\n      protocol-version: 1\n      protocol-version: 1\n'
                            '      entrypoint: host/main.py\n',
                            '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
                            '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'):
            with self.subTest(declaration), self.assertRaises(package.PackageError):
                package.parse_descriptor(self.descriptor(declaration).encode())


class HostDispatcherClosure(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(writable, self.base)

    def fixture(self, name='root'):
        root = copy_root(self.base / name)
        host = root / 'host'
        (host / 'library' / 'empty').mkdir(parents=True)
        (host / 'data').mkdir()
        (host / 'main.py').write_text('raise RuntimeError("manifest capture never imports this")\n')
        (host / 'library' / '__init__.py').write_text('value = "captured"\n')
        (host / 'data' / 'settings.json').write_text('{"configured":true}\n')
        declaration = ('    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
                       '      dependencies: [host/library, host/data/settings.json]\n')
        descriptor = DESCRIPTOR.replace('    workflow: workflows/config.yml\n',
                                        '    workflow: workflows/config.yml\n' + declaration)
        (root / 'plugin.yaml').write_text(descriptor)
        regenerate(root)
        return root

    def binding(self, root):
        descriptor = package.validate_descriptor(package.parse_descriptor((root / 'plugin.yaml').read_bytes()))
        return next(skill for skill in descriptor['skills'] if skill['name'] == 'dk-config')

    def test_manifest_matches_raw_declared_paths_modes_and_bytes(self):
        root = self.fixture()
        modes = {'host/main.py': 0o640, 'host/library': 0o750, 'host/library/empty': 0o700,
                 'host/library/__init__.py': 0o654, 'host/data/settings.json': 0o600}
        for name, mode in modes.items():
            (root / name).chmod(mode)
        binding = self.binding(root)
        manifest = package.dispatcher_manifest(root, binding)
        expected = []
        for name in sorted(modes):
            path = root / name
            item = {'path': name, 'kind': 'directory' if path.is_dir() else 'file',
                    'mode': modes[name], 'size': 0}
            if path.is_file():
                data = path.read_bytes()
                item.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
            expected.append(item)
        self.assertEqual(manifest, {'version': 1, 'protocol_version': 1, 'skill': 'dk-config',
                                    'entrypoint': 'host/main.py', 'module_root': 'host', 'entries': expected})
        built = package.dispatcher_manifest(root, binding, build_modes=True)
        self.assertEqual(built, {**manifest, 'entries': [
            {**entry, 'mode': 0o755 if entry['kind'] == 'directory' or entry['mode'] & 0o111 else 0o644}
            for entry in expected]})
        self.assertNotIn('host', {item['path'] for item in manifest['entries']})
        self.assertNotIn('host/data', {item['path'] for item in manifest['entries']})
        _, closure = package.declared_closure(root)
        self.assertTrue({'host/main.py', 'host/library/__init__.py', 'host/data/settings.json'} <= set(closure))
        self.assertNotIn('host/library/empty', closure)  # File closure remains a file digest map.
        self.assertIsNone(package.dispatcher_manifest(root, {'name': 'ordinary'}))

    def test_relocated_read_only_dispatcher_copies_have_identical_manifests(self):
        first, second = self.fixture('first install'), self.fixture('second install')
        for root in (first, second):
            read_only(root)
        manifests = [package.dispatcher_manifest(root, self.binding(root)) for root in (first, second)]
        self.assertEqual(manifests[0], manifests[1])
        self.assertEqual(package.check(first)['closure_digest'], package.check(second)['closure_digest'])
        self.assertEqual(manifests[0], package.dispatcher_manifest(first, self.binding(first)))

    def test_invalid_host_files_and_generated_records_reject(self):
        def missing_entry(root):
            (root / 'host/main.py').unlink()

        def directory_entry(root):
            (root / 'host/main.py').unlink()
            (root / 'host/main.py').mkdir()

        def missing_dependency(root):
            (root / 'host/data/settings.json').unlink()

        def linked_dependency(root):
            (root / 'host/library/linked.py').symlink_to(root / 'host/main.py')

        def generated_record(root):
            (root / 'dispatchers').mkdir()
            (root / 'dispatchers/dk-config.json').write_text('{}')

        def generated_directory_dependency(root):
            (root / 'dispatchers').mkdir()
            descriptor = (root / 'plugin.yaml').read_text().replace(
                'dependencies: [host/library, host/data/settings.json]', 'dependencies: [host/library, dispatchers]')
            (root / 'plugin.yaml').write_text(descriptor)

        cases = {'missing entry': missing_entry, 'directory entry': directory_entry,
                 'missing dependency': missing_dependency, 'linked dependency': linked_dependency,
                 'generated record': generated_record, 'generated directory dependency': generated_directory_dependency}
        cases.update({suffix: lambda root, suffix=suffix: (root / ('host/library/compiled' + suffix)).write_bytes(b'bad')
                      for suffix in ('.pyc', '.pyo', '.SO', '.pyd', '.dll', '.dylib')})
        for number, (name, mutate) in enumerate(cases.items()):
            with self.subTest(name):
                root = self.fixture('invalid-' + str(number))
                mutate(root)
                with self.assertRaises(package.PackageError):
                    package.declared_closure(root)


class Closure(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(writable, self.base)

    def test_relocated_read_only_copies_have_identical_closures(self):
        first = copy_root(self.base / 'first install' / 'cf workflows')
        second = copy_root(self.base / 'second install' / 'plugin root')
        os.utime(second / 'plugin.yaml', (1, 1))
        read_only(first)
        read_only(second)
        results = [package.report(root) for root in (first, second)]
        self.assertEqual(results[0], results[1])
        checked = package.check(first)
        installed = json.loads((first / dk_pr_fix.CLOSURE).read_text())['files']
        self.assertEqual({path: entry['sha256'] for path, entry in checked['files'].items()
                          if path != dk_pr_fix.CLOSURE}, installed)
        self.assertEqual(results[0]['files'], len(installed) + 1)
        # The checks wrote nothing.
        self.assertEqual(package.check(first), checked)

    def test_closure_follows_workflow_references_helpers_and_agents(self):
        descriptor, closure = package.declared_closure(copy_root(self.base / 'root'))
        expected = {'plugin.yaml', 'skills/dk-pr-fix/SKILL.md', 'LICENSE', 'agents.yml', 'closure.json',
                    'request.example.json'}
        self.assertTrue(expected <= set(closure))
        self.assertTrue({'workflows/main.yml', 'workflows/native.yml', 'workflows/helpers/action.py',
                         'workflows/helpers/prfix/core.py', 'workflows/agents/verifier.yaml'} <= set(closure))

    def test_undeclared_missing_and_linked_resources_reject(self):
        def plant(root):
            (root / 'notes.txt').write_text('scratch')

        def unreachable(root):
            (root / 'workflows' / 'extra.yml').write_text('name: extra\n')

        def missing(root):
            (root / 'request.example.json').unlink()

        def link(root):
            (root / 'skills' / 'dk-pr-fix' / 'SKILL.md').unlink()
            (root / 'skills' / 'dk-pr-fix' / 'SKILL.md').symlink_to(package.ROOT / 'skills/dk-pr-fix/SKILL.md')

        def manifest(root):
            (root / '.codex-plugin').mkdir()
            (root / '.codex-plugin' / 'plugin.json').write_text('{}')

        def collision(root):
            (root / 'license').write_text('copy')

        def bytecode(root):
            (root / 'workflows' / 'helpers' / '__pycache__').mkdir()

        def mismatch(root):
            text = (root / 'skills/dk-pr-fix/SKILL.md').read_text().replace('name: dk-pr-fix', 'name: dk-pr-review')
            (root / 'skills/dk-pr-fix/SKILL.md').write_text(text)

        def remote(root):
            text = (root / 'workflows/main.yml').read_text().replace('uses: workflows/cycle.yml', 'uses: o/r/x.yml@v1')
            (root / 'workflows/main.yml').write_text(text)

        def escaping(root):
            text = (root / 'workflows/helper.yml').read_text().replace('- helpers/', '- ../helpers/')
            (root / 'workflows/helper.yml').write_text(text)

        def cycle(root):
            text = (root / 'workflows/cycle.yml').read_text().replace('uses: workflows/stage.yml',
                                                                      'uses: workflows/main.yml')
            (root / 'workflows/cycle.yml').write_text(text)

        def native_agent(root):
            text = (root / 'workflows/native.yml').read_text().replace('agents/leaf.yaml', 'agents/leaf.toml')
            (root / 'workflows/native.yml').write_text(text)

        def flow_files(root):
            text = (root / 'workflows/ci-poll.yml').read_text().replace(
                '      files:\n      - helpers/\n      - agents/\n', '      files: [helpers/, agents/, helpers/absent.py]\n')
            (root / 'workflows/ci-poll.yml').write_text(text)

        def flow_definitions(root):
            text = (root / 'workflows/native.yml').read_text().replace(
                'definitions:\n', 'definitions: {leaf: agents/absent.yaml}\n          x-definitions:\n')
            (root / 'workflows/native.yml').write_text(text)

        def not_reusable(root):
            text = (root / 'workflows/helper.yml').read_text().replace('  workflow_call:', '  workflow_dispatch:')
            (root / 'workflows/helper.yml').write_text(text)

        def first_binding(root):
            # A workflow bound to a skill is still checked when another skill's workflow calls it.
            self.skill(root, 'x-helper', 'workflows/helper.yml', first=True)
            not_reusable(root)

        def skill_directory(root):
            (root / 'skills/dk-pr-fix/SKILL.md').unlink()
            (root / 'skills/dk-pr-fix/SKILL.md').mkdir()
            (root / 'skills/dk-pr-fix/SKILL.md/x').write_text('x')

        def workflow_directory(root):
            (root / 'workflows/helper.yml').unlink()
            (root / 'workflows/helper.yml').mkdir()
            (root / 'workflows/helper.yml/x').write_text('x')

        def invalid_utf8(root):
            (root / 'skills/dk-pr-fix/SKILL.md').write_bytes(b'---\nname: dk-pr-fix\ndescription: \xff\n---\nx\n')

        def invalid_workflow_utf8(root):
            with (root / 'workflows/helper.yml').open('ab') as stream:
                stream.write(b'# \xff\n')

        def commented_files(root):
            text = (root / 'workflows/ci-poll.yml').read_text().replace(
                '      files:\n      - helpers/\n', '      files:\n      - helpers/\n# note\n      - helpers/absent.py\n')
            (root / 'workflows/ci-poll.yml').write_text(text)

        def commented_definitions(root):
            text = (root / 'workflows/native.yml').read_text().replace(
                '            leaf: agents/leaf.yaml\n', '            leaf: agents/leaf.yaml\n  # note\n'
                '            absent: agents/absent.yaml\n')
            (root / 'workflows/native.yml').write_text(text)

        def invalid_agent(root):
            (root / 'workflows/agents/verifier.yaml').write_text('name: "pr-fix-verifier"\n')

        def normalization(root):
            (root / 'extra').mkdir()
            for form in ('NFC', 'NFD'):
                (root / 'extra' / unicodedata.normalize(form, 'caf\u00e9.txt')).write_text(form)
            text = (root / 'plugin.yaml').read_text().replace('  - LICENSE', '  - LICENSE\n  - extra')
            (root / 'plugin.yaml').write_text(text)

        cases = {'flow files': (flow_files, 'files must be a block list'),
                 'flow definitions': (flow_definitions, 'definitions must be a block list'),
                 'not reusable': (not_reusable, 'workflows/helper.yml: a called plugin workflow requires'),
                 'not reusable but bound first': (first_binding,
                                                  'workflows/helper.yml: a called plugin workflow requires'),
                 'skill directory': (skill_directory, 'SKILL.md: requires a regular file'),
                 'workflow directory': (workflow_directory, 'helper.yml: requires a regular file'),
                 'invalid UTF-8 skill': (invalid_utf8, 'SKILL.md: must be UTF-8'),
                 'invalid UTF-8 workflow': (invalid_workflow_utf8, 'helper.yml: must be UTF-8'),
                 'normalization collision': (normalization, 'normalizing hosts'),
                 'helper after a comment': (commented_files, 'helpers/absent.py'),
                 'agent after a comment': (commented_definitions, 'agents/absent.yaml'),
                 'invalid agent definition': (invalid_agent, 'workflows/agents/verifier.yaml'),
                 'undeclared': (plant, 'notes.txt'), 'unreachable workflow': (unreachable, 'workflows/extra.yml'),
                 'missing resource': (missing, 'request.example.json'), 'symlink': (link, 'skills/dk-pr-fix/SKILL.md'),
                 'hand-maintained manifest': (manifest, '.codex-plugin'), 'case collision': (collision, 'license'),
                 'bytecode': (bytecode, 'workflows/helpers/__pycache__'),
                 'skill name': (mismatch, 'skills/dk-pr-fix/SKILL.md'), 'remote reference': (remote, 'workflows/main.yml'),
                 'helper traversal': (escaping, 'workflows/helper.yml'), 'native agent': (native_agent, 'leaf.toml'),
                 'cycle': (cycle, 'dependency cycle')}
        for name, (change, path) in cases.items():
            with self.subTest(name):
                root = copy_root(self.base / name)
                change(root)
                if name not in ('hand-maintained manifest', 'case collision', 'bytecode', 'symlink',
                                'normalization collision', 'skill directory', 'workflow directory'):
                    regenerate(root)  # Even a refreshed closure.json cannot admit the change.
                with self.assertRaises(package.PackageError) as raised:
                    package.check(root)
                self.assertIn(path, str(raised.exception))
                if name == 'flow files':
                    self.assertRegex(str(raised.exception), r'^workflows/ci-poll\.yml:[0-9]+: ')

    def test_a_comment_between_on_and_workflow_call_keeps_a_workflow_reusable(self):
        root = copy_root(self.base / 'root')
        text = (root / 'workflows/helper.yml').read_text().replace("'on':\n", "'on':\n# called only\n")
        (root / 'workflows/helper.yml').write_text(text)
        regenerate(root)
        package.check(root)

    @staticmethod
    def skill(root, name, workflow, first=False):
        (root / 'skills' / name).mkdir()
        (root / 'skills' / name / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: x\n---\nRun it.\n')
        entry = f'  - name: {name}\n    path: skills/{name}/SKILL.md\n    workflow: {workflow}\n'
        text = (root / 'plugin.yaml').read_text()
        (root / 'plugin.yaml').write_text(text.replace('skills:\n', 'skills:\n' + entry) if first
                                          else text.replace('resources:', entry + 'resources:'))

    def test_dot_prefixed_skill_workflow_is_the_declared_file(self):
        root = copy_root(self.base / 'root')
        text = (root / 'plugin.yaml').read_text().replace('workflow: workflows/main.yml',
                                                          'workflow: ./workflows/main.yml')
        (root / 'plugin.yaml').write_text(text)
        regenerate(root)
        descriptor, closure = package.declared_closure(root)
        self.assertEqual(descriptor['skills'][0]['workflow'], 'workflows/main.yml')
        self.assertNotIn('./workflows/main.yml', closure)
        package.check(root)

    def test_installed_files_must_match_their_manifest(self):
        root = copy_root(self.base / 'root')
        with (root / 'agents.yml').open('a') as stream:
            stream.write('# edited\n')
        with self.assertRaisesRegex(package.PackageError, 'closure.json: installed closure differs'):
            package.check(root)

    def test_executable_mode_changes_the_closure_digest(self):
        root = copy_root(self.base / 'root')
        before = package.check(root)['closure_digest']
        helper = root / 'workflows' / 'helpers' / 'action.py'
        helper.chmod(helper.stat().st_mode | stat.S_IXUSR)
        self.assertNotEqual(package.check(root)['closure_digest'], before)


def policy_report_cases():
    """Authored controller/report fixture for testing the verifier, never native evidence."""
    cases = []
    grant = {'mode': 'read-only', 'provider': 'claude-sdk',
             'profile': build_check.FIXTURE_POLICY_PROFILE, 'native_tools': []}
    for name, mode in build_check.POLICY_CASES.items():
        call = {'uses': 'agent/run', 'phase': 'execute', 'call': 1, 'runtime': 'claude-sdk',
                'native-policy': copy.deepcopy(grant), 'worker': 'original-worker',
                'invocation': 'original-message', 'session': 'original-session'}
        policy = {'grant': copy.deepcopy(grant), 'agent': call['worker'], 'invocation_id': call['invocation'],
                  'task_attempt_id': 'original-attempt', 'session_fingerprint': hashlib.sha256(
                      call['session'].encode()).hexdigest(), 'formatting_tool': True}
        structured = {'explain': {'explanation': 'Fixture settings are transient.', 'citations': []},
                      'change': {'outcome': 'proposal', 'summary': 'Propose the exact setting.',
                                 'operations': [], 'questions': [], 'resolutions': []},
                      'onboard': {'sources': [], 'rules': [], 'facts': [], 'configuration': [],
                                  'conflicts': [], 'gaps': [], 'outcome': 'Fixture discovery report.'}}[mode]
        cases.append({'name': name, 'passed': True, 'state': 'succeeded', 'invocation-count': 1,
                      'invocations': [call], 'outputs': {mode: {'agent': call['worker'],
                      'tool_policy': policy, 'structured': structured, 'text': json.dumps(structured),
                      'schema_repair_count': 0}}})
    for name in build_check.POLICY_REJECTIONS:
        cases.append({'name': name, 'passed': True, 'state': 'needs_attention', 'invocation-count': 1,
                      'invocations': [{'native-policy': copy.deepcopy(grant)}]})
    return cases


class PolicyFixtureEvidence(unittest.TestCase):
    def test_recovered_receipts_bind_original_controller_turns_and_business_output(self):
        evidence = build_check.policy_fixture_evidence(policy_report_cases())
        self.assertEqual([item['case'] for item in evidence], list(build_check.POLICY_CASES))
        self.assertTrue(all(item['receipt_verified'] for item in evidence))

    def test_missing_replayed_broader_and_business_only_receipts_reject(self):
        def change_receipt(cases, field, value):
            cases[0]['outputs']['explain']['tool_policy'][field] = value
        mutations = [
            lambda c: c.pop(0),
            lambda c: c.append(copy.deepcopy(c[0])),
            lambda c: c[0].update({'invocation-count': 2}),
            lambda c: c[0]['invocations'][0].update({'requested-session': 'new-session'}),
            lambda c: change_receipt(c, 'agent', 'foreign-worker'),
            lambda c: change_receipt(c, 'invocation_id', 'foreign-message'),
            lambda c: change_receipt(c, 'task_attempt_id', ''),
            lambda c: change_receipt(c, 'session_fingerprint', '0' * 64),
            lambda c: change_receipt(c, 'formatting_tool', False),
            lambda c: c[0]['outputs']['explain']['tool_policy']['grant'].update({'native_tools': ['Read']}),
            lambda c: c[0]['outputs']['explain']['tool_policy']['grant'].update(
                {'profile': 'claude-sdk@0.3.322/native-task-read-only-v1'}),
            lambda c: c[0]['outputs']['explain'].update({'tool_policy': None}),
            lambda c: c[0]['outputs']['explain']['structured'].update({'tool_policy': {'grant': 'forged'}}),
            lambda c: c[0]['outputs'].update({'change': {'structured': {}}}),
            lambda c: c[0]['outputs']['explain'].update({'schema_repair_count': 1}),
            lambda c: c[0]['outputs']['explain'].update({'text': '{}'}),
            lambda c: c[-1].update({'outputs': {'explain': {'tool_policy': {'grant': 'forged'}}}}),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                cases = policy_report_cases()
                mutate(cases)
                with self.assertRaises(build_check.BuildCheckError):
                    build_check.policy_fixture_evidence(cases)


# A scripted stand-in for `agent-workflow plugin check|test|build`: it records every
# invocation, fails any other command, and injects one FAULT into its output.
# Emulate the descriptor/build report version of the current pinned toolchain.
FAKE_TOOLCHAIN = r"""#!{python}
import hashlib, io, json, os, sys, time, zipfile
from pathlib import Path
FAULT, LOG = {fault!r}, {log!r}
with open(LOG, 'a') as log:
    log.write(json.dumps(sys.argv[1:]) + '\n')
args = sys.argv[1:]
if args[:3] == ['plugin', 'check', '--json']:
    print(json.dumps({{'schema-version': 1, 'kind': 'structure', 'passed': FAULT != 'check',
                      'diagnostics': [{{'code': 'fake'}}] if FAULT == 'check' else []}}))
    sys.exit(FAULT == 'check')
if args[:3] == ['plugin', 'test', '--json']:
    print(json.dumps({{'passed': FAULT != 'fixtures', 'diagnostics': [{{'code': 'fake'}}] if FAULT == 'fixtures' else [],
                      'evidence': 'fixture-control-flow', 'cases': {policy_cases!r}}}))
    sys.exit(FAULT == 'fixtures')
if args[:3] != ['plugin', 'build', '--target'] or args[4] != '--output' or len(args) != 7:
    sys.exit('unconfigured fake operation ' + json.dumps(args))
targets, output, source = sorted(args[3].split(',')), Path(args[5]), Path(args[6])
sys.path.insert(0, {runtime_source!r})
from cf_workflows import package
descriptor = package.validate_descriptor(package.parse_descriptor((source/'plugin.yaml').read_bytes()))
name, version = 'cf-workflows', '0.1.1'
files = {{}}
for directory, _, entries in os.walk(source):
    for entry in entries:
        path = Path(directory) / entry
        files[path.relative_to(source).as_posix()] = path.read_bytes()
for skill in ('skills/dk-pr-fix/SKILL.md', 'skills/dk-pr-review/SKILL.md'):
    files[skill] += b'\n## Generated invocation guidance\n'
generated = {{'.claude-plugin/plugin.json': b'{{}}', '.codex-plugin/plugin.json': b'{{}}', 'plugin.json': b'{{}}',
             'compatibility.json': b'{{}}', 'scripts/agent-workflow': b'#!/bin/sh\n',
             'scripts/engine_bootstrap.py': b'# bootstrap\n'}}
files.update(generated)
for binding in descriptor['skills']:
    if 'host-dispatcher' in binding:
        record = package.dispatcher_manifest(source, binding, build_modes=True)
        if FAULT == 'dispatcher':
            record['digest'] = '0' * 64
        if FAULT != 'missing dispatcher':
            files['dispatchers/' + binding['name'] + '.json'] = json.dumps(record, sort_keys=True).encode()
if FAULT == 'undeclared':
    files['notes.txt'] = b'scratch'
if FAULT == 'dropped':
    del files['request.example.json']
if FAULT == 'altered':
    files['LICENSE'] += b'changed'
if FAULT == 'guidance':
    files['skills/dk-pr-fix/SKILL.md'] = b'generated only'
listed = sorted(set(files) - {{'plugin.yaml'}} | ({{'notes'}} if FAULT == 'descriptor' else set()))
files['plugin.yaml'] = ('schema-version: 1\nname: ' + name + '\nversion: ' + version + '\nengine-version: 0.2.15\n'
                        'resources:\n' + ''.join('    - ' + path + '\n' for path in listed)).encode()
tree = {{name + '/plugins/' + name + '/' + path: data for path, data in files.items()}}
tree[name + '/.agents/plugins/marketplace.json'] = b'{{}}'
tree[name + '/.claude-plugin/marketplace.json'] = b'{{}}'
buffer = io.BytesIO()
with zipfile.ZipFile(buffer, 'w') as archive:
    for path in sorted(tree):
        if FAULT == 'zip' and path.endswith('LICENSE'):
            continue
        archive.writestr(zipfile.ZipInfo(path, (1980, 1, 1, 0, 0, 0)), tree[path])
report = {{'schema_version': 1, 'name': name, 'version': version, 'engine_version': '0.2.15', 'targets': targets,
          'source_digest': '0' * 64, 'package_digest': '1' * 64, 'archive': name + '-' + version + '.zip'}}
if FAULT == 'timestamp':
    report['built_at'] = time.time_ns()
everything = {{**tree, report['archive']: buffer.getvalue(), 'build.json': json.dumps(report).encode()}}
for path, data in everything.items():
    (output / path).parent.mkdir(parents=True, exist_ok=True)
    (output / path).write_bytes(data)
    if path.endswith('scripts/agent-workflow'):
        (output / path).chmod(0o755)
sums = ''.join(hashlib.sha256(data).hexdigest() + '  ' + path + '\n' for path, data in sorted(everything.items())
               if not (FAULT == 'checksum' and path == 'build.json'))
(output / 'SHA256SUMS').write_text(sums)
"""


class PackageBuild(unittest.TestCase):
    """Two builds of relocated read-only copies compared byte for byte, and the payload against the closure."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='package build ')
        self.base = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(writable, self.base)

    def toolchain(self, fault=None):
        log = self.base / 'invocations.jsonl'
        log.unlink(missing_ok=True)
        cli = self.base / 'fake bin' / 'agent-workflow'
        cli.parent.mkdir(exist_ok=True)
        cli.write_text(FAKE_TOOLCHAIN.format(python=sys.executable, fault=fault, log=str(log),
                                             policy_cases=policy_report_cases(), runtime_source=str(ROOT)))
        cli.chmod(0o755)
        return cli, log

    def work(self, name):
        work = self.base / name
        work.mkdir()
        return work

    def invocations(self, log):
        return [json.loads(line)[:2] for line in log.read_text().splitlines()] if log.exists() else []

    def staged_gate_inputs(self):
        """Clone immutable inputs; every gate case still verifies and builds fresh copies."""
        if not hasattr(self, '_gate_input_template'):
            template = build_check.runtime_package.stage(self.base / 'gate input template')
            for directory, _, files in os.walk(template):
                for name in files:
                    path = Path(directory) / name
                    path.chmod(path.stat().st_mode & 0o555)
                Path(directory).chmod(0o555)
            self._gate_input_template = template
            self._gate_input_bytes = build_check.tree(template)

        def clone(destination):
            self.assertTrue(build_check.tree(self._gate_input_template) == self._gate_input_bytes,
                            'staged gate input changed')
            return Path(shutil.copytree(self._gate_input_template, destination))

        return patch.object(build_check.runtime_package, 'stage', side_effect=clone)

    def test_gate_input_clones_match_real_staging_and_do_not_share_mutations(self):
        fresh = build_check.runtime_package.stage(self.base / 'independent staged input')
        expected = build_check.tree(fresh)
        with self.staged_gate_inputs():
            first = build_check.runtime_package.stage(self.base / 'first gate input')
            second = build_check.runtime_package.stage(self.base / 'second gate input')
        self.assertEqual(build_check.tree(first), expected)
        self.assertEqual(build_check.tree(second), expected)
        changed = first / 'LICENSE'
        changed.chmod(0o644)
        changed.write_bytes(b'changed clone')
        self.assertEqual(build_check.tree(second), expected)
        with self.staged_gate_inputs():
            third = build_check.runtime_package.stage(self.base / 'third gate input')
        self.assertEqual(build_check.tree(third), expected)
        self.assertEqual(package.check(third)['closure_digest'], package.check(fresh)['closure_digest'])
        changed = self._gate_input_template / 'LICENSE'
        changed.chmod(0o644)
        changed.write_bytes(b'changed template')
        with self.staged_gate_inputs(), self.assertRaisesRegex(AssertionError, 'staged gate input changed'):
            build_check.runtime_package.stage(self.base / 'refused gate input')
        self.assertFalse((self.base / 'refused gate input').exists())

    def test_identical_builds_ship_exactly_the_closure_and_generated_assets(self):
        cli, log = self.toolchain()
        retained = self.base / 'retained'
        work = self.work('clean run')
        summary = build_check.verify(cli, work, output=retained)
        self.assertEqual(build_check.tree(retained), build_check.tree(work / 'build output 1'))
        staged = work / 'staged source'
        checked = package.check(staged)
        build_check.check_output(retained, checked['descriptor'], staged)
        closure = json.loads((staged / dk_pr_fix.CLOSURE).read_text())['files']
        generated = build_check.generated_assets(checked['descriptor'])
        self.assertEqual(summary['payload_files'], len(closure) + 1 + len(generated))
        self.assertIn('dispatchers/dk-config.json', summary['generated'])
        canonical = ROOT / 'cf_workflows'
        self.assertEqual((staged / 'host/cf_workflows/admission.py').read_bytes(),
                         (canonical / 'admission.py').read_bytes())
        self.assertEqual((staged / 'host/cf_workflows/installed_dispatch.py').read_bytes(),
                         (canonical / 'installed_dispatch.py').read_bytes())
        self.assertFalse((package.ROOT / 'host').exists())
        self.assertFalse(summary['released'])
        self.assertEqual(summary['fixture_project'], 'source-workflows')
        self.assertEqual(summary['closure_digest'], checked['closure_digest'])
        self.assertEqual(self.invocations(log), [['plugin', 'check'], ['plugin', 'test'], ['plugin', 'build']] * 2)
        builds = [json.loads(line) for line in log.read_text().splitlines() if json.loads(line)[1] == 'build']
        # Different target order, paths with spaces and a different umask still yield the same bytes.
        self.assertEqual([args[3] for args in builds], ['codex,claude', 'claude,codex'])
        self.assertTrue(all(' ' in args[-1] and ' ' in args[5] for args in builds))
        fixture_calls = [json.loads(line) for line in log.read_text().splitlines()
                         if json.loads(line)[1] == 'test']
        self.assertEqual(len(fixture_calls), 2)
        for fixture, build in zip(fixture_calls, builds):
            root = Path(fixture[-1])
            self.assertNotEqual(root, Path(build[-1]))
            self.assertEqual((root / 'fixtures/smoke.yaml').read_bytes(),
                             (package.ROOT / 'fixtures/smoke.yaml').read_bytes())
            self.assertFalse((root / 'host').exists())
            self.assertNotIn('host-dispatcher:', (root / 'plugin.yaml').read_text())
            self.assertEqual(package.check(root)['closure_digest'], package.check()['closure_digest'])

    def test_build_tree_rejects_links_to_directories(self):
        output = self.base / 'output'
        (output / 'plugin').mkdir(parents=True)
        (output / 'plugin' / 'file').write_text('x')
        self.assertEqual(set(build_check.tree(output)), {'plugin/file'})
        (output / 'plugin' / 'outside').symlink_to(self.base, target_is_directory=True)
        with self.assertRaisesRegex(build_check.BuildCheckError, 'outside: not a regular file'):
            build_check.tree(output)

    def test_toolchain_check_and_fixture_failures_reject(self):
        self.assert_package_faults_reject({
            'check': ('plugin check rejected', 1, 0),
            'fixtures': ('plugin test rejected', 1, 0),
        })

    def test_changed_package_closure_and_guidance_reject(self):
        self.assert_package_faults_reject({
            'undeclared': ("undeclared ['notes.txt']", 2, 2),
            'dropped': ("missing ['request.example.json']", 2, 2),
            'altered': ('LICENSE: shipped bytes differ', 2, 2),
            'guidance': ('drops the developer instructions', 2, 2),
        })

    def test_generated_package_descriptor_and_dispatchers_reject(self):
        self.assert_package_faults_reject({
            'descriptor': ('generated resources differ', 2, 2),
            'dispatcher': ('generated dispatcher record differs', 2, 2),
            'missing dispatcher': ('generated assets missing from the payload:', 2, 2),
        })

    def test_nondeterministic_builds_and_invalid_archives_reject(self):
        self.assert_package_faults_reject({
            'timestamp': ('SHA256SUMS differs between builds', 2, 2),
            'checksum': ('SHA256SUMS does not cover exactly', 2, 2),
            'zip': ('ZIP does not hold exactly the marketplace', 2, 2),
        })

    def assert_package_faults_reject(self, cases):
        for fault, (message, checks, builds) in cases.items():
            with self.subTest(fault):
                cli, log = self.toolchain(fault)
                retained = self.base / 'failed build'
                with self.assertRaises(build_check.BuildCheckError) as raised:
                    build_check.verify(cli, self.work(fault), output=retained)
                self.assertIn(message, str(raised.exception))
                self.assertFalse(retained.exists())
                calls = self.invocations(log)
                self.assertEqual((calls.count(['plugin', 'check']), calls.count(['plugin', 'build'])),
                                 (checks, builds))

    def test_unconfigured_toolchain_operations_fail(self):
        cli, log = self.toolchain()
        with self.assertRaisesRegex(build_check.BuildCheckError, 'unconfigured fake operation'):
            build_check.run([str(cli), 'plugin', 'run', str(self.base)], self.work('unconfigured'))
        self.assertEqual(self.invocations(log), [['plugin', 'run']])

    def test_existing_output_rejects_before_building(self):
        with self.assertRaisesRegex(build_check.BuildCheckError, 'output must not exist'):
            build_check.main(self.base / 'missing engine', output=self.base)

    def test_required_skill_gate_must_pass_before_retaining_output_and_retry_uses_same_path(self):
        self._assert_required_skill_gate_case('failure')

    def test_required_skill_gate_timeout_prevents_retaining_output_and_retry_uses_same_path(self):
        self._assert_required_skill_gate_case('timeout')

    def _assert_required_skill_gate_case(self, fault):
        with self.subTest(fault=fault):
            cli, _ = self.toolchain()
            destination = self.base / (fault + ' retained output')
            real_run = subprocess.run
            gates = []

            def gate(argv, **kwargs):
                if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                    return real_run(argv, **kwargs)
                # Verification really built and checked both package copies,
                # but publication-intended output must still be absent.
                self.assertFalse(destination.exists())
                self.assertEqual(kwargs['env']['CF_SKILL_ENGINE'], str(cli))
                self.assertEqual(kwargs['env']['CF_ASSESS_ENGINE'], str(cli))
                self.assertEqual(kwargs['env']['CF_CONFIG_ENGINE'], str(cli))
                self.assertEqual(kwargs['env']['CF_REVIEW_SKILL_ENGINE'], str(cli))
                self.assertEqual(kwargs['env']['CF_PLAN_ENGINE'], str(cli))
                self.assertTrue(argv[-1].startswith(('test_skill_installation.Specialization.',
                                                    'test_assessment_engine.EngineFixtures.',
                                                    'test_configuration_engine.EngineFixtures.',
                                                    'test_review_skill_installation.ReviewFixtures.',
                                                    'test_plan_admission_engine.EngineFixtures.',
                                                    'test_installed_dispatch_engine.InstalledDispatcherEngine',
                                                    'test_installed_plans_engine.InstalledProspectivePlans',
                                                    'test_installed_session_engine.InstalledSessionEngine',
                                                    'test_installed_semantic_engine.InstalledSemanticEngine',
                                                    'test_installed_configuration_engine.InstalledConfigurationEngine',
                                                    'tests.test_main_fixture_reports.NativeReports.',
                                                    'tests.test_installed_main_engine.InstalledMainEngine.')))
                gates.append(argv)
                if len(gates) == 1:
                    if fault == 'timeout':
                        raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                    return subprocess.CompletedProcess(argv, 1, b'', b'synthetic skill fixture failure')
                report = (b'Ran 4 tests in 0.01s\n\nOK\n' if argv[-1].startswith('test_installed_dispatch_engine.')
                          else b'Ran 2 tests in 0.01s\n\nOK\n' if argv[-1].startswith('test_installed_plans_engine.')
                          else b'Ran 1 test in 0.01s\n\nOK\n' if argv[-1].startswith(('test_installed_session_engine.', 'test_installed_semantic_engine.',
                                                                                 'test_installed_configuration_engine.', 'tests.test_main_fixture_reports.',
                                                                                 'tests.test_installed_main_engine.'))
                          else b'')
                return subprocess.CompletedProcess(argv, 0, b'', report)

            (self.base / 'fixture-controller.json').write_bytes(b'synthetic trusted controller build receipt')
            with self.staged_gate_inputs(), \
                 patch.object(build_check, 'build_cli', return_value=cli), \
                 patch('tests.test_installed_main_engine.build_controller', return_value=(cli, self.base / 'fixture-controller')), \
                 patch.object(build_check.subprocess, 'run', side_effect=gate):
                error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                with self.assertRaises(error):
                    build_check.main(self.base / 'unused source', output=destination)
                self.assertFalse(destination.exists())
                summary = build_check.main(self.base / 'unused source', output=destination)
            self.assertEqual(len(gates), 24)
            self.assertEqual(summary['supplied_skill_fixture_cases'], 5)
            self.assertEqual(summary['internal_assessment_fixture_cases'], 4)
            self.assertEqual(summary['internal_configuration_fixture_cases'], 4)
            self.assertEqual(summary['incoming_review_skill_fixture_cases'], 4)
            self.assertEqual(summary['native_plan_fixture_cases'], 11)
            self.assertEqual(summary['installed_dispatch_tests'], 4)
            self.assertEqual(summary['installed_dispatch_fixture_cases'], 18)
            self.assertEqual(summary['installed_prospective_tests'], 2)
            self.assertEqual(summary['installed_prospective_fixture_cases'], 38)
            self.assertEqual(summary['installed_session_tests'], 2)
            self.assertEqual(summary['installed_semantic_tests'], 3)
            self.assertEqual(summary['installed_configuration_tests'], 8)
            self.assertEqual(summary['installed_session_fixture_cases'], 3)
            expected = build_check.runtime_package.stage(self.base / (fault + ' expected staged source'))
            build_check.check_output(destination, package.check(expected)['descriptor'], expected)
            before = build_check.tree(destination)
            with patch.object(build_check, 'build_cli') as build_cli, \
                 self.assertRaisesRegex(build_check.BuildCheckError, 'output must not exist'):
                build_check.main(self.base / 'unused source', output=destination)
            build_cli.assert_not_called()
            self.assertEqual(build_check.tree(destination), before)

    def test_internal_assessment_gate_must_pass_before_output_is_retained(self):
        for fault in ('failure', 'timeout'):
            with self.subTest(fault=fault):
                cli, _ = self.toolchain()
                destination = self.base / (fault + ' assessment output')
                real_run = subprocess.run
                gates = []
                def gate(argv, **kwargs):
                    if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                        return real_run(argv, **kwargs)
                    self.assertFalse(destination.exists())
                    gates.append(argv[-1])
                    if argv[-1].startswith('test_assessment_engine.'):
                        if fault == 'timeout':
                            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                        return subprocess.CompletedProcess(argv, 1, b'', b'internal graph fixture failure')
                    return subprocess.CompletedProcess(argv, 0, b'', b'')
                with self.staged_gate_inputs(), \
                     patch.object(build_check, 'build_cli', return_value=cli), \
                     patch.object(build_check.subprocess, 'run', side_effect=gate):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        build_check.main(self.base / 'unused source', output=destination)
                self.assertEqual(len(gates), 2)
                self.assertFalse(destination.exists())

    def test_internal_configuration_gate_must_pass_before_output_is_retained(self):
        for fault in ('failure', 'timeout'):
            with self.subTest(fault=fault):
                cli, _ = self.toolchain()
                destination = self.base / (fault + ' configuration output')
                real_run = subprocess.run
                gates = []
                def gate(argv, **kwargs):
                    if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                        return real_run(argv, **kwargs)
                    self.assertFalse(destination.exists())
                    gates.append(argv[-1])
                    if argv[-1].startswith('test_configuration_engine.'):
                        if fault == 'timeout':
                            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                        return subprocess.CompletedProcess(argv, 1, b'', b'internal graph fixture failure')
                    return subprocess.CompletedProcess(argv, 0, b'', b'')
                with self.staged_gate_inputs(), \
                     patch.object(build_check, 'build_cli', return_value=cli), \
                     patch.object(build_check.subprocess, 'run', side_effect=gate):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        build_check.main(self.base / 'unused source', output=destination)
                self.assertEqual(len(gates), 3)
                self.assertFalse(destination.exists())

    def test_incoming_review_skill_gate_must_pass_before_output_is_retained(self):
        for fault in ('failure', 'timeout'):
            with self.subTest(fault=fault):
                cli, _ = self.toolchain()
                destination = self.base / (fault + ' incoming review output')
                real_run = subprocess.run
                gates = []
                def gate(argv, **kwargs):
                    if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                        return real_run(argv, **kwargs)
                    self.assertFalse(destination.exists())
                    gates.append(argv[-1])
                    if argv[-1].startswith('test_review_skill_installation.'):
                        if fault == 'timeout':
                            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                        return subprocess.CompletedProcess(argv, 1, b'', b'incoming review fixture failure')
                    return subprocess.CompletedProcess(argv, 0, b'', b'')
                with self.staged_gate_inputs(), \
                     patch.object(build_check, 'build_cli', return_value=cli), \
                     patch.object(build_check.subprocess, 'run', side_effect=gate):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        build_check.main(self.base / 'unused source', output=destination)
                self.assertEqual(len(gates), 4)
                self.assertFalse(destination.exists())

    def test_native_plan_gate_must_pass_before_output_is_retained(self):
        for fault in ('failure', 'timeout'):
            with self.subTest(fault=fault):
                cli, _ = self.toolchain()
                destination = self.base / (fault + ' captured plan output')
                real_run = subprocess.run
                gates = []
                def gate(argv, **kwargs):
                    if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                        return real_run(argv, **kwargs)
                    self.assertFalse(destination.exists())
                    gates.append(argv[-1])
                    if argv[-1].startswith('test_plan_admission_engine.'):
                        if fault == 'timeout':
                            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                        return subprocess.CompletedProcess(argv, 1, b'', b'captured plan fixture failure')
                    return subprocess.CompletedProcess(argv, 0, b'', b'')
                with self.staged_gate_inputs(), \
                     patch.object(build_check, 'build_cli', return_value=cli), \
                     patch.object(build_check.subprocess, 'run', side_effect=gate):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        build_check.main(self.base / 'unused source', output=destination)
                self.assertEqual(len(gates), 5)
                self.assertFalse(destination.exists())

    def test_installed_pure_entry_gate_must_pass_before_output_is_retained(self):
        for fault in ('failure', 'timeout', 'skipped'):
            with self.subTest(fault=fault):
                cli, _ = self.toolchain()
                destination = self.base / (fault + ' installed entry output')
                real_run = subprocess.run
                gates = []
                def gate(argv, **kwargs):
                    if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                        return real_run(argv, **kwargs)
                    self.assertFalse(destination.exists())
                    gates.append(argv[-1])
                    if argv[-1].startswith('test_installed_dispatch_engine.'):
                        self.assertEqual(kwargs['env']['CF_PLAN_ENGINE'], str(cli))
                        if fault == 'timeout':
                            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                        if fault == 'skipped':
                            return subprocess.CompletedProcess(argv, 0, b'', b'Ran 4 tests in 0.01s\n\nOK (skipped=2)\n')
                        return subprocess.CompletedProcess(argv, 1, b'', b'installed pure-entry fixture failure')
                    return subprocess.CompletedProcess(argv, 0, b'', b'')
                with self.staged_gate_inputs(), \
                     patch.object(build_check, 'build_cli', return_value=cli), \
                     patch.object(build_check.subprocess, 'run', side_effect=gate):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        build_check.main(self.base / 'unused source', output=destination)
                self.assertEqual(len(gates), 6)
                self.assertFalse(destination.exists())

    def test_installed_prospective_gate_requires_both_tests_without_skips_before_retaining_output(self):
        for fault in ('failure', 'timeout', 'skipped', 'missing'):
            with self.subTest(fault=fault):
                cli, _ = self.toolchain()
                destination = self.base / (fault + ' prospective output')
                real_run = subprocess.run
                gates = []
                def gate(argv, **kwargs):
                    if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                        return real_run(argv, **kwargs)
                    self.assertFalse(destination.exists())
                    gates.append(argv[-1])
                    if argv[-1].startswith('test_installed_plans_engine.'):
                        self.assertEqual(kwargs['env']['CF_PLAN_ENGINE'], str(cli))
                        self.assertEqual(kwargs['timeout'], 180)
                        if fault == 'timeout':
                            raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                        evidence = {'failure': b'prospective fixture failed',
                                    'skipped': b'Ran 2 tests in 0.01s\n\nOK (skipped=1)\n',
                                    'missing': b'Ran 0 tests in 0.01s\n\nOK\n'}[fault]
                        return subprocess.CompletedProcess(argv, int(fault == 'failure'), b'', evidence)
                    return subprocess.CompletedProcess(argv, 0, b'', b'Ran 4 tests in 0.01s\n\nOK\n')
                with self.staged_gate_inputs(), \
                     patch.object(build_check, 'build_cli', return_value=cli), \
                     patch.object(build_check.subprocess, 'run', side_effect=gate):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        build_check.main(self.base / 'unused source', output=destination)
                self.assertEqual(len(gates), 7)
                self.assertTrue(gates[-1].startswith('test_installed_plans_engine.'))
                self.assertFalse(destination.exists())

    def test_installed_session_gate_must_pass_without_skips_before_retaining_output(self):
        self.assert_installed_session_gate_must_pass_without_skips_before_retaining_output(0)

    def test_installed_session_cleanup_gate_must_pass_without_skips_before_retaining_output(self):
        self.assert_installed_session_gate_must_pass_without_skips_before_retaining_output(1)

    def assert_installed_session_gate_must_pass_without_skips_before_retaining_output(self, target):
        for fault in ('failure', 'timeout', 'skipped', 'missing'):
            with self.subTest(target=target, fault=fault):
                cli, _ = self.toolchain()
                destination = self.base / (str(target) + fault + ' installed session output')
                real_run = subprocess.run
                gates, sessions = [], []
                def gate(argv, **kwargs):
                    if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                        return real_run(argv, **kwargs)
                    self.assertFalse(destination.exists())
                    gates.append(argv[-1])
                    if argv[-1].startswith('test_installed_session_engine.'):
                        self.assertEqual(kwargs['env']['CF_PLAN_ENGINE'], str(cli))
                        self.assertEqual(kwargs['timeout'], 480)
                        self.assertNotIn(argv[-1], sessions)
                        sessions.append(argv[-1])
                        if len(sessions) - 1 == target:
                            if fault == 'timeout':
                                raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                            if fault == 'skipped':
                                return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0.01s\n\nOK (skipped=1)\n')
                            if fault == 'missing':
                                return subprocess.CompletedProcess(argv, 0, b'', b'Ran 0 tests in 0.01s\n\nOK\n')
                            return subprocess.CompletedProcess(argv, 1, b'', b'installed session fixture failure')
                        return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0.01s\n\nOK\n')
                    report = (b'Ran 4 tests in 0.01s\n\nOK\n' if argv[-1].startswith('test_installed_dispatch_engine.')
                              else b'Ran 2 tests in 0.01s\n\nOK\n' if argv[-1].startswith('test_installed_plans_engine.') else b'')
                    return subprocess.CompletedProcess(argv, 0, b'', report)
                with self.staged_gate_inputs(), \
                     patch.object(build_check, 'build_cli', return_value=cli), \
                     patch.object(build_check.subprocess, 'run', side_effect=gate):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        build_check.main(self.base / 'unused source', output=destination)
                self.assertEqual(len(gates), 8 + target)
                self.assertEqual(len(sessions), target + 1)
                self.assertFalse(destination.exists())

    def test_installed_semantic_acceptance_gate_is_required_and_independently_bounded(self):
        self.assert_installed_semantic_gate_is_required_and_independently_bounded(0)

    def test_installed_semantic_rejection_gate_is_required_and_independently_bounded(self):
        self.assert_installed_semantic_gate_is_required_and_independently_bounded(1)

    def test_installed_semantic_question_gate_is_required_and_independently_bounded(self):
        self.assert_installed_semantic_gate_is_required_and_independently_bounded(2)

    def assert_installed_semantic_gate_is_required_and_independently_bounded(self, target):
        for fault in ('failure', 'timeout', 'skipped', 'missing'):
            with self.subTest(target=target, fault=fault):
                cli, _ = self.toolchain()
                destination = self.base / (str(target) + fault + ' installed semantic output')
                real_run = subprocess.run
                semantic_gates = []
                def gate(argv, **kwargs):
                    if argv[:4] != [sys.executable, '-B', '-m', 'unittest']:
                        return real_run(argv, **kwargs)
                    self.assertFalse(destination.exists())
                    if argv[-1].startswith('test_installed_semantic_engine.'):
                        self.assertEqual(kwargs['timeout'], 480)
                        self.assertNotIn(argv[-1], semantic_gates)
                        semantic_gates.append(argv[-1])
                        if len(semantic_gates) - 1 == target:
                            if fault == 'timeout':
                                raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                            report = {'failure': b'synthetic semantic failure',
                                      'skipped': b'Ran 1 test in 0.01s\n\nOK (skipped=1)\n',
                                      'missing': b'Ran 0 tests in 0.01s\n\nOK\n'}[fault]
                            return subprocess.CompletedProcess(argv, int(fault == 'failure'), b'', report)
                    report = (b'Ran 4 tests in 0.01s\n\nOK\n' if argv[-1].startswith('test_installed_dispatch_engine.')
                              else b'Ran 2 tests in 0.01s\n\nOK\n' if argv[-1].startswith('test_installed_plans_engine.')
                              else b'Ran 1 test in 0.01s\n\nOK\n')
                    return subprocess.CompletedProcess(argv, 0, b'', report)
                with self.staged_gate_inputs(), \
                     patch.object(build_check, 'build_cli', return_value=cli), \
                        patch.object(build_check.subprocess, 'run', side_effect=gate):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        build_check.main(self.base / 'unused source', output=destination)
                self.assertEqual(len(semantic_gates), target + 1)
                self.assertFalse(destination.exists())

    @unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW'),
                         'set CF_AGENT_WORKFLOW to a local agent-workflow clone with the pinned toolchain commit')
    def test_pinned_unreleased_toolchain_builds_identical_packages(self):
        summary = build_check.main(Path(os.environ['CF_AGENT_WORKFLOW']))
        self.assertEqual(summary['toolchain_commit'], build_check.TOOLCHAIN_COMMIT)
        self.assertEqual(summary['targets'], ['claude', 'codex'])
        self.assertEqual(summary['fixture_cases'], 41)
        self.assertEqual(summary['internal_assessment_fixture_cases'], 4)
        self.assertEqual(summary['internal_configuration_fixture_cases'], 4)
        self.assertEqual(summary['incoming_review_skill_fixture_cases'], 4)
        self.assertEqual(summary['native_plan_fixture_cases'], 11)
        self.assertEqual(summary['installed_dispatch_tests'], 4)
        self.assertEqual(summary['installed_dispatch_fixture_cases'], 18)
        self.assertEqual(summary['installed_prospective_tests'], 2)
        self.assertEqual(summary['installed_prospective_fixture_cases'], 38)
        self.assertEqual(summary['installed_session_tests'], 2)
        self.assertEqual(summary['installed_semantic_tests'], 3)
        self.assertEqual(summary['installed_configuration_tests'], 8)
        self.assertEqual(summary['installed_main_tests'], 2)
        self.assertEqual(summary['installed_main_report_tests'], 1)
        self.assertEqual(summary['installed_session_fixture_cases'], 3)
        self.assertEqual(summary['fixture_evidence'], 'fixture-control-flow')
        self.assertEqual(summary['fixture_project'], 'source-workflows')
        self.assertEqual([item['case'] for item in summary['fixture_policy']], list(build_check.POLICY_CASES))
        self.assertEqual(summary['fixture_helpers'], [
            {'case': 'approvers-override-helper-recovery', 'executions': 3,
             'operations': ['snapshot_request', 'approvers_collect', 'approvers_check'],
             'recovery': ['validate_checkpoint'] * 3},
            {'case': 'approvers-override-lost-response', 'executions': 3,
             'operations': ['snapshot_request', 'approvers_collect', 'approvers_check'],
             'recovery': ['reconcile', 'validate_checkpoint']},
        ])
        self.assertFalse(summary['released'])


class InventoryStatus(unittest.TestCase):
    def descriptor(self):
        return package.validate_descriptor(package.parse_descriptor(DESCRIPTOR.encode()))

    def test_lists_only_delivered_rows_and_is_not_releasable(self):
        status = package.inventory_status(self.descriptor())
        self.assertEqual(status['listed'], [{'skill': 'cf-workflows:' + name, 'parity_status': 'not_implemented'}
                                            for name in ('dk-pr-fix', 'dk-pr-review', 'dk-pr-iter',
                                                         'dk-pr-feedback-read', 'dk-pr-feedback-address',
                                                         'dk-pr-feedback-reply',
                                                         'dk-pr-publish', 'dk-pr-review-post', 'dk-plain-english',
                                                         'dk-asd-ste100', 'dk-pr-decisions', 'dk-pr-reviewers-run',
                                                         'dk-code-simplify', 'dk-pr-approvers',
                                                         'dk-pr-description', 'dk-commit-message', 'dk-issue',
                                                         'dk-commit-split', 'dk-pr-split', 'dk-repo-onboard',
                                                         'dk-config', 'dk-preferences', 'dk-ci', 'dk-ci-approve',
                                                         'dk-ci-flakes', 'dk-issue-alternatives',
                                                         'dk-pr-alternatives', 'dk-alternatives-review',
                                                         'dk-pr-review-alternatives')])
        self.assertEqual(status['inventory_rows'], 29)
        self.assertFalse(status['releasable'])
        missing = {item['prerequisite'] for item in status['blockers']}
        self.assertEqual([item['prerequisite'] for item in status['blockers'][:1]],
                         ['engine release'])
        blockers = {item['prerequisite']: item['missing'] for item in status['blockers']}
        self.assertNotIn('plugin test secrets', blockers)
        self.assertNotIn('plugin test native policy', blockers)
        # Merged upstream capabilities are not listed as missing; only their release is.
        self.assertFalse({'agent-workflow#130', 'agent-workflow#131', 'agent-workflow#132',
                          'agent-workflow#133'} & missing)
        self.assertTrue({'engine release', 'cf-workflows', 'cf-workflows:dk-pr-fix',
                         'cf-workflows:dk-pr-review', 'cf-workflows:dk-pr-iter', 'cf-workflows:dk-pr-feedback-read',
                         'cf-workflows:dk-pr-feedback-address', 'cf-workflows:dk-pr-feedback-reply',
                         'cf-workflows:dk-plain-english', 'cf-workflows:dk-asd-ste100',
                         'live acceptance: user_supplied_skill',
                         'live acceptance: live_provider', 'live acceptance: github_publication',
                         'compatibility', 'acceptance matrix'} <= missing)

    def test_unknown_rows_and_foreign_identities_reject(self):
        for change in ({'skills': [{'name': 'dk-everything', 'path': 'skills/x/SKILL.md',
                                    'workflow': 'workflows/main.yml'}]},
                       {'version': '5.17.0'}, {'name': 'dk-workflows'}):
            with self.subTest(change):
                descriptor = {**copy.deepcopy(self.descriptor()), **change}
                with self.assertRaises(package.PackageError):
                    package.inventory_status(descriptor)

    def test_status_cannot_become_releasable_by_editing_the_descriptor(self):
        with tempfile.TemporaryDirectory() as temp:
            repository = Path(temp) / 'repo copy'
            (repository / 'baselines').mkdir(parents=True)
            sources = json.loads((ROOT / 'baselines/sources.json').read_text())
            sources['suite']['runnable'] = True
            inventory = json.loads((ROOT / 'baselines/inventory.json').read_text())
            for row in inventory['skills']:
                row['parity_status'] = 'implemented'
            (repository / 'baselines/sources.json').write_text(json.dumps(sources))
            (repository / 'baselines/inventory.json').write_text(json.dumps(inventory))
            matrix = json.loads((ROOT / 'baselines/acceptance-matrix.json').read_text())
            for row in matrix['rows']:
                row['status'].update(parity='implemented', native_execution='verified', live_acceptance='recorded')
            (repository / 'baselines/acceptance-matrix.json').write_text(json.dumps(matrix))
            status = package.inventory_status(self.descriptor(), repository)
            # Upstream toolchain and engine release blockers remain until actually consumed, and
            # matrix statuses without accepted live evidence invalidate the matrix instead of passing.
            self.assertFalse(status['releasable'])
            self.assertEqual([item['prerequisite'] for item in status['blockers']],
                             [name for name, _ in package.UPSTREAM_BLOCKERS] + ['acceptance matrix'])
            self.assertIn('native_execution must be pending', status['blockers'][-1]['missing'])


class MainGate(unittest.TestCase):
    def test_report_and_each_host_are_fail_fast_independently_bounded_and_never_skipped(self):
        from tests import test_installed_main_engine as fixture
        for target in range(3):
            for fault in ('failure', 'timeout', 'skipped', 'missing'):
                calls = []
                def run(argv, **kwargs):
                    self.assertEqual(kwargs['timeout'], 60 if not calls else 3780)
                    calls.append(argv[-1])
                    if len(calls) - 1 == target:
                        if fault == 'timeout': raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                        message = {'failure': b'failed', 'skipped': b'Ran 1 test in 0s\nOK (skipped=1)\n',
                                   'missing': b'Ran 0 tests in 0s\nOK\n'}[fault]
                        return subprocess.CompletedProcess(argv, int(fault == 'failure'), b'', message)
                    return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0s\nOK\n')
                with tempfile.TemporaryDirectory() as directory, \
                     patch.object(build_check.subprocess, 'run', side_effect=run), \
                     patch.object(fixture, 'build_controller', return_value=('/cli', Path(directory) / 'controller')) as build, \
                     self.subTest(target=target, fault=fault):
                    (Path(directory) / 'controller.json').write_bytes(b'fresh trusted build receipt')
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error): build_check.installed_main_gate({}, Path('/engine'), Path(directory), '/cli')
                    self.assertEqual(len(calls), target + 1)
                    self.assertEqual(build.call_count, int(target > 0))
                    if target < 2: self.assertFalse(any('claude_full_default' in call for call in calls))

    def test_gate_supplies_fresh_whole_receipt_pin_to_both_host_processes(self):
        from tests import test_installed_main_engine as fixture
        with tempfile.TemporaryDirectory() as directory:
            controller = Path(directory) / 'controller'
            receipt = b'{"fresh":"trusted build producer provenance"}'
            controller.with_suffix('.json').write_bytes(receipt)
            expected = hashlib.sha256(receipt).hexdigest()
            calls = []
            def run(argv, **kwargs):
                calls.append((argv[-1], kwargs['env'].copy()))
                return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0s\nOK\n')
            with patch.object(build_check.subprocess, 'run', side_effect=run), \
                 patch.object(fixture, 'build_controller', return_value=('/cli', controller)):
                result = build_check.installed_main_gate(
                    {'CF_MAIN_CONTROLLER_RECEIPT_SHA256': 'untrusted-inherited-value'}, Path('/engine'), Path(directory), '/cli')
            self.assertEqual(result['installed_main_tests'], 2)
            self.assertEqual(len(calls), 3)
            for _, environment in calls[1:]:
                self.assertEqual(environment['CF_MAIN_CONTROLLER'], str(controller))
                self.assertEqual(environment['CF_MAIN_CONTROLLER_RECEIPT_SHA256'], expected)

    def test_parallel_hosts_overlap_and_each_failure_still_refuses(self):
        from tests import test_installed_main_engine as fixture
        for target in ('codex', 'claude'):
            for fault in ('success', 'failure', 'timeout', 'skipped', 'missing'):
                together = threading.Barrier(2, timeout=3)
                completed = []
                def run(argv, **kwargs):
                    method = argv[-1]
                    if 'InstalledMainEngine.' not in method:
                        self.assertEqual(kwargs['timeout'], 60)
                        return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0s\nOK\n')
                    self.assertEqual(kwargs['timeout'], 3780)
                    together.wait()  # A serial implementation fails instead of hanging.
                    completed.append(method)
                    if target + '_full_default' in method and fault != 'success':
                        if fault == 'timeout': raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                        message = {'failure': b'failed', 'skipped': b'Ran 1 test in 0s\nOK (skipped=1)\n',
                                   'missing': b'Ran 0 tests in 0s\nOK\n'}[fault]
                        return subprocess.CompletedProcess(argv, int(fault == 'failure'), b'', message)
                    return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0s\nOK\n')
                with tempfile.TemporaryDirectory() as directory, \
                     patch.object(build_check.subprocess, 'run', side_effect=run), \
                     patch.object(fixture, 'build_controller', return_value=('/cli', Path(directory) / 'controller')), \
                     self.subTest(target=target, fault=fault):
                    (Path(directory) / 'controller.json').write_bytes(b'fresh trusted build receipt')
                    if fault == 'success':
                        summary = build_check.installed_main_gate({'CF_MAIN_HOST_JOBS': '2'}, Path('/engine'), Path(directory), '/cli')
                        self.assertEqual(summary['installed_main_host_jobs'], 2)
                        self.assertEqual(summary['installed_main_tests'], 2)
                    else:
                        error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                        with self.assertRaises(error):
                            build_check.installed_main_gate({'CF_MAIN_HOST_JOBS': '2'}, Path('/engine'), Path(directory), '/cli')
                    self.assertEqual(len(completed), 2)  # Both workers are joined, including after failure.

    def test_parallel_gate_overlaps_real_child_processes(self):
        # Exercise OS process startup and the gate's waits without building an
        # engine. Both children must be alive before either can report success.
        from tests import test_installed_main_engine as fixture
        child = """import os, sys, time
from pathlib import Path
root, host = Path(sys.argv[1]), sys.argv[2]
(root / (host + '.ready')).write_text(str(os.getpid()))
deadline = time.monotonic() + 3
while len(list(root.glob('*.ready'))) != 2:
    if time.monotonic() >= deadline: raise SystemExit('peer never started')
    time.sleep(.01)
(root / (host + '.done')).write_text('complete')
print('Ran 1 test in 0s\\nOK', file=sys.stderr)
"""
        real_run = subprocess.run
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); controller = root / 'controller'
            controller.with_suffix('.json').write_bytes(b'fresh trusted build receipt')
            def run(argv, **kwargs):
                method = argv[-1]
                if 'InstalledMainEngine.' not in method:
                    return subprocess.CompletedProcess(argv, 0, b'', b'Ran 1 test in 0s\nOK\n')
                host = 'codex' if 'codex_full_default' in method else 'claude'
                return real_run([sys.executable, '-c', child, str(root), host], **kwargs)
            with patch.object(build_check.subprocess, 'run', side_effect=run), \
                 patch.object(fixture, 'build_controller', return_value=('/cli', controller)):
                result = build_check.installed_main_gate({'CF_MAIN_HOST_JOBS': '2'}, Path('/engine'), root, '/cli')
            self.assertEqual(result['installed_main_tests'], 2)
            pids = {int(path.read_text()) for path in root.glob('*.ready')}
            self.assertEqual(len(pids), 2); self.assertNotIn(os.getpid(), pids)
            self.assertEqual({path.stem for path in root.glob('*.done')}, {'codex', 'claude'})

    def test_invalid_host_jobs_refuse_before_build_or_any_process(self):
        from tests import test_installed_main_engine as fixture
        for value in ('', '0', '3', '02', 'two', None, 2):
            with patch.object(build_check.subprocess, 'run') as run, \
                 patch.object(fixture, 'build_controller') as build, \
                 self.subTest(value=value), self.assertRaisesRegex(build_check.BuildCheckError, 'CF_MAIN_HOST_JOBS'):
                try:
                    build_check.installed_main_gate({'CF_MAIN_HOST_JOBS': value}, Path('/engine'), Path('/work'), '/cli')
                finally:
                    run.assert_not_called(); build.assert_not_called()
        with patch.dict(os.environ, {'CF_MAIN_HOST_JOBS': '3'}), patch.object(build_check, 'build_cli') as build:
            with self.assertRaisesRegex(build_check.BuildCheckError, 'CF_MAIN_HOST_JOBS'):
                build_check.main(Path('/engine'))
            build.assert_not_called()

    def test_package_entry_forwards_parallel_jobs_to_the_full_gate(self):
        def existing_gates(argv, **kwargs):
            count = 4 if argv[-1].startswith('test_installed_dispatch_engine.') else 2 if argv[-1].startswith('test_installed_plans_engine.') else 1
            report = ('Ran ' + str(count) + ' test' + ('s' if count > 1 else '') + ' in 0s\nOK\n').encode()
            return subprocess.CompletedProcess(argv, 0, b'', report)
        with patch.dict(os.environ, {'CF_MAIN_HOST_JOBS': '2'}), \
             patch.object(build_check, 'build_cli', return_value='/cli'), \
             patch.object(build_check, 'verify', return_value={}), \
             patch.object(build_check.subprocess, 'run', side_effect=existing_gates), \
             patch.object(build_check, 'installed_main_gate', return_value={'installed_main_host_jobs': 2}) as gate:
            summary = build_check.main(Path('/engine'))
        self.assertEqual(gate.call_args.args[0]['CF_MAIN_HOST_JOBS'], '2')
        self.assertEqual(summary['installed_main_host_jobs'], 2)

    def test_gate_and_controller_failure_prevent_output_retention(self):
        from tests import test_installed_main_engine as fixture
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'output'
            def existing_gates(argv, **kwargs):
                self.assertFalse(destination.exists())
                count = 4 if argv[-1].startswith('test_installed_dispatch_engine.') else 2 if argv[-1].startswith('test_installed_plans_engine.') else 1
                return subprocess.CompletedProcess(argv, 0, b'', ('Ran ' + str(count) + ' test' + ('s' if count > 1 else '') + ' in 0s\nOK\n').encode())
            with patch.object(build_check, 'build_cli', return_value='/cli'), \
                 patch.object(build_check, 'verify', return_value={}), \
                 patch.object(build_check.subprocess, 'run', side_effect=existing_gates), \
                 patch.object(fixture, 'build_controller', side_effect=ValueError('controller build refusal')), \
                 patch.object(build_check.shutil, 'copytree') as retain:
                with self.assertRaisesRegex(ValueError, 'controller build refusal'):
                    build_check.main(Path('/engine'), output=destination)
                retain.assert_not_called(); self.assertFalse(destination.exists())


if __name__ == '__main__':
    unittest.main()
