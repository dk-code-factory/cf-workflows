"""Default public reply bridge. All engine ports are scripted; no remote effects."""
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_admission import Fixture
import test_installed_workflows as read_fixture
from cf_workflows import (admission, derived_package, dk_pr_feedback, dk_pr_fix, installed_dispatch,
    installed_recovery, installed_workflow_state, installed_workflows, recovery, runtime_package)

ENTRY = 'dk-pr-feedback-reply'
WORKFLOW = 'workflows/feedback-reply.yml'


class ReplyEngine(read_fixture.Engine):
    def package_identity(self, *, root):
        files, _ = derived_package._files(Path(root))
        host = {name: [mode, hashlib.sha256(raw).hexdigest()]
                for name, (mode, raw) in files.items() if name.startswith('host/')}
        return {**super().package_identity(root=root), 'skill': ENTRY, 'workflow': WORKFLOW,
                'host_digest': admission.digest(host)}

    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate'] = item['coordinate'].replace(read_fixture.installed_workflows.WORKFLOW, WORKFLOW, 1)
        value['identity'] = admission.digest({k: v for k, v in value.items() if k != 'identity'})
        return value

    def projection(self, workflow):
        value = super().projection(workflow)
        value['provenance']['skill'] = ENTRY
        return value


def generated_roundtrip(install, context, repository, state):
    """Executed in a fresh interpreter importing the staged runtime, not repository aliases."""
    install, repository, state = Path(install), Path(repository), Path(state)
    assert Path(installed_workflows.__file__).is_relative_to(install / 'host')
    case = SimpleNamespace(install=install, repo=repository, state=state,
        retained=state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(context['scope']))
    engine = ReplyEngine(case)
    entry = runpy.run_path(str(install / 'host/main.py'))['dispatch']
    first = entry(context, engine)
    assert first['status'] == 'complete', first
    assert entry(context, engine) == first
    assert engine.calls['start'] == engine.calls['configured'] == engine.calls['lookup'] == 1
    [reservation] = list((case.retained / 'workflows').glob('*.json'))
    saved = json.loads(reservation.read_bytes())
    assert saved['attempted'] and saved['workflow'] == engine.started[0]
    assert saved['binding']['request_inputs_digest'] == admission.digest(context['request']['inputs'])
    return {'first': first, 'workflow': engine.started[0], 'calls': dict(engine.calls),
            'runtime_origin': str(Path(installed_workflows.__file__)),
            'runtime_sha256': hashlib.sha256(Path(installed_workflows.__file__).read_bytes()).hexdigest(),
            'host_sha256': hashlib.sha256((install / 'host/main.py').read_bytes()).hexdigest(),
            'request': private_request_for_host(case, engine)}


def private_request_for_host(case, engine):
    reference = engine.started[0]['intent']['inputs']['request']
    [path] = list(case.state.rglob(Path(reference).name))
    return json.loads(path.read_bytes())


class ReplyCase(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installed')
        self.state = self.base / 'state'
        environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        environment.start()
        self.addCleanup(environment.stop)
        (self.repo / 'agents.yml').write_text('agent-runtime: selected\n')
        self.deployment['agents'] = {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}
        self.engine = ReplyEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.context = {'version': 1, 'skill': ENTRY, 'scope': {
            'version': 1, 'skill': ENTRY, 'request_id': 'original', 'workspace': str(self.repo),
            'original_root': str(self.install), 'original_digest': identity['digest'],
            'host_digest': identity['host_digest'], 'request_digest': '6' * 64},
            'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                'request': self.request, 'deployment': self.deployment, 'configuration': None, 'phase': 'run'}}}
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])

    def dispatch(self):
        return installed_dispatch.dispatch(self.context, self.engine)

    def refused(self, value):
        self.assertIn(value['status'], ('blocked', 'rejected'), value)
        self.assertNotIn('complete', value)

    def private_request(self):
        reference = self.engine.started[0]['intent']['inputs']['request']
        [path] = list(self.state.rglob(Path(reference).name))
        return json.loads(path.read_bytes())

    def saved_path(self):
        [path] = list((self.retained / 'workflows').glob('*.json'))
        return path


