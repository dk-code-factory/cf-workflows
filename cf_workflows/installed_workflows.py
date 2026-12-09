"""Five fixed captured public workflows; no caller-selected orchestration.

Requires the separately pinned engine workflow-result API. Scripted port tests
establish this adapter's contract, not real helper/native runtime qualification.
"""
import copy
import hashlib
import os
import re
from pathlib import Path

from . import admission, derived_package, drafting, dk_ci, dk_pr_feedback, dk_pr_fix, installed_plans, installed_workflow_state, installed_issue_journal
from .installed_semantics import SemanticTransport
from .validator_binding import BindingError

ENTRY = 'dk-pr-feedback-read'
WORKFLOW = 'workflows/feedback-read.yml'


class _PublicWorkflowTransport(SemanticTransport):
    def __init__(self, context, *args, **kwargs):
        self.contract = (installed_workflow_state._issue_contract(context['scope']['skill'])
            if installed_issue_journal.applicable(context) else
            installed_workflow_state.contract(context['scope']['skill']))
        admission.require(context['skill'] == self.contract.entry == self._entry,
                          'dispatcher.scope', self._scope_error)
        super().__init__(context, *args, **kwargs)

    def structural_admission(self, *, defaults=None, **arguments):
        prepared = admission.prepare(**arguments, defaults=defaults, read_asset=self.read_asset)
        if prepared['preflight'] != 'prepared':
            return prepared
        record = prepared['prepared']
        self._check_prepared(record)
        self.check_enclosing_scope(reserve=False)
        projection = self._prepared_projection(record)
        if self.contract.workflow == installed_issue_journal._H.TARGET:
            original = installed_issue_journal.reserve(self, projection)
            projection['inputs']['owner_nonce'] = original['issue']['nonce']
            if self.contract.entry == 'dk-alternatives-review':
                projection['inputs']['entry'] = self.contract.entry
        if self.contract.entry in (ENTRY, 'dk-pr-feedback-address', 'dk-pr-feedback-reply'):
            options = self.context['request']['inputs'].get('entry_inputs', {}).get('options')
            projection['inputs'] = dk_pr_feedback.workflow_projection(self.contract.entry, projection['inputs'],
                dk_pr_feedback.check_options(self.contract.entry, options))
        scope = self.context['scope']
        try:
            # Refuse a stale enclosing source/host before capture creates any
            # retained directories. Staging still rechecks under its own lock.
            original = self.engine.package_identity(root=scope['original_root'])
            if original['digest'] != scope['original_digest'] or original['host_digest'] != scope['host_digest']:
                raise ValueError('original installed package identity differs')
            root, identity = derived_package.stage(self.context, self.engine, self.retained_root,
                                                   target=self.contract.workflow, public=True)
        except ValueError as error:
            if self.contract.entry == 'dk-pr-fix':
                raise admission.AdmissionError('workflow_capture', str(error)) from None
            raise BindingError(str(error)) from None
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
            providers=record['runtime']['providers'], workflow=self.contract.workflow)
        if not self.pure['bound']:
            raise BindingError('engine refused the original ' + self.contract.entry.removeprefix('dk-pr-') + ' controls: ' +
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
                    'workflow_binding': {'entry': self.contract.entry, 'pure_identity': report['identity'],
                                         'execution_authority': 'none'}}}})

    def _prepared_projection(self, record):
        return dk_pr_fix.prepared_projection(record, repository_only=True) if self.contract.workflow == installed_issue_journal._H.TARGET else dk_pr_fix.prepared_projection(record)

    def _projection(self, projection, run_id=None):
        admission.fields(projection, 'workflow_projection',
                         ('version', 'run_id', 'status', 'package', 'provenance'))
        scope = self.context['scope']
        provenance = {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
            'skill': self.contract.entry, 'purpose': 'workflow'}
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
        if self.contract.workflow == installed_issue_journal._H.TARGET:
            if not os.path.lexists(path):
                installed_issue_journal._H.require(not os.path.lexists(self.retained_root / 'outer-request.json'),
                    'original ISSUE index missing; restore original state')
                return None
            return installed_issue_journal.resume(self)
        if not os.path.lexists(path):
            return None
        # Validate the directory chain before creating/opening its lock.
        derived_package.safe_directory(directory)
        with derived_package.lock(directory / (self.request_key + '.lock')):
            saved = derived_package.read(path)
            installed_workflow_state.validate(saved, self.retained_root, self.context['scope'])
            binding = saved['binding']
            admission.require(binding['request_inputs_digest'] == admission.digest(self.context['request']['inputs']),
                'workflow_reservation', 'original workflow request or scope changed')
            if not saved['attempted']:
                return None
            workflow = saved['workflow']
            self.identity = binding['identity']
            admission.require(self.engine.package_identity(root=workflow['intent']['derived_root']) == self.identity,
                'workflow_reservation', 'original retained public package changed')
            return self.lookup(workflow)

    def lookup(self, workflow):
        found = self.engine.lookup_workflow(workflow=copy.deepcopy(workflow))
        admission.fields(found, 'workflow_lookup', ('found',), ('retained',))
        admission.require(type(found['found']) is bool, 'workflow_lookup', 'expected boolean lookup state')
        if not found['found']:
            return {'status': 'waiting', 'phase': 'reconciliation', 'uncertain': True}
        return self.observe(workflow, found['retained'], _once=True)

    def observe(self, workflow, run, *, _once=False):
        run = self._projection(run)
        run_id = run['run_id']
        # A capable bridge waits inside this caller's existing request instead
        # of repeatedly verifying an unchanged family on separate status reads.
        # Immediate observations use the same authenticated lifecycle fields
        # already returned by the independently checked result read below.
        if _once and self._caller_deadline is not None:
            self.caller_end_ns()
        observe_status = None if _once else getattr(self.engine, 'wait_workflow_status', None)
        status = None
        if callable(observe_status):
            # A changed family is not necessarily a settled root. Keep this
            # invocation's original end while observing subsequent changes.
            original_end = self.caller_end_ns()
            while True:
                admission.require(self.caller_end_ns() == original_end, 'caller_deadline',
                                  'workflow wait changed the original caller end')
                status = self._observation(observe_status(workflow=copy.deepcopy(workflow), run_id=run_id),
                                           workflow, run_id)
                if status['workflow']['status'] not in ('queued', 'running'):
                    break
                gates = self._workflow_gates(workflow, run_id)
                admission.require(all(type(gate) is dict and gate.get('state') in
                    ('pending', 'accepted', 'consumed', 'canceled', 'replaced')
                    for gate in gates['gates']), 'workflow_gates', 'unsupported retained gate state')
                if any(gate['state'] == 'pending' for gate in gates['gates']):
                    break
        result = self._observation(self.engine.read_workflow_result(workflow=copy.deepcopy(workflow),
            run_id=run_id), workflow, run_id, result=True)
        if status is None:
            status = {key: copy.deepcopy(result[key]) for key in
                      ('version', 'workflow', 'plan_identity', 'terminal', 'succeeded')}
        response = {'status': 'waiting', 'run_id': run_id, 'engine_status': status,
                    'workflow_result': result, 'target_execution': 'requested'}
        if result['ready']:
            outputs = self._outputs(result)
            response.update(status='complete' if outputs['complete'] else 'settled', **outputs)
        elif result['terminal']:
            response['status'] = 'blocked'
            response['error'] = {'path': 'workflow_result', 'message': 'original root has no readable application result'}
        else:
            gates = self._workflow_gates(workflow, run_id)
            response['gates'] = gates
        return response

    def _workflow_gates(self, workflow, run_id):
        gates = self.engine.read_workflow_gates(workflow=copy.deepcopy(workflow), run_id=run_id)
        admission.fields(gates, 'workflow_gates', ('version', 'session', 'plan_identity', 'gates'))
        self._projection(gates['session'], run_id)
        admission.require(type(gates['version']) is int and gates['version'] == 1 and
            gates['plan_identity'] == workflow['expected_identity'] and isinstance(gates['gates'], list),
            'workflow_gates', 'original workflow gate binding differs')
        return gates

    def execute(self, prepared):
        self.check_enclosing_scope(reserve=False if self.contract.workflow == installed_issue_journal._H.TARGET else True)
        directory = derived_package.safe_directory(self.retained_root / 'workflows')
        path = directory / (self.request_key + '.json')
        with derived_package.lock(directory / (self.request_key + '.lock')):
            workflow = copy.deepcopy(self.workflow)
            binding = {'scope': self.context['scope'], 'prepared_digest': self.prepared_digest,
                       'workflow': copy.deepcopy(workflow), 'pure': self.pure,
                       'request_inputs_digest': admission.digest(self.context['request']['inputs']),
                       'identity': copy.deepcopy(self.identity)}
            if self.contract.workflow == installed_issue_journal._H.TARGET:
                saved = installed_issue_journal.for_execute(self, binding)
                if saved['attempted']:
                    return installed_issue_journal._lookup(self, saved)
                workflow = saved['workflow']
            else:
                if os.path.lexists(path):
                    saved = derived_package.read(path)
                    installed_workflow_state.validate(saved, self.retained_root, self.context['scope'])
                    admission.require(saved['binding'] == binding,
                        'workflow_reservation', 'original workflow request or capture changed')
                    workflow = saved['workflow']
                else:
                    saved = {'schema_version': 1, 'kind': 'installed_workflow_request',
                             'binding': binding, 'workflow': workflow, 'attempted': False}
                    installed_workflow_state.validate(saved, self.retained_root, self.context['scope'])
                    derived_package.write(path, saved)
            if not saved['attempted']:
                plan = self.engine.inspect_workflow(workflow=copy.deepcopy(workflow))
                plan = installed_workflow_state.configured(plan, self.pure)
                workflow['expected_identity'] = plan['identity']
                attempted = {**saved, 'workflow': workflow, 'configured': plan, 'attempted': True}
                # Check the exact bytes the existing bounded reader will reopen,
                # before staging the private request or attempting any start.
                if self.contract.workflow == installed_issue_journal._H.TARGET:
                    installed_workflow_state._issue_attempt(attempted, self.retained_root, self.context['scope'])
                else:
                    installed_workflow_state.validate(attempted, self.retained_root, self.context['scope'])
                # Stage only the existing preflight's private request, never an
                # arbitrary assignment or workflow. Persist before one start.
                if self.contract.workflow == installed_issue_journal._H.TARGET:
                    installed_issue_journal.check_request(self, prepared)
                dk_pr_fix.stage_request(prepared)
                if self.contract.workflow == installed_issue_journal._H.TARGET:
                    installed_issue_journal.commit(self, attempted)
                else:
                    derived_package.write(path, attempted)
                try:
                    run = self.engine.start_workflow(workflow=copy.deepcopy(workflow))
                except Exception:
                    return {'status': 'waiting', 'phase': 'reconciliation', 'uncertain': True}
            else:
                return self.lookup(workflow)
            # Admission is durable before this first observation. Return the
            # actual current root promptly without consuming the work allowance.
            return self.observe(workflow, run, _once=True)


