"""Skill declaration, binding and evidence rules using in-memory values only.

Provider observations are data supplied to the consumer. These tests start no
engine/session and perform no structural admission, file capture or staging.
"""
from collections import Counter
import copy
import hashlib
import unittest

from cf_workflows import admission, skills

SKILL_MD = '---\nname: lint\ndescription: Lint the change.\n---\nUse [rules](refs/rules.md).\n'
CHILD = {'name': 'review', 'prompt': 'Review the retained reference and return the full result.',
         'description': 'Review retained reference', 'resources': ['refs/rules.md']}
CODEX_ROOT = '/engine/retained/plan-1'


class Gateway:
    """Fake provider gateway: each session records its loaded skills and emits provider-native events.

    It produces the engine's session records; any other operation fails without
    a live fallback.
    """

    def __init__(self, provider, binding, body=SKILL_MD):
        self.provider, self.binding, self.body = provider, binding, body
        self.calls = Counter()

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        raise AssertionError('unconfigured fixture operation: ' + name)

    def locator(self, name):
        """Where the engine registers a skill: its Claude plugin command or the retained Codex entry."""
        return skills.qualified(name) if self.provider == 'claude' else f'{CODEX_ROOT}/skills/{name}/SKILL.md'

    def session(self, continuation='new', loaded=None, invoke=True, children=(), outcome='completed',
                invoked=None, nested=False, locator=None, body=None, arguments=None, controls=None,
                succeeded=True, fragment=None):
        self.calls['session'] += 1
        session = f'{self.provider}-session-{self.calls["session"]}'
        skill = self.binding['skills'][0] if self.binding['skills'] else None
        if loaded is None:
            loaded = [{'name': skill['name'], 'sha256': skill['sha256']}] if skill else []
        loaded = [{'locator': self.locator(item['name']), **item} for item in loaded]
        name = invoked or (skill['name'] if skill else 'lint')
        locator = locator or self.locator(name)
        events = []
        if self.provider == 'codex':
            # The typed skill input is only a request; the native fragment is the evidence.
            events.append({'method': 'turn/start', 'params': {'input': [
                {'type': 'text', 'text': 'Perform the assignment.'}, {'type': 'skill', 'name': name, 'path': locator}]}})
            if invoke:
                text = f'<skill>\n<name>{name}</name>\n<path>{locator}</path>\n{body or self.body}\n</skill>'
                item = {'type': 'message', 'role': 'user', 'id': session + '-fragment',
                        'content': [{'type': 'input_text', 'text': text}],
                        'internal_chat_message_metadata_passthrough': {
                            'turn_id': 'turn-1', 'content_item_kinds': [skills.CODEX_SKILL_KIND],
                            'content_item_metadata': [{'provenance': {'type': 'skills'}}]}}
                params = {'threadId': session, 'turnId': 'turn-1', 'item': item}
                if fragment:
                    fragment(params)
                events.append({'method': 'item/completed', 'params': params})
            for number, (agent_type, _) in enumerate(children, 1):
                events.append({'method': 'item/completed', 'params': {'threadId': session, 'item': {
                    'type': 'collabAgentToolCall', 'id': f'call-{number}', 'tool': 'spawnAgent',
                    'senderThreadId': session, 'receiverThreadIds': [f'{session}-child'], 'agentType': agent_type}}})
        else:
            if invoke:
                call = f'{session}-skill'
                selected = arguments if arguments is not None else (skill['arguments'] if skill else '')
                events.append({'type': 'assistant', 'parent_tool_use_id': None, 'message': {'content': [
                    {'type': 'tool_use', 'id': call, 'name': 'Skill',
                     'input': {'skill': locator, **({'args': selected} if selected else {})}}]}})
                if succeeded is not None:
                    events.append({'type': 'user', 'tool_use_result': {'success': succeeded, 'commandName': locator},
                                   'message': {'content': [{'type': 'tool_result', 'tool_use_id': call,
                                                            'is_error': not succeeded}]}})
            for number, (agent_type, result) in enumerate(children, 1):
                tool = f'{session}-agent-{number}'
                call = {'subagent_type': agent_type, 'prompt': CHILD['prompt'], 'description': CHILD['description'],
                        'run_in_background': False, **(controls or {})}
                events.append({'type': 'assistant', 'parent_tool_use_id': 'outer' if nested else None,
                               'message': {'content': [{'type': 'tool_use', 'id': tool, 'name': 'Agent',
                                                        'input': call}]}})
                events.append({'type': 'system', 'subtype': 'task_started', 'task_id': tool + '-task',
                               'tool_use_id': tool})
                events.append({'type': 'assistant', 'parent_tool_use_id': tool,
                               'message': {'content': [{'type': 'text', 'text': 'child work'}]}})
                if result in ('completed', 'failed'):
                    events.append({'type': 'system', 'subtype': 'task_notification', 'task_id': tool + '-task',
                                   'status': result})
        return {'schema_version': 1, 'kind': 'session_observation', 'source': 'engine', 'provider': self.provider,
                'occurrence': self.binding['occurrence'], 'binding': self.binding['binding'], 'session': session,
                'continuation': continuation, 'loaded': loaded, 'events': events, 'outcome': outcome}


