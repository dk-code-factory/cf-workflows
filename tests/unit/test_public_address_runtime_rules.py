"""Address protocol and result association over literal acquired records."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests import public_entry_address_fixture as fixture
from tests.test_public_entry_read_runtime_runtime import endpoint_module as read_endpoint_module
from tests import public_entry_address_component as component_module
from tests.public_entry_address_component import AddressCodexTerminal, decoded_report, verify_claims
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_read_component import ReadCodexTerminal

hold, read = read_endpoint_module()
spec=importlib.util.spec_from_file_location('address_endpoint_rules',fixture.ROOT/'terminal_codex.py')
protocol=importlib.util.module_from_spec(spec)
contract=(fixture.ROOT/'contract.json').read_bytes()
# The unchanged module receives its already-acquired sibling contract on import.
with patch.dict(sys.modules,{'hold_protocol':hold,'read_terminal':read}), \
     patch.object(Path,'read_bytes',return_value=contract):
    spec.loader.exec_module(protocol)

# Literal acquired claims, reports and handoff identities; no compiler/store setup.
ACQUIRED = [{'assignment': {'authorization': {},
                 'claim': 'claim_9aca013758a7c68f9982f7fe820b0133607d0e6c5118b32082746e8a3b0042c5',
                 'feedback': {'sources': []},
                 'findings': [],
                 'instructions': 'Address the complete fixture feedback and reconcile settled '
                                 'decisions. Make only required focused source fixes. Do not '
                                 'publish, push or merge. This frozen fixture has no actionable '
                                 'feedback; preserve its source and Git history.',
                 'invocation': 0,
                 'snapshot': {'base': '7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0',
                              'head': 'a22d2a7aa9bf18290c4acb61f601eee6c950c355'},
                 'task': {'assignment': 'Capture all actionable inline threads, review bodies and '
                                        'general comments; preserve source identities and '
                                        'obligations.\n',
                          'cacheable': True,
                          'checklist': [{'id': 'assignment',
                                         'text': 'Perform the exact assigned task against current '
                                                 'source and retained original instructions.'},
                                        {'id': 'evidence',
                                         'text': 'Attach source files with current SHA-256 '
                                                 'evidence and preserve every original '
                                                 'finding/source identity.'},
                                        {'id': 'scope',
                                         'text': 'Account for requirements, blockers and all '
                                                 'proposed changes or publication operations '
                                                 'without expanding user authority.'}],
                          'definition': 'leaf',
                          'definition_digest': 'd918f6522bcd8c3fca259bb6b90b22b790cf3cc7ecadf47ca62204569eee5312',
                          'head_sensitive': False,
                          'history': False,
                          'id': 'task_d7114d05c5788869709776f7',
                          'implementation': '9d7b4ac420f1f5a71a8a40494f1bd3d4a0adf1cd1f0084e014433e520856461e',
                          'kind': 'inspection',
                          'options': {},
                          'required': True,
                          'resources': [],
                          'runtime_fingerprint': 'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
                          'skill': 'read-feedback',
                          'writes': False}},
  'report': {'audience': None,
             'blockers': [],
             'changes': [],
             'checklist': [{'evidence': ['source'], 'id': 'assignment', 'status': 'completed'},
                           {'evidence': ['source'], 'id': 'evidence', 'status': 'completed'},
                           {'evidence': ['source'], 'id': 'scope', 'status': 'completed'}],
             'commit_message': None,
             'complete': True,
             'deliverables': '{}',
             'dispositions': [],
             'evidence': [{'id': 'source',
                           'path': 'source.txt',
                           'sha256': 'c67cfc9f43ebe40627e35e50fe64fd9ab39e3450ec1edd2edc36d3e3b2cf7bff'}],
             'findings': [],
             'operations': []},
  'report_reference': 'artifacts/fb1d797da5690a725f3fbdaac311ed9e6c5ed98835b82354723c4a0a05ffc51a.json'},
 {'assignment': {'authorization': {},
                 'claim': 'claim_fd8cd2dfed10258656e8e475d174287010145c36f623ff681b617574220e697d',
                 'decisions': {'answers': [],
                               'bound': {'instruction:request': 'c8d3593bf21ed4a87f574c4273e972746c4aa3886e7a5fb57bd215bc715ae905',
                                         'pr-body': 'a37b0d2a072f14b1fed4c4442cdcc3203c3046e21d8f69c2b41c26040099ee71'},
                               'changed': ['instruction:request', 'pr-body'],
                               'contract': 'Return deliverables.decisions as exactly {summary, '
                                           'decisions, contradictions, questions, '
                                           'language_review}. Each decision is {id, subject, text, '
                                           'status, scope, sources} with optional conditions, '
                                           'revisit and supersedes; status is settled, proposal, '
                                           'excluded or paused, and sources name context.sources '
                                           'IDs. Each contradiction is {id, subject, decisions, '
                                           'sources, question, resolution}; resolution is null or '
                                           '{direction, sources} with an optional decision. Each '
                                           'question is {id, question, sources, blocking}. '
                                           'language_review is {passes, changed, ambiguities}. '
                                           'Return every decision and contradiction named in '
                                           'context.subjects; keep the others in context.retained '
                                           'unchanged unless a changed source applies. Propose no '
                                           'operations: the helper drafts the bounded section and '
                                           'publishes it only under separate authority.',
                               'governing': '7d8e4e161a7115b97b120a08ccc80af1a5f0d36a35852e311123d43b25c2f664',
                               'history': None,
                               'kind': 'decisions_context',
                               'language_prompt': 'Write one material choice per entry. Name the '
                                                  'component and chosen behavior. Use short '
                                                  'sentences and familiar words. Remove filler, '
                                                  'vague qualifiers, unclear pronouns and wording '
                                                  'with multiple meanings. Keep the reasons, '
                                                  'scope, conditions, exceptions and compatibility '
                                                  'limits needed to understand the choice. '
                                                  'Preserve exact source links and user '
                                                  'quotations. Shortening must not remove meaning '
                                                  'or make conditional choices unconditional. '
                                                  'Resolve ambiguity from evidence. If evidence is '
                                                  'insufficient, report uncertainty without '
                                                  'inventing details or calling the choice '
                                                  'settled.\n',
                               'language_review_passes': 3,
                               'previous_report': None,
                               'published': {'entries': [], 'present': False},
                               'reconciliation_prompt': 'Reconcile sourced PR decisions with '
                                                        'advised and selected alternatives before '
                                                        'dependent implementation. Interpret the '
                                                        "user's complete current instructions by "
                                                        'meaning, including revisions, exceptions, '
                                                        'conditions, exclusions and directions to '
                                                        'reconsider earlier decisions; do not '
                                                        'require special phrases or keywords. '
                                                        'Apply explicit user direction within its '
                                                        'stated scope and host instruction '
                                                        'priority without asking for confirmation '
                                                        'already supplied. Preserve unaffected '
                                                        'decisions and original evidence. If an '
                                                        'advised or selected alternative '
                                                        'contradicts a settled user decision or a '
                                                        'repository maintainer/admin decision, '
                                                        'first look for an applicable sourced user '
                                                        'resolution. Reuse that answer while its '
                                                        'subject, scope, conditions and governing '
                                                        'sources still apply; ordinary commits, '
                                                        'fix cycles and new sessions alone are not '
                                                        'reasons to ask again. Otherwise explain '
                                                        'the concrete conflict and ask the user '
                                                        'which direction to follow, blocking only '
                                                        'dependent implementation. Do not treat '
                                                        'recommendations, scores, recency or '
                                                        'repository role alone as permission to '
                                                        'override a decision. Retain the exact '
                                                        'user answer or instruction and source '
                                                        'references in the existing private '
                                                        'managed result; reference original '
                                                        'selections rather than copying their '
                                                        'analysis. Pass effective commitments, '
                                                        'scoped exceptions, unresolved conflicts '
                                                        'and required changes to the fixing agent. '
                                                        'Refresh affected reconciliation when '
                                                        'relevant instructions, decisions, '
                                                        'alternatives or conditions change, '
                                                        'preserving unaffected analysis. Selection '
                                                        'and reconciliation do not expand edit or '
                                                        'publication permission.',
                               'retained': {'contradictions': [], 'decisions': []},
                               'role_prompt': 'Read the complete PR discussion, user instructions '
                                              'and current Decisions. Distinguish settled choices '
                                              'from suggestions, open questions and generated '
                                              'progress. Save exact sources. Ask the user about '
                                              'important unresolved scope choices. Base proposals '
                                              'on evidence and label them as proposals.\n',
                               'schema_version': 1,
                               'section_heading': 'Decisions',
                               'skill': 'cf-workflows:dk-pr-decisions',
                               'sources': [{'author': {'id': 1, 'login': 'fixture'},
                                            'authority': 'participant',
                                            'created_at': '',
                                            'id': 'pr-body',
                                            'kind': 'pr',
                                            'order': 0,
                                            'public': True,
                                            'sha256': '824deccf72478c43d87ac1b5160d0eb6f0d98fa2e7b3c7e5508ce4b5b0865c78',
                                            'text': 'Synthetic read-only fixture.',
                                            'url': 'https://github.com/fixture/one-leaf/pull/17'},
                                           {'author': None,
                                            'authority': 'user',
                                            'created_at': None,
                                            'id': 'instruction:request',
                                            'kind': 'instruction',
                                            'order': 1,
                                            'public': False,
                                            'sha256': 'e0fc212390464bc922b0b03f2153a9715acdbcef72efb4f8184148e20f14c67c',
                                            'text': 'Address the complete fixture feedback and '
                                                    'reconcile settled decisions. Make only '
                                                    'required focused source fixes. Do not '
                                                    'publish, push or merge. This frozen fixture '
                                                    'has no actionable feedback; preserve its '
                                                    'source and Git history.',
                                            'url': None}],
                               'subjects': {'contradictions': [],
                                            'decisions': [],
                                            'full': True,
                                            'removed': [],
                                            'sources': ['instruction:request', 'pr-body']}},
                 'findings': [],
                 'instructions': 'Address the complete fixture feedback and reconcile settled '
                                 'decisions. Make only required focused source fixes. Do not '
                                 'publish, push or merge. This frozen fixture has no actionable '
                                 'feedback; preserve its source and Git history.',
                 'invocation': 0,
                 'snapshot': {'base': '7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0',
                              'head': 'a22d2a7aa9bf18290c4acb61f601eee6c950c355'},
                 'task': {'assignment': 'Reconcile settled decisions from original sources, exact '
                                        'request and repository guidance; do not invent user '
                                        'authority.\n',
                          'cacheable': True,
                          'checklist': [{'id': 'assignment',
                                         'text': 'Perform the exact assigned task against current '
                                                 'source and retained original instructions.'},
                                        {'id': 'evidence',
                                         'text': 'Attach source files with current SHA-256 '
                                                 'evidence and preserve every original '
                                                 'finding/source identity.'},
                                        {'id': 'scope',
                                         'text': 'Account for requirements, blockers and all '
                                                 'proposed changes or publication operations '
                                                 'without expanding user authority.'}],
                          'definition': 'leaf',
                          'definition_digest': 'd918f6522bcd8c3fca259bb6b90b22b790cf3cc7ecadf47ca62204569eee5312',
                          'head_sensitive': False,
                          'history': False,
                          'id': 'task_d7f0859215972e33b0e16c0a',
                          'implementation': '9d7b4ac420f1f5a71a8a40494f1bd3d4a0adf1cd1f0084e014433e520856461e',
                          'kind': 'decisions',
                          'options': {},
                          'required': True,
                          'resources': [],
                          'runtime_fingerprint': 'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
                          'skill': 'reconcile-decisions',
                          'writes': False}},
  'report': {'audience': None,
             'blockers': [],
             'changes': [],
             'checklist': [{'evidence': ['source'], 'id': 'assignment', 'status': 'completed'},
                           {'evidence': ['source'], 'id': 'evidence', 'status': 'completed'},
                           {'evidence': ['source'], 'id': 'scope', 'status': 'completed'}],
             'commit_message': None,
             'complete': True,
             'deliverables': '{"decisions": {"summary": "The fixture contains no settled design '
                             'choices.", "decisions": [], "contradictions": [], "questions": [], '
                             '"language_review": {"passes": 1, "changed": [false], "ambiguities": '
                             '[]}}}',
             'dispositions': [],
             'evidence': [{'id': 'source',
                           'path': 'source.txt',
                           'sha256': 'c67cfc9f43ebe40627e35e50fe64fd9ab39e3450ec1edd2edc36d3e3b2cf7bff'}],
             'findings': [],
             'operations': []},
  'report_reference': 'artifacts/b6d895f4eac3593272ab321b76f363ff571cb89ed15fc44e38a4cfdaad0a3e14.json'},
 {'assignment': {'authorization': {},
                 'claim': 'claim_f97bf7817d8c2a0d46307de4bd33a5074c181f9fadb1508aaabb8feaf045f5d7',
                 'decisions': {'commitments': [],
                               'contested': [],
                               'dependent_work': 'released',
                               'exceptions': [],
                               'proposals': [],
                               'questions': [],
                               'result': 'artifacts/b6d895f4eac3593272ab321b76f363ff571cb89ed15fc44e38a4cfdaad0a3e14.json',
                               'unresolved': []},
                 'feedback': {'fixes': [], 'sources': [], 'unbacked': []},
                 'findings': [],
                 'instructions': 'Address the complete fixture feedback and reconcile settled '
                                 'decisions. Make only required focused source fixes. Do not '
                                 'publish, push or merge. This frozen fixture has no actionable '
                                 'feedback; preserve its source and Git history.',
                 'invocation': 0,
                 'snapshot': {'base': '7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0',
                              'head': 'a22d2a7aa9bf18290c4acb61f601eee6c950c355'},
                 'task': {'assignment': 'Verify actionable feedback and implement focused changes. '
                                        'Account for original findings and every changed file; '
                                        'preserve unrelated work.\n',
                          'cacheable': True,
                          'checklist': [{'id': 'assignment',
                                         'text': 'Perform the exact assigned task against current '
                                                 'source and retained original instructions.'},
                                        {'id': 'evidence',
                                         'text': 'Attach source files with current SHA-256 '
                                                 'evidence and preserve every original '
                                                 'finding/source identity.'},
                                        {'id': 'scope',
                                         'text': 'Account for requirements, blockers and all '
                                                 'proposed changes or publication operations '
                                                 'without expanding user authority.'}],
                          'definition': 'leaf',
                          'definition_digest': 'd918f6522bcd8c3fca259bb6b90b22b790cf3cc7ecadf47ca62204569eee5312',
                          'head_sensitive': False,
                          'history': False,
                          'id': 'task_b242948e658ecbc8bc49245b',
                          'implementation': '9d7b4ac420f1f5a71a8a40494f1bd3d4a0adf1cd1f0084e014433e520856461e',
                          'kind': 'fix',
                          'options': {},
                          'required': True,
                          'resources': [],
                          'runtime_fingerprint': 'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
                          'skill': 'address-feedback',
                          'writes': True}},
  'report': {'audience': None,
             'blockers': [],
             'changes': [],
             'checklist': [{'evidence': ['source'], 'id': 'assignment', 'status': 'completed'},
                           {'evidence': ['source'], 'id': 'evidence', 'status': 'completed'},
                           {'evidence': ['source'], 'id': 'scope', 'status': 'completed'}],
             'commit_message': None,
             'complete': True,
             'deliverables': '{"feedback": {"assessments": []}}',
             'dispositions': [],
             'evidence': [{'id': 'source',
                           'path': 'source.txt',
                           'sha256': 'c67cfc9f43ebe40627e35e50fe64fd9ab39e3450ec1edd2edc36d3e3b2cf7bff'}],
             'findings': [],
             'operations': []},
  'report_reference': 'artifacts/5450a8ed3432deb60ec44fafa00fb8484548c16ebdedb5edd5d4ce350291a448.json'}]


def turns():
    return [{'assignment':copy.deepcopy(value['assignment']),'report':copy.deepcopy(value['report']),
             'session':'fixture-thread','turn':'original-turn', 'schema':copy.deepcopy(read.CONTRACT['schema']),
             'prompt':protocol.full_prompt(value['assignment']),'report_emitted':True}
            for value in ACQUIRED]


def claims_and_reports():
    claims=[];reports=[]
    for index,value in enumerate(ACQUIRED):
        a=value['assignment'];worker='agent_'+str(index+1)*32
        claims.append({'id':a['claim'],'state':'complete','task':a['task']['id'],
                       'agent':worker,'report':value['report_reference']})
        reports.append({'reference':value['report_reference'],'task':a['task']['id'],
                        'agent':worker,'report':json.dumps(decoded_report(value['report']))})
    return claims,reports


class MemoryPath:
    """A private-copy read/result port scoped to the checked component module."""
    files={}
    def __init__(self,value):self.path=Path(str(value))
    def __str__(self):return str(self.path)
    def __truediv__(self,name):return MemoryPath(self.path/name)
    def as_uri(self):return self.path.as_uri()
    def read_bytes(self):return self.files[str(self)]
    def read_text(self):return self.read_bytes().decode()
    def write_bytes(self,raw):self.files[str(self)]=raw;return len(raw)


class ReadDatabase:
    def __init__(self,name):self.name=name
    def close(self):pass


class CapturedClosure:
    def __init__(self,tables,preserved):self.tables=tables;self.preserved=preserved
    def capture(self,*args):return copy.deepcopy(self.preserved)
    def query(self,db,sql):
        if not sql.startswith('SELECT * FROM '):raise AssertionError(sql)
        return copy.deepcopy(self.tables[db.name][sql.removeprefix('SELECT * FROM ')])


def terminal_inputs(injury=None):
    observations=turns();claims,reports=claims_and_reports()
    raw=b''.join(fixture.canonical(t)+b'\n' for t in observations)
    MemoryPath.files={'/unit/witness':raw,'/unit/installed/workflows/agents/leaf.yaml':b'acquired leaf bytes'}
    engine={key:[] for key in ('runs','attempts','action_attempts','workers','messages','invocations','admission_requests')}
    ledger={key:[] for key in ('claims','submissions','accepted_reports','operations','publication_intents',
                              'publication_events','publication_effects','local_commits','report_rejections','native_failures')}
    ledger['claims']=claims;ledger['accepted_reports']=reports
    actions=[]
    for index,(turn,value,claim) in enumerate(zip(observations,ACQUIRED,claims)):
        worker=claim['agent'];attempt_id='native-'+str(index)
        attempt={'id':attempt_id,'status':'succeeded','agent_task':{'input':{'turns':8,
            'input':turn['assignment'],'prompt':turn['prompt'].rsplit(protocol.MARKER,1)[0],
            'output':{'format':'json','schema':turn['schema'],'repair_attempts':0}}},
            'result':{'outputs':{'agent':worker,'structured':turn['report']}}}
        engine['attempts'].append({'record':json.dumps(attempt)})
        engine['workers'].append({'record':json.dumps({'id':worker,'session_id':turn['session'],
            'agent_definition':{'bytes':'acquired leaf bytes'}})})
        engine['messages'].append({'record':json.dumps({'worker_id':worker,'task_attempt_id':attempt_id,
            'status':'succeeded','result':{'session_id':turn['session'],'outputs':{'response':json.dumps(turn['report'])}}})})
        engine['runs'].append({'record':json.dumps({'id':'native-run-'+str(index),'workflow_ref':'workflows/native.yml',
            'jobs':{name:{'status':'skipped'} for name in ('retry','checklist','prepare')}})})
        ledger['submissions'].append({'claim_id':claim['id'],'agent':worker,'round':0})
        MemoryPath.files['/unit/captured/'+claim['report'].replace('/','-')]=fixture.canonical({
            'claim':claim['id'],'agent':worker,'report':decoded_report(turn['report'])})
        actions.append({'input':{'operation':'native_accept','payload':{'claim':claim['id']}},'state':'completed',
            'result':{'output':{'claim':claim['id'],'agent':worker,'report':claim['report'],
                'complete':True,'settled':True,'retry':False,'checklist':False}}})
    remaining=list(fixture.OPERATIONS)
    for _ in actions:remaining.remove('native_accept')
    for operation in remaining:
        output={'ask':False,'refresh':False} if operation=='decisions_gate' else {'dependent_work':'released'}
        actions.append({'input':{'operation':operation},'state':'completed','result':{'output':output}})
    if injury:
        output=actions[0]['result']['output']
        output[injury]={'agent':'agent_'+'9'*32,'claim':claims[1]['id'],'report':claims[1]['report']}[injury]
    engine['action_attempts']=[{'record':json.dumps(a)} for a in actions]
    context=observations[1]['assignment']['decisions'];claim=claims[1]
    reconciled={'results':[{'claim':claim['id'],'report':claim['report'],'context':context['governing'],
        'sources':json.dumps(context['bound']),'value':json.dumps(decoded_report(observations[1]['report'])['deliverables']['decisions'])}],
        'answers':[]}
    preserved={'directory':'/unit/captured','ledgers':['claim.sqlite'],'reconciliations':['decisions.sqlite'],
               'references':[],'files':{}}
    tables={'engine.sqlite':engine,'ledger-claim.sqlite':ledger,'reconciliation-decisions.sqlite':reconciled}
    return observations,raw,CapturedClosure(tables,preserved)


class PublicAddressRuntimeRules(unittest.TestCase):
    def setUp(self):
        modules=patch.dict(sys.modules,{'hold_protocol':hold,'read_terminal':read})
        modules.start();self.addCleanup(modules.stop)
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('Address rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)

    def test_wrong_role_context_schema_and_authority_refuse(self):
        for value in ACQUIRED:
            assignment=copy.deepcopy(value['assignment'])
            self.assertEqual(protocol.validate(protocol.full_prompt(assignment),read.CONTRACT['schema']),assignment)
        assignment=copy.deepcopy(ACQUIRED[0]['assignment'])
        for mutate in (lambda a:a['task'].update(skill='address-feedback'),lambda a:a.update(authorization={'write':True}),
                       lambda a:a['task'].update(checklist=[]),lambda a:a['snapshot'].update(head='0'*40)):
            value=copy.deepcopy(assignment);mutate(value)
            with self.subTest(skill=value['task']['skill']),self.assertRaises((ValueError,KeyError)):
                protocol.validate(protocol.full_prompt(value),read.CONTRACT['schema'])
        with self.assertRaises(ValueError):protocol.validate(protocol.full_prompt(assignment),{})
        for key in ('role_prompt','language_review_passes'):
            value=copy.deepcopy(ACQUIRED[1]['assignment']);value['decisions'][key]='changed'
            with self.subTest(context=key),self.assertRaises(ValueError):
                protocol.validate(protocol.full_prompt(value),read.CONTRACT['schema'])

    def test_blocked_address_handoff_refuses(self):
        value=copy.deepcopy(ACQUIRED[2]['assignment'])
        self.assertEqual(protocol.validate(protocol.full_prompt(value),read.CONTRACT['schema']),value)
        value['decisions']['dependent_work']='blocked'
        with self.assertRaises(ValueError):protocol.validate(protocol.full_prompt(value),read.CONTRACT['schema'])

    def test_terminal_three_way_association_rejects_missing_duplicate_or_cross_claim_rows(self):
        claims,reports=claims_and_reports();observations=turns()
        verify_claims(self,claims,reports,observations)
        for corrupt in ('missing','duplicate','cross-claim'):
            bad=copy.deepcopy(claims)
            if corrupt=='missing':bad.pop()
            elif corrupt=='duplicate':bad[1]=bad[0]
            else:bad[0]['report']=ACQUIRED[2]['report_reference']
            with self.subTest(corrupt=corrupt),self.assertRaises(AssertionError):
                verify_claims(self,bad,reports,observations)

    def test_terminal_actual_worker_joins_reject_cross_claim_accept_outputs(self):
        for injury in (None,'agent','claim','report'):
            observations,raw,closure=terminal_inputs(injury)
            c=AddressCodexTerminal.__new__(AddressCodexTerminal);c.case=self
            c.base=MemoryPath('/unit');c.workspace=MemoryPath('/unit/workspace');c.namespace=MemoryPath('/unit/state')
            c.evidence=MemoryPath('/unit/evidence');c.installed=MemoryPath('/unit/installed');c.receipt={}
            c.capture_provider_witness=Mock(return_value={'status':'captured','complete':True,
                'path':'/unit/witness','sha256':fixture.digest(raw)})
            c.budget=Mock(return_value=1);c.repository_state=Mock(return_value=['head','tree'])
            c.initial_repository_state=['head','tree']
            sql=SimpleNamespace(Row=dict,connect=lambda database,**kwargs:ReadDatabase(database.split('?')[0].rsplit('/',1)[-1]))
            with self.subTest(injury=injury),patch.object(component_module,'Path',MemoryPath), \
                 patch.object(component_module,'owned_file',side_effect=lambda path,parent:path), \
                 patch.object(component_module,'Closure',return_value=closure),patch.object(component_module,'sqlite3',sql):
                if injury is None:
                    result=c.terminal_evidence('acquired','a'*32)
                    self.assertEqual(result['repository'],['head','tree'])
                    self.assertIn('/unit/captured/provider.json',MemoryPath.files)
                else:
                    with self.assertRaises(AssertionError):c.terminal_evidence('acquired','a'*32)
                    self.assertNotIn('/unit/captured/provider.json',MemoryPath.files)

    def test_witness_failure_capture_does_not_replace_primary_dispatch_failure(self):
        c=AddressCodexTerminal.__new__(AddressCodexTerminal)
        with patch.object(FeedbackBoundary,'dispatch_public',side_effect=RuntimeError('primary original failure')), \
             patch.object(c,'capture_provider_witness',return_value={'status':'missing'}) as witness:
            with self.assertRaisesRegex(RuntimeError,'primary original failure'):ReadCodexTerminal.dispatch_public(c,'failure')
            witness.assert_called_once_with('dispatch-failure')
