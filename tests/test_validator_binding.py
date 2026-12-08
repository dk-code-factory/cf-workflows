"""Installed validator assets, admission wiring and persisted acceptance/gates.

Rule permutations live in test_validator_binding_rules with in-memory inputs.
The remaining scripted port checks connect those rules to actual file reads,
semantic admission and persisted application state; no engine runs here.
"""
from collections import Counter
import copy
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import acceptance, admission, semantic, validator_binding  # noqa: E402
from test_admission import Fixture  # noqa: E402
from test_semantic import UNCERTAIN, verdict  # noqa: E402

PROMPT = 'invocation.prompts[0]'
ENGINE = {'version': 'fixture-engine', 'capabilities': ['durable-task-state-v1', 'durable-external-input-v1'],
          'providers': {'fixture-provider': ['admitted_roles', 'native_session'],
                        'claude-sdk': ['admitted_roles', 'native_session']}}


class FakeEngine:
    """Agent Workflow port: installed-workflow runs and durable ExternalInputGate records."""

    def __init__(self, validate=None, capabilities=ENGINE):
        self.runs, self.gates, self.calls = [], {}, Counter()
        self.validate, self.offered = validate, capabilities

    def capabilities(self):
        self.calls['capabilities'] += 1
        return copy.deepcopy(self.offered)

    def run(self, workflow, inputs, key):
        mode = {validator_binding.VALIDATION: 'validate', validator_binding.CLARIFICATION: 'clarify'}[workflow]
        self.calls['run:' + mode] += 1
        run_id = f'run-{len(self.runs) + 1}'
        self.runs.append({'run_id': run_id, 'workflow': workflow, 'inputs': copy.deepcopy(inputs), 'key': key})
        if mode == 'validate':
            return {'run_id': run_id, **self.validate(inputs)}
        number = sum(map(len, self.gates.values())) + 1
        self.gates.setdefault(key, []).append({'gate_id': f'gate-{number}', 'origin_run_id': run_id,
                      'run_id': run_id, 'evidence_id': inputs['evidence_id'], 'prompt': inputs['prompt'],
                      'payload': copy.deepcopy(inputs['payload']), 'state': 'pending', 'answer': None,
                      'history': [{'state': 'pending'}]})
        return {'run_id': run_id, 'status': 'waiting'}

    def inputs(self, key):
        self.calls['inputs'] += 1
        return copy.deepcopy(self.gates.get(key, []))

    def answer(self, gate_id, answer_id, value, evidence_id=None):
        [gate] = [gate for gates in self.gates.values() for gate in gates if gate['gate_id'] == gate_id]
        gate.update(state='accepted', answer={'answer_id': answer_id, 'value': value,
                                              'evidence_id': evidence_id or gate['evidence_id']})


def succeeded(verdict_body, provider='fixture-provider', **outputs):
    """A succeeded `validate` run as the engine records it: no operation receipt."""
    return lambda inputs: {'status': 'succeeded', 'outputs': {'agent': 'agent-ref-1', 'provider': provider,
                                                              'verdict': verdict_body, **outputs}}


ACCEPTED = {'verdict': 'accepted', 'summary': 'Fine.', 'conflicts': [], 'uncertainties': [], 'resolved': []}


class Binding(Fixture):
    def setUp(self):
        super().setUp()
        self.invocation = {'prompts': [{'id': 'local', 'slot': 'additional', 'text': 'Keep the diff small.'}]}

    def admit(self, engine, invocation='default', transport=None, ledger=None):
        self.transport = transport or validator_binding.EngineTransport(engine, self.roots)
        return semantic.admit(request=copy.deepcopy(self.request), configuration=None,
                              invocation=copy.deepcopy(self.invocation if invocation == 'default' else invocation),
                              deployment=self.deployment, roles=self.roles, roots=self.roots,
                              transport=self.transport, ledger=ledger)

    def ledger(self):
        """A fresh connection to one disposable configuration ledger."""
        ledger = acceptance.Ledger(self.base / 'state' / 'configuration.sqlite3')
        self.addCleanup(ledger.close)
        return ledger


