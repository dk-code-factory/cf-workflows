"""Installed dk-pr-fix: closure, provenance, preflight and a relocated read-only run.

Disposable repositories, a fail-closed fake engine transport and a fail-closed
fake GitHub transport. No provider, engine or network is used; these results do
not certify any engine, provider or host.
"""
import ast
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from cf_workflows import acceptance, admission, dk_pr_fix, dk_pr_review, configuration_binding, validator_binding, writes  # noqa: E402
from test_acceptance import Interrupted, Store  # noqa: E402
from test_semantic import Engine, verdict  # noqa: E402

sys.dont_write_bytecode = True  # Importing the helpers must not add caches to the installed closure.

INSTALL = dk_pr_fix.INSTALL
HELPERS = INSTALL / 'workflows' / 'helpers'
DRIVER = ROOT / 'tests' / 'fixtures' / 'dk_pr_fix_driver.py'
PROVENANCE = json.loads((ROOT / 'baselines' / 'dk-pr-fix-closure.json').read_text())
PR = 'https://github.com/Owner/Repo/pull/7'
CAPABILITIES = {'engine': {'version': 'fixture-engine', 'capabilities': ['durable_input']},
                'providers': {'fixture-provider': ['admitted_roles', 'native_session']}}
GIT_ENV = {'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_TEMPLATE_DIR': ''}


class FakeTransport:
    """Records every operation; anything not configured fails without a live fallback."""

    def __init__(self, capabilities=CAPABILITIES):
        self.configured = {'capabilities': lambda: copy.deepcopy(capabilities)}
        self.calls = Counter()

    def __getattr__(self, name):
        def operation(*args, **kwargs):
            self.calls[name] += 1
            if name not in self.configured:
                raise AssertionError('unconfigured fixture operation: ' + name)
            return self.configured[name](*args, **kwargs)
        return operation


def git(root, *args):
    return subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, *args], cwd=root, check=True,
                          capture_output=True, env={**os.environ, **GIT_ENV}).stdout.decode().strip()


def clean_install(destination):
    """A copy of the source installation without any developer bytecode caches."""
    shutil.copytree(INSTALL, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    return destination


def workflow_files():
    return {path.name: path.read_text() for path in sorted((INSTALL / 'workflows').glob('*.yml'))}


class InstalledClosure(unittest.TestCase):
    def test_installation_matches_its_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            install = clean_install(Path(temp) / 'install')
            dk_pr_fix.verify_installation(install)
            manifest = json.loads((install / dk_pr_fix.CLOSURE).read_text())
            self.assertEqual(manifest['files'], dk_pr_fix.closure_digests(install))

    def test_bytecode_caches_are_never_part_of_a_verified_installation(self):
        with tempfile.TemporaryDirectory() as temp:
            install = clean_install(Path(temp) / 'install')
            prfix = install / 'workflows' / 'helpers' / 'prfix'
            for planted in (prfix / '__pycache__' / 'ci.cpython-312.pyc', prfix / 'ci.pyc'):
                with self.subTest(planted=planted.name):
                    planted.parent.mkdir(exist_ok=True)
                    planted.write_bytes(b'planted bytecode')
                    with self.assertRaisesRegex(dk_pr_fix.InstallationError, 'bytecode'):
                        dk_pr_fix.verify_installation(install)
                    planted.unlink()
            (prfix / '__pycache__').rmdir()
            (prfix / '__pycache__').mkdir()
            with self.assertRaisesRegex(dk_pr_fix.InstallationError, 'bytecode'):
                dk_pr_fix.verify_installation(install)

    def test_reusable_references_resolve_inside_the_installation(self):
        files = workflow_files()
        # Every descriptor skill row names an entry: main.yml (dk-pr-fix), review.yml and
        # iter.yml (docs/review.md), feedback-*.yml (docs/feedback-skills.md), publish.yml and
        # review-post.yml (docs/publication-skills.md), plain-english.yml and
        # asd-ste100.yml (docs/prose.md), decisions.yml (docs/decisions.md), reviewers-run.yml,
        # code-simplify.yml and approvers.yml (docs/reviewer-skills.md), and description.yml,
        # commit-message.yml and issue.yml (docs/drafting.md), commit-split.yml and pr-split.yml
        # (docs/splitting.md), onboard.yml, config.yml and preferences.yml
        # (docs/configuration-skills.md), ci.yml, ci-approve.yml and flakes.yml (docs/ci-skills.md),
        # and the four alternatives presets (docs/alternatives.md).
        entries = re.findall(r'^    workflow: workflows/(\S+)$', (INSTALL / 'plugin.yaml').read_text(), re.M)
        self.assertEqual(entries, ['main.yml', 'review.yml', 'iter.yml', 'feedback-read.yml', 'feedback-address.yml',
                                   'feedback-reply.yml', 'publish.yml', 'review-post.yml',
                                   'plain-english.yml', 'asd-ste100.yml', 'decisions.yml', 'reviewers-run.yml',
                                   'code-simplify.yml', 'approvers.yml', 'description.yml',
                                   'commit-message.yml', 'issue.yml', 'commit-split.yml', 'pr-split.yml',
                                   'onboard.yml', 'config.yml', 'preferences.yml', 'ci.yml', 'ci-approve.yml',
                                   'flakes.yml',
                                   'issue-alternatives.yml', 'pr-alternatives.yml', 'alternatives-review.yml',
                                   'pr-review-alternatives.yml'])
        # Host procedures dispatch assessment, configuration and the fixed issue-only
        # original root directly, outside public presets.
        from cf_workflows import installed_issue_alternatives
        reachable, pending = set(), [*entries, 'iter-identity.yml', *(path.split('/', 1)[1] for path in (validator_binding.ASSESSMENT,
            validator_binding.VALIDATION, validator_binding.CLARIFICATION,
            *configuration_binding.SESSION_WORKFLOWS.values(), installed_issue_alternatives.WORKFLOW))]
        while pending:
            name = pending.pop()
            if name in reachable:
                continue
            reachable.add(name)
            body = files[name]
            self.assertNotRegex(body, r'uses:\s*examples/')
            for target in re.findall(r'^\s*uses:\s*(\S+)\s*$', body, re.M):
                if target in ('agent/run', 'input/wait'):
                    continue
                self.assertRegex(target, r'^workflows/[a-z-]+\.yml$')
                self.assertTrue((INSTALL / target).is_file(), target)
                pending.append(target.split('/', 1)[1])
            for item in re.findall(r'^\s*- (helpers/|agents/)\s*$', body, re.M):
                self.assertTrue((INSTALL / 'workflows' / item).is_dir(), item)
        self.assertEqual(reachable, set(files), 'every installed workflow is reachable from an entry')
        native = files['native.yml']
        for role in admission.ADMITTED_ROLES:
            self.assertIn(f'{role}: agents/{role}.yaml', native)
        self.assertNotIn('.toml', ''.join(files.values()))

    def test_roles_are_canonical_yaml_for_admission_and_helpers(self):
        sys.path.insert(0, str(HELPERS))
        try:
            from prfix.prepare import agent_definition
        finally:
            sys.path.remove(str(HELPERS))
        catalog = dk_pr_fix.role_catalog()
        self.assertEqual(set(catalog), set(admission.ADMITTED_ROLES))
        for role, record in catalog.items():
            data = (INSTALL / record['path']).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), record['sha256'])
            admission.role_definition(data, role)
            self.assertTrue(agent_definition(data)['instructions'].strip())
        for invalid in (b'name = "toml"\n', b'name: "a"\ndescription: "b"\n', b'name: plain\n',
                        b'name: "a"\ndescription: "b"\ninstructions: "c"\nname: "d"\n',
                        b'name: "a"\ndescription: "b"\ninstructions: "c"\nhooks: "x"\n',
                        b'name: "a"\ndescription: "b"\ninstructions: "\\u0063"\n',
                        b'name: "a"\r\ndescription: "b"\r\ninstructions: "c"\r\n'):
            with self.subTest(invalid=invalid):
                with self.assertRaises(admission.AdmissionError):
                    admission.role_definition(invalid, 'role')
                with self.assertRaises(ValueError):
                    agent_definition(invalid)

    def test_provenance_covers_the_extracted_closure(self):
        self.assertEqual(PROVENANCE['commit'], json.loads((ROOT / 'baselines/sources.json').read_text())
                         ['sources'][1]['commit'])
        local = {entry['path']: entry for entry in PROVENANCE['files']}
        installed = {'cf_workflows/workflows/dk-pr-fix/' + path for path in dk_pr_fix.closure_digests()}
        ported = {'tests/dk_pr_fix/' + path.name for path in (ROOT / 'tests/dk_pr_fix').glob('*.py')
                  if path.name != '__init__.py'}
        authored = {entry['path'] for entry in PROVENANCE['authored']}
        self.assertFalse(authored & set(local))
        self.assertEqual(set(local) | authored, installed | ported)
        for path, entry in local.items():
            digest = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            self.assertEqual(entry['change'] == 'verbatim', digest == entry['upstream_sha256'], path)
            self.assertEqual(entry['change'] == 'converted', path.endswith('.yaml'), path)
        self.assertEqual((INSTALL / 'LICENSE').read_bytes(), (ROOT / PROVENANCE['license']).read_bytes())

    def _check_helper_source(self, path, source):
        # A bounded source regression guard, not a proof about arbitrary Python.
        banned = {'codex', 'claude', 'agent-workflow', 'docker', 'podman', 'npx', 'node'}
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                self.assertNotIn(node.value, banned, path)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name for alias in node.names] + [getattr(node, 'module', None) or '']
                forbidden = {'threading', 'multiprocessing', 'asyncio', 'socket'}
                # This private read-only engine capability has no application wiring.
                # Keep every other helper under the original socket prohibition.
                if path == HELPERS / 'prfix/runtime_controls.py':
                    forbidden.remove('socket')
                    if 'socket' in names:
                        self.assertIsInstance(node, ast.Import, path)
                        self.assertTrue(all(alias.name != 'socket' or alias.asname is None
                                            for alias in node.names), path)
                self.assertFalse(forbidden & set(names), path)
        if path == HELPERS / 'prfix/runtime_controls.py':
            parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
            socket_calls, connect_calls = [], []
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id == 'socket':
                    self.assertIsInstance(parents[node], ast.Attribute, path)
                    self.assertIs(parents[node].value, node, path)
                    self.assertIsInstance(node.ctx, ast.Load, path)
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, {'AF_INET', 'AF_INET6', 'SOCK_DGRAM', 'bind',
                        'listen', 'accept', 'accept4', 'connect_ex', 'create_connection',
                        'getaddrinfo', 'gethostbyname', 'socketpair', 'fromfd', '__call__'}, path)
                    if isinstance(node.value, ast.Name) and node.value.id == 'socket':
                        self.assertIn(node.attr, {'socket', 'AF_UNIX', 'SOCK_STREAM'}, path)
                        self.assertIsInstance(node.ctx, ast.Load, path)
                        parent = parents[node]
                        self.assertIsInstance(parent, ast.Call, path)
                        if node.attr == 'socket':
                            # No constructor aliases or nested attribute dispatch.
                            self.assertIs(parent.func, node, path)
                        else:
                            # Constants occur only as the original constructor args.
                            self.assertIn(node, parent.args, path)
                            self.assertEqual(ast.dump(parent, include_attributes=False),
                                ast.dump(ast.parse('socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)',
                                                   mode='eval').body), path)
                    if node.attr == 'connect':
                        parent = parents[node]
                        self.assertIsInstance(parent, ast.Call, path)
                        self.assertIs(parent.func, node, path)
                        self.assertEqual(ast.dump(parent, include_attributes=False),
                            ast.dump(ast.parse("sock.connect(descriptor['socket'])", mode='eval').body), path)
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name):
                        self.assertNotIn(node.func.id, {'getattr', 'setattr', '__import__',
                                                      'eval', 'exec', 'globals', 'locals'}, path)
                    if (isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                            and node.func.value.id == 'socket' and node.func.attr == 'socket'):
                        socket_calls.append(node)
                    if isinstance(node.func, ast.Attribute) and node.func.attr == 'connect':
                        connect_calls.append(node)
            self.assertEqual(len(socket_calls), 1, path)
            self.assertEqual(ast.dump(socket_calls[0], include_attributes=False),
                             ast.dump(ast.parse('socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)', mode='eval').body), path)
            self.assertEqual(len(connect_calls), 1, path)
            self.assertEqual(ast.dump(connect_calls[0], include_attributes=False),
                             ast.dump(ast.parse("sock.connect(descriptor['socket'])", mode='eval').body), path)

    def test_helpers_launch_no_provider_or_controller(self):
        for path in sorted(HELPERS.rglob('*.py')):
            self._check_helper_source(path, path.read_text())
        for name, body in workflow_files().items():
            # Only engine-owned agent/run steps start sessions; every helper step runs one action
            # operation, apart from the bounded polling delays. CI polls at the helper's validated
            # configured interval (prfix/ci.py observe), never at a plan-supplied string.
            for argv in re.findall(r'argv:\s*\n((?:\s*- .*\n)+)', body):
                argv = [line.strip()[2:] for line in argv.strip().splitlines()]
                self.assertTrue(argv[:3] == ['python3', '-B', '/actions/helpers/action.py'] and len(argv) == 4
                                or argv == ['sleep', "'10'"]
                                or name == 'ci-poll.yml'
                                and argv == ['sleep', '${{ steps.ci.outputs.poll_interval }}'], name)
            for argv in re.findall(r'argv: \[(.*)\]', body):
                self.assertTrue(argv.startswith('python3, -B, /actions/helpers/action.py'), name)
            # Every helper step sees the mounted state namespace.
            self.assertEqual(body.count('CF_WORKFLOWS_STATE: /cf-workflows-state'), body.count('/actions/helpers/action.py'), name)


    def test_private_socket_guard_rejects_alias_and_dynamic_dispatch_mutations(self):
        path = HELPERS / 'prfix/runtime_controls.py'
        source = path.read_text()
        self._check_helper_source(path, source)
        variants = {
            'constructor alias': '\nconstructor = socket.socket\nconstructor(2, 1)\n',
            'constructor and connect __call__': '\nextra = socket.socket.__call__(2, 1)\nextra.connect.__call__(("127.0.0.1", 9))\n',
            'connect alias': '\nconnector = extra.connect\nconnector(("127.0.0.1", 9))\n',
            'constant alias': '\nfamily = socket.AF_UNIX\n',
            'module alias': '\ntransport = socket\n',
            'import alias': '\nimport socket as transport\n',
            'direct INET': '\nextra = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n',
            'numeric family': '\nextra = socket.socket(2, 1)\n',
            'listener': '\nsock.listen()\n',
            'bind': '\nsock.bind("/tmp/forbidden")\n',
            'accept': '\nsock.accept()\n',
            'dynamic getattr': '\ngetattr(socket, "socket")(2, 1)\n',
            'nested constant': '\nfamily = socket.AF_UNIX.real\n',
        }
        for label, addition in variants.items():
            with self.subTest(mutation=label), self.assertRaises(AssertionError):
                # Source variants are parsed only; no socket code is executed.
                self._check_helper_source(path, source + addition)
        # The exception stays private to the exact helper and preserves old bans.
        for name in ('threading', 'multiprocessing', 'asyncio'):
            with self.subTest(imported=name), self.assertRaises(AssertionError):
                self._check_helper_source(path, source + '\nimport ' + name + '\n')
        with self.assertRaises(AssertionError):
            self._check_helper_source(HELPERS / 'prfix/other.py', 'import socket\n')