class ReplyCapture(ReplyCase):
    def test_default_has_no_authority_and_retains_original_responses_capture(self):
        self.engine.outputs = {'complete': False, 'provisional': False}
        result = self.dispatch()
        self.assertEqual(result['status'], 'settled', result)
        self.assertEqual(result['workflow_result']['outputs'], self.engine.outputs)
        self.assertEqual(set(self.engine.started[0]['intent']['inputs']), set(dk_pr_feedback.INPUTS))

    def test_full_original_projection_and_definition_bytes_are_preserved(self):
        before, _ = derived_package._files(self.install)
        with patch.object(dk_pr_fix, 'stage_request', wraps=dk_pr_fix.stage_request) as stage:
            self.assertEqual(self.dispatch()['status'], 'complete')
        prepared = stage.call_args.args[0]
        snapshot = prepared['snapshot']
        self.assertEqual([(s['kind'], s['phase']) for s in snapshot['plan']['stages']], [('responses', 'tasks')])
        self.assertEqual([t['adapter'] for t in snapshot['plan']['tasks']], ['reply-feedback'])
        self.assertEqual({key: snapshot['options'][key]['value'] for key in ('tasks', 'finalizers', 'reviewers')},
                         {'tasks': [{'stage': 'responses'}], 'finalizers': [], 'reviewers': []})
        self.assertEqual(snapshot['adapters']['reply-feedback']['assignment'],
                         admission.BASELINE_ADAPTERS['reply-feedback']['assignment'])
        self.assertTrue(snapshot['adapters']['reply-feedback']['assignment'].endswith(admission.REPLY_PROMPT))
        self.assertFalse(any(v['effective'] for v in snapshot['permissions'].values()))
        self.assertEqual(self.private_request()['authorizations'], {})
        [workflow] = self.engine.started
        inputs = workflow['intent']['inputs']
        self.assertEqual(inputs, prepared['inputs'])
        self.assertEqual(set(inputs), {'request', 'limits', 'permissions', 'ci', 'merge_method',
                                      'accounts', 'settings', 'resources', 'turns'})
        self.assertFalse(any(inputs['permissions'].values()))
        self.assertEqual(workflow['intent']['secret_refs'], {'github_token': 'CF_WORKFLOWS_GITHUB_TOKEN'})
        captured, _ = derived_package._files(Path(workflow['intent']['derived_root']))
        self.assertEqual({p: v for p, v in before.items() if p.startswith('workflows/')},
                         {p: v for p, v in captured.items() if p.startswith('workflows/')})
        descriptor = json.loads(captured['plugin.yaml'][1])
        self.assertEqual(next(s for s in descriptor['skills'] if s['name'] == ENTRY)['workflow'], WORKFLOW)
        import yaml
        original = yaml.safe_load(captured[WORKFLOW][1])['jobs']['feedback']['with']
        self.assertEqual((original['tasks'], original['finalizers'], original['reviewers']),
                         ([{'stage': 'responses'}], [], []))
        saved = derived_package.read(self.saved_path())
        self.assertTrue(saved['attempted'])
        self.assertEqual(saved['workflow'], workflow)
        self.assertEqual(saved['configured']['selected_runtime'], 'codex-app-server@0.173.0')
        self.assertEqual(saved['binding']['request_inputs_digest'], admission.digest(self.context['request']['inputs']))
        self.assertEqual(saved['binding']['pure']['inputs_digest'], read_fixture.installed_plans.inputs_digest(inputs))
        self.assertEqual(derived_package._files(self.install)[0], before)
        self.assertEqual((self.engine.calls['configured'], self.engine.calls['start']), (1, 1))


GRANTS = {'reply': {'request_id': 'reply-original', 'instruction': 'Answer the affected feedback.', 'source': 'chat:reply'},
          'resolve_thread': {'request_id': 'resolve-original', 'instruction': 'Resolve fully answered threads.',
                             'source': 'chat:resolve'}}


def authorize(case, *actions, options=None):
    case.request['authorizations'] = {action: copy.deepcopy(GRANTS[action]) for action in actions}
    case.context['request']['inputs']['invocation'] = {'permissions': {action: True for action in actions}}
    if options is not None:
        case.context['request']['inputs']['entry_inputs'] = {'options': options}