class Definition(unittest.TestCase):
    def test_installed_definition_is_the_conversion_of_the_pinned_bootstrap(self):
        digest = validator_binding.check_definition()
        installed = (validator_binding.INSTALL / validator_binding.DEFINITION).read_bytes()
        self.assertEqual(digest, hashlib.sha256(installed).hexdigest())
        # The installed validator adds the supported native policy to its pinned instructions.
        self.assertEqual(set(re.findall(r'^([a-z-]+):', installed.decode(), re.M)),
                         {'name', 'description', 'instructions', 'tool-policy'})
        self.assertIn(b'tool-policy: "read-only"', installed)

    def test_legacy_assessment_asset_keeps_its_original_bytes(self):
        self.assertEqual(validator_binding.ASSESSMENT, 'workflows/assess.yml')
        self.assertEqual(hashlib.sha256((validator_binding.INSTALL / validator_binding.ASSESSMENT).read_bytes()).hexdigest(),
                         '0ffc1c80b404b10826dc323f032ffe3d7d7352ade7e3fa5da35039d508ef902d')

    def test_assessment_workflow_runs_the_literal_definition_without_skills(self):
        import yaml
        legacy = yaml.safe_load((validator_binding.INSTALL / validator_binding.ASSESSMENT).read_text())
        validation = yaml.safe_load((validator_binding.INSTALL / validator_binding.VALIDATION).read_text())
        clarification = yaml.safe_load((validator_binding.INSTALL / validator_binding.CLARIFICATION).read_text())
        for mode, document in [('validate', validation), ('clarify', clarification)]:
            self.assertEqual(set(document['jobs']), {mode})
            self.assertNotIn('if', document['jobs'][mode])
            original = {key: value for key, value in legacy['jobs'][mode].items() if key != 'if'}
            self.assertEqual(document['jobs'][mode], original)
            call = document['on']['workflow_call']
            self.assertNotIn('mode', call['inputs'])
            for spec in call['outputs'].values():
                self.assertIn('jobs.' + mode + '.', spec['value'])
        self.assertEqual(validation['schemas'], legacy['schemas'])
        step = validation['jobs']['validate']['steps'][0]
        self.assertEqual(step['uses'], 'agent/run')
        self.assertEqual(step['with']['agent'], validator_binding.DEFINITION.split('/', 1)[1])
        self.assertNotIn('skill', step['with'])
        self.assertEqual(step['with']['output'], {'format': 'json', 'repair-attempts': 0, 'schema': 'verdict'})


@unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW'),
                     'set CF_AGENT_WORKFLOW to a local agent-workflow clone with the pinned toolchain commit')
class EngineVocabulary(unittest.TestCase):
    """The mapped names against the engine source at the pinned unreleased toolchain commit."""

    def source(self, path):
        import importlib.util
        spec = importlib.util.spec_from_file_location('check_package_build',
                                                      Path(__file__).resolve().parents[1] / 'scripts/check_package_build.py')
        build_check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_check)
        return subprocess.run(['git', '-C', os.environ['CF_AGENT_WORKFLOW'], 'show',
                               f'{build_check.TOOLCHAIN_COMMIT}:{path}'],
                              check=True, capture_output=True, text=True).stdout

    def test_provider_fields_are_the_engine_provider_capabilities_record(self):
        body = re.search(r'type ProviderCapabilities struct \{(.*?)\n\}', self.source('pkg/workflows/context.go'), re.S)
        self.assertEqual(tuple(re.findall(r'json:"([a-z_]+)"', body.group(1))), validator_binding.ENGINE_PROVIDER_FIELDS)

    def test_mapped_contracts_are_engine_contracts(self):
        listed = re.search(r'func Capabilities\(\) \[\]string \{\s*return \[\]string\{([^}]*)\}',
                           self.source('pkg/workflows/application_actions.go')).group(1)
        constants = dict(re.findall(r'const (\w+) = "([^"]+)"', self.source('pkg/workflows/external_input.go')))
        self.assertIn('DurableExternalInputV1', [name.strip() for name in listed.split(',')])
        self.assertEqual(set(validator_binding.ENGINE_CAPABILITIES), {constants['DurableExternalInputV1']})
        profiles = dict(re.findall(r'const (\w+) = "([^"]+)"', self.source('pkg/clirunner/skill.go')))
        self.assertEqual((admission.CLAUDE_SKILL_PROFILE, admission.CLAUDE_CHILD_PROFILE,
                          admission.CODEX_SKILL_PROFILE),
                         (profiles['claudeSkillProfile'], profiles['claudeSkillChildProfile'],
                          profiles['codexSkillProfile']))
        policy = dict(re.findall(r'const (\w+) = "([^"]+)"',
                                 self.source('pkg/clirunner/native_task_policy.go')))
        self.assertEqual(semantic.VALIDATOR_POLICY_PROFILE, policy['claudeNativeReadOnlyProfile'])