class PersistentState(unittest.TestCase):
    """Installed declarations and host staging use Agent Workflow's resource namespace."""

    def test_every_helper_container_declares_the_same_resource(self):
        import yaml
        declared = set()
        for name, body in workflow_files().items():
            workflow = yaml.safe_load(body)
            steps = [step for job in workflow['jobs'].values() for step in job.get('steps', [])]
            steps += [definition['step'] for definition in workflow.get('step-definitions', {}).values()]
            helpers = [step for step in steps if '/actions/helpers/action.py' in step.get('argv', [])]
            if helpers:
                declared.add(name)
                self.assertEqual(workflow['persistent-state'],
                                 {'ledger': {'mount-target': dk_pr_fix.STATE_MOUNT}}, name)
                for step in helpers:
                    self.assertEqual(step['env']['CF_WORKFLOWS_STATE'], dk_pr_fix.STATE_MOUNT, name)
            else:
                self.assertNotIn('persistent-state', workflow, name)
        self.assertEqual(declared, {'helper.yml', 'native.yml', 'ci-poll.yml', 'cycle.yml', 'publication.yml', 'issue-alternatives-repository.yml', 'iter-identity.yml'})

    def test_namespace_matches_engine_workspace_package_and_resource_contract(self):
        with tempfile.TemporaryDirectory(prefix='persistent state ') as temp:
            root = Path(temp)
            workspace = root / 'target checkout'
            other = root / 'second checkout'
            workspace.mkdir()
            other.mkdir()
            home = root / 'state home'
            expected = (home / 'agent-workflow' / 'plugin-state' / 'repositories'
                        / hashlib.sha256(str(workspace.resolve()).encode()).hexdigest() / 'cf-workflows' / 'ledger')
            self.assertEqual(dk_pr_fix.state_namespace(home, workspace), expected)
            self.assertEqual(dk_pr_fix.state_namespace(home / '..' / home.name, workspace), expected)
            self.assertNotEqual(dk_pr_fix.state_namespace(home, other), expected)
            alias = root / 'checkout alias'
            alias.symlink_to(workspace, target_is_directory=True)
            self.assertEqual(dk_pr_fix.state_namespace(home, alias), expected)
            self.assertFalse(home.exists(), 'derivation must not initialize application state')
            with self.assertRaisesRegex(ValueError, 'absolute'):
                dk_pr_fix.state_namespace('relative', workspace)
            with patch.dict(os.environ, {'XDG_STATE_HOME': 'relative'}):
                with self.assertRaisesRegex(ValueError, 'absolute'):
                    dk_pr_fix.state_namespace(dk_pr_fix.state_home(), workspace)
            home.symlink_to(other, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'real directories'):
                dk_pr_fix.state_namespace(home, workspace)
            self.assertEqual(list(other.iterdir()), [])

    def test_blocker_is_named_in_package_prerequisites_and_matrix(self):
        from cf_workflows import package
        blockers = dict(package.UPSTREAM_BLOCKERS)
        self.assertNotIn('helper state mount', blockers)
        self.assertIn('#149-#152', blockers['engine release'])
        matrix = json.loads((ROOT / 'baselines' / 'acceptance-matrix.json').read_text())
        row = next(row for row in matrix['rows'] if row['skill'] == 'dk-pr-fix')
        self.assertEqual(row['status']['native_execution'], 'pending')
        self.assertNotIn('Agent Workflow #149', row['remaining'])
        for number in (191, 193):
            self.assertIn(f'Agent Workflow #{number}', row['remaining'])
        qualification = (ROOT / 'docs' / 'qualification.md').read_text()
        self.assertIn('Delivered source capabilities', qualification)
        self.assertIn('[#149](https://github.com/dk-code-factory/agent-workflow/issues/149)', qualification)
        self.assertIn('#149', (ROOT / 'docs' / 'dk-pr-fix.md').read_text())

    @unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW'),
                         'set CF_AGENT_WORKFLOW to a clone containing the pinned toolchain commit')
    def test_pinned_engine_source_supports_declared_persistent_state(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('check_package_build', ROOT / 'scripts/check_package_build.py')
        build_check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_check)

        def show(path):
            return subprocess.run(['git', '-C', os.environ['CF_AGENT_WORKFLOW'], 'show',
                                   f'{build_check.TOOLCHAIN_COMMIT}:{path}'],
                                  check=True, capture_output=True).stdout.decode()
        state = show('pkg/workflows/persistent_state.go')
        self.assertIn('filepath.EvalSymlinks(workspace)', state)
        self.assertIn('sha256.Sum256([]byte(workspace))', state)
        self.assertIn('"agent-workflow", "plugin-state", "repositories", hex.EncodeToString(hash[:])', state)
        self.assertIn('filepath.Join(root, binding.Package, binding.Name)', state)
        self.assertIn('Source: source, Target: binding.Target', state)
        self.assertIn('persistent-state requires an admitted package', state)
        launch = show('pkg/runtimeexec/api_container.go')
        self.assertIn('for _, m := range o.PersistentState', launch)
        self.assertIn('runtimeexec.PersistentStateMount{Source: source, Target: binding.Target}', state)

class PreflightFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='cfw dk pr fix ')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / 'target repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q')
        (self.repo / 'AGENTS.md').write_text('Run tests.\n')
        git(self.repo, 'config', 'user.email', 'fixture@example.invalid')
        git(self.repo, 'config', 'user.name', 'Fixture')
        git(self.repo, 'config', 'commit.gpgsign', 'false')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'Guidance')
        self.home = self.base / 'state home'
        self.clean = clean_install(self.base / 'clean install')
        self.request = {'pr': PR, 'instructions': '  Fix the flaky test exactly as discussed.\n'}
        self.deployment = {'controller': {'run-timeout': '2h'},
                           'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'codex': {'provider': 'fixture-provider', 'sandbox': 'workspace-write'}}}

    def preflight(self, install=None, transport=None, **changes):
        install = install or self.clean
        self.transport = transport or FakeTransport()
        arguments = {'request': self.request, 'configuration': None, 'invocation': None,
                     'deployment': self.deployment, 'repository': self.repo, 'home': self.home}
        arguments.update(changes)
        result = dk_pr_fix.preflight(transport=self.transport, install=install, **copy.deepcopy(arguments))
        self.assertLessEqual(set(self.transport.calls), {'capabilities'})
        self.assertFalse(self.home.exists(), 'preflight writes nothing')
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--ignored'), '')
        return result


class Preflight(PreflightFixture):
    def test_default_plan_maps_admitted_options_to_declared_inputs(self):
        result = self.preflight()
        self.assertEqual((result['preflight'], result['structural'], result['semantic']), ('admitted', 'accepted', None))
        self.assertEqual(self.transport.calls['capabilities'], 1)
        inputs = result['inputs']
        self.assertEqual(set(inputs), {'request', 'tasks', 'finalizers', 'reviewers', 'adapters', 'limits',
                                       'permissions', 'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns'})
        self.assertEqual(inputs['tasks'], admission.DEFAULTS['tasks'])
        self.assertEqual(inputs['limits'], {'review_cycles': 5, 'retries_per_task': 1,
                                            'ci_repairs_per_cycle': 5, 'ci_reruns_per_head': 3,
                                            'max_parallel_reviewers': 0})
        self.assertEqual(inputs['ci'], {'timeout_seconds': 1800})
        self.assertFalse(any(inputs['permissions'].values()))
        # The simplification reviewer belongs to incoming review's preset, not the fix plan.
        self.assertEqual(set(inputs['adapters']), set(admission.BASELINE_ADAPTERS) - {admission.SIMPLIFIER})
        for name, adapter in inputs['adapters'].items():
            self.assertEqual(adapter['assignment'], admission.BASELINE_ADAPTERS[name]['assignment'])
        state = result['state']
        self.assertEqual(state['request_document']['instructions'], self.request['instructions'])
        self.assertEqual(state['request_document']['pr'], 'https://github.com/owner/repo/pull/7')
        self.assertEqual(inputs['request'], state['request'])
        self.assertEqual(Path(state['namespace']), dk_pr_fix.state_namespace(self.home, self.repo))
        self.assertEqual(result['installation']['closure_digest'], dk_pr_fix.verify_installation(self.clean))

    def test_supplied_skills_reject_at_preflight(self):
        skills = self.base / 'skills'
        (skills / 'lint').mkdir(parents=True)
        body = b'---\nname: lint\ndescription: Lint the change.\n---\nLint.\n'
        (skills / 'lint' / 'SKILL.md').write_bytes(body)
        files = {'SKILL.md': hashlib.sha256(body).hexdigest()}
        skill = {'id': 'lint-skill', 'name': 'lint', 'root': 'skills', 'path': 'lint',
                 'sha256': admission.skill_digest(files),
                 'files': [{'path': 'SKILL.md', 'sha256': files['SKILL.md']}]}
        # Supplied skills run only on an Agent Workflow #139 provider profile.
        skilled = {**self.deployment, 'agents': {'task': {'provider': 'claude-sdk', 'execution': {'mode': 'local'}}}}
        offered = copy.deepcopy(CAPABILITIES)
        offered['providers']['claude-sdk'] = ['admitted_roles', 'native_session', admission.CLAUDE_SKILL_PROFILE]
        # Rejected structurally, before any gate read or validator session (asserted by preflight()).
        with patch.object(admission, 'SUPPLIED_SKILL_EXECUTION', False):
            result = self.preflight(invocation={'options': {'tasks': [{'task': 'review', 'skill': 'lint-skill'}],
                                                        'finalizers': []}, 'skills': [skill]},
                                transport=FakeTransport(offered), roots={'skills': skills}, deployment=skilled)
        self.assertEqual((result['preflight'], result['structural'], result['semantic']),
                         ('rejected', 'accepted', 'blocked'))
        self.assertEqual(result['error']['path'], 'custom.skills')
        self.assertNotIn('inputs', result)
        self.assertNotIn('state', result)

    def test_publication_needs_enabled_permission_and_explicit_authorization(self):
        grant = {'request_id': 'r1', 'instruction': 'Push the fix and answer the review.', 'source': 'chat:1'}
        # An enabled permission alone grants nothing.
        result = self.preflight(invocation={'permissions': {'push': True}})
        self.assertEqual(result['preflight'], 'admitted')
        self.assertFalse(any(result['inputs']['permissions'].values()))
        self.assertEqual(result['state']['request_document']['authorizations'], {})
        # An authorization without the accepted permission rejects instead of silently dropping it.
        result = self.preflight(request={**self.request, 'authorizations': {'push': grant}})
        self.assertEqual((result['preflight'], result['structural']), ('rejected', 'accepted'))
        self.assertEqual(result['error']['path'], 'request.authorizations.push')
        self.assertNotIn('state', result)
        # Both together enable exactly the mapped inputs and stage exactly those grants.
        result = self.preflight(request={**self.request, 'authorizations': {'push': grant, 'reply': grant}},
                                invocation={'permissions': {'push': True, 'reply': True, 'edit_pr': True}})
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual({key for key, value in result['inputs']['permissions'].items() if value},
                         {'push_commits', 'reply_to_feedback'})
        self.assertEqual(set(result['inputs']['permissions']), set(dk_pr_fix.PERMISSION_INPUTS))
        self.assertEqual(result['state']['request_document']['authorizations'], {'push': grant, 'reply': grant})
        self.assertEqual(self.transport.calls['capabilities'], 1)

    def test_unavailable_publication_actions_reject(self):
        grant = {'request_id': 'r1', 'instruction': 'Do it.', 'source': 'chat:1'}
        offered = copy.deepcopy(CAPABILITIES)
        offered['providers']['fixture-provider'].append('merge_guard')
        for action, owner in (('approve_pr', 'incoming review'), ('create_issue', '#32'),
                              ('edit_issue', '#32'), ('approve_fork_ci', 'incoming review')):
            with self.subTest(action=action):
                result = self.preflight(request={**self.request, 'authorizations': {action: grant}},
                                        invocation={'permissions': {action: True}}, transport=FakeTransport(offered))
                self.assertEqual(result['preflight'], 'rejected')
                self.assertEqual(result['error']['path'], 'request.authorizations.' + action)
                self.assertIn(owner, result['error']['message'])
                self.assertNotIn('state', result)

    def test_merge_maps_only_with_its_own_grant_and_the_engine_merge_guard(self):
        grant = {'request_id': 'r1', 'instruction': 'Merge when ready.', 'source': 'chat:1'}
        request = {**self.request, 'authorizations': {'merge': grant}}
        # Without the engine's merge guard, admission rejects after one capability query.
        transport = FakeTransport(CAPABILITIES)
        result = self.preflight(request=request, invocation={'permissions': {'merge': True}}, transport=transport)
        self.assertEqual(result['preflight'], 'rejected')
        self.assertIn('merge_guard', result['error']['message'])
        self.assertNotIn('state', result)
        self.assertEqual(transport.calls['capabilities'], 1)
        offered = copy.deepcopy(CAPABILITIES)
        offered['providers']['fixture-provider'].append('merge_guard')
        # Another action's grant never enables merge.
        other = {**self.request, 'authorizations': {'push': grant}}
        result = self.preflight(request=other, invocation={'permissions': {'push': True, 'merge': True}},
                                transport=FakeTransport(offered))
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertFalse(result['inputs']['permissions']['merge'])
        transport = FakeTransport(offered)
        result = self.preflight(request=request, invocation={'permissions': {'merge': True}}, transport=transport)
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual({key for key, value in result['inputs']['permissions'].items() if value}, {'merge'})
        self.assertEqual(result['state']['request_document']['authorizations'], {'merge': grant})
        self.assertEqual(transport.calls['capabilities'], 1)

    def test_installed_permission_inputs_match_the_publication_helpers(self):
        body = (INSTALL / 'workflows' / 'main.yml').read_text()
        block = body.split('      permissions:\n', 1)[1].split('      ci:\n', 1)[0]
        declared = re.findall(r'^          ([a-z_]+): false$', block, re.M)
        self.assertEqual(declared, list(dk_pr_fix.PERMISSION_INPUTS))
        sys.path.insert(0, str(HELPERS))
        try:
            from prfix.publication import PERMISSION_INPUTS
        finally:
            sys.path.remove(str(HELPERS))
        self.assertEqual(sorted(declared), PERMISSION_INPUTS)
        self.assertLessEqual(set(dk_pr_fix.PUBLICATION_ACTIONS), set(admission.ACTIONS))
        self.assertEqual(set(dk_pr_fix.PUBLICATION_ACTIONS), set(admission.ACTIONS))
        self.assertLessEqual(set(dk_pr_fix.OWNED_ACTIONS), set(dk_pr_fix.PUBLICATION_ACTIONS))

    def test_tampered_or_overlapping_installation_rejects_before_the_engine(self):
        copy_root = clean_install(self.base / 'install copy')
        (copy_root / 'workflows' / 'agents' / 'leaf.yaml').write_text('name: "x"\ndescription: "y"\ninstructions: "z"\n')
        result = self.preflight(install=copy_root)
        self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'installation'))
        self.assertEqual(self.transport.calls['capabilities'], 0)
        shutil.copy2(INSTALL / 'workflows' / 'agents' / 'leaf.yaml', copy_root / 'workflows' / 'agents' / 'leaf.yaml')
        (copy_root / 'workflows' / 'extra.yml').write_text('name: extra\n')
        self.assertEqual(self.preflight(install=copy_root)['error']['path'], 'installation')
        (copy_root / 'workflows' / 'extra.yml').unlink()
        (copy_root / 'workflows' / 'link.yml').symlink_to(copy_root / 'workflows' / 'main.yml')
        self.assertEqual(self.preflight(install=copy_root)['error']['path'], 'installation')
        (copy_root / 'workflows' / 'link.yml').unlink()
        for repository in (copy_root, copy_root / 'workflows'):
            with self.subTest(repository=repository):
                result = self.preflight(install=copy_root, repository=repository)
                self.assertEqual(result['error']['path'], 'repository')
        result = self.preflight(install=copy_root, roots={'cf-workflows': self.base})
        self.assertEqual(result['error']['path'], 'roots')
        self.assertEqual(self.transport.calls['capabilities'], 0)

    def test_engine_failure_blocks_without_staging(self):
        transport = FakeTransport()
        transport.configured['capabilities'] = lambda: (_ for _ in ()).throw(OSError('engine down'))
        result = self.preflight(transport=transport)
        self.assertEqual((result['preflight'], result['structural']), ('blocked', 'accepted'))

    def test_previous_repository_keyed_state_requires_explicit_migration(self):
        prepared = self.preflight()
        previous = Path(prepared['state']['previous_namespace'])
        previous.mkdir(parents=True)
        retained = previous / 'requests' / 'pending.json'
        retained.parent.mkdir()
        retained.write_bytes(b'original retained request')
        with self.assertRaisesRegex(ValueError, 'explicitly migrate'):
            dk_pr_fix.stage_request(prepared)
        self.assertFalse(Path(prepared['state']['namespace']).exists())
        result = dk_pr_fix.preflight(request=self.request, configuration=None, invocation=None,
                                    deployment=self.deployment, repository=self.repo, home=self.home,
                                    transport=FakeTransport(), install=self.clean)
        self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'state'))
        self.assertIn('explicitly migrate', result['error']['message'])
        self.assertEqual(retained.read_bytes(), b'original retained request')
        self.assertFalse(Path(prepared['state']['namespace']).exists())

    def test_staging_rechecks_normalized_legacy_path_for_every_installed_entry(self):
        from cf_workflows import approvers, ci_flakes
        common = {'request': self.request, 'deployment': self.deployment,
                  'repository': self.repo, 'install': self.clean}
        preflights = {
            'fix': lambda home: dk_pr_fix.preflight(configuration=None, invocation=None, home=home,
                                                   transport=FakeTransport(), **common),
            'approvers': lambda home: approvers.installed_preflight(head=git(self.repo, 'rev-parse', 'HEAD'),
                                                                   home=home, transport=FakeTransport(), **common),
            'flakes': lambda home: ci_flakes.installed_preflight(home=home, transport=FakeTransport(), **common),
        }
        for entry, preflight in preflights.items():
            with self.subTest(entry=entry):
                normalized = self.base / (entry + ' state home')
                raw = self.base / 'missing' / '..' / normalized.name
                self.assertFalse((self.base / 'missing').exists())
                prepared = preflight(raw)
                self.assertEqual(prepared['preflight'], 'admitted', prepared)
                previous = dk_pr_fix.previous_state_namespace(normalized, 'github.com/owner/repo')
                previous.mkdir(parents=True)
                retained = previous / 'pending-publication.json'
                retained.write_bytes(b'original uncertain publication')
                # A previous-version writer created state after admission. The
                # staging check must inspect the same normalized path admission
                # checked, despite the nonexistent segment before '..'.
                with self.assertRaisesRegex(ValueError, 'explicitly migrate'):
                    dk_pr_fix.stage_request(prepared)
                self.assertEqual(Path(prepared['state']['previous_namespace']), previous)
                self.assertFalse(Path(prepared['state']['namespace']).exists())
                self.assertEqual(retained.read_bytes(), b'original uncertain publication')
        with self.assertRaisesRegex(ValueError, 'absolute'):
            dk_pr_fix.previous_state_namespace('relative', 'github.com/owner/repo')

    def test_staging_refuses_a_changed_namespace_ancestor_before_writing(self):
        prepared = self.preflight()
        unrelated = self.base / 'unrelated data'
        unrelated.mkdir()
        self.home.symlink_to(unrelated, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'real directories'):
            dk_pr_fix.stage_request(prepared)
        self.assertEqual(list(unrelated.iterdir()), [])

    def test_staging_creates_a_fresh_owned_namespace_once(self):
        prepared = self.preflight()
        reference = dk_pr_fix.stage_request(prepared)
        namespace = Path(prepared['state']['namespace'])
        self.assertEqual(sorted(os.listdir(namespace)), [dk_pr_fix.STATE_MARKER, 'requests'])
        data = (namespace / reference).read_bytes()
        self.assertEqual(reference, 'requests/' + hashlib.sha256(data).hexdigest() + '.json')
        self.assertEqual(json.loads(data)['instructions'], self.request['instructions'])
        self.assertEqual(stat.S_IMODE((namespace / reference).stat().st_mode), 0o600)
        self.assertEqual(dk_pr_fix.stage_request(prepared), reference)
        (namespace / reference).write_text('{}')
        with self.assertRaisesRegex(ValueError, 'conflict'):
            dk_pr_fix.stage_request(prepared)
        shutil.rmtree(namespace)
        namespace.mkdir()
        (namespace / '.pr-fix-state').mkdir()
        with self.assertRaisesRegex(ValueError, 'nonempty'):
            dk_pr_fix.stage_request(prepared)
        self.assertEqual(os.listdir(namespace), ['.pr-fix-state'])
        # An interrupted (or concurrent) first marker write leaves only its temporary file: still adoptable.
        shutil.rmtree(namespace)
        namespace.mkdir()
        (namespace / '.staged-interrupted').write_bytes(b'{}')
        self.assertEqual(dk_pr_fix.stage_request(prepared), reference)
        self.assertTrue((namespace / dk_pr_fix.STATE_MARKER).is_file())


