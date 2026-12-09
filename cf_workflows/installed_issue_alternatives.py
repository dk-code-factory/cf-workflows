"""Fixed issue-only public admission over the original retained alternatives Walk.

Repository requirements and compatibility routing keep the existing alternatives
contract. No PR identity, extra native allowance or replacement attempt is created.
"""
import copy
import re
from pathlib import Path

from . import admission, alternatives, dk_pr_fix, entries, semantic, issue_disposal_observation
from .installed_workflows import _PublicWorkflowTransport

ENTRIES = ('dk-issue-alternatives', 'dk-alternatives-review')
WORKFLOW = 'workflows/issue-alternatives-repository.yml'


def settings(name, request, entry_inputs, configuration):
    admission.require(name in ENTRIES, 'entry', 'fixed issue alternatives entry required')
    admission.fields(entry_inputs, 'entry_inputs', (), ('options', 'controls', 'requirements', 'route'))
    admission.require(not entry_inputs.get('controls'), 'entry_inputs.controls', 'issue alternatives takes no native controls')
    original = admission.resolve_request(request)
    admission.require(original['pr'] is None, 'request.pr', 'this installed path requires a repository issue target')
    admission.require(not request.get('authorizations'), 'request.authorizations', 'issue alternatives grants no write permission')
    admission.require(not request.get('continuations'), 'request.continuations', 'issue-only continuations require their original retained assessment')
    saved = alternatives.saved_options(configuration, 'dk-issue-alternatives', request)
    values, prompts = alternatives.option_prompts('dk-issue-alternatives', entry_inputs.get('options'),
                                                  'issue-alternatives', saved)
    admission.require(not prompts, 'entry_inputs.options', 'custom alternatives prompts require the shared semantic execution bridge')
    raw = {'requirements': copy.deepcopy(entry_inputs.get('requirements')), 'options': values}
    if 'route' in entry_inputs:
        raw['route'] = entry_inputs['route']
    # The same original closed settings check is used by the compiler and Walk.
    alternatives._H.settings(raw, entry=name, mode='review', adapter='issue-alternatives', request=request)
    return raw


class IssueAlternativesTransport(_PublicWorkflowTransport):
    _entry = 'dk-issue-alternatives'
    _scope_error = 'issue alternatives scope required'

    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
                          'custom', 'the installed issue Walk accepts its original baseline inputs')
        admission.require(record['original']['pr'] is None and
            not any(value['effective'] for value in record['effective_permissions'].values()),
            'request', 'issue alternatives requires a repository target without write permissions')
        snapshot = dk_pr_fix.prepared_snapshot(record)
        admission.require([(stage['kind'], stage['phase']) for stage in snapshot['plan']['stages']] == [('tasks', 'tasks')]
            and [task['adapter'] for task in snapshot['plan']['tasks']] == ['issue-alternatives']
            and snapshot['options']['finalizers']['value'] == snapshot['options']['reviewers']['value'] == [],
            'plan', 'issue alternatives runs its original single read-only occurrence')

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs', self.contract.outputs,
                                   ('assessment_disposition',))
        admission.require(all(type(outputs[key]) is bool for key in ('complete', 'ready', 'provisional'))
            and outputs['complete'] and not outputs['ready'] and not outputs['provisional']
            and isinstance(outputs['analysis'], str) and
            re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', outputs['analysis']),
            'workflow_result.outputs', 'expected the original terminal analysis artifact without readiness')
        return outputs

    def observe(self, workflow, run, *, _once=False):
        result = super().observe(workflow, run, _once=_once)
        result['disposal'] = {'status': 'held', 'reason': 'original native assessment handle closure is not qualified'}
        if result['workflow_result']['ready']:
            result['disposal'] = issue_disposal_observation.observe(self, workflow, result)
        return result


class CompatibilityTransport(IssueAlternativesTransport):
    _entry = 'dk-alternatives-review'
    _scope_error = 'whole-problem compatibility scope required'


def preflight(name, *, request, deployment, configuration, invocation, entry_inputs,
              repository, transport, install):
    try:
        selected = settings(name, request, entry_inputs, configuration)
        invocation = {} if invocation is None else invocation
        admission.require(isinstance(invocation, dict) and not invocation, 'invocation',
                          'the installed issue Walk uses its fixed baseline prompts and read-only preset')
        dk_pr_fix.verify_preflight_installation(install, transport)
        admission.require(Path(repository).is_dir() and dk_pr_fix._disjoint(repository, install),
                          'repository', 'target checkout must be separate from the installation')
        defaults = {**entries.preset(name), 'settings': {'alternatives': selected}}
        result = semantic.admit(request=copy.deepcopy(request), configuration=None, invocation=None,
            deployment=copy.deepcopy(deployment), roles=dk_pr_fix.role_catalog(install),
            roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, transport=transport,
            defaults=defaults, structural_admission=transport.structural_admission)
        if result['preflight'] != 'admitted':
            return result
        projection = dk_pr_fix.workflow_projection(result['snapshot'], repository_only=True)
        # Reservation happened only after the closed local preparation. The original
        # namespace and content reference are reused; the first start stages its bytes.
        from . import installed_issue_journal
        _, original = installed_issue_journal._read(transport)
        admission.require(original['issue']['request_reference'] == projection['request_reference'],
                          'request', 'original issue request differs from the admitted projection')
        return {**result, 'inputs': copy.deepcopy(transport.workflow['intent']['inputs']),
            'state': {'namespace': original['issue']['namespace'], 'request': projection['request_reference'],
                      'request_document': projection['request_document']}}
    except (admission.AdmissionError, alternatives.StageError) as error:
        return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
                'error': {'path': error.path, 'message': error.message}}


def dispatch(context, engine, *, retained_root=None):
    name = context.get('skill')
    admission.require(name in ENTRIES and type(context.get('version')) is int and context['version'] == 1
        and context['scope']['skill'] == name, 'dispatcher.scope', 'original issue scope required')
    admission.require(callable(getattr(engine, 'read_workflow_result', None)), 'workflow_result_api',
                      'installed issue alternatives requires the pinned workflow-result API')
    install, repository = Path(context['scope']['original_root']), Path(context['scope']['workspace'])
    kind = CompatibilityTransport if name == 'dk-alternatives-review' else IssueAlternativesTransport
    transport = kind(context, engine, install=install,
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, retained_root=retained_root)
    # An attempted original wins before any current config, prompt or deployment
    # preparation. A missing acknowledgement is looked up, never sent a second time.
    resumed = transport.resume()
    if resumed is not None:
        return resumed
    inputs = context['request']['inputs']
    prepared = preflight(name, request=inputs['request'], configuration=inputs['configuration'],
        deployment=inputs['deployment'], invocation=inputs.get('invocation'),
        entry_inputs=inputs.get('entry_inputs', {}), repository=repository, transport=transport, install=install)
    if prepared['preflight'] != 'admitted':
        return {'status': prepared['preflight'], 'admission': prepared, 'target_execution': 'not_requested'}
    return transport.execute(prepared)