def declared_skill(children=False):
    """Literal normalized declaration at the admission/evidence boundary."""
    return {'id': 'lint-skill', 'name': 'lint', 'root': 'skills', 'path': 'lint',
            'entry': 'SKILL.md', 'sha256': 'a' * 64,
            'files': {'SKILL.md': hashlib.sha256(SKILL_MD.encode()).hexdigest(), 'refs/rules.md': 'b' * 64},
            'resources': ['refs/rules.md'], 'arguments': '',
            'children': ([{**copy.deepcopy(CHILD), 'type': 'aw-child-review', 'tools': ['Read'],
                'model': 'inherit', 'max_turns': 2, 'max_calls': 1, 'background': False}] if children else [])}


def session_binding(selected=True, children=False):
    selected_skill = declared_skill(children)
    return {'occurrence': 'unit-review-occurrence', 'binding': 'c' * 64, 'writes': False,
        'skills': [selected_skill] if selected else [],
        'controls': {'skill_tool': selected, 'agent_tool': selected and children,
                    'agent_types': ['aw-child-review'] if selected and children else []},
        'evidence': ({'invocation': 'lint', 'children': selected_skill['children'], 'outcome': 'completed'}
                     if selected else None)}


def admitted_snapshot(selected=True, children=False):
    tasks = []
    for number, (adapter, kind) in enumerate((('read-feedback', 'read'), ('assess-scope', 'read'),
                                            ('review', 'review'), ('review', 'review'))):
        tasks.append({'id': 'task_' + str(number + 1), 'adapter': adapter, 'phase': 'tasks',
            'kind': kind, 'writes': False, 'instructions': None, 'definition': 'leaf',
            'path': 'invocation.options.tasks[' + str(number) + ']',
            'skill': 'lint-skill' if selected and number == 2 else None})
    return {'structural': 'accepted', 'snapshot': {'plan': {'tasks': tasks,
        'stages': [{'kind': 'reviews', 'groups': [['task_3', 'task_4']]}]},
        'resources': {'skills': {'lint-skill': declared_skill(children)} if selected else {}}}}


def checked_skill(content=SKILL_MD.encode(), **changes):
    """Feed the production read checks bytes from a literal, private memory map."""
    contents = {'SKILL.md': content, 'refs/rules.md': b'Rule one.\n'}
    files = {name: hashlib.sha256(body).hexdigest() for name, body in contents.items()}
    record = {'id': 'lint-skill', 'name': 'lint', 'root': 'skills', 'path': 'lint',
              'sha256': admission.skill_digest(files),
              'files': [{'path': name, 'sha256': sha} for name, sha in files.items()], **changes}
    path = 'invocation.skills[0]'
    admission._skill_spec(record, {'skills'}, path)
    expected = admission._skill_files(record, list(contents), path)
    checks = admission._skill_read_checks(record, expected, {}, path)
    try:
        demand = next(checks)
        while True:
            root, relative, where = demand
            if root != 'skills' or where != path:
                raise AssertionError('unexpected skill read')
            demand = checks.send(contents[relative])
    except StopIteration as result:
        return result.value