class ReplyAuthority(ReplyCase):
    def check_actions(self, actions, options=None):
        authorize(self, *actions, options=options)
        self.assertEqual(self.dispatch()['status'], 'complete')
        inputs = self.engine.started[0]['intent']['inputs']
        self.assertEqual({k for k, v in inputs['permissions'].items() if v},
                         {dict(reply='reply_to_feedback', resolve_thread='resolve_threads')[a] for a in actions})
        self.assertEqual(self.private_request()['authorizations'], {a: GRANTS[a] for a in actions})
        self.assertEqual(self.private_request()['instructions'], self.request['instructions'])

    def test_reply_only_never_authorizes_resolution(self):
        self.check_actions(('reply',))

    def test_reply_and_resolution_keep_separate_original_grants(self):
        self.check_actions(('reply', 'resolve_thread'))

    def test_resolution_only_does_not_infer_an_owed_reply(self):
        self.check_actions(('resolve_thread',))

    def test_false_resolution_option_with_reply_only_keeps_threads_open(self):
        self.check_actions(('reply',), {'resolve_answered_threads': False, 'reply_prompt': admission.REPLY_PROMPT})

    def test_configured_permissions_without_original_grants_supply_no_authority(self):
        self.context['request']['inputs']['configuration'] = self.configuration([
            self.scope('configured', 'personal', 'me', permissions={'reply': True, 'resolve_thread': True})])
        with patch.object(dk_pr_fix, 'stage_request', wraps=dk_pr_fix.stage_request) as stage:
            self.assertEqual(self.dispatch()['status'], 'complete')
        permissions = stage.call_args.args[0]['snapshot']['permissions']
        for action in GRANTS:
            self.assertTrue(permissions[action]['enabled'])
            self.assertFalse(permissions[action]['authorized'])
            self.assertFalse(permissions[action]['effective'])
        self.assertFalse(any(self.engine.started[0]['intent']['inputs']['permissions'].values()))
        self.assertEqual(self.private_request()['authorizations'], {})

    def test_disabled_permission_for_each_original_grant_refuses(self):
        for action in GRANTS:
            with self.subTest(action=action):
                self.request['authorizations'] = {action: GRANTS[action]}
                self.refused(self.dispatch())
                self.assertEqual(self.engine.calls, Counter())
                self.assertFalse(self.state.exists())

    def test_configured_prohibition_intersects_each_enabled_grant(self):
        for action in GRANTS:
            with self.subTest(action=action):
                authorize(self, action)
                self.context['request']['inputs']['configuration'] = self.configuration([
                    self.scope('deny', 'personal', 'me', options={'prohibitions': [action]})])
                value = self.dispatch()
                self.refused(value)
                self.assertIn('prohibition', str(value))
                self.assertEqual(self.engine.calls, Counter())
                self.assertFalse(self.state.exists())