class SemanticPreflight(PreflightFixture):
    """Custom inputs pass one engine validator task and durable gates before anything is mapped."""

    CUSTOM = {'prompts': [{'id': 'tone', 'slot': 'additional', 'text': 'Keep the diff small.'}],
              'options': {'tasks': [{'task': 'address-feedback', 'instructions': 'Only touch tests/.'}],
                          'requirements': ['Every fix gets a regression test.'],
                          'prohibitions': ['merge', 'Never edit vendored code.'],
                          'adapters': {'check-docs': {'kind': 'inspection', 'writes': False, 'definition': 'leaf',
                                                      'assignment': 'Check that docs match the change.'}},
                          'finalizers': ['check-docs']}}

    def setUp(self):
        super().setUp()
        self.engine = Engine()

    def assess(self, *sessions, invocation=None, **changes):
        """One preflight against a fake engine: scripted validator tasks and a durable gate store."""
        self.transport = FakeTransport()
        script = list(sessions)
        self.assignments = []

        def session(task):
            self.assignments.append(task)
            if not script:
                raise AssertionError('unscripted validator session')
            return script.pop(0)(task)
        self.transport.configured.update(
            validator_session=session, open_input_gate=self.engine.open,
            input_gates=lambda request_id: copy.deepcopy([gate for gate in self.engine.gates
                                                          if gate['request_id'] == request_id]))
        arguments = {'request': self.request, 'configuration': None,
                     'invocation': self.CUSTOM if invocation is None else invocation,
                     'deployment': self.deployment, 'repository': self.repo, 'home': self.home, **changes}
        result = dk_pr_fix.preflight(transport=self.transport, install=self.clean, **copy.deepcopy(arguments))
        self.assertLessEqual(set(self.transport.calls),
                             {'capabilities', 'input_gates', 'validator_session', 'open_input_gate'})
        self.assertFalse(self.home.exists(), 'preflight writes nothing')
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--ignored'), '')
        return result

    def test_default_plan_runs_no_validator_task(self):
        result = self.assess(invocation={})
        self.assertEqual((result['preflight'], result['semantic']), ('admitted', None))
        self.assertEqual(self.transport.calls, Counter(capabilities=1))
        self.assertNotIn('prompts', result['inputs'])
        self.assertNotIn('policy', result['inputs'])

    def test_accepted_custom_inputs_reach_the_declared_inputs(self):
        structural = admission.admit(**{key: copy.deepcopy(value) for key, value in (
            ('request', self.request), ('configuration', None), ('invocation', self.CUSTOM),
            ('deployment', self.deployment))}, roles=dk_pr_fix.role_catalog(self.clean),
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.clean}, transport=FakeTransport())
        self.assertEqual(structural['preflight'], 'semantic_required')
        result = self.assess(verdict('accepted'))
        self.assertEqual((result['preflight'], result['structural'], result['semantic']),
                         ('admitted', 'accepted', 'accepted'), result.get('error'))
        self.assertEqual(self.transport.calls, Counter(capabilities=1, input_gates=1, validator_session=1))
        [task] = self.assignments
        self.assertEqual(task['input'], structural['admission_input'])
        self.assertEqual(sorted(task['subjects']), sorted(
            ['invocation.prompts[0]', 'invocation.options.tasks[0].instructions',
             'invocation.options.adapters.check-docs', 'invocation.options.requirements[0]',
             'invocation.options.prohibitions[1]']))
        inputs = result['inputs']
        self.assertEqual(inputs['prompts'], [{'id': 'tone', 'slot': 'additional', 'target': None,
                                              'text': 'Keep the diff small.'}])
        # Action prohibitions stay permissions; only free text is policy.
        self.assertEqual(inputs['policy'], {'requirements': ['Every fix gets a regression test.'],
                                            'prohibitions': ['Never edit vendored code.']})
        self.assertEqual(inputs['tasks'], self.CUSTOM['options']['tasks'])
        self.assertEqual(inputs['finalizers'], ['check-docs'])
        self.assertEqual(inputs['adapters']['check-docs']['assignment'], 'Check that docs match the change.')
        self.assertEqual(result['admission']['evidence_refs'][-1], 'native:result-' + task['claim'])
        # Acceptance grants nothing: permissions and the staged request are the structural ones.
        self.assertFalse(any(inputs['permissions'].values()))
        self.assertEqual(result['snapshot'], structural['snapshot'])

    def test_clarification_waits_then_the_answered_revision_is_assessed_again(self):
        question = [{'id': 'u1', 'paths': ['invocation.prompts[0]'], 'question': 'Small enough to skip tests?'}]
        result = self.assess(verdict('needs_clarification', uncertainties=question))
        self.assertEqual((result['preflight'], result['semantic']), ('waiting', 'needs_clarification'))
        self.assertEqual(result['gate']['status'], 'waiting')
        self.assertNotIn('inputs', result)
        self.assertNotIn('state', result)
        # Interrupted: the same proposal keeps waiting on the same gate, with no new session.
        self.assertEqual(self.assess()['preflight'], 'waiting')
        self.assertEqual(self.transport.calls, Counter(capabilities=1, input_gates=1))
        self.engine.answer('gate-1', 'answer-1', {'action': 'supplement', 'text': 'Tests still apply.'})
        result = self.assess(verdict('accepted', resolved=[{'id': 'r1', 'paths': ['invocation.prompts[0]'],
                                                            'detail': 'Answered.'}]))
        self.assertEqual((result['preflight'], result['semantic']), ('admitted', 'accepted'), result.get('error'))
        self.assertEqual(self.transport.calls, Counter(capabilities=2, input_gates=1, validator_session=1))
        self.assertEqual([item['text'] for item in result['inputs']['prompts']],
                         ['Keep the diff small.', 'Tests still apply.'])
        self.assertEqual(result['clarifications'][0]['answer_id'], 'answer-1')

    def test_rejection_or_a_blocked_validator_maps_nothing(self):
        conflict = [{'id': 'c1', 'paths': ['invocation.prompts[0]', 'invocation.options.prohibitions[1]'],
                     'detail': 'Contradiction.'}]
        for response, outcome in ((verdict('rejected', conflicts=conflict), 'rejected'),
                                  (verdict('accepted', operations=[{'kind': 'write', 'target': 'repository:x'}]),
                                   'blocked'),
                                  (verdict('accepted', operations=None, skills_loaded=['lint']), 'blocked')):
            with self.subTest(outcome=outcome):
                self.engine = Engine()
                result = self.assess(response)
                self.assertEqual(result['preflight'], outcome)
                self.assertNotIn('inputs', result)
                self.assertEqual(self.transport.calls['validator_session'], 1)

    def test_installed_workflow_limits_reject_before_any_gate_read_or_session(self):
        cases = [
            ({'request': {'repository': 'github.com/owner/repo', 'instructions': 'Fix it.'}}, 'request.pr'),
            ({'invocation': {**self.CUSTOM, 'prompts': [{'id': 'all', 'slot': 'behavior_replacement',
                                                          'text': 'Do something else.'}]}}, 'prompts'),
            ({'invocation': {**self.CUSTOM, 'options': {**self.CUSTOM['options'], 'tasks': ['draft-commit-message']}}},
             'options.tasks'),
        ]
        for changes, path in cases:
            with self.subTest(path=path):
                result = self.assess(**changes)
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path), result)
                self.assertEqual(self.transport.calls, Counter(capabilities=1))

    def test_resource_bearing_custom_inputs_reject_before_any_gate_read_or_session(self):
        # The workflow carries no configured resource, so an adapter's resources or a prompt's
        # files would reach no occurrence; they reject instead of running without them.
        guidance = self.base / 'guidance'
        (guidance / 'prompts').mkdir(parents=True)
        files = {'guide.md': b'See [notes](prompts/notes.md).\n', 'prompts/notes.md': b'Prefer small diffs.\n'}
        for rel, body in files.items():
            (guidance / rel).write_bytes(body)
        configuration = {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows', 'revision': 'rev-1',
                         'scopes': [], 'resources': [{'root': 'configuration', 'path': rel,
                                                      'sha256': hashlib.sha256(body).hexdigest(),
                                                      'purpose': 'Guidance.', 'owner': 'maintainers'}
                                                     for rel, body in files.items()],
                         'admission': {'structural': 'pending', 'semantic': None, 'request_id': None,
                                       'context_digest': None, 'resource_digest': None,
                                       'capability_digest': None, 'evidence_refs': []}}
        adapter = self.CUSTOM['options']['adapters']['check-docs']
        cases = [
            ({**self.CUSTOM, 'options': {**self.CUSTOM['options'], 'adapters': {
                'check-docs': {**adapter, 'resources': ['configuration:prompts/notes.md']}}}},
             'options.adapters.check-docs.resources'),
            ({**self.CUSTOM, 'prompts': [{**self.CUSTOM['prompts'][0], 'resources': ['configuration:prompts/notes.md']}]},
             'invocation.prompts[0].resources'),
            ({**self.CUSTOM, 'prompts': [{'id': 'tone', 'slot': 'additional', 'resource': 'configuration:guide.md'}]},
             'invocation.prompts[0].resource'),
            ({**self.CUSTOM, 'preferences': [{'id': 'small', 'text': 'Keep it small.',
                                              'resources': ['configuration:prompts/notes.md']}]},
             'invocation.preferences[0].resources'),
        ]
        for invocation, path in cases:
            with self.subTest(path=path):
                result = self.assess(invocation=invocation, configuration=configuration,
                                     roots={'configuration': guidance})
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path), result)
                self.assertNotIn('inputs', result)
                self.assertEqual(self.transport.calls, Counter(capabilities=1))

    def test_preset_entries_keep_rejecting_custom_inputs_before_any_gate_read(self):
        self.transport = FakeTransport()
        result = dk_pr_fix.preflight(request=self.request, configuration=None, invocation=copy.deepcopy(self.CUSTOM),
                                     deployment=self.deployment, repository=self.repo, home=self.home,
                                     transport=self.transport, install=self.clean, custom=False)
        self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'custom'))
        self.assertEqual(self.transport.calls, Counter(capabilities=1))