class MetadataRules(unittest.TestCase):
    def test_skill_arguments_are_literal_and_bounded(self):
        self.assertEqual(checked_skill(arguments='Inspect literal <rules> & report.')['arguments'],
                         'Inspect literal <rules> & report.')
        self.assertEqual(checked_skill(arguments='x' * (64 << 10))['arguments'], 'x' * (64 << 10))
        for name, value, fragment in [
                ('expression', '${{ inputs.target }}', 'literal; expressions are not admitted'),
                ('not a string', ['x'], 'must be a string'),
                ('nul', 'a\0b', 'without NUL'),
                ('too long', 'x' * ((64 << 10) + 1), 'at most 64 KiB')]:
            with self.subTest(name):
                with self.assertRaises(admission.AdmissionError) as caught:
                    checked_skill(arguments=value)
                self.assertEqual(caught.exception.path, 'invocation.skills[0].arguments')
                self.assertIn(fragment, caught.exception.message)

    def test_skill_md_frontmatter_is_limited_to_name_and_description(self):
        body = 'Use [rules](refs/rules.md).\n'
        for name, content, fragment in [
                ('no frontmatter', body, 'needs name/description frontmatter'),
                ('unterminated', '---\nname: lint\ndescription: d\n' + body, 'unterminated'),
                ('authority', '---\nname: lint\ndescription: d\nallowed-tools: Bash\n---\n' + body,
                 'only name and description'),
                ('model', '---\nname: lint\ndescription: d\nmodel: opus\n---\n' + body, 'only name and description'),
                ('duplicate', '---\nname: lint\nname: lint\ndescription: d\n---\n' + body, 'duplicate'),
                ('missing description', '---\nname: lint\n---\n' + body, 'needs name and description'),
                ('blank description', "---\nname: lint\ndescription: ' '\n---\n" + body, 'nonempty'),
                ('boolean', '---\nname: lint\ndescription: true\n---\n' + body, 'must be strings'),
                ('number', '---\nname: lint\ndescription: 12\n---\n' + body, 'must be strings'),
                # yaml.v3 tags these plain scalars !!timestamp and !!merge, not !!str.
                ('date', '---\nname: lint\ndescription: 2026-11-26\n---\n' + body, 'must be strings'),
                ('timestamp', '---\nname: lint\ndescription: 2001-12-14 21:59:43.10\n---\n' + body,
                 'must be strings'),
                ('merge key', '---\nname: lint\ndescription: <<\n---\n' + body, 'must be strings'),
                ('block scalar', '---\nname: lint\ndescription: |\n  d\n---\n' + body, 'metadata'),
                ('flow', '---\nname: lint\ndescription: [a]\n---\n' + body, 'quote it'),
                ('other name', '---\nname: other\ndescription: d\n---\n' + body, 'differs from the SKILL.md'),
                ('unportable name', '---\nname: Lint_X\ndescription: d\n---\n' + body, 'portable skill name'),
                # 11000 bytes become 66000 after Go's HTML-safe JSON escaping: over the 64 KiB bound.
                ('escaped size', '---\nname: lint\ndescription: d\n---\n' + body + '<' * 11000,
                 'exceeds the 64 KiB')]:
            with self.subTest(name):
                with self.assertRaises(admission.AdmissionError) as caught:
                    checked_skill(content.encode())
                self.assertTrue(caught.exception.path.startswith('invocation.skills[0]'))
                self.assertIn(fragment, caught.exception.message)
        with self.assertRaisesRegex(admission.AdmissionError, 'UTF-8'):
            checked_skill(b'---\nname: lint\ndescription: \xff\n---\n' + body.encode())
        for content in ('---\nname: lint\ndescription: "Lint: the change."\n---\n' + body,
                        "---\nname: 'lint'\ndescription: 'It''s fine'\n---\n" + body,
                        "---\nname: lint\ndescription: '2026-11-26'\n---\n" + body,
                        '---\ndescription: Lint the change.\nname: lint\n---\n' + body + '<' * 10000):
            with self.subTest(content=content[:40]):
                self.assertEqual(checked_skill(content.encode())['name'], 'lint')

    def test_plain_metadata_scalars_resolve_as_yaml_v3_does(self):
        # Tags checked against gopkg.in/yaml.v3 v3.0.1: every non-!!str plain scalar must reject.
        for raw in ('0X1F', '0B101', '0O17', '+0x1F', '+0b101', '+0o17', '+0X_1f', '0b+1', '0o-7', '+00', '08',
                    '1_000', '.0_5', '.5e1_0', '+._5', '1.', '+.INF', '.NaN', '~', 'FALSE', '<<'):
            with self.subTest(raw=raw):
                self.assertTrue(admission.yaml_non_string(raw))
                with self.assertRaisesRegex(admission.AdmissionError, 'must be strings'):
                    admission.frontmatter_value(raw, 'p')
        for raw in ('0x', '0xG', '0B2', '.0_', '._0', '.e1', '0b+-1', 'yes', 'on', 'Null0', '1a', 'lint'):
            with self.subTest(raw=raw):
                self.assertFalse(admission.yaml_non_string(raw))

    def test_child_declaration_matches_the_constrained_claude_profile(self):
        for name, children, fragment in [
                ('not a list', {'review': 1}, 'must be an array of at most 1'),
                ('two children', [CHILD, {**CHILD, 'name': 'second'}], 'must be an array of at most 1'),
                ('former shape', [{'agent_type': 'Explore', 'count': 1}], 'unsupported field'),
                ('override', [{**CHILD, 'model': 'opus'}], 'unsupported field(s): model'),
                ('tools', [{**CHILD, 'tools': ['Bash']}], 'unsupported field(s): tools'),
                ('background', [{**CHILD, 'background': True}], 'unsupported field(s): background'),
                ('bad name', [{**CHILD, 'name': 'Review'}], 'portable child name'),
                ('long name', [{**CHILD, 'name': 'r' * 49}], 'portable child name'),
                ('no resources', [{**CHILD, 'resources': []}], 'nonempty array'),
                ('entry resource', [{**CHILD, 'resources': ['SKILL.md']}], 'distinct declared skill file'),
                ('undeclared resource', [{**CHILD, 'resources': ['refs/other.md']}], 'distinct declared skill file'),
                ('duplicate resource', [{**CHILD, 'resources': ['refs/rules.md'] * 2}], 'distinct declared'),
                ('expression', [{**CHILD, 'prompt': 'Review ${{ inputs.target }}'}], 'literal')]:
            with self.subTest(name):
                with self.assertRaises(admission.AdmissionError) as caught:
                    admission.skill_children(children, ['refs/rules.md'], 'invocation.skills[0].children')
                self.assertTrue(caught.exception.path.startswith('invocation.skills[0].children'))
                self.assertIn(fragment, caught.exception.message)
        self.assertEqual(admission.skill_children([CHILD], ['refs/rules.md'], 'children'),
                         declared_skill(children=True)['children'])
        self.assertEqual(admission.skill_children([], ['refs/rules.md'], 'children'), [])