class ReplyRefusals(ReplyCase):
    def assert_pre_effect(self):
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls, Counter())
        self.assertFalse(self.state.exists())

    def test_foreign_grant_and_invocation_actions_refuse(self):
        self.request['authorizations'] = {'push': GRANTS['reply']}
        self.assert_pre_effect()
        self.request['authorizations'] = {}
        self.context['request']['inputs']['invocation'] = {'permissions': {'push': True}}
        self.assert_pre_effect()

    def test_transport_guard_refuses_foreign_effective_authority_from_original_preparation(self):
        request = {**self.request, 'authorizations': {'push': GRANTS['reply']}}
        invocation = {'permissions': {'push': True}, 'options': dk_pr_feedback.preset(ENTRY)}
        transport = installed_workflows.FeedbackReplyTransport(self.context, self.engine, install=self.install,
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install}, retained_root=self.retained)
        prepared = admission._prepare(request, None, invocation, self.deployment,
            dk_pr_fix.role_catalog(self.install), {'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install},
            read_asset=transport.read_asset)
        self.assertTrue(prepared['effective_permissions']['push']['effective'])
        self.assertFalse(prepared['semantic_required'])
        with self.assertRaisesRegex(admission.AdmissionError, 'only reply and resolve_thread permissions'):
            transport._check_prepared(prepared)
        self.assertEqual(self.engine.calls, Counter())
        self.assertFalse(self.state.exists())

    def test_false_resolution_option_refuses_resolution_grant(self):
        authorize(self, 'reply', 'resolve_thread', options={'resolve_answered_threads': False})
        self.assert_pre_effect()

    def test_custom_blank_nonboolean_unknown_options_refuse(self):
        for options in ({'reply_prompt': 'custom'}, {'reply_prompt': ' '}, {'resolve_answered_threads': 1},
                        {'resolve_answered_threads': 'true'}, {'unknown': True}):
            with self.subTest(options=options):
                self.context['request']['inputs']['entry_inputs'] = {'options': options}
                self.assert_pre_effect()

    def test_forged_tasks_adapters_and_controls_refuse(self):
        for invocation in ({'options': {'tasks': []}}, {'adapters': {}}, {'tasks': [{'stage': 'responses'}]}):
            with self.subTest(invocation=invocation):
                self.context['request']['inputs']['invocation'] = invocation
                self.assert_pre_effect()
        self.context['request']['inputs'].pop('invocation')
        self.context['request']['inputs']['entry_inputs'] = {'controls': {'turns': 1}}
        self.assert_pre_effect()

    def test_custom_supplied_skill_and_unsupported_runtime_refuse(self):
        shutil.copytree(self.skills_root / 'lint', self.repo / 'lint')
        supplied = self.skill(root='repository')
        invocation = {'skills': [supplied], 'options': {'tasks': [{'task': 'address-feedback', 'skill': 'lint-skill'}]}}
        self.context['request']['inputs']['invocation'] = invocation
        self.assert_pre_effect()
        self.deployment['agents']['selected']['execution'] = {'mode': 'local'}
        transport = installed_workflows.FeedbackReplyTransport(self.context, self.engine, install=self.install,
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install}, retained_root=self.retained)
        prepared = admission._prepare(self.request, None, invocation, self.deployment,
            dk_pr_fix.role_catalog(self.install), {'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.install},
            read_asset=transport.read_asset)
        self.assertEqual(prepared['custom']['skills'], ['lint-skill'])
        self.assertEqual(prepared['skills']['lint-skill']['sha256'], supplied['sha256'])
        self.assertEqual(prepared['profiles'], {'selected': {admission.CODEX_SKILL_PROFILE}})
        with self.assertRaisesRegex(admission.AdmissionError, 'feedback-reply preset accepts no custom inputs'):
            transport._check_prepared(prepared)
        self.context['request']['inputs'].pop('invocation')
        self.deployment['agents']['selected']['provider'] = admission.CLAUDE_PROVIDER
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['configured'], 0)
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(list(self.state.rglob('workflows/*.json')))
        self.assertFalse(list(self.state.rglob('requests/*.json')))

    def test_original_source_or_host_scope_mismatch_refuses_before_capture_directories(self):
        for field in ('original_digest', 'host_digest'):
            original = self.context['scope'][field]
            self.context['scope'][field] = 'a' * 64
            with self.subTest(field=field), patch.object(derived_package, 'stage', wraps=derived_package.stage) as capture:
                self.assert_pre_effect()
                capture.assert_not_called()
            self.context['scope'][field] = original

    def test_missing_result_api_refuses_before_state(self):
        self.engine.read_workflow_result = None
        self.assert_pre_effect()

    def test_configured_refusal_keeps_unattempted_original(self):
        self.engine.configured = {'bound': False}
        self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['configured'], 1)
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(derived_package.read(self.saved_path())['attempted'])
        self.assertFalse(list(self.state.rglob('requests/*.json')))

    def test_oversized_record_refuses_before_configured_start_and_private_staging(self):
        self.engine.pure_padding = 1000000
        with patch.object(dk_pr_fix, 'stage_request', wraps=dk_pr_fix.stage_request) as stage:
            self.refused(self.dispatch())
        stage.assert_not_called()
        self.assertEqual(self.engine.calls['configured'], 0)
        self.assertEqual(self.engine.calls['start'], 0)
        self.assertFalse(list((self.retained / 'workflows').glob('*.json')))