class FeedbackReadTransport(_PublicWorkflowTransport):
    _entry = ENTRY
    _scope_error = 'feedback-read scope required'

    def _check_prepared(self, record):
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

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', ('complete', 'provisional'))
        admission.require(all(type(v) is bool for v in outputs.values()) and
            not (outputs['complete'] and outputs['provisional']), 'workflow_result.outputs',
            'expected independent boolean complete and provisional outputs')
        return outputs


class FeedbackAddressTransport(FeedbackReadTransport):
    _entry = 'dk-pr-feedback-address'
    _scope_error = 'feedback-address scope required'

    def _check_prepared(self, record):
        admission.require(self.context['skill'] == self._entry, 'target.procedure', 'feedback-address binding required')
        admission.require(not record['semantic_required'] and not record['custom']['skills'],
                          'custom', 'the installed feedback-address preset accepts no custom inputs')
        admission.require(not any(v['effective'] for v in record['effective_permissions'].values()),
                          'permissions', 'feedback-address accepts no effective remote-write permission')
        snapshot = dk_pr_fix.prepared_snapshot(record)
        failure = (dk_pr_fix._constraints({'snapshot': snapshot}, 'fix', 'cf-workflows:' + self._entry) or
                   dk_pr_feedback._check_plan(self._entry, snapshot))
        if failure:
            raise admission.AdmissionError(*failure)


