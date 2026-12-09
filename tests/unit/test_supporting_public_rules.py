import dk_pr_fix as _policy_helpers
from prfix import flakes as flakes_policy
"""Supporting fixture rules use original validators and literal memory records."""
import dk_pr_fix as _policy_helpers
from prfix import flakes as ci_flakes_policy
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix
from cf_workflows import admission, ci_flakes
from prfix.publication import Publication, PublicationError
from tests import test_supporting_entry_runtime as fixture


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CARRIER = load('supporting_rule_carrier', fixture.FIXTURES / 'carrier.py')
BASE_REPORTS = load('supporting_rule_base_reports', fixture.main.FIXTURES / 'reports.py')
with patch.dict(sys.modules, {'base_reports': BASE_REPORTS}):
    REPORTS = load('supporting_rule_reports', fixture.FIXTURES / 'reports.py')
BASE_GITHUB = load('supporting_rule_base_github', fixture.main.FIXTURES / 'github.py')
with patch.dict(sys.modules, {'github': BASE_GITHUB}):
    WORLD = load('supporting_rule_world', fixture.FIXTURES / 'world.py')


def world_value():
    return {'evidence':{'metadata':{'id':117,'number':7,
            'html_url':'https://github.com/fixture/repository/pull/7','state':'open','merged':False,'draft':False,
            'title':'Original title','body':'Original body','updated_at':'fixture-time',
            'user':{'id':1,'login':'fixture'},
            'head':{'sha':'a'*40,'ref':'fix','repo':{'full_name':'fixture/repository'}},
            'base':{'sha':'b'*40,'ref':'main','repo':{'full_name':'fixture/repository'}}},
            'viewer':{'id':2,'login':'maintainer'},'comments':[],'reviews':[],'inline':[],'threads':[]},'writes':[],
            'run':{'id':41,'run_attempt':1,'status':'action_required','conclusion':'action_required'}}


def provider_value(world, profile='publish'):
    provider = object.__new__(WORLD.GitHub)
    provider.spec = {'profile': profile, 'head': 'a' * 40,
                     'pr': 'https://github.com/fixture/repository/pull/7'}
    provider.world = lambda: copy.deepcopy(world)
    def save(value):
        world.clear()
        world.update(copy.deepcopy(value))
    provider.save = save
    return provider


def publication_value(world, profile='publish'):
    provider = provider_value(world, profile)
    pr = {'host': 'github.com', 'owner': 'fixture', 'name': 'repository', 'number': 7,
          'url': provider.spec['pr']}
    kind = 'edit_pr' if profile == 'publish' else 'approve_fork_ci'
    authority = {'request_id': 'original', 'instruction': 'Publish only the exact original effect.',
                 'source': 'fixture-user:original'}
    plan = {'logical_run': 'supporting-unit', 'pr': pr, 'authorizations': {kind: authority},
            'options': {'permissions': {kind: True}}}
    ledger = Mock(spec=['transaction'])
    publisher = Publication(ledger, provider, Path('/unit/workspace'), plan,
                            source_validator=lambda source: source == 'accepted-original-report')
    proposal = {'kind': kind, 'head': 'a' * 40, 'target': 'b' * 40,
                'payload': {'title': 'Set fixture value to 2 from verified sources'} if profile == 'publish' else {'run_id': 41, 'attempt': 1},
                'sources': ['accepted-original-report']}
    return publisher, proposal


class BeforePersistence(BaseException):
    pass


class SupportingPublicRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen',
                       'subprocess.run', 'sqlite3.connect', 'socket.socket'):
            guard = patch(target, side_effect=AssertionError('supporting rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_carrier_binds_original_declared_context_and_redacts_capability(self):
        carrier=CARRIER
        request={'phase':'execute','context':{name:index for index,name in enumerate(carrier.CONTEXT)},
            'runtime_owner':{'run_id':'original-root','generation':1},
            'task_state':{'socket':'/engine-task-state/rpc.sock','token':'must-stay-private'}}
        request['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':123,
            'scope':{'phase':'execute','context':copy.deepcopy(request['context']),'runtime_owner':copy.deepcopy(request['runtime_owner'])}}
        request['context'].update(execution_fingerprint='original-fingerprint',credential_refs={'GH_TOKEN':'secret-reference'})
        record=carrier.retained(request,'publication_execute')
        self.assertNotIn('must-stay-private',json.dumps(record))
        self.assertNotIn('secret-reference',json.dumps(record))
        self.assertEqual(record['context']['credential_refs'],{'GH_TOKEN':'present'})
        for mutate in (lambda v:v['caller_deadline']['scope'].update(phase='reconcile'),
            lambda v:v['caller_deadline']['scope']['context'].update(operation_key='foreign'),
            lambda v:v['caller_deadline']['scope']['runtime_owner'].update(generation=2)):
            changed=copy.deepcopy(request);mutate(changed)
            with self.assertRaises(AssertionError):carrier.retained(changed,'publication_execute')
        with self.assertRaises(AssertionError):carrier.retained(request,'arbitrary-command')

    def test_completed_observation_has_new_bounded_caller_and_unchanged_original_deadline(self):
        original={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':17,'boot_id':'original-boot'}
        captured={'caller_deadline':copy.deepcopy(original)}
        end=fixture.completed_observation_end({'status':'succeeded'},captured,original,1_000_000_000)
        self.assertGreater(int(end*1e9),1_000_000_000)
        self.assertLessEqual(int(end*1e9),31_000_000_000)
        self.assertEqual(captured['caller_deadline'],original)
        for status in ('running','waiting','failed','canceled','needs_attention','skipped'):
            with self.subTest(status=status),self.assertRaisesRegex(AssertionError,'durably succeeded'):
                fixture.completed_observation_end({'status':status},captured,original,1_000_000_000)
        changed=copy.deepcopy(captured);changed['caller_deadline']['end_ns']+=1
        with self.assertRaisesRegex(AssertionError,'deadline changed'):
            fixture.completed_observation_end({'status':'succeeded'},changed,original,1_000_000_000)
        with self.assertRaisesRegex(AssertionError,'expired incomplete'):
            fixture.incomplete_observation_end({'status':'waiting'},captured,original,1_000_000_000)
        self.assertLessEqual(int(fixture.incomplete_observation_end({'status':'waiting'},captured,original,1)*1e9),17)

    def test_flakes_native_report_cannot_invent_linkage_or_waiver(self):
        assignment={'repository':'github.com/fixture/repository','options':{'lookback_days':30,'max_runs':100,'max_issues':500},
            'tests':[{'workflow':'unit.yml','job':'Unit','test':name,'status':status,'observations':['91/2/92'],
                'links':[{'issue':'https://github.com/fixture/repository/issues/9'}] if status=='linked' else []}
                for name,status in [('TestFlaky','linked'),('TestBroken','candidate')]],'gaps':['retained gap']}
        result=REPORTS.report(assignment,Path('/unit/workspace'))
        self.assertEqual({item['test']:item['status'] for item in result['tests']},{'TestFlaky':'linked','TestBroken':'candidate'})
        self.assertIsNone(result['tests'][1]['issue']);self.assertEqual(result['gaps'],['retained gap'])
        self.assertEqual(set(result),{'summary','tests','gaps'})


    def test_native_wire_uses_original_operation_strings_and_exact_independent_audience(self):
        root = Path('/unit/workspace')
        def read(path):
            self.assertEqual(path, root / 'AGENTS.md')
            return b'Original source.\n'
        assignment = {'task': {'kind': 'task', 'skill': 'prepare-publication', 'checklist': []},
                      'authorization': {'edit_pr': {}}, 'snapshot': {'head': 'a' * 40, 'target': 'b' * 40}}
        with patch.object(Path, 'read_bytes', read):
            result = REPORTS.report(assignment, root)
            self.assertIsInstance(result['operations'][0], str)
            operation = json.loads(result['operations'][0])
            self.assertEqual(operation['kind'], 'edit_pr')
            self.assertEqual(result['evidence'][0]['sha256'], hashlib.sha256(b'Original source.\n').hexdigest())
            for kind in ('edit_pr', 'approve_fork_ci', 'push', 'create_pr'):
                audience = REPORTS.report({'task': {'kind': 'publication_audience', 'checklist': []},
                    'payload': {'fingerprint': 'c' * 64, 'intent': {**operation, 'kind': kind}}}, root)
                self.assertEqual(audience['audience']['fingerprint'], 'c' * 64)
                self.assertEqual(audience['operations'], [])
                self.assertFalse(audience['changes'])

    def test_closed_world_effect_arguments_and_replays_refuse_without_foreign_writes(self):
        world = world_value()
        provider = provider_value(world)
        payload = {'title': 'Set fixture value to 2 from verified sources'}
        provider.request('PATCH', 'repos/fixture/repository/pulls/7', payload)
        self.assertEqual(len(world['writes']), 1)
        with self.assertRaises(AssertionError):
            provider.request('PATCH', 'repos/fixture/repository/pulls/7', payload)
        for method, path in [('PATCH', 'repos/foreign/repository/pulls/7'), ('POST', 'repos/fixture/repository/issues')]:
            before = copy.deepcopy(world)
            with self.subTest(method=method, path=path), self.assertRaises(AssertionError):
                provider.request(method, path, {})
            self.assertEqual(world, before)
        world = world_value()
        provider = provider_value(world, 'ci-approve')
        with self.assertRaises(AssertionError):
            provider.request('POST', 'repos/fixture/repository/actions/runs/42/approve', {})
        provider.request('POST', 'repos/fixture/repository/actions/runs/41/approve', {})
        self.assertEqual(world['run']['status'], 'queued')
        with self.assertRaises(AssertionError):
            provider.request('POST', 'repos/fixture/repository/actions/runs/41/approve', {})

    def test_publication_metadata_identity_refuses_before_any_persistence(self):
        original = world_value()
        publisher, proposal = publication_value(original)
        publisher.ledger.transaction.side_effect = BeforePersistence
        with self.assertRaises(BeforePersistence):
            publisher.prepare(proposal)
        publisher.ledger.transaction.assert_called_once()
        injuries = [('missing', lambda m: m.pop('id')), ('zero', lambda m: m.update(id=0)),
            ('negative', lambda m: m.update(id=-1)), ('boolean', lambda m: m.update(id=True)),
            ('foreign-number', lambda m: m.update(number=8)),
            ('foreign-url', lambda m: m.update(html_url='https://github.com/foreign/repository/pull/7')),
            ('foreign-repository', lambda m: m['base']['repo'].update(full_name='foreign/repository'))]
        for name, injure in injuries:
            world = copy.deepcopy(original)
            injure(world['evidence']['metadata'])
            publisher, proposal = publication_value(world)
            publisher.ledger.transaction.side_effect = BeforePersistence
            with self.subTest(injury=name), self.assertRaises((PublicationError, AssertionError)):
                publisher.prepare(proposal)
            publisher.ledger.transaction.assert_not_called()
            self.assertEqual(world['writes'], [])

    def test_fork_run_attempt_head_repository_pr_and_status_use_original_publication_guards(self):
        original = world_value()
        original['evidence']['metadata']['head']['repo']['full_name'] = 'contributor/repository'
        original['run'].update(event='pull_request', head_sha='a' * 40,
            repository={'full_name': 'fixture/repository'}, head_repository={'full_name': 'contributor/repository'},
            head_branch='fix', pull_requests=[{'number': 7}], path='.github/workflows/unit.yml@refs/pull/7/merge')
        publisher, proposal = publication_value(original, 'ci-approve')
        publisher.ledger.transaction.side_effect = BeforePersistence
        with self.assertRaises(BeforePersistence):
            publisher.prepare(proposal)
        publisher.ledger.transaction.assert_called_once()
        for field, value in [('run_attempt', 2), ('head_sha', 'c' * 40),
                             ('head_repository', {'full_name': 'foreign/repository'}),
                             ('pull_requests', [{'number': 8}]), ('status', 'completed')]:
            world = copy.deepcopy(original)
            world['run'][field] = value
            if field == 'status': world['run']['conclusion'] = 'success'
            publisher, proposal = publication_value(world, 'ci-approve')
            publisher.ledger.transaction.side_effect = BeforePersistence
            with self.subTest(field=field), self.assertRaises(PublicationError):
                publisher.prepare(proposal)
            publisher.ledger.transaction.assert_not_called()
            self.assertEqual(world['writes'], [])

    def test_flakes_collect_report_linkage_and_attempt_refusals_use_exact_memory_evidence(self):
        world = world_value()
        provider = provider_value(world, 'flakes')
        target = {'host': 'github.com', 'owner': 'fixture', 'name': 'repository', 'repository': 'github.com/fixture/repository'}
        options = {key: {'value': value} for key, value in {'lookback_days': 30, 'max_runs': 100, 'max_issues': 500}.items()}
        found = flakes_policy.collect(provider, target, options, 1796515200)
        assignment = {'options': {key: value['value'] for key, value in options.items()},
                      **{key: found[key] for key in ('repository', 'since', 'runs', 'issues', 'observations', 'tests',
                                                    'declared_unobserved', 'limits_reached', 'gaps')}}
        report = REPORTS.report(assignment, Path('/unit/workspace'))
        self.assertEqual(len(ci_flakes_policy.check_report(report, found)[0]), 2)
        forged = copy.deepcopy(report)
        [candidate] = [item for item in forged['tests'] if item['test'] == 'TestBroken']
        candidate['status'] = 'linked'
        with self.assertRaises(ci_flakes_policy.AdmissionError):
            ci_flakes_policy.check_report(forged, found)
        with self.assertRaises(AssertionError):
            provider.failure_logs(target, '91', '92', 1)
        self.assertEqual(world['writes'], [])