class ReplyResults(ReplyCase):
    def pair(self, complete, provisional):
        self.engine.outputs = {'complete': complete, 'provisional': provisional}
        result = self.dispatch()
        self.assertEqual(result['status'], 'complete' if complete else 'settled', result)
        self.assertEqual((result['complete'], result['provisional']), (complete, provisional))
        self.assertEqual(set(result['workflow_result']['outputs']), {'complete', 'provisional'})
        self.assertNotIn('ready', result)
        self.assertNotIn('clean_review', result)

    def test_false_false_settles_without_completion(self):
        self.pair(False, False)

    def test_false_true_preserves_provisional(self):
        self.pair(False, True)

    def test_true_false_preserves_completion(self):
        self.pair(True, False)

    def test_extra_missing_integer_string_and_incompatible_outputs_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        invalid = [{'complete': True}, {'provisional': False}, {'complete': True, 'provisional': False, 'ready': True},
                   {'complete': 1, 'provisional': False}, {'complete': True, 'provisional': 0},
                   {'complete': 'true', 'provisional': False}, {'complete': False, 'provisional': 'false'},
                   {'complete': True, 'provisional': True}]
        for outputs in invalid:
            with self.subTest(outputs=outputs):
                self.engine.outputs = outputs
                self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_wrong_run_root_skill_workflow_host_package_provenance_plan_lifecycle_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        mutations = [lambda v: v.update(plan_identity='7' * 64),
            lambda v: v['workflow'].update(run_id='8' * 32),
            lambda v: v['workflow']['package'].update(workflow='workflows/main.yml'),
            lambda v: v['workflow']['package'].update(skill='dk-pr-feedback-read'),
            lambda v: v['workflow']['package'].update(digest='9' * 64),
            lambda v: v['workflow']['package'].update(host_digest='9' * 64),
            lambda v: v['workflow']['provenance'].update(source_digest='9' * 64),
            lambda v: v['workflow']['provenance'].update(workspace_digest='9' * 64),
            lambda v: v['workflow']['provenance'].update(request_digest='9' * 64),
            lambda v: v['workflow']['provenance'].update(host_digest='9' * 64),
            lambda v: v['workflow']['provenance'].update(skill='dk-pr-feedback-read'),
            lambda v: v.update(terminal=False), lambda v: v.update(succeeded=False),
            lambda v: v.update(unexpected=True)]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.engine.mutate = mutate
                self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)

    def test_running_gates_and_terminal_unreadable_omit_application_outputs(self):
        self.engine.ready, self.engine.status = False, 'running'
        waiting = self.dispatch()
        self.assertEqual(waiting['status'], 'waiting', waiting)
        self.assertIn('gates', waiting)
        self.assertNotIn('complete', waiting)
        self.assertNotIn('outputs', waiting['workflow_result'])
        self.engine.status = 'canceled'
        blocked = self.dispatch()
        self.assertEqual(blocked['status'], 'blocked', blocked)
        self.assertNotIn('outputs', blocked['workflow_result'])
        self.assertNotIn('complete', blocked)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_wrong_gate_binding_refuses(self):
        self.engine.ready, self.engine.status = False, 'running'
        original = self.engine.read_workflow_gates
        def changed(**args):
            value = original(**args)
            value['session']['provenance']['skill'] = 'dk-pr-feedback-address'
            return value
        with patch.object(self.engine, 'read_workflow_gates', side_effect=changed):
            self.refused(self.dispatch())
        self.assertEqual(self.engine.calls['start'], 1)


