"""Fixed public PR alternatives presets over the original retained helper Walk.

The four existing descriptor workflows retain their entry/route/direct-request
contracts. Repository-only issues continue through their separate O1/O2 path.
This adapter does not introduce orchestration, editing or publication authority.
"""
import copy
from pathlib import Path

from . import admission, alternatives, dk_pr_fix, entries, installed_workflow_state, semantic
from .installed_workflows import _PublicWorkflowTransport
from .validator_binding import BindingError

ENTRIES = tuple(installed_workflow_state.PR_ALTERNATIVES)


def settings(name, request, entry_inputs, configuration):
    admission.require(name in ENTRIES, 'entry', 'fixed PR alternatives entry required')
    admission.fields(entry_inputs, 'entry_inputs', (), ('options','controls','requirements','route'))
    original=admission.resolve_request(request)
    admission.require(original['pr'] is not None, 'request.pr', 'the PR alternatives preset needs its real PR target')
    admission.require(not request.get('authorizations'), 'request.authorizations', 'alternatives grants no write permission')
    admission.require(not entry_inputs.get('controls'), 'entry_inputs.controls', 'alternatives takes no native controls')
    route=entry_inputs.get('route')
    delegate=('dk-issue-alternatives' if name=='dk-issue-alternatives' or
        name=='dk-alternatives-review' and route=='whole-problem' else 'dk-pr-alternatives')
    adapter=entries.ENTRIES[delegate]['adapter']
    saved=alternatives.saved_options(configuration,delegate,request)
    values,prompts=alternatives.option_prompts(delegate,entry_inputs.get('options'),adapter,saved)
    admission.require(not prompts, 'entry_inputs.options', 'custom alternatives prompts require the shared semantic execution bridge')
    raw={'requirements':copy.deepcopy(entry_inputs.get('requirements')),'options':values}
    if 'route' in entry_inputs:raw['route']=route
    alternatives._H.settings(raw,entry=name,mode='review',adapter=adapter,request=request)
    return adapter,raw


class PRAlternativesTransport(_PublicWorkflowTransport):
    _entry='dk-pr-alternatives'
    _scope_error='original PR alternatives scope required'

    def _check_prepared(self,record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values()),
            'custom','the installed alternatives preset accepts its original baseline inputs')
        admission.require(record['original']['pr'] is not None and
            not any(value['effective'] for value in record['effective_permissions'].values()),
            'request','PR alternatives requires its real PR target without write permissions')
        snapshot=dk_pr_fix.prepared_snapshot(record)
        selected,raw=settings(self._entry,self.context['request']['inputs']['request'],
            self.context['request']['inputs'].get('entry_inputs',{}),self.context['request']['inputs']['configuration'])
        admission.require([(stage['kind'],stage['phase']) for stage in snapshot['plan']['stages']]==[('tasks','tasks')]
            and [task['adapter'] for task in snapshot['plan']['tasks']]==[selected]
            and snapshot['options']['finalizers']['value']==snapshot['options']['reviewers']['value']==[]
            and snapshot['options']['settings']['value']=={'alternatives':raw},
            'plan','alternatives runs exactly its original read-only occurrence and settings')

    def _outputs(self,result):
        outputs=admission.fields(result.get('outputs'),'workflow_result.outputs',self.contract.outputs)
        admission.require(all(type(value) is bool for value in outputs.values()) and
            not outputs['ready'] and not outputs['provisional'],
            'workflow_result.outputs','alternatives never grants readiness or provisional publication')
        return outputs


class WholeProblemPRTransport(PRAlternativesTransport):
    _entry='dk-issue-alternatives'


class CompatibilityPRTransport(PRAlternativesTransport):
    _entry='dk-alternatives-review'


class ManualPRTransport(PRAlternativesTransport):
    _entry='dk-pr-review-alternatives'


TRANSPORTS={'dk-pr-alternatives':PRAlternativesTransport,'dk-issue-alternatives':WholeProblemPRTransport,
    'dk-alternatives-review':CompatibilityPRTransport,'dk-pr-review-alternatives':ManualPRTransport}


def preflight(name,*,request,deployment,configuration,invocation,entry_inputs,repository,transport,install):
    try:
        selected,raw=settings(name,request,entry_inputs,configuration)
        admission.require(invocation is None or type(invocation) is dict and not invocation,'invocation',
            'the installed alternatives preset fixes baseline prompts and read-only tasks')
        dk_pr_fix.verify_preflight_installation(install,transport)
        admission.require(Path(repository).is_dir() and dk_pr_fix._disjoint(repository,install),
            'repository','target checkout must be separate from the installation')
        defaults={**entries.preset(name,selected),'settings':{'alternatives':raw}}
        prepared=semantic.admit(request=copy.deepcopy(request),configuration=None,invocation=None,
            deployment=copy.deepcopy(deployment),roles=dk_pr_fix.role_catalog(install),
            roots={'repository':repository,dk_pr_fix.INSTALL_ROOT:install},transport=transport,
            defaults=defaults,structural_admission=transport.structural_admission)
        if prepared['preflight']!='admitted':return prepared
        projection=dk_pr_fix.workflow_projection(prepared['snapshot'])
        namespace=dk_pr_fix.state_namespace(dk_pr_fix.state_home(),repository,
            repository=prepared['snapshot']['request']['pr']['repository'])
        admission.require(dk_pr_fix._disjoint(namespace,repository) and dk_pr_fix._disjoint(namespace,install),
            'state','original namespace must be disjoint from checkout and installation')
        return {**prepared,'inputs':projection['inputs'],'state':{'namespace':str(namespace),
            'request':projection['request_reference'],'request_document':projection['request_document'],
            'previous_namespace':str(dk_pr_fix.previous_state_namespace(dk_pr_fix.state_home(),
                prepared['snapshot']['request']['pr']['repository']))}}
    except (admission.AdmissionError,alternatives.StageError) as error:
        return {'preflight':'rejected','structural':'rejected','semantic':None,
            'error':{'path':error.path,'message':error.message}}


def dispatch(context,engine,*,retained_root=None):
    name=context.get('skill')
    admission.require(name in TRANSPORTS and type(context.get('version')) is int and context['version']==1 and
        context['scope']['skill']==name,'dispatcher.scope','original PR alternatives scope required')
    admission.require(callable(getattr(engine,'read_workflow_result',None)),'workflow_result_api',
        'installed PR alternatives requires the pinned workflow-result API')
    install,repository=Path(context['scope']['original_root']),Path(context['scope']['workspace'])
    transport=TRANSPORTS[name](context,engine,install=install,
        roots={'repository':repository,dk_pr_fix.INSTALL_ROOT:install},retained_root=retained_root)
    try:
        resumed=transport.resume()
        if resumed is not None:return resumed
        inputs=context['request']['inputs']
        prepared=preflight(name,request=inputs['request'],deployment=inputs['deployment'],
            configuration=inputs['configuration'],invocation=inputs.get('invocation'),
            entry_inputs=inputs.get('entry_inputs',{}),repository=repository,transport=transport,install=install)
        if prepared['preflight']!='admitted':
            return {'status':prepared['preflight'],'admission':prepared,'target_execution':'not_requested'}
        return transport.execute(prepared)
    except (BindingError,OSError,RuntimeError,AttributeError) as error:
        return {'status':'blocked','error':{'path':'installed_pr_alternatives','message':str(error)}}
