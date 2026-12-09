"""Reply endpoint and barrier decisions over literal already-acquired records."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from tests import public_entry_reply_fixture as fixture
from tests import installed_feedback_fixture as original
from tests import public_entry_address_fixture as address
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_address_component import AddressCodexTerminal
from tests.public_entry_reply_component import ReplyCodexAudienceHeld
from tests.public_entry_read_component import verify_native_input
from tests.test_public_entry_read_runtime_runtime import endpoint_module as read_endpoint_module
from tests.ci_grant_witness import WitnessBoundary
from cf_workflows import admission, installed_admission, installed_workflows
from tests import dk_pr_fix  # noqa: F401 (installed helper import path)
from prfix.publication import Publication, PublicationError

# Load the unchanged endpoint source; its sibling contract read receives the
# already-acquired contract, so no staged bridge/package is built.
hold, read = read_endpoint_module()
spec = importlib.util.spec_from_file_location('reply_endpoint_rules',fixture.ROOT / 'terminal_codex.py')
protocol = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules,{'hold_protocol':hold,'read_terminal':read}), \
     patch.object(Path,'read_bytes',return_value=fixture.canonical(fixture.CONTRACT)):
    spec.loader.exec_module(protocol)

# Literal acquired assignments, including the accepted intent and its real identity.
ACQUIRED = {'audience': {'authorization': {'reply': {'instruction': 'Answer the exact comment.',
                                          'request_id': 'fixture-reply',
                                          'source': 'fixture:grant'}},
              'claim': 'claim_b9c6b0c44404552ab76fda3006fa4fcab170b42e392b0b1ca0730c0694841668',
              'findings': [],
              'format': 'cf-workflows-dk-pr-fix-v1',
              'instructions': 'Inspect the exact fixture without changing it.',
              'invocation': 0,
              'payload': {'fingerprint': 'bca335023287e77ad3302476d2991605c7ea120f2ad106bf9db573ed369f5e14',
                          'intent': {'action': 'reply',
                                     'actor_id': 1,
                                     'authorization': {'instruction': 'Answer the exact comment.',
                                                       'request_id': 'fixture-reply',
                                                       'source': 'fixture:grant'},
                                     'before': {'comment_ids': [400]},
                                     'branch': 'fixture-change',
                                     'discussion': 'f7d44b92cbc22842a439c6ae9dad7f8365a9fdb086c928c19d960372939cf5bc',
                                     'head': 'a22d2a7aa9bf18290c4acb61f601eee6c950c355',
                                     'head_repository': 'fixture/one-leaf',
                                     'kind': 'reply',
                                     'lease': 'a22d2a7aa9bf18290c4acb61f601eee6c950c355',
                                     'payload': {'body': 'https://github.com/fixture/one-leaf/pull/17#issuecomment-400\n'
                                                         '\n'
                                                         'source.txt records one fixture change '
                                                         'from the baseline.'},
                                     'permission': 'reply_to_feedback',
                                     'pr': {'host': 'github.com',
                                            'name': 'one-leaf',
                                            'number': 17,
                                            'owner': 'fixture',
                                            'repository': 'github.com/fixture/one-leaf',
                                            'url': 'https://github.com/fixture/one-leaf/pull/17'},
                                     'pr_id': 117,
                                     'run': 'pr_73b57294c2fbcfb95caadde62c06f478',
                                     'source': {'fingerprint': '2cc0947b21b24a07bbd05b1b64d72dc9823a4d98ad63f44d5ab6afc852984086',
                                                'id': 400,
                                                'kind': 'comment',
                                                'version': 'fa15ccceb42ac821956b8b2de54c116454c437548f53fb07690f39ab22a14315'},
                                     'sources': ['artifacts/9b758fd83ea81417fac3573d7fc033c4148b1dc62bf7a08c9a24a63ed7e1eaa1.json'],
                                     'target': '7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0'}},
              'report_contract': 'Source evidence is {id,path,sha256}; path must name a current '
                                 'regular repository source file, relative to the workspace (for '
                                 'example AGENTS.md or the reviewed code). Never put '
                                 '.agent-workflow, .git, generated workflow files or absolute '
                                 'paths in evidence. Retained snapshot/artifact references are '
                                 'context, not source evidence; cite them in deliverables instead. '
                                 'Checklist evidence names only verified source evidence IDs. '
                                 'Return exactly the assigned checklist IDs, without extra items; '
                                 'put required test results and supplemental checks in '
                                 'deliverables. Do not publish, commit, coordinate stages or start '
                                 'provider processes. Keep original finding IDs in dispositions. '
                                 'Disposition sources must name only evidence IDs from this '
                                 'report; preserve original report/artifact references in '
                                 'deliverables. A fixed disposition without new changes requires '
                                 'verified_existing_fixes for that original finding: the earlier '
                                 'controlled fix commit must remain an ancestor and all its '
                                 'changed source bytes must remain intact. Do not make redundant '
                                 'edits.',
              'settings': {},
              'snapshot': {'base': '7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0',
                           'head': 'a22d2a7aa9bf18290c4acb61f601eee6c950c355'},
              'task': {'assignment': 'Review the exact public intent in payload for its audience. '
                                     'Return a source-backed checklist and '
                                     'audience={fingerprint,suitable,evidence}. Do not publish or '
                                     'change the payload.',
                       'cacheable': True,
                       'checklist': [{'id': 'assignment',
                                      'text': 'Perform the exact assigned task against current '
                                              'source and retained original instructions.'},
                                     {'id': 'evidence',
                                      'text': 'Attach source files with current SHA-256 evidence '
                                              'and preserve every original finding/source '
                                              'identity.'},
                                     {'id': 'scope',
                                      'text': 'Account for requirements, blockers and all proposed '
                                              'changes or publication operations without expanding '
                                              'user authority.'}],
                       'definition': 'audience',
                       'definition_digest': 'f0e77bf7a03c4fcebe21b2b0f5db040374606fbd6e3fdec71aa6e617105403de',
                       'head_sensitive': True,
                       'id': 'publication_audience_13a69d5b62bc2a1e62f2176495d1e11ccb5d3c57e6e9f1a8cf380a2106a1c695',
                       'implementation': '84c167a95790803ddfa565a838eb2e139827ac644fc27d53d2800455175c81f0',
                       'kind': 'publication_audience',
                       'publication': {'fingerprint': 'bca335023287e77ad3302476d2991605c7ea120f2ad106bf9db573ed369f5e14',
                                       'id': 'response_91995b90d6d3eafc0ae5acefb0723d1a9fd316fcd52f53c0'},
                       'required': True,
                       'resources': [],
                       'writes': False},
              'verified_existing_fixes': {}},
 'leaf': {'authorization': {'reply': {'instruction': 'Answer the exact comment.',
                                      'request_id': 'fixture-reply',
                                      'source': 'fixture:grant'}},
          'claim': 'claim_74924e203191e46f71f4f5c5de1b09a296ad576ea37ed747dc6338ce5f790909',
          'feedback': {'sources': [{'changed': False,
                                    'current': None,
                                    'fingerprint': 'fa15ccceb42ac821956b8b2de54c116454c437548f53fb07690f39ab22a14315',
                                    'identity': {'author_id': 2,
                                                 'id': 400,
                                                 'kind': 'comment',
                                                 'root': None},
                                    'source': 'comment:400',
                                    'thread': None,
                                    'url': 'https://github.com/fixture/one-leaf/pull/17#issuecomment-400'}]},
          'findings': [],
          'format': 'cf-workflows-dk-pr-fix-v1',
          'instructions': 'Inspect the exact fixture without changing it.',
          'invocation': 0,
          'payload': {},
          'report_contract': 'Source evidence is {id,path,sha256}; path must name a current '
                             'regular repository source file, relative to the workspace (for '
                             'example AGENTS.md or the reviewed code). Never put .agent-workflow, '
                             '.git, generated workflow files or absolute paths in evidence. '
                             'Retained snapshot/artifact references are context, not source '
                             'evidence; cite them in deliverables instead. Checklist evidence '
                             'names only verified source evidence IDs. Return exactly the assigned '
                             'checklist IDs, without extra items; put required test results and '
                             'supplemental checks in deliverables. Do not publish, commit, '
                             'coordinate stages or start provider processes. Keep original finding '
                             'IDs in dispositions. Disposition sources must name only evidence IDs '
                             'from this report; preserve original report/artifact references in '
                             'deliverables. A fixed disposition without new changes requires '
                             'verified_existing_fixes for that original finding: the earlier '
                             'controlled fix commit must remain an ancestor and all its changed '
                             'source bytes must remain intact. Do not make redundant edits.',
          'settings': {},
          'snapshot': {'base': '7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0',
                       'head': 'a22d2a7aa9bf18290c4acb61f601eee6c950c355'},
          'task': {'assignment': 'Assess every feedback source against the published changes: '
                                 'quote each request, its addressee, implementation disposition '
                                 'and response disposition. Draft one exact reply for each source '
                                 'that needs an answer. Do not publish. Reply prompt: Keep replies '
                                 'concise. When it is simply fixed, reply with "Addressed", '
                                 '"Agreed, fixed", "Done", or similar. Use your judgment about '
                                 'whether more detail is necessary; stay concise when you add it. '
                                 "Never mention the fixing commit's ID or link to that commit. "
                                 'When referencing code, use a GitHub permalink pinned to a full '
                                 'commit SHA with line anchors, never a branch URL or '
                                 'branch-relative reference. Keep internal workflow details '
                                 'private.\n',
                   'cacheable': True,
                   'checklist': [{'id': 'assignment',
                                  'text': 'Perform the exact assigned task against current source '
                                          'and retained original instructions.'},
                                 {'id': 'evidence',
                                  'text': 'Attach source files with current SHA-256 evidence and '
                                          'preserve every original finding/source identity.'},
                                 {'id': 'scope',
                                  'text': 'Account for requirements, blockers and all proposed '
                                          'changes or publication operations without expanding '
                                          'user authority.'}],
                   'definition': 'leaf',
                   'definition_digest': 'd918f6522bcd8c3fca259bb6b90b22b790cf3cc7ecadf47ca62204569eee5312',
                   'head_sensitive': False,
                   'history': False,
                   'id': 'task_1a078f4d986927188e5d42be',
                   'implementation': '84c167a95790803ddfa565a838eb2e139827ac644fc27d53d2800455175c81f0',
                   'kind': 'reply',
                   'options': {},
                   'required': True,
                   'resources': [],
                   'runtime_fingerprint': 'pure-fixture-execution',
                   'skill': 'reply-feedback',
                   'writes': False},
          'verified_existing_fixes': {}}}


def assignment(role):
    value = copy.deepcopy(ACQUIRED[role])
    # Retain the acquired assignment shape with the current helper source identity.
    value['task']['implementation'] = fixture.CONTRACT['implementation']
    return value


def endpoint(state='turn'):
    value=object.__new__(protocol.Endpoint)
    value.workspace=Path('/unit/workspace');value.state=state;value.thread='fixture-thread'
    value.turn='original-turn';value.events=[];value.complete=False;value.disabled=set()
    return value


def turns():
    return [{'assignment':assignment(role),'session':'fixture-thread','turn':'original-turn',
             'report_emitted':role=='leaf','report':{'complete':True} if role=='leaf' else None}
            for role in ('leaf','audience')]


class InheritedPreparationReached(BaseException):
    pass


class PublicReplyRuntimeRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('Reply runtime rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)

    def test_original_thread_role_controls_refuse_wrong_scope_before_turn(self):
        for role in ('leaf','audience'):
            value=endpoint('thread')
            params={'cwd':'/unit/workspace','approvalPolicy':'never','sandbox':'read-only',
                    'model':'configured-model','baseInstructions':'\n\n'+fixture.CONTRACT['role_instructions'][role]}
            for key,replacement in (('sandbox','danger-full-access'),('approvalPolicy','always'),
                              ('cwd','/unit/other'),('baseInstructions','arbitrary role')):
                with self.subTest(role=role,injury=key),self.assertRaises(ValueError):
                    value.handle({'id':8,'method':'thread/start','params':{**params,key:replacement}})
            frames=value.handle({'id':8,'method':'thread/start','params':params})
            self.assertEqual(value.fixed_role,role);self.assertEqual(value.state,'turn')
            self.assertEqual(frames,[{'id':8,'result':{'thread':{'id':value.thread}}}])


    def test_wrong_role_definition_claim_grant_source_checklist_and_intent_refuse(self):
        for role in ('leaf','audience'):
            a=assignment(role)
            self.assertEqual(protocol.validate(protocol.full_prompt(a),fixture.CONTRACT['schema']),a)
        changes=[('claim',lambda a:a.update(claim='claim_bad')),('instructions',lambda a:a.update(instructions='other')),
            ('grant',lambda a:a.update(authorization={})),('invocation',lambda a:a.update(invocation=True)),
            ('definition',lambda a:a['task'].update(definition_digest='0'*64)),
            ('checklist',lambda a:a['task'].update(checklist=[])),('writes',lambda a:a['task'].update(writes=True)),
            ('head',lambda a:a['snapshot'].update(head='0'*40)),
            ('extra',lambda a:a.update(arbitrary='untrusted')),('missing',lambda a:a.pop('instructions')),
            ('implementation',lambda a:a['task'].update(implementation='0'*64))]
        for original_assignment in (assignment('leaf'),assignment('audience')):
            for name,change in changes:
                a=copy.deepcopy(original_assignment);change(a)
                with self.subTest(role=protocol.role(original_assignment),injury=name),self.assertRaises((ValueError,KeyError,TypeError)):
                    protocol.validate(protocol.full_prompt(a),fixture.CONTRACT['schema'])
        for injury in ('source','draft','publication','fingerprint'):
            a=assignment('audience')
            if injury=='source': a['payload']['intent']['source']['version']='0'*64
            elif injury=='draft': a['payload']['intent']['payload']['body']='unaccepted draft'
            elif injury=='publication': a['task']['publication']['id']='other'
            else: a['payload']['fingerprint']='0'*64
            with self.subTest(injury=injury),self.assertRaises(ValueError):
                protocol.validate(protocol.full_prompt(a),fixture.CONTRACT['schema'])
        a=assignment('leaf');a['feedback']['sources'][0]['url']='https://elsewhere.invalid'
        with self.assertRaises(ValueError):protocol.validate(protocol.full_prompt(a),fixture.CONTRACT['schema'])


    def test_schema_prose_duplicate_nonfinite_refuse(self):
        task=assignment('leaf');prompt=protocol.full_prompt(task)
        self.assertEqual(protocol.validate(prompt,fixture.CONTRACT['schema']),task)
        self.assertEqual(protocol.decode(b'{"x":1}'),{'x':1})
        for value in (prompt.replace('Structured output contract:','Other contract:'),prompt+' trailing'):
            with self.assertRaises(ValueError):protocol.validate(value,fixture.CONTRACT['schema'])
        with self.assertRaises(ValueError):protocol.validate(prompt,{})
        for raw in (b'{"x":1,"x":2}',b'{"x":NaN}',b'{'):
            with self.subTest(raw=raw),self.assertRaises(ValueError):protocol.decode(raw)

    def test_native_eight_turn_prompt_assignment_and_schema_are_exact(self):
        for role in ('leaf','audience'):
            task=assignment(role);prompt=protocol.full_prompt(task)
            turn={'assignment':task,'prompt':prompt,'schema':fixture.CONTRACT['schema']}
            inputs={'turns':8,'input':task,'prompt':prompt.rsplit(protocol.MARKER,1)[0],
                    'output':{'format':'json','schema':fixture.CONTRACT['schema'],'repair_attempts':0}}
            verify_native_input(self,inputs,turn)
            for key,value in (('turns',7),('output',{'format':'json','schema':fixture.CONTRACT['schema'],'repair_attempts':1}),
                              ('output',{'format':'json','schema':{}}),('prompt','other')):
                with self.subTest(role=role,native_control=key),self.assertRaises(AssertionError):
                    verify_native_input(self,{**inputs,key:value},turn)

    def test_missing_grant_and_disabled_permission_refuse_before_publication_sources(self):
        value=object.__new__(Publication)
        value.plan={'authorizations':copy.deepcopy(fixture.CONTRACT['authorization']),
                    'options':{'permissions':{'reply_to_feedback':True}}}
        self.assertEqual(value._authorization('reply'),fixture.CONTRACT['authorization']['reply'])
        self.assertIsNone(value._permission('reply'))
        for injury in ('grant','permission'):
            value.plan={'authorizations':copy.deepcopy(fixture.CONTRACT['authorization']),
                        'options':{'permissions':{'reply_to_feedback':True}}}
            if injury=='grant':value.plan['authorizations']={}
            else:value.plan['options']['permissions']['reply_to_feedback']=False
            with self.subTest(injury=injury),self.assertRaisesRegex(PublicationError,
                    'explicit user authorization' if injury=='grant' else 'configured permission forbids'):
                value.prepare({'kind':'reply','payload':{'body':'Accepted reply.'}})

    def test_default_address_reply_literal_routing_and_unbound_runtime_refusal(self):
        for cls,module in ((FeedbackBoundary,original),(AddressCodexTerminal,address),(ReplyCodexAudienceHeld,fixture)):
            self.assertIs(cls.public_fixture(None),module)
            c=cls.__new__(cls);c.case=self;c.base=Path('/unit/base');c.workspace=Path('/unit/workspace')
            c.installed=Path('/unit/installed');c.request_id='routing-only';c.request_path=Path('/unit/request.json')
            c.receipt={};c.command=Mock(return_value={'status':'waiting'})
            c.capture_materials=Mock()
            FeedbackBoundary.dispatch_public(c,'pure-routing')
            self.assertEqual(c.command.call_args.args[-1],module.ENTRY)
            c.capture_materials.assert_called_once_with('pure-routing')
            inputs=module.public_request()['inputs']
            context={'skill':module.ENTRY,'scope':{'skill':module.ENTRY,'workspace':str(c.workspace),
                'original_root':str(c.installed)},'request':{'inputs':inputs}}
            with patch.object(installed_workflows,'dispatch',return_value={'route':module.WORKFLOW}) as port:
                self.assertEqual(installed_admission.dispatch(context,None),{'route':module.WORKFLOW})
                port.assert_called_once()
                with self.assertRaises(admission.AdmissionError):
                    installed_admission.dispatch({**context,'request':{'inputs':{**inputs,'extra':'untrusted'}}},None)
                self.assertEqual(port.call_count,1)
        self.assertEqual(fixture.public_request()['inputs']['request'],fixture.REQUEST)
        self.assertEqual(fixture.public_request()['inputs']['deployment']['execution']['image'],fixture.IMAGE)
        self.assertIsNone(fixture.RUNTIME_BINDING)
        with patch.object(fixture,'check_contract',return_value={'already_acquired':'source-identity'}), \
             patch.object(FeedbackBoundary,'prepare',side_effect=AssertionError('unbound runtime reached inherited allocation')) as inherited:
            with self.assertRaisesRegex(ValueError,'current-pin'):
                ReplyCodexAudienceHeld.prepare(ReplyCodexAudienceHeld.__new__(ReplyCodexAudienceHeld))
            inherited.assert_not_called()
        component=ReplyCodexAudienceHeld.__new__(ReplyCodexAudienceHeld)
        with patch.object(fixture,'check_contract',return_value={'already_acquired':'source-identity'}), \
             patch.object(fixture,'RUNTIME_BINDING',{'reviewed':'current-pin'}), \
             patch.object(FeedbackBoundary,'prepare',side_effect=InheritedPreparationReached) as inherited:
            with self.assertRaises(InheritedPreparationReached):component.prepare()
            inherited.assert_called_once_with(component)
        with patch.dict(os.environ,{'CF_F03F_IMAGE_RECEIPT':'/unit/other.json'}):
            with self.assertRaisesRegex(ValueError,'original P1 phase-B'):component.image_prerequisite()

    def test_poststop_exact_barrier_role_claim_turn_and_report_are_required(self):
        names=('reply-responder.jsonl','reply-audience.jsonl')
        original_turns=turns()
        expected=dict(zip(names,copy.deepcopy(original_turns)))
        records=[{'name':name,'sha256':str(i)*64} for i,name in enumerate(names)]
        for injury in ('valid','changed-turn','changed-claim','emitted-responder','emitted-audience',
                       'audience-report','missing-barrier','foreign-name'):
            for index in (0,1):
                c=ReplyCodexAudienceHeld.__new__(ReplyCodexAudienceHeld)
                c.base=Path('/unit/base');c.receipt={};c.preserve_reason=None;c.eligible=True
                c.reply_barrier_provider=copy.deepcopy(expected);observed=copy.deepcopy(original_turns)
                if injury=='changed-turn':observed[index]['turn']='other-complete-turn'
                elif injury=='changed-claim':observed[index]['assignment']['claim']='claim_'+'0'*64
                elif injury=='emitted-responder':observed[0]['report_emitted']=False
                elif injury=='emitted-audience':observed[1]['report_emitted']=True
                elif injury=='audience-report':observed[1]['report']={'complete':True}
                elif injury=='missing-barrier':del c.reply_barrier_provider
                elif injury=='foreign-name':c.reply_barrier_provider['other']=c.reply_barrier_provider.pop(names[1])
                c.capture_provider_witness=Mock(return_value=copy.deepcopy(records))
                # The authenticated private-copy reader is the narrow boundary;
                # capture_stable's exact accepted-barrier comparison stays real.
                c.provider_turns=Mock(return_value=observed)
                with self.subTest(injury=injury,index=index), \
                     patch.object(WitnessBoundary,'capture_stable',return_value={'stopped':'parent'}):
                    self.assertEqual(c.capture_stable('poststop'),{'stopped':'parent'})
                validation=c.receipt['reply_poststop_validations'][0]
                if injury=='valid':
                    self.assertEqual(validation['status'],'validated');self.assertIsNone(c.preserve_reason)
                    self.assertTrue(c.eligible);self.assertEqual(validation['sha256'],[r['sha256'] for r in records])
                else:
                    self.assertEqual(validation['status'],'error');self.assertFalse(c.eligible)
                    self.assertEqual(c.preserve_reason,'reply-poststop-provider-witness-invalid')