class ReplyReentry(ReplyCase):
    def test_lost_start_ack_finds_original_without_restarting(self):
        authorize(self, 'reply')
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        raw = self.saved_path().read_bytes()
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.saved_path().read_bytes(), raw)
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured'], self.engine.calls['lookup']), (1, 1, 1))

    def test_absent_original_lookup_never_replaces_uncertain_start(self):
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = False
        raw = self.saved_path().read_bytes()
        self.assertTrue(self.dispatch()['uncertain'])
        self.assertEqual(self.saved_path().read_bytes(), raw)
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_result_read_failure_keeps_attempted_original(self):
        with patch.object(self.engine, 'read_workflow_result', side_effect=RuntimeError('unavailable')):
            self.refused(self.dispatch())
        self.assertTrue(derived_package.read(self.saved_path())['attempted'])
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_current_config_and_installation_are_not_readmitted(self):
        authorize(self, 'reply')
        self.assertEqual(self.dispatch()['status'], 'complete')
        (self.repo / 'agents.yml').write_text('agent-runtime: replaced\n')
        leaf = self.install / 'workflows/agents/leaf.yaml'
        leaf.write_bytes(leaf.read_bytes() + b'\n# current replacement\n')
        with patch.object(self.engine, 'inspect_workflow_pure_v1', side_effect=AssertionError('fresh preparation')), \
             patch.object(installed_workflows.FeedbackReplyTransport, 'verify_installation', side_effect=AssertionError('fresh installation')):
            self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (1, 1))

    def test_changed_original_request_grant_or_default_equivalent_options_refuse(self):
        authorize(self, 'reply')
        self.assertEqual(self.dispatch()['status'], 'complete')
        original = copy.deepcopy(self.context['request']['inputs'])
        raw = self.saved_path().read_bytes(); calls = self.engine.calls.copy()
        for change in ('request', 'grant', 'options'):
            self.context['request']['inputs'] = copy.deepcopy(original)
            inputs = self.context['request']['inputs']
            if change == 'request':
                inputs['request']['instructions'] += 'changed'
            elif change == 'grant':
                inputs['request']['authorizations']['reply']['source'] = 'chat:other'
            else:
                inputs['entry_inputs'] = {'options': {'reply_prompt': admission.REPLY_PROMPT}}
            with self.subTest(change=change):
                self.refused(self.dispatch())
                self.assertEqual(self.saved_path().read_bytes(), raw)
                self.assertEqual(self.engine.calls, calls)

    def test_retained_runtime_definition_output_and_capture_mutations_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        path = self.saved_path(); raw = path.read_bytes(); calls = self.engine.calls.copy()
        mutations = [lambda v: v['configured'].update(selected_runtime='replacement'),
            lambda v: v['binding']['pure'].update(sources_digest='7' * 64, identity='8' * 64),
            lambda v: (v['binding']['pure']['boundaries'][0].update(identity='7' * 64),
                       v['binding']['pure'].update(identity='8' * 64)),
            lambda v: v['binding']['pure'].update(outputs_digest='7' * 64),
            lambda v: v['workflow']['intent']['inputs'].update(tasks=[]),
            lambda v: v['workflow']['intent'].update(derived_root=str(self.base / 'foreign'))]
        for mutate in mutations:
            value = json.loads(raw); mutate(value); changed = admission.canonical(value); path.write_bytes(changed)
            with self.subTest(mutation=mutate):
                self.refused(self.dispatch())
                self.assertEqual(path.read_bytes(), changed)
                self.assertEqual(self.engine.calls, calls)
        path.write_bytes(raw)

    def test_missing_original_retained_package_refuses_without_regeneration(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        original = Path(self.engine.started[0]['intent']['derived_root'])
        shutil.rmtree(original)
        raw = self.saved_path().read_bytes(); calls = self.engine.calls.copy()
        self.refused(self.dispatch())
        self.assertFalse(original.exists())
        self.assertEqual(self.saved_path().read_bytes(), raw)
        self.assertEqual(self.engine.calls, calls)


class ReplyGenerated(ReplyCase):
    def test_codex_host_dispatches_staged_runtime_and_retains_original_reply(self):
        self.generated('codex')

    def test_claude_host_dispatches_staged_runtime_and_retains_original_reply(self):
        self.generated('claude')

    def generated(self, host):
        authorize(self, 'reply', options={'resolve_answered_threads': False})
        read_fixture.FeedbackRead.generated_host(self, host)
        self.context['scope']['host_digest'] = ReplyEngine(self).package_identity(root=self.install)['host_digest']
        self.retained = self.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(self.context['scope'])
        context = self.base / ('context-' + host + '.json')
        context.write_bytes(admission.canonical(self.context))
        source = Path(__file__).resolve().parents[1]
        environment = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'XDG_STATE_HOME': str(self.state),
            'PYTHONPATH': os.pathsep.join((str(self.install / 'host'), str(source / 'tests'), str(source)))}
        code = ('import json,sys,cf_workflows.installed_workflows; from test_installed_feedback_reply import generated_roundtrip; '
                'print(json.dumps(generated_roundtrip(sys.argv[1],json.load(open(sys.argv[2])),sys.argv[3],sys.argv[4])))')
        result = subprocess.run([sys.executable, '-B', '-c', code, str(self.install), str(context),
                                 str(self.repo), str(self.state)], env=environment, cwd=self.base,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value['runtime_sha256'], hashlib.sha256(Path(installed_workflows.__file__).read_bytes()).hexdigest())
        self.assertTrue(Path(value['runtime_origin']).is_relative_to(self.install / 'host'))
        self.assertEqual(value['host_sha256'], hashlib.sha256((self.install / 'host/main.py').read_bytes()).hexdigest())
        self.assertEqual(value['workflow']['intent']['scope']['skill'], ENTRY)
        self.assertEqual(set(value['workflow']['intent']['inputs']), set(dk_pr_feedback.INPUTS))
        self.assertEqual({k for k, v in value['workflow']['intent']['inputs']['permissions'].items() if v}, {'reply_to_feedback'})
        self.assertEqual(value['request']['authorizations'], {'reply': GRANTS['reply']})
        self.assertEqual(value['first']['workflow_result']['outputs'], {'complete': True, 'provisional': False})
        self.assertEqual(self.context['request']['inputs']['entry_inputs']['options'], {'resolve_answered_threads': False})

    def test_staged_source_and_host_changes_refuse_before_new_state(self):
        for target in ('original', 'source-record', 'host'):
            with self.subTest(target=target):
                read_fixture.FeedbackRead.generated_host(self, 'codex')
                self.engine = ReplyEngine(self)
                if target == 'original':
                    path = self.install / 'workflows/agents/leaf.yaml'
                    path.write_bytes(path.read_bytes() + b'\n# altered source\n')
                elif target == 'source-record':
                    path = self.install / 'host/cf_workflows/source-installation.json'
                    value = json.loads(path.read_bytes()); value['files']['workflows/agents/leaf.yaml'] = '0' * 64
                    path.write_bytes(admission.canonical(value))
                else:
                    path = self.install / 'host/main.py'
                    path.write_bytes(path.read_bytes() + b'\n# altered host\n')
                identity = self.engine.package_identity(root=self.install)
                self.context['scope']['original_digest'] = identity['digest']
                self.refused(self.dispatch())
                self.assertEqual(self.engine.calls, Counter())
                self.assertFalse(self.state.exists())
                shutil.rmtree(self.install)