def policy_receipt(**changes):
    return {'grant': {'mode': 'read-only', 'provider': 'claude-sdk',
                      'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
            'agent': 'agent-ref-1', 'invocation_id': 'message-original', 'task_attempt_id': 'attempt-original',
            'session_fingerprint': 'b' * 64, 'formatting_tool': True, **changes}


class ValidatorTask(Binding):
    def setUp(self):
        super().setUp()
        self.deployment['agents']['codex']['provider'] = 'claude-sdk'

    def engine(self, **outputs):
        return FakeEngine(succeeded(ACCEPTED, provider='claude-sdk', **outputs))

    def test_default_plan_needs_no_validator_or_policy_on_other_providers(self):
        self.deployment['agents']['codex']['provider'] = 'fixture-provider'
        engine = FakeEngine()
        result = self.admit(engine, invocation=None)
        self.assertEqual(result['preflight'], 'admitted')
        self.assertEqual(engine.calls, Counter(capabilities=1))


    def test_the_task_carries_the_assignment_and_exact_readable_bytes(self):
        engine = self.engine()
        self.admit(engine)
        [run] = engine.runs
        self.assertEqual(run['workflow'], validator_binding.VALIDATION)
        task = run['inputs']['input']['assignment']
        self.assertEqual(run['key'], task['claim'])
        self.assertEqual((task['role'], task['skills'], task['tools']), (admission.VALIDATOR_ROLE, [], 'read-only'))
        files = run['inputs']['input']['files']
        self.assertEqual(set(files), set(task['readable']))
        self.assertEqual(files['repository:AGENTS.md'], (self.repo / 'AGENTS.md').read_text())
        for key, text in files.items():
            self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), task['readable'][key], key)


    def test_engine_policy_admits_a_tool_free_validator(self):
        engine = self.engine(tool_policy=policy_receipt())
        result = self.admit(engine)
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual(result['assessment']['validator']['session_id'], 'agent-ref-1')


    def test_a_blocked_task_is_never_retained_so_each_fresh_preflight_runs_one(self):
        for _ in range(2):
            engine = self.engine()
            result = self.admit(engine, ledger=self.ledger())
            self.assertEqual(result['preflight'], 'blocked')
            self.assertEqual(engine.calls['run:validate'], 1)
        ledger = self.ledger()
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM acceptances').fetchone()[0], 0)

    def test_with_a_recorded_receipt_the_agent_run_reference_is_the_reused_evidence(self):
        # Fresh preflight reuses the original grant-bound reference and performs no validator run.
        engine = self.engine(tool_policy=policy_receipt())
        first = self.admit(engine, ledger=self.ledger())
        self.assertEqual(first['preflight'], 'admitted', first.get('error'))
        reference = first['assessment']['validator']['result_ref']
        self.assertTrue(reference.startswith('agent-run:'))
        fresh = FakeEngine()
        again = self.admit(fresh, ledger=self.ledger())
        self.assertEqual((again['preflight'], again['semantic']), ('admitted', 'accepted'))
        self.assertEqual(fresh.calls, Counter(capabilities=1))
        self.assertEqual(set(again['reuse']['reused'].values()), {reference})
        self.assertIn('native:' + reference, again['admission']['evidence_refs'])

    def test_original_claim_reconciles_its_retained_legacy_run_without_replacement(self):
        engine = self.engine()
        transport = validator_binding.EngineTransport(engine, self.roots)
        structural = admission.admit(request=copy.deepcopy(self.request), configuration=None,
            invocation=copy.deepcopy(self.invocation), deployment=self.deployment, roles=self.roles,
            roots=self.roots, transport=transport)
        self.assertEqual(structural['preflight'], 'semantic_required')
        task = semantic.assignment(structural, structural['admission']['request_id'], [],
                                   acceptance.plan(structural, None))
        legacy_inputs = {'mode': 'validate', **validator_binding.validate_inputs(task, self.roots)}
        original = {'workflow': validator_binding.ASSESSMENT, 'inputs': legacy_inputs,
                    'key': task['claim'], 'run_id': 'retained-legacy-run'}
        outcome = {'run_id': original['run_id'], **succeeded(ACCEPTED, provider='claude-sdk',
                                                          tool_policy=policy_receipt())(legacy_inputs)}
        retained = {original['key']: {'admission': original, 'outcome': outcome}}
        engine.runs.append(original)
        before = copy.deepcopy(retained)
        expected = validator_binding.session(task, outcome)
        # Fake-port contract only: the key selects an explicitly retained legacy
        # admission before the port considers a new workflow reference.
        def reconcile(workflow, inputs, key):
            self.assertIn(key, retained, 'unknown claim would require a forbidden replacement run')
            record = retained[key]
            self.assertEqual(workflow, validator_binding.VALIDATION)
            self.assertEqual(key, record['admission']['key'])
            self.assertEqual(record['admission']['workflow'], validator_binding.ASSESSMENT)
            self.assertEqual(record['admission']['inputs']['mode'], 'validate')
            self.assertEqual(inputs, {name: value for name, value in record['admission']['inputs'].items()
                                      if name != 'mode'})
            engine.calls['reconcile:legacy-assess'] += 1
            return copy.deepcopy(record['outcome'])
        engine.run = reconcile
        engine.calls.clear()
        result = self.admit(engine)
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual(result['assessment']['validator']['result_ref'], expected['result_ref'])
        self.assertEqual(result['assessment']['validator']['session_id'], expected['observation']['session_id'])
        self.assertEqual(retained, before)
        self.assertEqual(engine.runs, [before[task['claim']]['admission']])
        self.assertEqual(engine.calls, Counter(capabilities=1, inputs=1, **{'reconcile:legacy-assess': 1}))

    def test_drifted_readable_file_blocks_before_dispatch(self):
        drift = self.engine(tool_policy=policy_receipt())
        original = drift.capabilities

        def capabilities():
            # The guidance changes after structural admission read it.
            result = original()
            self.write(self.repo, 'AGENTS.md', 'Changed.\n')
            return result
        drift.capabilities = capabilities
        result = self.admit(drift)
        self.assertEqual((result['preflight'], result['semantic']), ('blocked', 'blocked'))
        self.assertEqual(result['error']['message'], 'validator session failed: BindingError')
        self.assertEqual(result['admission']['evidence_refs'][-1][:9], 'snapshot:')
        self.assertEqual(drift.runs, [])


