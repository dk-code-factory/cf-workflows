"""Package parser, graph and build-result rules with literal data and narrow ports."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from cf_workflows import dk_pr_fix, package

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('package_rule_build_check', ROOT / 'scripts/check_package_build.py')
build_check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_check)

DESCRIPTOR = """schema-version: 1
name: cf-workflows
version: 0.1.1
engine-version: 0.2.15
hosts: [codex, claude]
skills:
  - name: dk-pr-fix
    path: skills/dk-pr-fix/SKILL.md
    workflow: workflows/main.yml
  - name: dk-config
    path: skills/dk-config/SKILL.md
    workflow: workflows/config.yml
resources:
  - LICENSE
"""


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('package rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class DescriptorRules(RuleCase):
    def test_literal_descriptor_accepts_both_hosts_and_normalizes_local_workflow(self):
        value = package.validate_descriptor(package.parse_descriptor(DESCRIPTOR.encode()))
        self.assertEqual(value['hosts'], ['codex', 'claude'])
        self.assertEqual([skill['name'] for skill in value['skills']], ['dk-pr-fix', 'dk-config'])
        altered = DESCRIPTOR.replace('workflow: workflows/main.yml', 'workflow: ./workflows/main.yml')
        self.assertEqual(package.validate_descriptor(package.parse_descriptor(altered.encode()))['skills'][0]['workflow'],
                         'workflows/main.yml')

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


class HostDispatcherDescriptor(RuleCase):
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


class PolicyFixtureEvidence(RuleCase):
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


class SkillAndGraphRules(RuleCase):
    def test_skill_frontmatter_requires_identity_description_and_instructions(self):
        valid = b'---\nname: dk-unit\ndescription: Check one rule.\n---\nRun the check.\n'
        self.assertEqual(package.skill_metadata(valid, 'skill'), {'name': 'dk-unit', 'description': 'Check one rule.'})
        for body in (b'\xff', b'no frontmatter', valid.replace(b'Run the check.', b''),
                     valid.replace(b'name: dk-unit', b'name: dk-unit\nname: duplicate'),
                     valid.replace(b'description: Check one rule.', b'author: somebody'),
                     valid.replace(b'name: dk-unit', b'name: Invalid_Name')):
            with self.assertRaises(package.PackageError):
                package.skill_metadata(body, 'skill')

    def graph(self, documents, start='workflows/main.yml'):
        closure, visited = set(), {}
        def read(root, name):
            if name not in documents:
                raise package.PackageError(name, 'declared resource is missing')
            return documents[name]
        with patch.object(package, '_read', side_effect=read):
            package._workflow(Path('/virtual/package'), start, closure, visited)
        return closure, visited

    def test_workflow_graph_resolves_reusable_children_and_builtin_actions(self):
        docs = {'workflows/main.yml': b'name: main\njobs:\n  child:\n    uses: workflows/child.yml\n',
                'workflows/child.yml': b"name: child\n'on':\n# explanation\n  workflow_call:\njobs:\n  run:\n    uses: agent/run\n"}
        self.assertEqual(self.graph(docs)[0], {'workflows/main.yml', 'workflows/child.yml'})
        docs['workflows/child.yml'] = json.dumps({'on': {'workflow_call': {}},
                                                  'jobs': {'run': {'steps': [{'uses': 'input/wait'}]}}}).encode()
        self.assertEqual(self.graph(docs)[0], {'workflows/main.yml', 'workflows/child.yml'})

    def test_workflow_cycles_nonreusable_calls_and_remote_references_reject(self):
        docs = {'workflows/main.yml': b'jobs:\n  child:\n    uses: workflows/child.yml\n',
                'workflows/child.yml': b'on:\n  workflow_call:\njobs:\n  back:\n    uses: workflows/main.yml\n'}
        with self.assertRaisesRegex(package.PackageError, 'dependency cycle'):
            self.graph(docs)
        docs['workflows/child.yml'] = b'on:\n  workflow_dispatch:\njobs: {}\n'
        with self.assertRaisesRegex(package.PackageError, 'requires on.workflow_call'):
            self.graph(docs)
        for reference in ('o/r/x.yml@v1', '../main.yml', 'workflows//main.yml'):
            with self.assertRaises(package.PackageError):
                self.graph({'workflows/main.yml': ('jobs:\n  child:\n    uses: ' + reference + '\n').encode()})

    def test_workflow_file_definition_and_agent_declarations_fail_before_resource_reads(self):
        for body, message in ((b'files: [helpers/, agents/]\n', 'files must be a block'),
                               (b'definitions: {leaf: agents/a.yaml}\n', 'definitions must be a block'),
                               (b'files:\n- ../helpers/\n', 'traversal'),
                               (b'agent: agents/leaf.toml\n', 'must be YAML'),
                               (b'# \xff\n', 'must be UTF-8')):
            with self.subTest(body=body), self.assertRaisesRegex(package.PackageError, message):
                self.graph({'workflows/main.yml': body})
        role = b'name: "unit"\ndescription: "Test role"\ninstructions: "Check one rule."\n'
        closure, _ = self.graph({'workflows/main.yml': b'agent: agents/leaf.yaml\n', 'workflows/agents/leaf.yaml': role})
        self.assertEqual(closure, {'workflows/main.yml', 'workflows/agents/leaf.yaml'})

    def test_comments_do_not_end_blocks_or_create_false_reusable_workflows(self):
        lines = ['files:', '- helpers/', '# comment', '', '- agents/', 'next: value']
        self.assertEqual(list(package._block(lines, 0, 0)), ['- helpers/', '- agents/'])
        self.assertTrue(package._reusable(['on:', '# call comment', '  workflow_call:']))
        self.assertFalse(package._reusable(['jobs:', '  nested:', '    on: {workflow_call: {}}']))
        self.assertFalse(package._reusable(['on:', '  workflow_dispatch:']))


# File-oriented build producers are separate boundaries: these tests consume
# their successful CLI/report values and exercise the real gate orchestration.
class BuildGateRules(RuleCase):
    def pipeline(self, target=None, fault=None):
        from contextlib import nullcontext
        from types import ModuleType
        controller = ModuleType('tests.test_installed_main_engine_runtime')
        controller.build_controller = lambda engine, work, cli: (cli, work / 'controller')
        calls = []
        def run(argv, **kwargs):
            method = argv[-1]
            calls.append(method)
            expected_timeout = (3780 if 'InstalledMainEngine.' in method else
                                60 if 'NativeReports.' in method else
                                480 if any(value in method for value in ('InstalledSessionEngine.', 'InstalledSemanticEngine.',
                                                                         'InstalledConfigurationEngine.')) else 180)
            self.assertEqual(kwargs['timeout'], expected_timeout)
            self.assertEqual(argv[:4], [sys.executable, '-B', '-m', 'unittest'])
            self.assertEqual(kwargs['env']['CF_PLAN_ENGINE'], '/cli')
            count = 4 if 'InstalledDispatcherEngine' in method else 2 if 'InstalledProspectivePlans' in method else 1
            report = f'Ran {count} test' + ('s' if count > 1 else '') + ' in 0s\nOK\n'
            if target is not None and target in method:
                if fault == 'timeout':
                    raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
                if fault == 'failure':
                    return subprocess.CompletedProcess(argv, 1, b'', b'failed')
                report = f'Ran {count} tests in 0s\nOK (skipped=1)\n' if fault == 'skipped' else 'Ran 0 tests in 0s\nOK\n'
            return subprocess.CompletedProcess(argv, 0, b'', report.encode())
        with patch.object(build_check.tempfile, 'TemporaryDirectory', return_value=nullcontext('/virtual/work')), \
             patch.object(build_check, 'build_cli', return_value='/cli') as build, \
             patch.object(build_check, 'verify', return_value={'closure_digest': 'a' * 64}) as verify, \
             patch.object(build_check.subprocess, 'run', side_effect=run), \
             patch.object(build_check.os, 'walk', return_value=[]), \
             patch.object(Path, 'read_bytes', lambda path: b'trusted controller receipt' if path == Path('/virtual/work/controller.json') else (_ for _ in ()).throw(AssertionError('unconfigured byte read: ' + str(path)))), \
             patch.dict(sys.modules, {'tests.test_installed_main_engine_runtime': controller}), \
             patch.dict(os.environ, {'PATH': '/scripted/bin', 'CF_MAIN_HOST_JOBS': '1'}, clear=True):
            self.pipeline_calls = calls
            result = build_check.main(Path('/engine'))
            build.assert_called_once_with(Path('/engine'), Path('/virtual/work'), build_check.TOOLCHAIN_COMMIT)
            verify.assert_called_once_with('/cli', Path('/virtual/work'))
            return result, calls

    def reject(self, targets, faults):
        for target in targets:
            for fault in faults:
                with self.subTest(target=target, fault=fault):
                    error = subprocess.TimeoutExpired if fault == 'timeout' else build_check.BuildCheckError
                    with self.assertRaises(error):
                        self.pipeline(target, fault)
                    self.assertIn(target, self.pipeline_calls[-1])
                    self.assertEqual(sum(target in call for call in self.pipeline_calls), 1)

    def test_successful_gate_pipeline_runs_every_declared_case(self):
        summary, calls = self.pipeline()
        self.assertEqual(len(calls), 23)
        self.assertEqual(len(calls), len(set(calls)))
        self.assertEqual(summary['installed_configuration_tests'], 8)
        self.assertEqual(summary['installed_session_tests'], 2)
        self.assertEqual(summary['installed_semantic_tests'], 3)
        self.assertEqual(summary['installed_main_tests'], 2)
        self.assertEqual(summary['installed_main_host_jobs'], 1)

    def test_early_engine_gate_failures_and_timeouts_stop_the_pipeline(self):
        self.reject(('test_skill_installation_runtime.Specialization.', 'test_assessment_engine_runtime.EngineFixtures.',
                     'test_configuration_engine_runtime.EngineFixtures.', 'test_review_skill_installation_runtime.ReviewFixtures.',
                     'test_plan_admission_engine_runtime.EngineFixtures.'), ('failure', 'timeout'))

    def test_installed_dispatch_and_prospective_gates_require_complete_unskipped_results(self):
        self.reject(('test_installed_dispatch_engine_runtime.InstalledDispatcherEngine',
                     'test_installed_plans_engine_runtime.InstalledProspectivePlans'), ('failure', 'timeout', 'skipped', 'missing'))

    def test_each_session_and_semantic_case_has_its_own_required_result(self):
        self.reject(('test_both_hosts_complete_reopen_and_restart_without_another_provider_turn',
                     'test_assertion_cleanup_stops_cold_started_replacement_after_tracked_process_exits',
                     'test_actual_acceptance_reuse_and_restart_codex_host',
                     'test_actual_rejection_has_no_target_claude_host',
                     'test_actual_question_revised_proposal_claude_host'), ('failure', 'timeout', 'skipped', 'missing'))

    def test_each_configuration_case_requires_a_complete_unskipped_result(self):
        self.reject(build_check.CONFIGURATION_METHODS, ('failure', 'timeout', 'skipped', 'missing'))

    def test_report_and_each_host_fail_fast_on_incomplete_or_failed_results(self):
        self.reject(('tests.test_main_fixture_reports.NativeReports.', 'test_codex_full_default_main_original_root',
                     'test_claude_full_default_main_original_root'), ('failure', 'timeout', 'skipped', 'missing'))

    def test_host_jobs_accept_only_the_supported_literal_values(self):
        self.assertEqual(build_check.main_host_jobs({}), 1)
        for value in ('1', '2'):
            self.assertEqual(build_check.main_host_jobs({'CF_MAIN_HOST_JOBS': value}), int(value))
        for value in ('', '0', '3', '02', 'two', None, 2):
            with self.assertRaisesRegex(build_check.BuildCheckError, 'CF_MAIN_HOST_JOBS'):
                build_check.main_host_jobs({'CF_MAIN_HOST_JOBS': value})


class InventoryRules(RuleCase):
    def status(self, descriptor):
        documents = {'sources.json': {'suite': {'name': 'cf-workflows', 'version': '0.1.1', 'runnable': False}},
                     'inventory.json': {'skills': [{'name': 'dk-pr-fix', 'entrypoint': 'cf-workflows:dk-pr-fix',
                                                   'parity_status': 'not_implemented'}]}}
        def read(path):
            if path.parent == Path('/virtual/repository/baselines') and path.name in documents:
                return json.dumps(documents[path.name])
            raise FileNotFoundError('unconfigured source: ' + str(path))
        with patch.object(Path, 'read_text', read):
            return package.inventory_status(descriptor, Path('/virtual/repository'))

    def descriptor(self):
        value = package.validate_descriptor(package.parse_descriptor(DESCRIPTOR.encode()))
        value['skills'] = value['skills'][:1]
        return value

    def test_unknown_rows_and_foreign_identities_reject(self):
        for change in ({'skills': [{'name': 'dk-everything', 'path': 'skills/x/SKILL.md',
                                    'workflow': 'workflows/main.yml'}]},
                       {'version': '5.17.0'}, {'name': 'dk-workflows'}):
            with self.subTest(change=change), self.assertRaises(package.PackageError):
                self.status({**self.descriptor(), **change})
        valid = self.status(self.descriptor())
        self.assertEqual(valid['listed'], [{'skill': 'cf-workflows:dk-pr-fix', 'parity_status': 'not_implemented'}])
        self.assertEqual(valid['inventory_rows'], 1)
        self.assertFalse(valid['releasable'])


class PayloadRules(RuleCase):
    def values(self):
        descriptor = package.validate_descriptor(package.parse_descriptor(DESCRIPTOR.encode()))
        descriptor['skills'] = descriptor['skills'][:1]
        source = {'plugin.yaml': DESCRIPTOR.encode(), 'LICENSE': b'License text.\n',
                  'skills/dk-pr-fix/SKILL.md': b'Original developer instructions.\n'}
        source['closure.json'] = json.dumps({'files': {name: 'literal-digest' for name in source}}).encode()
        payload = {name: (data, False) for name, data in source.items()}
        payload.update({name: (b'generated asset', False) for name in build_check.generated_assets(descriptor)})
        generated = ('name: cf-workflows\nversion: 0.1.1\nengine-version: 0.2.15\nresources:\n'
                     + ''.join('  - ' + name + '\n' for name in sorted(set(payload) - {'plugin.yaml'})))
        payload['plugin.yaml'] = (generated.encode(), False)
        payload['skills/dk-pr-fix/SKILL.md'] = (source['skills/dk-pr-fix/SKILL.md'] + b'Generated invocation guidance.\n', False)
        return descriptor, source, payload

    def check(self, descriptor, source, payload):
        from types import SimpleNamespace
        root = Path('/virtual/source')
        def read(path):
            return source[path.relative_to(root).as_posix()]
        with patch.object(Path, 'read_bytes', read), \
             patch.object(build_check.os, 'stat', side_effect=lambda path: SimpleNamespace(st_mode=0o644)):
            build_check.check_payload(payload, root, descriptor)

    def test_payload_preserves_original_bytes_and_allows_appended_invocation_guidance(self):
        self.check(*self.values())

    def test_undeclared_missing_altered_and_replaced_instruction_payloads_reject(self):
        for fault in ('undeclared', 'missing', 'altered', 'instructions'):
            descriptor, source, payload = self.values()
            if fault == 'undeclared': payload['notes.txt'] = (b'notes', False)
            elif fault == 'missing': del payload['LICENSE']
            elif fault == 'altered': payload['LICENSE'] = (b'changed', False)
            else: payload['skills/dk-pr-fix/SKILL.md'] = (b'generated only', False)
            with self.subTest(fault=fault), self.assertRaises(build_check.BuildCheckError):
                self.check(descriptor, source, payload)

    def test_generated_descriptor_identity_and_resource_list_match_the_payload(self):
        descriptor, source, payload = self.values()
        for before, after in ((b'name: cf-workflows', b'name: other'), (b'version: 0.1.1', b'version: 9.0.0'),
                              (b'engine-version: 0.2.15', b'engine-version: 0.2.16'),
                              (b'  - LICENSE\n', b'  - undeclared\n')):
            changed = dict(payload)
            changed['plugin.yaml'] = (payload['plugin.yaml'][0].replace(before, after), False)
            with self.subTest(before=before), self.assertRaises(build_check.BuildCheckError):
                self.check(descriptor, source, changed)

    def test_missing_generated_assets_and_changed_executable_modes_reject(self):
        descriptor, source, payload = self.values()
        missing = dict(payload)
        del missing[build_check.generated_assets(descriptor)[0]]
        with self.assertRaisesRegex(build_check.BuildCheckError, 'generated assets missing'):
            self.check(descriptor, source, missing)
        payload['LICENSE'] = (payload['LICENSE'][0], True)
        with self.assertRaisesRegex(build_check.BuildCheckError, 'executable bit changed'):
            self.check(descriptor, source, payload)


class GatePreflightRules(RuleCase):
    def test_invalid_host_jobs_refuse_before_build_or_any_process(self):
        for value in ('', '0', '3', '02', 'two', None, 2):
            with patch.object(build_check.subprocess, 'run', side_effect=AssertionError('unexpected subprocess')), \
                 self.subTest(value=value), self.assertRaisesRegex(build_check.BuildCheckError, 'CF_MAIN_HOST_JOBS'):
                build_check.installed_main_gate({'CF_MAIN_HOST_JOBS': value}, Path('/engine'), Path('/work'), '/cli')
        with patch.dict(os.environ, {'CF_MAIN_HOST_JOBS': '3'}), \
             patch.object(build_check, 'build_cli', side_effect=AssertionError('unexpected build')):
            with self.assertRaisesRegex(build_check.BuildCheckError, 'CF_MAIN_HOST_JOBS'):
                build_check.main(Path('/engine'))


if __name__ == '__main__':
    unittest.main()