class ReplyRecovery(ReplyCase):
    def test_actual_audit_backup_archive_restore_keeps_original_and_journal_bytes(self):
        authorize(self, 'reply', 'resolve_thread')
        self.engine.raise_start = True
        self.assertTrue(self.dispatch()['uncertain'])
        original = copy.deepcopy(self.engine.started[0]); before = self.engine.calls.copy()
        request = self.private_request()
        [request_path] = list(self.state.rglob(Path(original['intent']['inputs']['request']).name))
        namespace = request_path.parent.parent
        # Initialize the real nonterminal journals. No reply receipt or completion is fabricated.
        import dk_pr_fix as helper_fixtures  # noqa: F401 (adds the checked-in helpers to sys.path)
        from prfix import core, feedback
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(namespace)}):
            with core.Ledger(self.repo, request['logical_run'], request['pr']) as ledger:
                ledger.reserve('review_cycles', 'original-pending-response', 5)
                ledger.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                ledger.db.execute('PRAGMA journal_mode=DELETE')
            journal = feedback.Ledger(feedback.ledger_path(namespace, request['logical_run']),
                                      logical_run=request['logical_run'], pr=core.identity(request['pr']))
            journal.close()
        original_files = {p.relative_to(self.state): p.read_bytes() for p in self.state.rglob('*') if p.is_file() and
                          not p.name.endswith(('.lock', '.sqlite'))}
        import sqlite3
        def journal_rows(path):
            with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
                return list(db.iterdump())
        original_journals = {p.relative_to(self.state): journal_rows(p) for p in namespace.rglob('*.sqlite')}
        found = recovery.audit(self.state / 'cf-workflows')
        self.assertIn('installed_workflow', found['files'].values())
        backup = self.base / 'reply-backup'
        recovery.backup(self.state, backup, install=self.install)
        recovery.audit(backup / 'state', archive=True)
        shutil.rmtree(self.state)
        recovery.restore(backup, self.state, install=self.install)
        recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.engine.calls, before)
        for relative, raw in original_files.items():
            with self.subTest(path=relative):
                self.assertEqual((self.state / relative).read_bytes(), raw)
        for relative, rows in original_journals.items():
            self.assertEqual(journal_rows(self.state / relative), rows)
        self.engine.found = False
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = True
        self.assertEqual(self.dispatch()['status'], 'complete')
        self.assertEqual(self.engine.started, [original])
        self.assertEqual(self.engine.calls['configured'], 1)
        self.assertEqual(self.private_request()['authorizations'], GRANTS)