class ProfileRules(unittest.TestCase):
    def test_codex_rejects_children_and_arguments_before_any_claim(self):
        agent = {'provider': 'codex-app-server', 'execution': {'mode': 'local'}}
        selected = declared_skill()
        for name, changes, fragment in [
                ('children', {'children': [CHILD]}, 'Codex native children are not supported (skill lint-skill)'),
                ('arguments', {'arguments': 'exact arguments'}, 'Codex skill arguments must be empty')]:
            with self.subTest(name):
                with self.assertRaises(admission.AdmissionError) as caught:
                    admission.skill_profiles(agent, [{**selected, **changes}], 'deployment.agents.task')
                self.assertIn(fragment, caught.exception.message)
        for sandbox, accepted in (('read-only', True), ('workspace-write', False)):
            with self.subTest(sandbox=sandbox):
                if accepted:
                    self.assertEqual(admission.skill_profiles({**agent, 'sandbox': sandbox}, [selected], 'task'),
                                     {admission.CODEX_SKILL_PROFILE})
                else:
                    with self.assertRaisesRegex(admission.AdmissionError, 'read-only sandbox'):
                        admission.skill_profiles({**agent, 'sandbox': sandbox}, [selected], 'task')
        for provider in ('claude-sdk', 'codex-app-server'):
            for execution in ({'execution': {'mode': 'container'}}, {}, {'execution': {}}):
                with self.subTest(provider=provider, execution=execution):
                    with self.assertRaisesRegex(admission.AdmissionError, 'explicit local execution'):
                        admission.skill_profiles({'provider': provider, **execution}, [selected], 'task')
        selected['arguments'] = 'exact arguments'
        self.assertEqual(admission.skill_profiles({'provider': 'claude-sdk', 'execution': {'mode': 'local'}},
                                                 [selected], 'task'), {admission.CLAUDE_SKILL_PROFILE})
        self.assertEqual(skills.selection(selected)['arguments'], 'exact arguments')
        admitted = admitted_snapshot()
        admitted['snapshot']['resources']['skills']['lint-skill']['arguments'] = 'exact arguments'
        binding = skills.session_plan(admitted)['occurrences'][2]
        self.assertEqual(binding['selection']['arguments'], 'exact arguments')
        self.assertEqual(binding['skills'][0]['arguments'], 'exact arguments')

    def test_runtime_profiles_bind_each_selected_shape(self):
        local = {'execution': {'mode': 'local'}}
        plain, child = declared_skill(), declared_skill(children=True)
        self.assertEqual(admission.skill_profiles({'provider': 'claude-sdk', **local}, [plain], 'task'),
                         {admission.CLAUDE_SKILL_PROFILE})
        self.assertEqual(admission.skill_profiles({'provider': 'claude-sdk', **local}, [child], 'task'),
                         {admission.CLAUDE_CHILD_PROFILE})
        self.assertEqual(admission.skill_profiles({'provider': 'codex-app-server', **local}, [plain], 'task'),
                         {admission.CODEX_SKILL_PROFILE})
        with self.assertRaisesRegex(admission.AdmissionError, 'unsupported supplied-skill provider'):
            admission.skill_profiles({'provider': 'unknown', **local}, [plain], 'task')