class LedgeredPreflight(SemanticPreflight):
    """Installed preflight with the suite's configuration ledger and store: reuse and write recovery."""

    INSTRUCTION = 'invocation.options.tasks[0].instructions'
    SAVED = 'configuration.scopes[0].options.tasks[0].instructions'

    def setUp(self):
        super().setUp()
        self.xdg = {'HOME': str(self.base / 'user home'), 'XDG_STATE_HOME': str(self.base / 'xdg state'),
                    'XDG_CONFIG_HOME': str(self.base / 'xdg config')}
        self.reopen()

    def reopen(self):
        """A fresh process: new connections to the same durable ledger and store."""
        store, self.ledger = writes.open_state(self.xdg)
        self.addCleanup(self.ledger.close)
        self.store = Store(store.path)

    def admit(self, *sessions, invocation=None, capabilities=CAPABILITIES, stored=False, **changes):
        self.transport = FakeTransport(capabilities)
        script = list(sessions)
        self.assignments = []

        def session(task):
            self.assignments.append(task)
            if not script:
                raise AssertionError('unscripted validator session')
            return script.pop(0)(task)
        self.transport.configured.update(
            validator_session=session, open_input_gate=self.engine.open,
            input_gates=lambda request_id: copy.deepcopy([gate for gate in self.engine.gates
                                                          if gate['request_id'] == request_id]))
        self.store.calls.clear()
        arguments = {'request': self.request, 'configuration': None,
                     'invocation': self.CUSTOM if invocation is None else invocation,
                     'deployment': self.deployment, 'repository': self.repo, 'home': self.home, **changes}
        result = dk_pr_fix.preflight(transport=self.transport, install=self.clean, ledger=self.ledger,
                                     store=self.store if stored else None, **copy.deepcopy(arguments))
        self.assertLessEqual(set(self.transport.calls),
                             {'capabilities', 'input_gates', 'validator_session', 'open_input_gate'})
        self.assertLessEqual(self.transport.calls['validator_session'], 1)
        # Only the suite's own XDG ledger and configuration store are written.
        self.assertFalse(self.home.exists(), 'preflight stages nothing')
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--ignored'), '')
        return result

    def test_ledger_and_store_live_in_the_suites_own_xdg_namespaces(self):
        paths = acceptance.locations(self.xdg)
        self.assertEqual((self.ledger.path, self.store.inner.path), (paths['ledger'], paths['configuration']))
        self.assertEqual(paths['ledger'], self.base / 'xdg state' / 'cf-workflows' / 'configuration.sqlite3')
        self.assertEqual(paths['configuration'], self.base / 'xdg config' / 'cf-workflows' / 'configuration.json')
        # A store needs the ledger, and never stands beside an explicit configuration.
        for changes in ({'ledger': None, 'store': self.store},
                        {'ledger': self.ledger, 'store': self.store, 'configuration': {}}):
            with self.subTest(changes=sorted(changes)):
                result = dk_pr_fix.preflight(**{'request': self.request, 'configuration': None, 'invocation': None,
                                                'deployment': self.deployment, 'repository': self.repo,
                                                'home': self.home, 'transport': FakeTransport(),
                                                'install': self.clean, **changes})
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'configuration'))
        self.assertEqual(self.store.calls, Counter())

    def test_unchanged_fresh_preflight_reuses_original_evidence_without_a_validator_task(self):
        first = self.admit(verdict('accepted'))
        self.assertEqual((first['preflight'], first['semantic']), ('admitted', 'accepted'), first.get('error'))
        self.assertEqual(self.transport.calls, Counter(capabilities=1, input_gates=1, validator_session=1))
        [task] = self.assignments
        original = 'native:result-' + task['claim']
        self.reopen()
        self.engine = Engine()  # No gate survives: reuse needs none.
        again = self.admit()
        self.assertEqual((again['preflight'], again['semantic']), ('admitted', 'accepted'), again.get('error'))
        self.assertEqual(self.transport.calls, Counter(capabilities=1))
        self.assertIn(original, again['admission']['evidence_refs'])
        self.assertEqual(set(again['reuse']['reused'].values()), {'result-' + task['claim']})
        self.assertEqual((again['reuse']['subjects'], again['reuse']['invalidated']), ([], {}))
        self.assertEqual(again['inputs'], first['inputs'])
        self.assertEqual(again['state']['request_document'], first['state']['request_document'])

    def test_each_changed_input_invalidates_only_its_units(self):
        self.admit(verdict('accepted'))
        [task] = self.assignments
        original = 'result-' + task['claim']
        options = self.CUSTOM['options']
        adapter = options['adapters']['check-docs']
        cases = [
            ('instruction', {**self.CUSTOM, 'options': {**options, 'tasks': [
                {'task': 'address-feedback', 'instructions': 'Only touch tests/ and docs/.'}]}},
             CAPABILITIES, {'instruction:' + self.INSTRUCTION: ['content']}),
            # The custom adapter is a finalizer of this plan, so untargeted text and policy are bound to it.
            ('adapter', {**self.CUSTOM, 'options': {**options, 'adapters': {
                'check-docs': {**adapter, 'assignment': 'Check that docs and examples match.'}}}},
             CAPABILITIES, {'adapter:check-docs': ['content'], 'policy': ['plan'],
                            'prompt:invocation:invocation:tone': ['plan']}),
            ('capabilities', None, {**CAPABILITIES, 'engine': {**CAPABILITIES['engine'], 'version': 'fixture-2'}},
             None),
        ]
        for name, invocation, capabilities, invalidated in cases:
            with self.subTest(name):
                result = self.admit(verdict('accepted'), invocation=invocation, capabilities=capabilities)
                self.assertEqual((result['preflight'], result['semantic']), ('admitted', 'accepted'),
                                 result.get('error'))
                self.assertEqual(self.transport.calls['validator_session'], 1)
                assessed = self.assignments[-1]
                if invalidated is None:  # Actual capabilities bind every unit.
                    self.assertEqual(result['reuse']['reused'], {})
                    self.assertEqual(len(result['reuse']['invalidated']), 4)
                    self.assertTrue(all('capabilities' in reasons
                                        for reasons in result['reuse']['invalidated'].values()))
                    continue
                self.assertEqual(result['reuse']['invalidated'], invalidated)
                self.assertEqual(sorted(result['reuse']['subjects']), sorted(invalidated))
                # Unchanged units are context with their original native evidence, not subjects.
                self.assertTrue(result['reuse']['reused'])
                self.assertEqual(set(result['reuse']['reused'].values()), {original})
                self.assertEqual(set(assessed['accepted'].values()), {'native:' + original})
                self.assertFalse(set(assessed['accepted']) & set(assessed['subjects']))
                self.assertIn('native:' + original, result['admission']['evidence_refs'])
        # The original proposal is still current: a fresh preflight runs nothing.
        self.reopen()
        self.assertEqual(self.admit()['semantic'], 'accepted')
        self.assertEqual(self.transport.calls, Counter(capabilities=1))

    def test_clarified_acceptance_replays_answers_then_reuses_without_any_gate(self):
        question = [{'id': 'u1', 'paths': ['invocation.prompts[0]'], 'question': 'Small enough to skip tests?'}]
        self.assertEqual(self.admit(verdict('needs_clarification', uncertainties=question))['preflight'], 'waiting')
        self.engine.answer('gate-1', 'answer-1', {'action': 'supplement', 'text': 'Tests still apply.'})
        accepted = self.admit(verdict('accepted', resolved=[{'id': 'r1', 'paths': ['invocation.prompts[0]'],
                                                             'detail': 'Answered.'}]))
        self.assertEqual(accepted['semantic'], 'accepted', accepted.get('error'))
        # The original invocation replays the answered gate (read once) into the same revision, now current.
        self.reopen()
        replayed = self.admit()
        self.assertEqual((replayed['preflight'], replayed['semantic']), ('admitted', 'accepted'))
        self.assertEqual(self.transport.calls, Counter(capabilities=2, input_gates=1))
        self.assertEqual(replayed['inputs'], accepted['inputs'])
        self.assertEqual([gate['gate_id'] for gate in self.engine.gates], ['gate-1'])

    def test_lost_gate_response_asks_the_retained_question_without_a_new_task(self):
        question = [{'id': 'u1', 'paths': ['invocation.prompts[0]'], 'question': 'Small enough to skip tests?'}]

        def lost(request):
            raise ConnectionError('gate response lost before the engine created it')
        self.engine.open, opened = lost, self.engine.open
        first = self.admit(verdict('needs_clarification', uncertainties=question))
        self.assertEqual((first['preflight'], first['error']['path']), ('blocked', 'gate'))
        self.engine.open = opened
        self.reopen()
        again = self.admit()
        self.assertEqual((again['preflight'], again['gate']['gate_id']), ('waiting', 'gate-1'))
        self.assertEqual(self.transport.calls, Counter(capabilities=1, input_gates=1, open_input_gate=1))
        self.assertEqual(self.engine.gates[0]['request']['payload']['verdict']['uncertainties'], question)

    def stored(self, instructions='Rewrite everything.'):
        saved = {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows',
                 'scopes': [{'id': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
                             'options': {'tasks': [{'task': 'address-feedback', 'instructions': instructions}]},
                             'permissions': {}, 'prompts': [], 'skills': [], 'preferences': []}],
                 'resources': [],
                 'admission': {'structural': 'pending', 'semantic': None, 'request_id': None,
                               'context_digest': None, 'resource_digest': None, 'capability_digest': None,
                               'evidence_refs': []}}
        self.store.inner.write(None, saved)
        return self.store.inner.read()['revision']

    def clarify_saved(self, fault=None):
        base = self.stored()
        question = [{'id': 'u1', 'paths': [self.SAVED, 'request.instructions'], 'question': 'Everything?'}]
        first = self.admit(verdict('needs_clarification', uncertainties=question), invocation={}, stored=True)
        self.assertEqual(first['preflight'], 'waiting', first.get('error'))
        self.assertEqual(first['recovered_writes'], [])
        self.engine.answer('gate-1', 'answer-1', {'action': 'replace', 'path': self.SAVED,
                                                  'text': 'Only the flaky test.'})
        self.store.fault = fault
        return base

    def saved_instruction(self):
        return self.store.inner.read()['scopes'][0]['options']['tasks'][0]['instructions']

    def test_answered_revision_of_the_saved_configuration_is_written_once(self):
        base = self.clarify_saved()
        result = self.admit(verdict('accepted'), invocation={}, stored=True)
        self.assertEqual((result['preflight'], result['semantic']), ('admitted', 'accepted'), result.get('error'))
        self.assertEqual(result['configuration_write']['status'], 'applied')
        self.assertEqual(self.store.calls, Counter(read=1, write=1))
        self.assertEqual(self.saved_instruction(), 'Only the flaky test.')
        self.assertEqual(result['inputs']['tasks'], [{'task': 'address-feedback',
                                                      'instructions': 'Only the flaky test.'}])
        [intent] = self.ledger.writes()
        self.assertEqual((intent['status'], intent['dispatches'], intent['base_revision']), ('applied', 1, base))
        # A fresh preflight reads the written revision and reuses its acceptance: no task, gate or write.
        self.reopen()
        self.engine = Engine()
        again = self.admit(invocation={}, stored=True)
        self.assertEqual((again['preflight'], again['semantic']), ('admitted', 'accepted'), again.get('error'))
        self.assertEqual(self.transport.calls, Counter(capabilities=1))
        self.assertEqual(self.store.calls, Counter(read=1))
        self.assertNotIn('configuration_write', again)
        self.assertEqual(again['inputs'], result['inputs'])

    def test_lost_write_response_settles_by_readback_without_a_retry(self):
        self.clarify_saved('lost-response')
        result = self.admit(verdict('accepted'), invocation={}, stored=True)
        self.assertEqual(result['configuration_write']['status'], 'applied')
        self.assertEqual(self.store.calls, Counter(read=2, write=1))
        [intent] = self.ledger.writes()
        self.assertEqual((intent['status'], intent['dispatches'], intent['receipt']['by']), ('applied', 1, 'readback'))

    def test_interrupted_write_is_reconciled_before_preflight_reads_the_configuration(self):
        for fault, writes_after in (('interrupt-after', 0), ('interrupt-before', 1)):  # Before: same intent again.
            with self.subTest(fault):
                self.setUp()
                base = self.clarify_saved(fault)
                with self.assertRaises(Interrupted):
                    self.admit(verdict('accepted'), invocation={}, stored=True)
                [intent] = self.ledger.writes()
                self.assertEqual((intent['status'], intent['dispatches']), ('pending', 1))
                self.reopen()
                self.engine = Engine()  # The answered gate is gone; nothing can be asked or answered again.
                result = self.admit(invocation={}, stored=True)
                self.assertEqual(result['recovered_writes'], [{'intent_id': intent['intent_id'], 'status': 'applied'}])
                self.assertEqual((result['preflight'], result['semantic']), ('admitted', 'accepted'),
                                 result.get('error'))
                # Readback first, then the revised configuration reuses its acceptance.
                self.assertEqual(self.transport.calls, Counter(capabilities=1))
                self.assertEqual(self.store.calls['write'], writes_after)
                self.assertNotIn('configuration_write', result)
                self.assertEqual(self.saved_instruction(), 'Only the flaky test.')
                self.assertNotEqual(self.store.inner.read()['revision'], base)
                [intent] = self.ledger.writes()
                self.assertEqual((intent['status'], intent['dispatches']), ('applied', 1 + writes_after))

    def test_a_failed_write_back_returns_the_admitted_result(self):
        self.clarify_saved()
        failure = acceptance.LedgerError('configuration write cfgw_other must be reconciled before another write')
        with patch.object(self.ledger, 'prepare', side_effect=failure):
            result = self.admit(verdict('accepted'), invocation={}, stored=True)
        self.assertEqual((result['preflight'], result['semantic']), ('admitted', 'accepted'), result.get('error'))
        self.assertEqual(result['configuration_write'], {'intent_id': None, 'status': 'deferred'})
        self.assertEqual(result['recovered_writes'], [])
        self.assertIn('inputs', result)
        self.assertEqual(self.store.calls['write'], 0)

    def test_another_writer_leaves_the_uncertain_write_blocked_and_reassesses(self):
        self.clarify_saved('interrupt-before')
        with self.assertRaises(Interrupted):
            self.admit(verdict('accepted'), invocation={}, stored=True)
        current = self.store.inner.read()
        self.store.inner.write(current['revision'], {**{k: v for k, v in current.items() if k != 'revision'},
                                                     'scopes': []})
        self.reopen()
        result = self.admit(invocation={}, stored=True)
        [intent] = self.ledger.writes()
        self.assertEqual(result['recovered_writes'], [{'intent_id': intent['intent_id'], 'status': 'blocked'}])
        self.assertEqual(intent['status'], 'blocked')
        # The other writer's configuration has no custom input: the default plan, with nothing written.
        self.assertEqual((result['preflight'], result['semantic']), ('admitted', None))
        self.assertEqual(self.store.calls, Counter(read=2))
        self.assertNotIn('configuration_write', result)

    def test_incoming_review_preflight_recovers_writes_from_the_same_store(self):
        self.clarify_saved('interrupt-after')
        with self.assertRaises(Interrupted):
            self.admit(verdict('accepted'), invocation={}, stored=True)
        [intent] = self.ledger.writes()
        self.reopen()
        transport = FakeTransport()
        result = dk_pr_review.preflight(request=self.request, configuration=None, invocation=None,
                                        deployment=self.deployment, repository=self.repo, home=self.home,
                                        transport=transport, install=self.clean, ledger=self.ledger,
                                        store=self.store)
        self.assertEqual(result['recovered_writes'], [{'intent_id': intent['intent_id'], 'status': 'applied'}])
        self.assertEqual(self.store.calls, Counter(read=2))
        self.assertEqual(self.saved_instruction(), 'Only the flaky test.')
        # Recovery precedes admission, which then rejects the saved writing task for incoming review.
        self.assertEqual((result['preflight'], result['error']['message']),
                         ('rejected', 'incoming review tasks cannot write'))
        self.assertEqual(transport.calls, Counter(capabilities=1))

    def test_unavailable_store_blocks_before_any_gate_read_or_task(self):
        self.stored()
        self.store.fault = 'read'
        result = self.admit(invocation={}, stored=True)
        self.assertEqual((result['preflight'], result['error']['path']), ('blocked', 'configuration_store'))
        self.assertEqual(self.transport.calls, Counter())
        self.assertNotIn('inputs', result)