class ReplyRecoveryRefusals(ReplyCase):
    def test_receipt_workflow_skill_host_key_and_digest_substitutions_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        [receipt] = list((self.retained / 'packages').glob('*.json'))
        raw = receipt.read_bytes(); before = self.engine.calls.copy()
        mutations = [lambda v: v['identity'].update(workflow='workflows/feedback-read.yml'),
            lambda v: v['identity'].update(workflow='workflows/feedback-address.yml'),
            lambda v: v['identity'].update(workflow='workflows/main.yml'),
            lambda v: v['identity'].update(skill='dk-pr-feedback-read'),
            lambda v: v['identity'].update(skill='dk-pr-feedback-address'),
            lambda v: v['identity'].update(skill='dk-pr-fix'),
            lambda v: v['identity'].update(skill='unknown'),
            lambda v: v['identity'].update(host_digest='a' * 64),
            lambda v: v['identity'].update(digest='a' * 64), lambda v: v.update(key='a' * 64)]
        for number, mutate in enumerate(mutations):
            value = json.loads(raw); mutate(value); changed = admission.canonical(value); receipt.write_bytes(changed)
            with self.subTest(mutation=mutate), self.assertRaises(recovery.RecoveryError):
                recovery.audit(self.state / 'cf-workflows')
            destination = self.base / ('refused-backup-' + str(number))
            with self.assertRaises(recovery.RecoveryError):
                recovery.backup(self.state, destination, install=self.install)
            self.assertFalse(destination.exists())
            self.assertEqual(receipt.read_bytes(), changed)
        receipt.write_bytes(raw); receipt.unlink()
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        receipt.write_bytes(raw)
        self.assertEqual(self.engine.calls, before)

    def test_outer_scope_and_reservation_substitutions_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        outer = self.retained / 'outer-request.json'; workflow = self.saved_path()
        raw_outer, raw_workflow = outer.read_bytes(), workflow.read_bytes()
        calls = self.engine.calls.copy()
        for field in ('skill', 'original_digest', 'host_digest', 'request_digest'):
            value = json.loads(raw_outer)
            value['scope'][field] = 'unknown' if field == 'skill' else 'a' * 64
            changed = admission.canonical(value); outer.write_bytes(changed)
            with self.subTest(field=field), self.assertRaises(recovery.RecoveryError):
                recovery.audit(self.state / 'cf-workflows')
            self.assertEqual(outer.read_bytes(), changed)
        outer.write_bytes(raw_outer)
        value = json.loads(raw_workflow); value['workflow']['intent']['derived_root'] = str(self.base / 'foreign')
        workflow.write_bytes(admission.canonical(value))
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        self.assertEqual(self.engine.calls, calls)

    def test_changed_closure_descriptor_symlink_and_mode_refuse(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        root = Path(self.engine.started[0]['intent']['derived_root'])
        calls = self.engine.calls.copy()
        for target in ('closure.json', 'plugin.yaml', 'workflows/feedback-reply.yml'):
            path = root / target; raw = path.read_bytes(); mode = path.stat().st_mode & 0o777
            if target.endswith('.json'):
                value = json.loads(raw); value['files'].pop('workflows/feedback-reply.yml'); changed = admission.canonical(value)
            elif target.endswith('.yaml'):
                value = json.loads(raw)
                next(s for s in value['skills'] if s['name'] == ENTRY)['workflow'] = 'workflows/feedback-read.yml'
                changed = admission.canonical(value)
            else:
                changed = raw + b'\n# altered workflow\n'
            path.write_bytes(changed)
            with self.subTest(target=target), self.assertRaises(recovery.RecoveryError):
                recovery.audit(self.state / 'cf-workflows')
            self.assertEqual(path.read_bytes(), changed)
            path.write_bytes(raw); path.chmod(mode)
        path = root / WORKFLOW; raw = path.read_bytes(); mode = path.stat().st_mode & 0o777
        outside = self.base / 'outside'; outside.write_bytes(raw)
        path.unlink(); path.symlink_to(outside)
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        self.assertTrue(path.is_symlink())
        path.unlink(); path.write_bytes(raw); path.chmod(mode)
        directory_mode = (root / 'workflows').stat().st_mode & 0o777
        (root / 'workflows').chmod(0o4755)
        with self.assertRaises(recovery.RecoveryError):
            recovery.audit(self.state / 'cf-workflows')
        (root / 'workflows').chmod(directory_mode)
        path.chmod(0o4644)
        with self.assertRaises(recovery.RecoveryError):
            recovery.backup(self.state, self.base / 'unsafe-mode-backup', install=self.install)
        self.assertFalse((self.base / 'unsafe-mode-backup').exists())
        path.chmod(mode)
        self.assertEqual(self.engine.calls, calls)

    def test_archive_corrupt_package_refuses_before_restore_publication(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        backup = self.base / 'reply-backup'
        recovery.backup(self.state, backup, install=self.install)
        [receipt] = list((backup / 'state/installed-sessions' / self.retained.name / 'packages').glob('*.json'))
        captured = receipt.with_suffix('') / WORKFLOW
        captured.write_bytes(captured.read_bytes() + b'\n# archive corruption\n')
        target = self.base / 'refused-restore'; before = self.engine.calls.copy()
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(backup, target, install=self.install)
        self.assertFalse((target / 'cf-workflows').exists())
        self.assertEqual(self.engine.calls, before)

    def test_reply_is_not_a_configuration_session_or_semantic_index(self):
        self.assertEqual(self.dispatch()['status'], 'complete')
        scope = copy.deepcopy(self.context['scope'])
        session = {'intent': {'scope': scope, 'derived_root': self.engine.started[0]['intent']['derived_root'],
            'derived_digest': 'a' * 64, 'inputs': {}}, 'correlation_key': 'original', 'purpose': 'configuration',
            'result_workflow': 'workflows/configure-explain.yml', 'result_job': 'explain', 'result_step': 'session',
            'expected_pure_identity': 'a' * 64}
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported installed session skill'):
            installed_recovery.session(session, False, self.retained, scope)
        import sqlite3
        from cf_workflows.installed_semantics import INDEX_SCHEMA
        database = sqlite3.connect(':memory:')
        self.addCleanup(database.close)
        for statement in INDEX_SCHEMA.values():
            database.execute(statement)
        database.execute('PRAGMA user_version=1')
        database.execute('INSERT INTO request_scope VALUES(1,?)', (admission.canonical(scope).decode(),))
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported installed semantic skill'):
            installed_recovery.index(database, self.retained, scope)
