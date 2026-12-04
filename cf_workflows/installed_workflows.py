"""One captured public feedback-read workflow; no caller-selected orchestration.

Requires the separately pinned engine workflow-result API. Scripted port tests
establish this adapter's contract, not real helper/native runtime qualification.
"""
import copy
import hashlib
import os
import re
from pathlib import Path

from . import admission, derived_package, dk_pr_feedback, dk_pr_fix, installed_plans
from .installed_semantics import SemanticTransport
from .validator_binding import BindingError

ENTRY = 'dk-pr-feedback-read'
WORKFLOW = 'workflows/feedback-read.yml'


class FeedbackReadTransport(SemanticTransport):
    def structural_admission(self, *, defaults=None, **arguments):
        prepared = admission.prepare(**arguments, defaults=defaults, read_asset=self.read_asset)
        if prepared['preflight'] != 'prepared':
            return prepared
        record = prepared['prepared']
        admission.require(self.context['skill'] == ENTRY, 'target.procedure', 'feedback-read binding required')
        admission.require(not record['semantic_required'] and not record['custom']['skills'],
                          'custom', 'the installed feedback-read preset accepts no custom inputs')
        admission.require(not any(v['effective'] for v in record['effective_permissions'].values()),
                          'permissions', 'feedback-read accepts no effective write permission')
        snapshot = dk_pr_fix.prepared_snapshot(record)
        failure = (dk_pr_fix._constraints({'snapshot': snapshot}, 'fix', 'cf-workflows:' + ENTRY) or
                   dk_pr_feedback._check_plan(ENTRY, snapshot))
        if failure:
            raise admission.AdmissionError(*failure)
        self.check_enclosing_scope(reserve=False)
        projection = dk_pr_fix.prepared_projection(record)
        projection['inputs'] = dk_pr_feedback.workflow_projection(ENTRY, projection['inputs'], {})
        try:
            root, identity = derived_package.stage(self.context, self.engine, self.retained_root,
                                                   target=WORKFLOW, public=True)
        except ValueError as error:
            raise BindingError(str(error)) from None
        scope = self.context['scope']
        config = admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration')
        self.workflow = {'intent': {'scope': copy.deepcopy(scope), 'derived_root': root,
            'derived_digest': identity['digest'], 'inputs': projection['inputs'],
            'secret_refs': {'github_token': installed_plans.SECRET_REFERENCE}}}
        expected_scope = {'original_package_digest': scope['original_digest'],
            'derived_package_digest': identity['digest'], 'host_digest': scope['host_digest'],
            'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        report = self.engine.inspect_workflow_pure_v1(workflow=copy.deepcopy(self.workflow))
        self.pure = installed_plans.evidence(report, scope=expected_scope,
            config_sha256=hashlib.sha256(config).hexdigest(),
            inputs_sha256=installed_plans.inputs_digest(projection['inputs']),
            providers=record['runtime']['providers'], workflow=WORKFLOW)
        if not self.pure['bound']:
            raise BindingError('engine refused the original feedback-read controls: ' +
                               ','.join(self.pure.get('diagnostics', [])))
        self.workflow['expected_pure_identity'] = self.pure['identity']
        admission.require(self.engine.inspect_workflow_pure_v1(workflow=copy.deepcopy(self.workflow)) == report and
            admission.read_file(self.roots['repository'], 'agents.yml', 'engine_configuration') == config and
            self.engine.package_identity(root=root) == identity, 'workflow_capture',
            'public capture changed before workflow reservation')
        self.identity = identity
        self.prepared_digest = prepared['prepared_digest']
        # The full workflow remains pending until configured engine admission.
        # No generic provider capabilities or config-leaf binding are invented.
        return admission._finish(record, {'engine': identity['engine_version'],
            'engine_required': [], 'required': [], 'bindings': {
                self.pure['selected_role']: {'provider': admission.CODEX_PROVIDER,
                    'workflow_binding': {'entry': ENTRY, 'pure_identity': report['identity'],
                                         'execution_authority': 'none'}}}})

    def _projection(self, projection, run_id=None):
        admission.fields(projection, 'workflow_projection',
                         ('version', 'run_id', 'status', 'package', 'provenance'))
        scope = self.context['scope']
        provenance = {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
            'skill': ENTRY, 'purpose': 'workflow'}
        package = {key: self.identity[key] for key in
                   ('name', 'version', 'engine_version', 'skill', 'workflow', 'digest', 'host_digest')}
        admission.require(type(projection['version']) is int and projection['version'] == 1 and
            isinstance(projection['run_id'], str) and re.fullmatch('[0-9a-f]{32}', projection['run_id']) and
            (run_id is None or projection['run_id'] == run_id) and projection['package'] == package and
            projection['provenance'] == provenance, 'workflow_projection',
            'engine result belongs to another original root or capture')
        return projection

    def _observation(self, value, workflow, run_id, *, result=False):
        admission.fields(value, 'workflow_result' if result else 'workflow_status',
            ('version', 'workflow', 'plan_identity', 'terminal', 'succeeded') + (('ready',) if result else ()),
            ('outputs',) if result else ())
        projection = self._projection(value['workflow'], run_id)
        terminal = projection['status'] in ('succeeded', 'failed', 'canceled', 'skipped')
        admission.require(type(value['version']) is int and value['version'] == 1 and
            value['plan_identity'] == workflow['expected_identity'] and
            type(value['terminal']) is bool and value['terminal'] == terminal and
            type(value['succeeded']) is bool and value['succeeded'] == (projection['status'] == 'succeeded'),
            'workflow_result', 'workflow lifecycle or plan identity differs')
        if result:
            admission.require(type(value['ready']) is bool and
                (value['ready'] and value['succeeded'] or not value['ready'] and 'outputs' not in value),
                'workflow_result', 'unreadable workflow result cannot supply outputs')
        return value

    def resume(self):
        """Read an attempted original before mutable installation/config preparation."""
        self.check_enclosing_scope(reserve=False)
        directory = self.retained_root / 'workflows'
        path = directory / (self.request_key + '.json')
        if not os.path.lexists(path):
            return None
        # Validate the directory chain before creating/opening its lock.
        derived_package.safe_directory(directory)
        with derived_package.lock(directory / (self.request_key + '.lock')):
            saved = derived_package.read(path)
            admission.fields(saved, 'workflow_reservation', ('version', 'binding', 'workflow', 'attempted'),
                             ('configured',))
            admission.require(type(saved['version']) is int and saved['version'] == 1 and
                type(saved['attempted']) is bool, 'workflow_reservation', 'invalid original workflow reservation')
            binding = admission.fields(saved['binding'], 'workflow_binding',
                ('scope', 'prepared_digest', 'workflow', 'pure', 'request_document', 'request_inputs', 'identity'))
            admission.require(binding['scope'] == self.context['scope'] and
                binding['request_inputs'] == self.context['request']['inputs'],
                'workflow_reservation', 'original workflow request or scope changed')
            if not saved['attempted']:
                return None
            workflow = saved['workflow']
            admission.fields(workflow, 'workflow_intent', ('intent', 'expected_pure_identity', 'expected_identity'))
            intent = admission.fields(workflow['intent'], 'workflow_intent.intent',
                ('scope', 'derived_root', 'derived_digest', 'inputs', 'secret_refs'))
            key = admission.digest({'source': self.context['scope']['original_digest'],
                'host': self.context['scope']['host_digest'], 'skill': ENTRY, 'target': WORKFLOW})
            admission.require({k: v for k, v in workflow.items() if k != 'expected_identity'} == binding['workflow'] and
                intent['scope'] == binding['scope'] and
                intent['derived_root'] == str(self.retained_root / 'packages' / key) and
                intent['secret_refs'] == {'github_token': installed_plans.SECRET_REFERENCE} and
                workflow['expected_pure_identity'] == binding['pure']['identity'] and
                saved.get('configured', {}).get('identity') == workflow['expected_identity'] and
                all(isinstance(workflow[k], str) and admission.SHA256.fullmatch(workflow[k])
                    for k in ('expected_pure_identity', 'expected_identity')),
                'workflow_reservation', 'original bound workflow intent changed')
            self.identity = binding['identity']
            admission.require(self.identity['skill'] == ENTRY and self.identity['workflow'] == WORKFLOW and
                self.identity['digest'] == workflow['intent']['derived_digest'] and
                self.engine.package_identity(root=intent['derived_root']) == self.identity,
                'workflow_reservation', 'original retained public package changed')
            return self.lookup(workflow)

    def lookup(self, workflow):
        found = self.engine.lookup_workflow(workflow=copy.deepcopy(workflow))
        admission.fields(found, 'workflow_lookup', ('found',), ('retained',))
        admission.require(type(found['found']) is bool, 'workflow_lookup', 'expected boolean lookup state')
        if not found['found']:
            return {'status': 'waiting', 'phase': 'reconciliation', 'uncertain': True}
        return self.observe(workflow, found['retained'])

    def observe(self, workflow, run):
        run = self._projection(run)
        run_id = run['run_id']
        status = self._observation(self.engine.workflow_status(workflow=copy.deepcopy(workflow), run_id=run_id),
                                   workflow, run_id)
        result = self._observation(self.engine.read_workflow_result(workflow=copy.deepcopy(workflow),
            run_id=run_id), workflow, run_id, result=True)
        response = {'status': 'waiting', 'run_id': run_id, 'engine_status': status,
                    'workflow_result': result, 'target_execution': 'requested'}
        if result['ready']:
            outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', ('complete', 'provisional'))
            admission.require(all(type(v) is bool for v in outputs.values()) and
                not (outputs['complete'] and outputs['provisional']), 'workflow_result.outputs',
                'expected independent boolean complete and provisional outputs')
            response.update(status='complete' if outputs['complete'] else 'settled', **outputs)
        elif result['terminal']:
            response['status'] = 'blocked'
            response['error'] = {'path': 'workflow_result', 'message': 'original root has no readable application result'}
        else:
            gates = self.engine.read_workflow_gates(workflow=copy.deepcopy(workflow), run_id=run_id)
            admission.fields(gates, 'workflow_gates', ('version', 'session', 'plan_identity', 'gates'))
            self._projection(gates['session'], run_id)
            admission.require(type(gates['version']) is int and gates['version'] == 1 and
                gates['plan_identity'] == workflow['expected_identity'] and isinstance(gates['gates'], list),
                'workflow_gates', 'original workflow gate binding differs')
            response['gates'] = gates
        return response

    def execute(self, prepared):
        self.check_enclosing_scope(reserve=True)
        directory = derived_package.safe_directory(self.retained_root / 'workflows')
        path = directory / (self.request_key + '.json')
        with derived_package.lock(directory / (self.request_key + '.lock')):
            workflow = copy.deepcopy(self.workflow)
            binding = {'scope': self.context['scope'], 'prepared_digest': self.prepared_digest,
                       'workflow': copy.deepcopy(workflow), 'pure': self.pure,
                       'request_document': prepared['state']['request_document'],
                       'request_inputs': copy.deepcopy(self.context['request']['inputs']),
                       'identity': copy.deepcopy(self.identity)}
            if os.path.lexists(path):
                saved = derived_package.read(path)
                admission.fields(saved, 'workflow_reservation', ('version', 'binding', 'workflow', 'attempted'),
                                 ('configured',))
                admission.require(type(saved['version']) is int and saved['version'] == 1 and
                    type(saved['attempted']) is bool and saved['binding'] == binding,
                    'workflow_reservation', 'original workflow request or capture changed')
                workflow = saved['workflow']
                admission.require({k: v for k, v in workflow.items() if k != 'expected_identity'} == self.workflow,
                                  'workflow_reservation', 'original workflow intent changed')
                if saved['attempted']:
                    admission.require(saved.get('configured', {}).get('identity') == workflow.get('expected_identity') and
                        isinstance(workflow.get('expected_identity'), str) and
                        admission.SHA256.fullmatch(workflow['expected_identity']), 'workflow_reservation',
                        'original configured identity is missing')
            else:
                saved = {'version': 1, 'binding': binding, 'workflow': workflow, 'attempted': False}
                derived_package.write(path, saved)
            if not saved['attempted']:
                plan = self.engine.inspect_workflow(workflow=copy.deepcopy(workflow))
                admission.require(isinstance(plan, dict) and type(plan.get('version')) is int and plan['version'] == 1 and
                    plan.get('bound') is True and plan.get('selection_binding') == 'actual-configured-runner' and
                    type(plan.get('pending')) is bool and type(plan.get('admitted')) is bool and
                    plan['admitted'] == (not plan['pending']) and
                    plan.get('selected_role') == self.pure['selected_role'] and
                    plan.get('selected_runtime') == self.pure['selected_runtime'] and
                    isinstance(plan.get('identity'), str) and admission.SHA256.fullmatch(plan['identity']) and
                    not plan.get('diagnostics'), 'workflow_admission',
                    'configured controller did not bind the original public workflow')
                workflow['expected_identity'] = plan['identity']
                # Stage only the existing preflight's private request, never an
                # arbitrary assignment or workflow. Persist before one start.
                dk_pr_fix.stage_request(prepared)
                saved.update(workflow=workflow, configured=copy.deepcopy(plan), attempted=True)
                derived_package.write(path, saved)
                try:
                    run = self.engine.start_workflow(workflow=copy.deepcopy(workflow))
                except Exception:
                    return {'status': 'waiting', 'phase': 'reconciliation', 'uncertain': True}
            else:
                return self.lookup(workflow)
            return self.observe(workflow, run)
def dispatch(context, engine, *, retained_root=None):
    admission.require(type(context.get('version')) is int and context['version'] == 1 and context['skill'] == ENTRY and
                      context['scope']['skill'] == ENTRY, 'dispatcher.scope', 'feedback-read scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed feedback-read requires the separately pinned workflow-result API')
    inputs = context['request']['inputs']
    install, repository = Path(context['scope']['original_root']), Path(context['scope']['workspace'])
    transport = FeedbackReadTransport(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        resumed = transport.resume()
        if resumed is not None:
            return resumed
        prepared = dk_pr_feedback.preflight(ENTRY, request=copy.deepcopy(inputs['request']),
            configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
            invocation=copy.deepcopy(inputs.get('invocation')), options=copy.deepcopy(inputs.get('entry_inputs', {}).get('options')),
            repository=repository, transport=transport, install=install)
        if prepared['preflight'] != 'admitted':
            return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
        return transport.execute(prepared)
    except BindingError as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
    except (OSError, RuntimeError, AttributeError) as error:
        return {'status': 'blocked', 'error': {'path': 'installed_workflow', 'message': str(error)}}