class RelocatedReadOnlyRun(PreflightFixture):
    """Admit, stage and run preparation and a first claim from a relocated read-only install."""

    def setUp(self):
        super().setUp()
        (self.repo / 'code.py').write_text('value = 1\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'Initial')
        self.target = git(self.repo, 'rev-parse', 'HEAD')
        git(self.repo, 'switch', '-q', '-c', 'fix')
        (self.repo / 'code.py').write_text('value = 2\n')
        git(self.repo, 'commit', '-q', '-am', 'Change')
        self.head = git(self.repo, 'rev-parse', 'HEAD')
        self.install = self.base / 'installed plugins' / 'cf workflows' / 'dk-pr-fix'
        clean_install(self.install)
        for path in [self.install, *self.install.rglob('*')]:
            path.chmod(path.stat().st_mode & ~0o222)
        self.addCleanup(lambda: [path.chmod(path.stat().st_mode | 0o200)
                                 for path in [self.install, *self.install.rglob('*')]])

    def evidence(self):
        metadata = {'html_url': 'https://github.com/owner/repo/pull/7', 'number': 7, 'state': 'open',
                    'merged': False, 'draft': False, 'title': 'Fix', 'body': 'Fix a problem', 'updated_at': 'now',
                    'user': {'id': 1, 'login': 'owner'},
                    'head': {'sha': self.head, 'ref': 'fix', 'repo': {'full_name': 'owner/repo'}},
                    'base': {'sha': self.target, 'ref': 'main', 'repo': {'full_name': 'owner/repo'}}}
        return {'metadata': metadata, 'viewer': {'id': 1, 'login': 'owner'},
                'comments': [], 'reviews': [], 'inline': [], 'threads': []}

    def run_driver(self, prepared, steps):
        spec = {'helpers': str(self.install / 'workflows' / 'helpers'), 'root': str(self.repo),
                'pr': prepared['state']['request_document']['pr'], 'evidence': self.evidence(),
                'execution': 'fixture-admitted-execution', 'steps': steps}
        environment = {'PATH': os.environ['PATH'], 'HOME': str(self.base), **GIT_ENV,
                       'CF_WORKFLOWS_STATE': prepared['state']['namespace']}
        completed = subprocess.run([sys.executable, '-I', '-B', str(DRIVER)], input=json.dumps(spec).encode(),
                                   capture_output=True, env=environment, cwd=self.base, timeout=120)
        return completed

    def test_preparation_and_first_claim_from_installed_resources(self):
        before = dk_pr_fix.verify_installation(self.install)
        prepared = self.preflight(install=self.install)
        self.assertEqual(prepared['preflight'], 'admitted', prepared)
        dk_pr_fix.stage_request(prepared)
        controls = {key: value for key, value in prepared['inputs'].items() if key != 'request'}
        steps = [{'name': 'request', 'operation': 'snapshot_request', 'input': {'request': prepared['inputs']['request']}},
                 {'name': 'prepare', 'operation': 'prepare', 'input': {'controls': controls},
                  'refs': {'snapshot': ['request', 'result', 'output', 'snapshot']}},
                 {'name': 'claim', 'operation': 'claim', 'input': {'cycle': 1, 'publication': ''},
                  'refs': {'plan': ['prepare', 'result', 'output', 'plan'],
                           'task': ['prepare', 'result', 'output', 'stages', 0, 'groups', 0, 'tasks', 0, 'id']}}]
        completed = self.run_driver(prepared, steps)
        self.assertEqual(completed.returncode, 0, completed.stderr.decode()[-4000:])
        output = json.loads(completed.stdout)
        for module in output['modules']:
            self.assertTrue(Path(module).is_relative_to(self.install), module)
        # Preparation, the claim's snapshot and the read-feedback occurrence's retained feedback.
        self.assertEqual(output['calls'], {'capture': 3})
        claim = output['results']['claim']['result']['output']
        self.assertTrue(claim['invoke'])
        assignment = claim['task_input']
        self.assertEqual(assignment['feedback'], {'sources': []})
        self.assertEqual(assignment['instructions'], self.request['instructions'])
        self.assertEqual((assignment['snapshot']['head'], assignment['snapshot']['target']), (self.head, self.target))
        self.assertEqual(assignment['task']['skill'], 'read-feedback')
        # Nothing reaches the target diff or the installation; state lives in its own namespace.
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--ignored'), '')
        self.assertEqual(dk_pr_fix.verify_installation(self.install), before)
        namespace = Path(prepared['state']['namespace'])
        self.assertTrue({'artifacts', 'requests', 'preparations', dk_pr_fix.STATE_MARKER} <= set(os.listdir(namespace)))
        plan_ref = output['results']['prepare']['result']['output']['plan']
        plan = json.loads((namespace / plan_ref).read_text())
        self.assertEqual(plan['instructions'], self.request['instructions'])
        self.assertEqual(plan['definitions'], {role: record['sha256'] for role, record in
                                               dk_pr_fix.role_catalog(self.install).items()})
        tasks = {task['id']: task for task in plan['tasks']}
        # Independent verification is its own required task on a separate admitted role.
        self.assertEqual((tasks['finding_verification']['definition'], tasks['finding_verification']['required']),
                         ('verifier', True))
        self.assertEqual({task['definition'] for task in plan['tasks'] if task['kind'] == 'review'}, {'reviewer'})
        # Without accepted custom inputs no occurrence carries prompts or policy, so fingerprints are unchanged.
        self.assertFalse([task['id'] for task in plan['tasks'] if {'prompts', 'policy', 'behavior'} & set(task)])

    def test_helper_restart_reuses_preparation_from_engine_selected_state(self):
        prepared = self.preflight(install=self.install)
        dk_pr_fix.stage_request(prepared)
        namespace = Path(prepared['state']['namespace'])
        self.assertEqual(namespace, dk_pr_fix.state_namespace(self.home, self.repo))
        controls = {key: value for key, value in prepared['inputs'].items() if key != 'request'}
        steps = [{'name': 'request', 'operation': 'snapshot_request', 'input': {'request': prepared['inputs']['request']}},
                 {'name': 'prepare', 'operation': 'prepare', 'input': {'controls': controls},
                  'refs': {'snapshot': ['request', 'result', 'output', 'snapshot']}}]
        before = dk_pr_fix.verify_installation(self.install)
        first = self.run_driver(prepared, copy.deepcopy(steps))
        self.assertEqual(first.returncode, 0, first.stderr.decode())
        first = json.loads(first.stdout)
        self.assertEqual(first['calls'], {'capture': 1})
        # Fresh interpreter has no in-memory state. Its original request has also
        # gone; the durable preparation and content-addressed snapshot own reuse.
        (namespace / prepared['inputs']['request']).unlink()
        second = self.run_driver(prepared, copy.deepcopy(steps))
        self.assertEqual(second.returncode, 0, second.stderr.decode())
        second = json.loads(second.stdout)
        self.assertEqual(second['calls'], {})
        self.assertEqual(second['results'], first['results'])
        self.assertEqual(dk_pr_fix.verify_installation(self.install), before)
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--ignored'), '')

    def test_accepted_custom_inputs_reach_the_first_claim(self):
        engine = Engine()
        transport = FakeTransport()
        transport.configured.update(validator_session=verdict('accepted'), open_input_gate=engine.open,
                                    input_gates=lambda request_id: [])
        invocation = {'prompts': [{'id': 'scope', 'slot': 'behavior_replacement', 'target': 'read-feedback',
                                   'text': 'Capture only threads on tests/.'},
                                  {'id': 'tone', 'slot': 'additional', 'text': 'Quote each source exactly.'},
                                  {'id': 'reviews', 'slot': 'reviewer', 'text': 'Check the test names.'}],
                      'options': {'tasks': [{'task': 'read-feedback', 'instructions': 'Skip bot comments.'}],
                                  'finalizers': [], 'requirements': ['Keep every source ID.']}}
        prepared = dk_pr_fix.preflight(request=self.request, configuration=None, invocation=invocation,
                                       deployment=self.deployment, repository=self.repo, home=self.home,
                                       transport=transport, install=self.install)
        self.assertEqual((prepared['preflight'], prepared['semantic']), ('admitted', 'accepted'), prepared.get('error'))
        self.assertEqual(transport.calls['validator_session'], 1)
        dk_pr_fix.stage_request(prepared)
        controls = {key: value for key, value in prepared['inputs'].items() if key != 'request'}
        steps = [{'name': 'request', 'operation': 'snapshot_request', 'input': {'request': prepared['inputs']['request']}},
                 {'name': 'prepare', 'operation': 'prepare', 'input': {'controls': controls},
                  'refs': {'snapshot': ['request', 'result', 'output', 'snapshot']}},
                 {'name': 'claim', 'operation': 'claim', 'input': {'cycle': 1, 'publication': ''},
                  'refs': {'plan': ['prepare', 'result', 'output', 'plan'],
                           'task': ['prepare', 'result', 'output', 'stages', 0, 'groups', 0, 'tasks', 0, 'id']}}]
        completed = self.run_driver(prepared, steps)
        self.assertEqual(completed.returncode, 0, completed.stderr.decode()[-4000:])
        task = json.loads(completed.stdout)['results']['claim']['result']['output']['task_input']['task']
        # The accepted replacement stands in for the adapter assignment; the instructions still follow it.
        self.assertEqual(task['assignment'], 'Capture only threads on tests/.\nSkip bot comments.')
        self.assertEqual(task['behavior'], 'prompt:scope')
        # A reviewer-slot prompt reaches review occurrences only.
        self.assertEqual(task['prompts'], [{'id': 'tone', 'slot': 'additional', 'text': 'Quote each source exactly.'}])
        self.assertEqual(task['policy'], {'requirements': ['Keep every source ID.']})

    def test_scoped_preferences_reach_only_their_modes_and_paths(self):
        engine = Engine()
        transport = FakeTransport()
        transport.configured.update(validator_session=verdict('accepted'), open_input_gate=engine.open,
                                    input_gates=lambda request_id: [])

        def scoped(ident, text, modes, include):
            return {'id': ident, 'text': text, 'applies_to': modes, 'include': include, 'exclude': [],
                    'condition': None}
        saved = {'schema_version': 1, 'kind': 'configuration', 'suite': admission.SUITE, 'revision': 'rev_none',
                 'resources': [], 'admission': {'structural': 'pending', 'semantic': None, 'request_id': None,
                                                'context_digest': None, 'resource_digest': None,
                                                'capability_digest': None, 'evidence_refs': []},
                 'scopes': [{'id': 'me', 'selector': {'kind': 'personal', 'id': 'me'}, 'options': {},
                             'permissions': {}, 'prompts': [], 'skills': [], 'preferences': [
                                 scoped('code', 'Keep code.py minimal.', ['implementation'],
                                        [{'type': 'file', 'path': 'code.py'}]),
                                 scoped('docs', 'Wrap docs at 80 columns.', ['implementation'],
                                        [{'type': 'directory', 'path': 'docs'}]),
                                 scoped('review', 'Check naming.', ['review'],
                                        [{'type': 'directory', 'path': '.'}]),
                                 {'id': 'plain', 'text': 'Be concise.'}]}]}
        # A reviewer makes the review-only preference applicable to the plan, not to the writer.
        invocation = {'options': {'tasks': ['sync-guidance', {'stage': 'reviews'}], 'finalizers': [],
                                  'reviewers': ['review']}}
        prepared = dk_pr_fix.preflight(request=self.request, configuration=saved, invocation=invocation,
                                       deployment=self.deployment, repository=self.repo, home=self.home,
                                       transport=transport, install=self.install)
        self.assertEqual(prepared['preflight'], 'admitted', prepared.get('error'))
        self.assertEqual({item['id'] for item in prepared['inputs']['prompts']}, {'code', 'docs', 'review', 'plain'})
        dk_pr_fix.stage_request(prepared)
        controls = {key: value for key, value in prepared['inputs'].items() if key != 'request'}
        steps = [{'name': 'request', 'operation': 'snapshot_request', 'input': {'request': prepared['inputs']['request']}},
                 {'name': 'prepare', 'operation': 'prepare', 'input': {'controls': controls},
                  'refs': {'snapshot': ['request', 'result', 'output', 'snapshot']}},
                 {'name': 'claim', 'operation': 'claim', 'input': {'cycle': 1, 'publication': ''},
                  'refs': {'plan': ['prepare', 'result', 'output', 'plan'],
                           'task': ['prepare', 'result', 'output', 'stages', 0, 'groups', 0, 'tasks', 0, 'id']}}]
        completed = self.run_driver(prepared, steps)
        self.assertEqual(completed.returncode, 0, completed.stderr.decode()[-4000:])
        assignment = json.loads(completed.stdout)['results']['claim']['result']['output']['task_input']
        # A writer implements: the review-only preference never reaches it; the unscoped one always does.
        self.assertEqual((assignment['task']['kind'], assignment['task']['writes']), ('synchronization', True))
        self.assertEqual([item['id'] for item in assignment['task']['prompts']], ['code', 'docs', 'plain'])
        handed = assignment['preferences']
        self.assertEqual((handed['mode'], handed['paths']), ('implementation', ['code.py']))
        # A writer may change a path the PR does not change yet: the docs preference stays, with no captured
        # path, and the rule applies it to any path the writer changes that its scope selects.
        self.assertEqual([(item['id'], item['paths'], item['requires_condition']) for item in handed['records']],
                         [('code', ['code.py'], False), ('docs', [], False)])
        self.assertIn('any other path you change that its scope includes', handed['rule'])

    def test_unconfigured_github_operation_fails_without_fallback(self):
        prepared = self.preflight(install=self.install)
        dk_pr_fix.stage_request(prepared)
        controls = {key: value for key, value in prepared['inputs'].items() if key != 'request'}
        steps = [{'name': 'request', 'operation': 'snapshot_request', 'input': {'request': prepared['inputs']['request']}},
                 {'name': 'prepare', 'operation': 'prepare', 'input': {'controls': controls},
                  'refs': {'snapshot': ['request', 'result', 'output', 'snapshot']}},
                 {'name': 'ci', 'operation': 'ci', 'input': {},
                  'refs': {'plan': ['prepare', 'result', 'output', 'plan']}}]
        completed = self.run_driver(prepared, steps)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('unconfigured fixture operation', completed.stderr.decode())
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--ignored'), '')

    def test_helpers_refuse_a_state_namespace_inside_the_checkout(self):
        prepared = self.preflight(install=self.install)
        dk_pr_fix.stage_request(prepared)
        inside = copy.deepcopy(prepared)
        inside['state']['namespace'] = str(self.repo / '.git' / 'cf state')
        Path(inside['state']['namespace']).mkdir()
        steps = [{'name': 'request', 'operation': 'snapshot_request', 'input': {'request': prepared['inputs']['request']}}]
        completed = self.run_driver(inside, steps)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn('disjoint from the target checkout', completed.stderr.decode())



class PreferenceHandoff(unittest.TestCase):
    """prfix/preferences.py: the installed narrowing of accepted scoped preferences."""

    def setUp(self):
        sys.path.insert(0, str(HELPERS))
        self.addCleanup(sys.path.remove, str(HELPERS))
        from prfix import preferences, prepare
        self.preferences, self.prepare = preferences, prepare

    def test_installed_selectors_are_the_library_selectors_verbatim(self):
        from cf_workflows import configuration

        def definitions(path):
            source = Path(path).read_text()
            return {node.name: ast.get_source_segment(source, node) for node in ast.parse(source).body
                    if isinstance(node, ast.FunctionDef)}
        installed, original = definitions(self.preferences.__file__), definitions(configuration.__file__)
        for name in ('_glob', 'selects'):
            with self.subTest(name):
                self.assertEqual(installed[name], original[name])
        self.assertEqual(self.preferences.PREFERENCE_MODES, admission.PREFERENCE_MODES)

    def test_handoff_selects_what_the_library_resolve_selects(self):
        from cf_workflows import configuration

        def scope(modes, include, exclude=(), condition=None):
            return {'applies_to': list(modes), 'include': list(include), 'exclude': list(exclude),
                    'condition': condition}
        records = [
            ('glob', scope(['review'], [{'type': 'glob', 'path': 'src/**/*.py'}], [{'type': 'file', 'path': 'src/gen.py'}])),
            ('dir', scope(['implementation', 'review'], [{'type': 'directory', 'path': 'docs'}])),
            ('cond', scope(['review'], [], condition='When a migration changes.')),
            ('impl', scope(['implementation'], [{'type': 'directory', 'path': '.'}]))]
        paths = ['src/a.py', 'src/deep/b.py', 'src/gen.py', 'docs/x.md', 'README.md']
        for kind, writes, mode in (('review', False, 'review'), ('fix', True, 'implementation')):
            with self.subTest(mode):
                task = {'kind': kind, 'writes': writes,
                        'prompts': [{'id': ident, 'slot': 'preference', 'text': ident, 'scope': value}
                                    for ident, value in records] + [{'id': 'plain', 'slot': 'preference',
                                                                     'text': 'Any.'}]}
                handed = self.preferences.handoff(task, paths)
                library = configuration.resolve([{'id': ident, 'source': 'accepted', 'text': ident, 'scope': value}
                                                 for ident, value in records], mode, paths)
                expected = [(item['id'], item['paths'], item['requires_condition']) for item in library['records']]
                if mode == 'implementation':
                    # A writer also keeps each preference of its mode that selects no captured path yet.
                    chosen = {item['id'] for item in library['records']}
                    expected = sorted(expected + [(ident, [], value['condition'] is not None)
                                                  for ident, value in records
                                                  if mode in value['applies_to'] and ident not in chosen])
                self.assertEqual([(item['id'], item['text'], item['scope'], item['paths'], item['requires_condition'])
                                  for item in handed['records']],
                                 [(ident, ident, dict(records)[ident], matched, conditional)
                                  for ident, matched, conditional in expected])
        # A writer keeps a path-scoped preference that selects no captured path; a reviewer leaves it out.
        narrow = [('tests', scope(['implementation', 'review'], [{'type': 'directory', 'path': 'tests'}]))]
        for kind, writes, expected in (('fix', True, [('tests', [])]), ('review', False, [])):
            with self.subTest(kind):
                handed = self.preferences.handoff({'kind': kind, 'writes': writes, 'prompts': [
                    {'id': ident, 'slot': 'preference', 'text': ident, 'scope': value} for ident, value in narrow]},
                    ['src/x.py'])
                self.assertEqual([(item['id'], item['paths']) for item in handed['records']], expected)
        # The binding covers only the selected records: an unrelated change leaves it unchanged.
        task = {'kind': 'review', 'writes': False,
                'prompts': [{'id': ident, 'slot': 'preference', 'text': ident, 'scope': value} for ident, value in records]}
        before = self.preferences.handoff(task, paths)['binding']
        task['prompts'][3]['text'] = 'Changed implementation-only text.'
        self.assertEqual(self.preferences.handoff(task, paths)['binding'], before)
        task['prompts'][0]['text'] = 'Changed review text.'
        self.assertNotEqual(self.preferences.handoff(task, paths)['binding'], before)
        # No scoped preference: no handoff, so other assignments are unchanged.
        self.assertIsNone(self.preferences.handoff({'kind': 'review', 'prompts': [
            {'id': 'plain', 'slot': 'preference', 'text': 'Any.'}]}, paths))

    def test_prepared_occurrences_receive_only_their_modes(self):
        review = {'id': 'r', 'slot': 'preference', 'target': None, 'text': 'Review it.',
                  'scope': {'applies_to': ['review'], 'include': [], 'exclude': [], 'condition': 'Always.'}}
        both = {'id': 'b', 'slot': 'preference', 'target': None, 'text': 'Both.',
                'scope': {'applies_to': ['implementation', 'review'], 'include': [{'type': 'directory', 'path': '.'}],
                          'exclude': [], 'condition': None}}
        plain = {'id': 'p', 'slot': 'preference', 'target': None, 'text': 'Plain.'}
        prompts = self.prepare.custom_prompts([review, both, plain])
        for name, kind, writes, expected in (('writer', 'fix', True, ['b', 'p']),
                                             ('reviewer', 'review', False, ['r', 'b', 'p']),
                                             ('read-only inspection', 'inspection', False, ['p'])):
            with self.subTest(name):
                task = self.prepare.customize({'kind': kind, 'writes': writes, 'assignment': 'Do it.\n',
                                               'base_assignment': 'Do it.'}, 'adapter', 'tasks', prompts, {})
                self.assertEqual([item['id'] for item in task['prompts']], expected)

if __name__ == '__main__':
    unittest.main()