class SessionPlanRules(unittest.TestCase):
    def test_default_plan_loads_no_skills_and_needs_no_skill_profile(self):
        plan = skills.session_plan(admitted_snapshot(selected=False))
        self.assertEqual(plan['with_skills'], [])
        self.assertIsNone(plan['verification'])
        for item in plan['occurrences']:
            self.assertEqual((item['skills'], item['evidence'], item['publication']), ([], None, False))
            self.assertEqual(item['controls'], {'skill_tool': False, 'agent_tool': False, 'agent_types': []})
            self.assertFalse({'input', 'selection', 'output'} & set(item))

    def test_only_the_selected_occurrence_loads_its_admitted_skill(self):
        plan = skills.session_plan(admitted_snapshot())
        self.assertEqual([(item['adapter'], bool(item['skills'])) for item in plan['occurrences']],
                         [('read-feedback', False), ('assess-scope', False), ('review', True), ('review', False)])
        selected = plan['occurrences'][2]
        self.assertEqual(plan['with_skills'], [selected['occurrence']])
        loaded = selected['skills'][0]
        self.assertEqual(loaded['sha256'], 'a' * 64)
        self.assertEqual((loaded['plugin'], loaded['qualified']), ('aw-lint', 'aw-lint:lint'))
        self.assertEqual((loaded['entry'], loaded['resources'], loaded['arguments']),
                         ('SKILL.md', ['refs/rules.md'], ''))
        self.assertEqual(selected['evidence'], {'invocation': 'lint', 'children': [], 'outcome': 'completed'})
        self.assertEqual(selected['controls'], {'skill_tool': True, 'agent_tool': False, 'agent_types': []})
        self.assertEqual(selected['input'], {'directory': {'root': 'skills', 'path': 'lint'}})
        self.assertEqual(selected['selection'], {'input': 'skill', 'arguments': '', 'resources': ['refs/rules.md'],
            'evidence': {'invocation': 'required', 'children': []}, 'children': []})
        self.assertEqual(selected['output'], {'format': 'json', 'repair-attempts': 0})
        self.assertEqual(plan['occurrences'][3]['skills'], [])
        self.assertEqual(plan['verification'], {'occurrence': 'finding_verification', 'definition': 'verifier',
            'skills': [], 'controls': {'skill_tool': False, 'agent_tool': False, 'agent_types': []},
            'sources': [selected['occurrence']]})
        plain = skills.session_plan(admitted_snapshot(selected=False))
        self.assertEqual([item['binding'] for item in plain['occurrences'][:2]],
                         [item['binding'] for item in plan['occurrences'][:2]])

    def test_declared_child_controls_are_projected_without_expanding_authority(self):
        selected = skills.session_plan(admitted_snapshot(children=True))['occurrences'][2]
        self.assertEqual(selected['controls'], {'skill_tool': True, 'agent_tool': True,
                                               'agent_types': ['aw-child-review']})
        self.assertEqual(selected['selection']['evidence'], {'invocation': 'required', 'children': ['review']})
        self.assertEqual(selected['selection']['children'], [{**CHILD, 'tools': ['Read'], 'model': 'inherit',
            'max-turns': 2, 'max-calls': 1, 'background': False}])