class Gates(Binding):
    """Clarification through engine input gates, with scripted validator sessions."""

    def scripted(self, engine, *sessions):
        transport = validator_binding.EngineTransport(engine, self.roots)
        script = list(sessions)
        transport.validator_session = lambda task: script.pop(0)(task)
        return transport

    def test_clarification_opens_one_pinned_gate_and_its_answer_revises_the_proposal(self):
        engine = FakeEngine()
        result = self.admit(engine, transport=self.scripted(engine, verdict('needs_clarification',
                                                                            uncertainties=UNCERTAIN)))
        self.assertEqual((result['preflight'], result['gate']['gate_id']), ('waiting', 'gate-1'))
        [run] = engine.runs
        self.assertEqual((run['workflow'], run['key']), (validator_binding.CLARIFICATION, result['admission']['request_id']))
        self.assertEqual(run['inputs']['evidence_id'], result['assessment']['evidence_id'])
        self.assertEqual(run['inputs']['payload']['request_id'], result['admission']['request_id'])
        self.assertEqual(run['inputs']['payload']['assessment']['verdict']['uncertainties'], UNCERTAIN)
        # Interrupted: the pending gate is read back; no new run.
        again = self.admit(engine, transport=self.scripted(engine))
        self.assertEqual((again['preflight'], again['gate']['gate_id']), ('waiting', 'gate-1'))
        self.assertEqual(len(engine.runs), 1)
        engine.answer('gate-1', 'delivery-1', {'action': 'replace', 'path': PROMPT + '.text',
                                               'text': 'Keep the diff small; tests still apply.'})
        revised = self.admit(engine, transport=self.scripted(engine, verdict('accepted')))
        self.assertEqual((revised['preflight'], revised['semantic']), ('admitted', 'accepted'))
        self.assertEqual(revised['proposal']['invocation']['prompts'][0]['text'],
                         'Keep the diff small; tests still apply.')
        self.assertEqual(revised['clarifications'][0]['gate_id'], 'gate-1')

    def test_lost_clarification_response_resumes_the_engine_gate_without_a_new_task(self):
        engine = FakeEngine()
        run = engine.run

        def created_then_lost(workflow, inputs, key):
            run(workflow, inputs, key)
            raise ConnectionError('response lost after the engine opened the gate')
        engine.run = created_then_lost
        first = self.admit(engine, ledger=self.ledger(), transport=self.scripted(
            engine, verdict('needs_clarification', uncertainties=UNCERTAIN)))
        self.assertEqual((first['preflight'], first['error']['path']), ('blocked', 'gate'))
        engine.run = run
        # A fresh preflight reads the engine's pending gate back: no validator task and no second gate.
        again = self.admit(engine, ledger=self.ledger(), transport=self.scripted(engine))
        self.assertEqual((again['preflight'], again['gate']['gate_id']), ('waiting', 'gate-1'))
        self.assertEqual([item['workflow'] for item in engine.runs], [validator_binding.CLARIFICATION])
        engine.answer('gate-1', 'delivery-1', {'action': 'replace', 'path': PROMPT + '.text',
                                               'text': 'Keep the diff small; tests still apply.'})
        revised = self.admit(engine, ledger=self.ledger(), transport=self.scripted(engine, verdict('accepted')))
        self.assertEqual(revised['semantic'], 'accepted')
        # The accepted answer replays to the same revision; it is current, so nothing runs again.
        replayed = self.admit(engine, ledger=self.ledger(), transport=self.scripted(engine))
        self.assertEqual((replayed['semantic'], replayed['proposal']), ('accepted', revised['proposal']))
        self.assertEqual(len(engine.runs), 1)

    def test_invalidated_gates_are_skipped_and_unpinned_answers_block(self):
        engine = FakeEngine()
        self.admit(engine, transport=self.scripted(engine, verdict('needs_clarification', uncertainties=UNCERTAIN)))
        [gate] = engine.gates[next(iter(engine.gates))]
        gate['state'] = 'canceled'
        # A canceled question has no answer: the proposal is assessed and asked again.
        result = self.admit(engine, transport=self.scripted(engine, verdict('needs_clarification',
                                                                            uncertainties=UNCERTAIN)))
        self.assertEqual((result['preflight'], result['gate']['gate_id']), ('waiting', 'gate-2'))
        engine.answer('gate-2', 'delivery-2', {'action': 'reject'}, evidence_id='cfg_other')
        result = self.admit(engine, transport=self.scripted(engine))
        self.assertEqual((result['preflight'], result['error']['path']), ('blocked', 'gates'))
        self.assertIn('BindingError', result['error']['message'])


if __name__ == '__main__':
    unittest.main()