class FeedbackReplyTransport(FeedbackReadTransport):
    _entry = 'dk-pr-feedback-reply'
    _scope_error = 'feedback-reply scope required'

    def _check_prepared(self, record):
        admission.require(self.context['skill'] == self._entry, 'target.procedure', 'feedback-reply binding required')
        admission.require(not record['semantic_required'] and not record['custom']['skills'],
                          'custom', 'the installed feedback-reply preset accepts no custom inputs')
        effective = {action for action, value in record['effective_permissions'].items() if value['effective']}
        admission.require(effective <= set(dk_pr_feedback.ENTRIES[self._entry]['actions']),
                          'permissions', 'feedback-reply accepts only reply and resolve_thread permissions')
        snapshot = dk_pr_fix.prepared_snapshot(record)
        failure = (dk_pr_fix._constraints({'snapshot': snapshot}, 'fix', 'cf-workflows:' + self._entry) or
                   dk_pr_feedback._check_plan(self._entry, snapshot))
        if failure:
            raise admission.AdmissionError(*failure)


class RepositoryDraftingTransport(_PublicWorkflowTransport):
    """Fixed read-only commit-message graph with original current draft proof."""
    _entry = 'dk-commit-message'
    _scope_error = 'repository commit-message scope required'

    def verify_installation(self):
        self._repository_source_closure = super().verify_installation()
        return self._repository_source_closure

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()) and
                          not record['profiles'], 'custom',
                          'repository drafting custom inputs remain pending their separate admission')
        drafting._repository_constraints(dk_pr_fix.prepared_snapshot(record), name=self.contract.entry)

    def _prepared_projection(self, record):
        options = self.context['request']['inputs'].get('entry_inputs', {}).get('options')
        return drafting._repository_projection(dk_pr_fix.prepared_snapshot(record), options, name=self.contract.entry)

    def resume(self):
        self.caller_end_ns()
        return super().resume()

    def execute(self, prepared):
        self.caller_end_ns()
        return super().execute(prepared)

    def observe(self, workflow, run, *, _once=False):
        # Both first observation and lookup supply the SAME checked original.
        self._repository_workflow = workflow
        return super().observe(workflow, run, _once=_once)

    def _outputs(self, result):
        from . import installed_drafting
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs',
            ('complete','ready','provisional','repository_drafting'))
        admission.require(all(type(outputs[k]) is bool for k in ('complete','ready','provisional')) and
            outputs['ready'] is False and not (outputs['complete'] and outputs['provisional']),
            'workflow_result.outputs', 'repository drafting cannot assert PR readiness')
        if not outputs['complete']:
            admission.require(outputs['repository_drafting'] is None, 'workflow_result.outputs',
                              'incomplete root cannot supply a completed draft proof')
            return {k:outputs[k] for k in ('complete','ready','provisional')}
        return installed_drafting.current_draft(self, outputs['repository_drafting'])