class EvidenceRules(unittest.TestCase):
    def setUp(self):
        self.plain = session_binding(selected=False)
        self.single = session_binding()
        self.parent = session_binding(children=True)

    def assertCoverage(self, binding, records, status, fragment=None):
        result = skills.coverage(binding, records)
        self.assertEqual(result['status'], status, result)
        if fragment:
            self.assertTrue(any(fragment in reason for reason in result['reasons']), result['reasons'])
        return result

    def test_default_sessions_load_and_invoke_nothing(self):
        for provider, child in (('claude', 'without a declared child'), ('codex', 'delegation is disabled')):
            with self.subTest(provider):
                gateway = Gateway(provider, self.plain)
                self.assertCoverage(self.plain, [gateway.session(invoke=False)], 'covered')
                self.assertCoverage(self.plain, [gateway.session(invoke=False, loaded=[{'name': 'lint', 'sha256': 'f' * 64}])],
                                    'failed', 'unadmitted skill loaded: lint')
                self.assertCoverage(self.plain, [gateway.session()], 'failed', 'without a supplied skill')
                self.assertCoverage(self.plain, [gateway.session(invoke=False, children=[('Explore', 'completed')])],
                                    'failed', child)
                self.assertEqual(gateway.calls['session'], 4)

    def test_observed_invocation_covers_and_report_only_does_not(self):
        for provider in skills.PROVIDERS:
            with self.subTest(provider):
                gateway = Gateway(provider, self.single)
                session = gateway.session()
                result = self.assertCoverage(self.single, [session], 'covered')
                self.assertEqual((result['invocations'], result['sessions']), (1, [session['session']]))
                # Result loss: rereading the same engine records decides the same, without another session.
                self.assertEqual(skills.coverage(self.single, [copy.deepcopy(session)]), result)
                self.assertFalse(skills.attempt_allowed(self.single, [session]))
                self.assertEqual(gateway.calls['session'], 1)
                report = {**session, 'source': 'report', 'events': [], 'claims': {'skill_invoked': True}}
                self.assertCoverage(self.single, [report], 'incomplete', 'report-only evidence is ignored')
                self.assertCoverage(self.single, [gateway.session(invoke=False)], 'incomplete',
                                    'no engine-observed invocation')
                self.assertCoverage(self.single, [gateway.session(invoked='other')], 'failed',
                                    'other than the admitted one')
                self.assertCoverage(self.single, [{**session, 'kind': 'report'}], 'incomplete', 'malformed engine record')
                # Loaded-skill values that are not strings are a malformed record, not a crash.
                for value in (['x'], None):
                    loaded = [{**session['loaded'][0], 'name': value},
                              {'name': 'stray', 'sha256': '0' * 64, 'locator': 'x'}]
                    self.assertCoverage(self.single, [{**session, 'loaded': loaded}], 'incomplete',
                                        'malformed engine record')

    def test_claude_invocation_needs_its_original_successful_result(self):
        gateway = Gateway('claude', self.single)
        self.assertCoverage(self.single, [gateway.session(succeeded=None)], 'incomplete', 'no engine-observed invocation')
        self.assertCoverage(self.single, [gateway.session(succeeded=False)], 'incomplete', 'no engine-observed invocation')
        self.assertCoverage(self.single, [gateway.session(arguments='other')], 'failed', 'arguments other than')
        record = gateway.session()
        record['events'][0]['message']['content'][0]['input']['model'] = 'opus'
        self.assertCoverage(self.single, [record], 'failed', 'unsupported options')
        # A result for another call does not complete this one.
        record = gateway.session()
        record['events'][1]['message']['content'][0]['tool_use_id'] = 'other'
        self.assertCoverage(self.single, [record], 'incomplete', 'no engine-observed invocation')

    def test_a_non_object_tool_result_never_hides_a_later_successful_retry(self):
        gateway = Gateway('claude', self.single)
        record = gateway.session()
        call, result = copy.deepcopy(record['events'][0]), copy.deepcopy(record['events'][1])
        call['message']['content'][0]['id'] = 'first-call'
        result['message']['content'][0] = {'type': 'tool_result', 'tool_use_id': 'first-call'}
        for value in ('Error: skill unavailable', [{'type': 'text', 'text': 'Error'}]):
            with self.subTest(value=value):
                retried = {**record, 'events': [call, {**result, 'tool_use_result': value}, *record['events']]}
                self.assertEqual(self.assertCoverage(self.single, [retried], 'covered')['invocations'], 1)

    def test_codex_consumption_fragment_must_carry_the_admitted_bytes_and_provenance(self):
        gateway = Gateway('codex', self.single)
        # The typed `skill` input alone is a request, not evidence.
        self.assertCoverage(self.single, [gateway.session(invoke=False)], 'incomplete', 'no engine-observed invocation')
        self.assertCoverage(self.single, [gateway.session(body='Other instructions.\n')], 'failed',
                            'differ from the admitted bytes')
        self.assertCoverage(self.single, [gateway.session(body='Lone \ud800 surrogate.\n')], 'failed',
                            'differ from the admitted bytes')

        def provenance(params):
            params['item']['internal_chat_message_metadata_passthrough']['content_item_metadata'] = [
                {'provenance': {'type': 'user'}}]

        def turn(params):
            params['turnId'] = 'turn-2'

        def thread(params):
            params['threadId'] = 'another-thread'

        def role(params):
            params['item']['role'] = 'assistant'

        def malformed(params):
            params['item']['content'][0]['text'] = 'Use the lint skill.'

        def content_object(params):
            params['item']['content'] = {'text': params['item']['content'][0]['text']}

        for name, change, fragment in [('provenance', provenance, 'mismatched identity or provenance'),
                                       ('turn', turn, 'mismatched identity or provenance'),
                                       ('thread', thread, 'mismatched identity or provenance'),
                                       ('role', role, 'mismatched identity or provenance'),
                                       ('malformed', malformed, 'fragment is malformed'),
                                       ('content object', content_object, 'mismatched identity or provenance')]:
            with self.subTest(name):
                result = self.assertCoverage(self.single, [gateway.session(fragment=change)], 'failed', fragment)
                self.assertEqual(result['invocations'], 0)

    def test_host_installed_and_mismatched_digests_never_count(self):
        admitted = self.single['skills'][0]
        for provider in skills.PROVIDERS:
            with self.subTest(provider):
                gateway = Gateway(provider, self.single)
                same_name = [{'name': 'lint', 'sha256': 'e' * 64}]
                self.assertCoverage(self.single, [gateway.session(loaded=same_name)], 'failed', 'not the admitted digest')
                extra = [{'name': 'lint', 'sha256': admitted['sha256']}, {'name': 'host-helper', 'sha256': 'e' * 64}]
                self.assertCoverage(self.single, [gateway.session(loaded=extra)], 'failed', 'unadmitted skill loaded')
                self.assertCoverage(self.single, [gateway.session(loaded=[])], 'failed', 'was not loaded')

    def test_same_named_skill_from_another_plugin_never_counts(self):
        admitted = self.single['skills'][0]
        for provider in skills.PROVIDERS:
            with self.subTest(provider):
                gateway = Gateway(provider, self.single)
                host = {'claude': 'host-plugin:lint', 'codex': '/home/user/.codex/skills/lint/SKILL.md'}[provider]
                self.assertCoverage(self.single, [gateway.session(locator=host)], 'failed',
                                    'other than the admitted one: ' + host)
                # The admitted digest registered outside the engine-owned plugin is not the admitted registration.
                moved = {'claude': 'aw-other:lint', 'codex': '/home/user/.codex/skills/lint'}[provider]
                result = self.assertCoverage(
                    self.single, [gateway.session(loaded=[{'name': 'lint', 'sha256': admitted['sha256'],
                                                           'locator': moved}], locator=moved)],
                    'failed', 'outside its engine-owned plugin')
                self.assertEqual(result['invocations'], 0)
        self.assertFalse(skills.locator_matches('codex', f'{CODEX_ROOT}/../skills/lint/SKILL.md', 'lint'))
        self.assertFalse(skills.locator_matches('codex', 'skills/lint/SKILL.md', 'lint'))
        self.assertTrue(skills.locator_matches('claude', 'aw-lint:lint', 'lint'))

    def test_the_declared_child_must_be_observed_exactly_once(self):
        gateway = Gateway('claude', self.parent)
        one = [('aw-child-review', 'completed')]
        result = self.assertCoverage(self.parent, [gateway.session(children=one)], 'covered')
        self.assertEqual([child['outcome'] for child in result['children']], ['completed'])
        self.assertCoverage(self.parent, [gateway.session()], 'incomplete', 'missing aw-child-review children: 0 of 1')
        self.assertCoverage(self.parent, [gateway.session(children=one * 2)], 'incomplete',
                            'duplicate aw-child-review children: 2 of 1')
        for outcome in ('failed', None):
            self.assertCoverage(self.parent, [gateway.session(children=[('aw-child-review', outcome)])],
                                'incomplete', 'no completed terminal outcome')
        for agent_type in ('general-purpose', 'Explore', 'review'):
            self.assertCoverage(self.parent, [gateway.session(children=[*one, (agent_type, 'completed')])],
                                'failed', 'child agent type not permitted: ' + agent_type)
        self.assertCoverage(self.parent, [gateway.session(children=one, nested=True)], 'failed', 'nested child')
        self.assertCoverage(self.parent, [gateway.session(invoke=False, children=one)], 'incomplete',
                            'before the admitted skill was invoked')
        for controls in ({'prompt': 'Do something else.'}, {'description': 'Other'}, {'run_in_background': True},
                         {'model': 'opus'}):
            self.assertCoverage(self.parent, [gateway.session(children=one, controls=controls)], 'failed',
                                'differs from the declared controls')
        # A skill without a declared child may not start any.
        self.assertCoverage(self.single, [Gateway('claude', self.single).session(children=one)], 'failed',
                            'without a declared child')
        # Codex disables native delegation: any spawned agent fails the occurrence.
        self.assertCoverage(self.parent, [Gateway('codex', self.parent).session(children=one)], 'failed',
                            'delegation is disabled')

    def test_resumed_and_checklist_sessions_must_still_load_the_skill(self):
        for provider, binding, children in (('claude', self.parent, [('aw-child-review', 'completed')]),
                                            ('codex', self.single, [])):
            with self.subTest(provider):
                gateway = Gateway(provider, binding)
                first = gateway.session(invoke=provider == 'codex', outcome='interrupted')
                self.assertCoverage(binding, [first], 'reconcile', 'reconcile its effects')
                self.assertFalse(skills.attempt_allowed(binding, [first]))
                # A fresh Codex process resuming a thread re-registers the root without a new fragment.
                resumed = gateway.session('resume', invoke=provider == 'claude', children=children)
                self.assertCoverage(binding, [first, resumed], 'covered')
                checklist = gateway.session('checklist', invoke=False)
                self.assertCoverage(binding, [first, resumed, checklist], 'covered')
                # Re-registration missing on the new process/session: a visible failure, never completion.
                lost = gateway.session('checklist', loaded=[], invoke=False)
                self.assertCoverage(binding, [first, resumed, lost], 'failed', 'unavailable in checklist session')
                self.assertCoverage(binding, [first, gateway.session('resume', loaded=[], children=children)],
                                    'failed', 'unavailable in resume session')
                self.assertCoverage(binding, [resumed], 'incomplete', 'start with one new session')

    def test_failed_writer_reconciles_and_reader_may_retry(self):
        writer = {**self.single, 'writes': True}
        for provider in skills.PROVIDERS:
            with self.subTest(provider):
                gateway = Gateway(provider, self.single)
                failed = gateway.session(outcome='failed')
                self.assertCoverage(self.single, [failed], 'incomplete', 'last session failed')
                self.assertTrue(skills.attempt_allowed(self.single, [failed]))
                self.assertCoverage(writer, [{**failed, 'binding': writer['binding']}], 'reconcile')
                self.assertFalse(skills.attempt_allowed(writer, [{**failed, 'binding': writer['binding']}]))

    def test_violations_never_lift_reconciliation(self):
        writer = {**self.single, 'writes': True}
        admitted = self.single['skills'][0]
        host = [{'name': 'lint', 'sha256': admitted['sha256']}, {'name': 'host', 'sha256': 'e' * 64}]
        for provider in skills.PROVIDERS:
            with self.subTest(provider):
                gateway = Gateway(provider, self.single)
                for binding, record in [
                        (self.single, gateway.session(outcome='interrupted', loaded=host)),
                        (self.single, gateway.session(outcome='unknown', loaded=[])),
                        (writer, gateway.session(outcome='failed', loaded=host)),
                        (self.parent, Gateway(provider, self.parent).session(
                            outcome='interrupted', children=[('general-purpose', 'completed')]))]:
                    record = {**record, 'binding': binding['binding']}
                    result = self.assertCoverage(binding, [record], 'failed')
                    self.assertTrue(result['reconcile'], result)
                    self.assertFalse(skills.attempt_allowed(binding, [record]))
                first = gateway.session(outcome='interrupted')
                lost = gateway.session('resume', loaded=[], outcome='unknown')
                self.assertFalse(skills.attempt_allowed(self.single, [first, lost]))
                clean = gateway.session(outcome='failed', loaded=host)
                self.assertFalse(skills.coverage(self.single, [clean])['reconcile'])
                self.assertTrue(skills.attempt_allowed(self.single, [clean]))