class RepositoryIssueDraftingTransport(RepositoryDraftingTransport):
    """Original repository issue draft, with no publication authority."""
    _entry = 'dk-issue'
    _scope_error = 'repository issue drafting scope required'


class MainTransport(_PublicWorkflowTransport):
    _entry = 'dk-pr-fix'
    _scope_error = 'main scope required'

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not record['custom']['skills'],
                          'custom', 'the installed main preset accepts no custom inputs')
        failure = dk_pr_fix._constraints({'snapshot': dk_pr_fix.prepared_snapshot(record)},
                                        'fix', dk_pr_fix.WORKFLOW)
        if failure:
            raise admission.AdmissionError(*failure)

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs',
                                   self.contract.outputs, ('repository_drafting',))
        admission.require(outputs.get('repository_drafting') is None, 'workflow_result.outputs',
                          'ordinary main cannot return a repository drafting proof')
        outputs = {key: outputs[key] for key in self.contract.outputs}
        admission.require(all(type(v) is bool for v in outputs.values()) and
            (not outputs['ready'] or outputs['complete'] and outputs['clean_review'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid main completion and readiness outputs')
        return outputs


class CIObservationTransport(_PublicWorkflowTransport):
    _entry = 'dk-ci'
    _scope_error = 'CI observation scope required'

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
                          'custom', 'the installed CI observation preset accepts no custom inputs')
        admission.require(not any(v['effective'] for v in record['effective_permissions'].values()),
                          'permissions', 'CI observation accepts no effective write permission')
        snapshot = dk_pr_fix.prepared_snapshot(record)
        failure = dk_pr_fix._constraints({'snapshot': snapshot}, 'fix', dk_ci.ENTRY['skill'])
        if failure:
            raise admission.AdmissionError(*failure)
        admission.require([(stage['kind'], stage['phase']) for stage in snapshot['plan']['stages']] ==
            [('ci', 'tasks')] and not snapshot['plan']['tasks'] and
            snapshot['options']['finalizers']['value'] == snapshot['options']['reviewers']['value'] == [] and
            type(snapshot['limits']['ci_repairs_per_cycle']) is int and snapshot['limits']['ci_repairs_per_cycle'] == 0,
            'plan', 'CI observation runs exactly its fixed stage with no repair allowance')

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs)
        admission.require(all(type(v) is bool for v in outputs.values()) and
            (not outputs['ready'] or outputs['complete'] and not outputs['provisional']),
            'workflow_result.outputs', 'invalid CI completion and readiness outputs')
        return outputs


def dispatch(context, engine, *, retained_root=None):
    from . import installed_current_selected_workflow
    if installed_current_selected_workflow.applicable(context):
        return installed_current_selected_workflow.dispatch(context, engine, retained_root=retained_root)
    if context.get('skill') in ('dk-pr-alternatives', 'dk-pr-review-alternatives', *installed_issue_journal.ENTRIES) and not installed_issue_journal.applicable(context):
        from . import installed_pr_alternatives
        return installed_pr_alternatives.dispatch(context, engine, retained_root=retained_root)
    if installed_issue_journal.applicable(context):
        from . import installed_issue_alternatives
        return installed_issue_alternatives.dispatch(context, engine, retained_root=retained_root)
    main = context.get('skill') == 'dk-pr-fix'
    address = context.get('skill') == 'dk-pr-feedback-address'
    reply = context.get('skill') == 'dk-pr-feedback-reply'
    ci = context.get('skill') == 'dk-ci'
    local = context.get('skill') in ('dk-commit-message', 'dk-issue')
    entry = context['skill'] if local else 'dk-ci' if ci else 'dk-pr-fix' if main else 'dk-pr-feedback-address' if address else 'dk-pr-feedback-reply' if reply else ENTRY
    admission.require(type(context.get('version')) is int and context['version'] == 1 and context['skill'] == entry and
                      context['scope']['skill'] == entry, 'dispatcher.scope',
                      'main scope required' if main else 'feedback-address scope required' if address else
                      'feedback-reply scope required' if reply else
                      'CI observation scope required' if ci else 'feedback-read scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed main requires the separately pinned workflow-result API' if main else
                      'installed feedback-address requires the separately pinned workflow-result API' if address else
                      'installed feedback-reply requires the separately pinned workflow-result API' if reply else
                      'installed CI observation requires the separately pinned workflow-result API' if ci else
                      'installed feedback-read requires the separately pinned workflow-result API')
    inputs = context['request']['inputs']
    install, repository = Path(context['scope']['original_root']), Path(context['scope']['workspace'])
    from .installed_repository_issue import Transport as PublicRepositoryIssueTransport
    transport_type = (PublicRepositoryIssueTransport if local and entry == 'dk-issue' else
                      RepositoryDraftingTransport if local else CIObservationTransport if ci else MainTransport if main else FeedbackAddressTransport if address else
                      FeedbackReplyTransport if reply else FeedbackReadTransport)
    transport = transport_type(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    try:
        resumed = transport.resume()
        if resumed is not None:
            return resumed
        if local:
            issue_inputs = ({key: copy.deepcopy(inputs.get('entry_inputs', {}).get(key))
                             for key in ('metadata', 'issue')} if entry == 'dk-issue' else {})
            prepared = drafting.installed(entry, request=copy.deepcopy(inputs['request']),
                configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
                invocation=copy.deepcopy(inputs.get('invocation')),
                options=copy.deepcopy(inputs.get('entry_inputs', {}).get('options')),
                repository=repository, transport=transport, install=install, **issue_inputs)
        elif main:
            prepared = dk_pr_fix.preflight(request=copy.deepcopy(inputs['request']),
                configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
                invocation=copy.deepcopy(inputs.get('invocation')), repository=repository,
                transport=transport, install=install)
        elif ci:
            prepared = dk_ci.preflight(request=copy.deepcopy(inputs['request']),
                configuration=copy.deepcopy(inputs['configuration']), deployment=copy.deepcopy(inputs['deployment']),
                invocation=copy.deepcopy(inputs.get('invocation')), options=copy.deepcopy(inputs.get('entry_inputs', {}).get('options')),
                repository=repository, transport=transport, install=install)
        else:
            prepared = dk_pr_feedback.preflight(entry, request=copy.deepcopy(inputs['request']),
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
