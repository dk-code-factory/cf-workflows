"""Provider-bound repository issue transport and captured read-only result."""
import copy
import hashlib
from pathlib import Path

from . import admission, dk_pr_fix, drafting, repository_issue_inputs as inputs, semantic
from .installed_drafting import _reader_process
from .installed_workflows import RepositoryIssueDraftingTransport


def _publications(result, proof):
    """Join only the reader's original atomic receipts; no live remote claim."""
    admission.require(result['remote_observation'] == 'retained-original-completion'
        and isinstance(result['publications'], list)
        and len(result['publications']) == len(proof['publications']),
        'repository_issue.publications', 'original retained publication rows differ')
    for observed, summary in zip(result['publications'], proof['publications']):
        admission.fields(observed, 'repository_issue.publication', ('id', 'state', 'receipt'))
        admission.require(observed['id'] == summary['id'] and observed['state'] == summary['state'],
                          'repository_issue.publication', 'original intent or state differs')
        receipt = observed['receipt']
        if receipt is None:
            admission.require(summary['state'] != 'applied' and summary['receipt_digest'] is None
                and summary['image_digest'] is None, 'repository_issue.publication', 'applied receipt is missing')
            continue
        admission.require(admission.digest(receipt) == summary['receipt_digest'],
                          'repository_issue.publication', 'original receipt bytes differ')
        if summary['state'] == 'applied':
            admission.fields(receipt, 'repository_issue.receipt',
                             ('id', 'run', 'repository', 'pr', 'head', 'kind', 'fingerprint',
                              'actor_id', 'result', 'evidence'))
            admission.require(receipt['id'] == summary['id'] and receipt['run'] == proof['logical_run']
                and receipt['repository'] == result['repository']
                and receipt['pr'] is None and receipt['kind'] in inputs.ACTIONS
                and receipt['fingerprint'] == summary['fingerprint'] and isinstance(receipt['result'], dict)
                and type(receipt['actor_id']) is int and receipt['actor_id'] > 0
                and admission.digest(receipt['result'].get('repository_issue')) == summary['image_digest'],
                'repository_issue.receipt', 'original applied issue image association differs')


class Transport(RepositoryIssueDraftingTransport):
    """Fixed original issue graph with separately bound metadata/write inputs."""
    def _check_prepared(self, record):
        admission.require(not record['semantic_required'] and not any(record['custom'].values())
            and not record['profiles'], 'custom', 'repository issue custom inputs remain separately held')
        inputs.constraints(dk_pr_fix.prepared_snapshot(record))

    def _prepared_projection(self, record):
        snapshot = dk_pr_fix.prepared_snapshot(record)
        supplied = self.context['request']['inputs'].get('entry_inputs', {})
        if inputs.applicable(snapshot, supplied):
            return inputs.projection(snapshot, supplied)
        return drafting._repository_projection(snapshot, supplied.get('options'), name='dk-issue')

    def _outputs(self, result):
        outputs = admission.fields(result.get('outputs'), 'workflow_result.outputs',
                                  ('complete', 'ready', 'provisional', 'repository_drafting'))
        proof = outputs['repository_drafting']
        if not isinstance(proof, dict) or proof.get('kind') != 'repository-issue-public-proof-v1':
            return super()._outputs(result)
        admission.require(all(type(outputs[key]) is bool for key in ('complete', 'ready', 'provisional'))
            and outputs['complete'] is True and outputs['ready'] is False and outputs['provisional'] is False,
            'workflow_result.outputs', 'repository issue completion cannot assert PR readiness')
        return current_issue(self, proof)


def installed(*, request, configuration, deployment, repository, transport, invocation=None,
              options=None, metadata=None, issue=None, roots=None, home=None,
              install=dk_pr_fix.INSTALL, ledger=None):
    """One genuine captured dk-issue preset; no write or alternate workflow here."""
    try:
        inputs.request(request)
        supplied = {key: value for key, value in
                    (('options', options), ('metadata', metadata), ('issue', issue)) if value is not None}
        entry_options, _, _ = inputs.entry_inputs(supplied)
        invocation = {} if invocation is None else invocation
        admission.fields(invocation, 'invocation', (), ('permissions',))
        permissions = invocation.get('permissions', {})
        admission.require(isinstance(permissions, dict) and set(permissions) <= inputs.ACTIONS,
                          'invocation.permissions', 'only original issue permissions may be supplied')
        from .installed_plans import ProspectiveTransport
        admission.require(isinstance(transport, (Transport, ProspectiveTransport))
            and transport.context['skill'] == 'dk-issue',
                          'target.procedure', 'repository issue requires its fixed captured transport')
        enclosing = transport.context['request']['inputs']
        expected_inputs = enclosing.get('entry_inputs', {})
        inputs.entry_inputs(expected_inputs)
        admission.require(request == enclosing['request'] and configuration == enclosing['configuration']
            and deployment == enclosing['deployment'] and invocation == (enclosing.get('invocation') or {})
            and supplied == {key: value for key, value in expected_inputs.items()
                             if key != 'controls' and value is not None},
            'enclosing_request', 'repository issue inputs differ from the original captured request')
        scope = transport.context['scope']
        workspace, original_root = Path(scope['workspace']), Path(scope['original_root'])
        admission.require(Path(repository).resolve(strict=True) == workspace
            == Path(transport.roots['repository']).resolve(strict=True)
            and Path(install).resolve(strict=True) == original_root
            == Path(transport.install).resolve(strict=True)
            == Path(transport.roots[dk_pr_fix.INSTALL_ROOT]).resolve(strict=True),
            'enclosing_roots', 'repository issue roots differ from original captured roots')
        roots = dict(roots or {})
        admission.require(not set(roots) & {'repository', dk_pr_fix.INSTALL_ROOT}
            and Path(repository).is_dir() and dk_pr_fix._disjoint(repository, install),
            'roots', 'repository and installation must be distinct original roots')
        dk_pr_fix.verify_preflight_installation(install, transport)
        merged = {'options': drafting.preset('dk-issue'), 'permissions': copy.deepcopy(permissions)}
        result = semantic.admit(request=copy.deepcopy(request), configuration=copy.deepcopy(configuration),
            invocation=merged, deployment=deployment, roles=dk_pr_fix.role_catalog(install),
            roots={**roots, 'repository': repository, dk_pr_fix.INSTALL_ROOT: install},
            transport=transport, ledger=ledger)
        result['entry'] = {'name': 'dk-issue', 'skill': 'cf-workflows:dk-issue', 'options': entry_options}
        if result['preflight'] != 'admitted':
            return result
        snapshot = inputs.constraints(result['snapshot'])
        closure = getattr(transport, '_repository_source_closure', None)
        admission.require(isinstance(closure, str) and admission.SHA256.fullmatch(closure),
                          'installation', 'repository issue lacks its checked original source closure')
        projection = (inputs.projection(snapshot, supplied) if inputs.applicable(snapshot, supplied)
                      else drafting._repository_projection(snapshot, options, name='dk-issue'))
        namespace = dk_pr_fix.state_namespace(home if home is not None else dk_pr_fix.state_home(),
                                             repository, repository=snapshot['request']['repository'])
        admission.require(all(dk_pr_fix._disjoint(namespace, other) for other in (repository, install)),
                          'state', 'state namespace overlaps original repository or installation')
        return {**result, 'workflow': drafting.ENTRIES['dk-issue']['skill'],
            'installation': {'root': str(Path(install).resolve()), 'entry': drafting.ENTRY_WORKFLOWS['dk-issue'],
                             'closure_digest': closure}, 'inputs': projection['inputs'],
            'state': {'namespace': str(namespace), 'mount': dk_pr_fix.STATE_MOUNT,
                'request': projection['request_reference'], 'request_document': projection['request_document'],
                'previous_namespace': str(dk_pr_fix.previous_state_namespace(
                    home if home is not None else dk_pr_fix.state_home(), snapshot['request']['repository']))}}
    except (admission.AdmissionError, OSError, ValueError) as error:
        return drafting._rejected(error.path if isinstance(error, admission.AdmissionError) else 'repository_issue',
                                  error.message if isinstance(error, admission.AdmissionError) else str(error))


def current_issue(transport, proof):
    """Read only the original captured helper and existing canonical state."""
    import os
    from pathlib import Path
    import sys
    from . import derived_package, dk_pr_fix

    proof = inputs.proof(proof)
    transport.caller_end_ns()  # Missing/expired/foreign authority precedes I/O.
    scope = transport.context['scope']
    workspace = Path(scope['workspace'])
    admission.require(workspace == Path(transport.roots['repository']).resolve(strict=True),
                      'repository_drafting', 'reader workspace differs from captured scope')
    workflow = transport._repository_workflow
    root = Path(workflow['intent']['derived_root'])
    identity = transport.engine.package_identity(root=str(root))
    admission.require(identity == transport.identity, 'repository_drafting', 'captured original package changed')
    dk_pr_fix.verify_installation(root)
    reservation = derived_package.read(transport.retained_root / 'workflows' / (transport.request_key + '.json'))
    from . import installed_workflow_state
    installed_workflow_state.validate(reservation, transport.retained_root, scope)
    config = admission.read_file(workspace, 'agents.yml', 'engine_configuration')
    admission.require(reservation['workflow'] == workflow and
        hashlib.sha256(config).hexdigest() ==
            reservation['binding']['pure']['config_sha256'],
        'repository_drafting', 'original current engine configuration differs')
    before = derived_package._files(root)
    helper = root / 'workflows/helpers/repository_issue_read.py'
    admission.require('workflows/helpers/repository_issue_read.py' in before[0],
                      'repository_drafting', 'captured original reader is missing')
    request = workflow['intent']['inputs']['request']
    target = inputs.staged_request(transport.context['request']['inputs']['request'])
    expected_target = {'version':1, 'kind':'repository_issue', 'entry':transport.contract.entry,
        'repository':target['repository'], 'request':target, 'request_digest':admission.digest(target)}
    admission.require(proof['target_digest'] == admission.digest(expected_target),
                      'repository_drafting', 'original draft proof belongs to another entry or request')
    namespace = dk_pr_fix.state_namespace(dk_pr_fix.state_home(), workspace,
                                         repository=target['repository'])
    admission.require(all(dk_pr_fix._disjoint(namespace, p) for p in (workspace, root)),
                      'repository_drafting', 'reader state overlaps captured source')
    environment = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
        'PYTHONDONTWRITEBYTECODE': '1', 'CF_WORKFLOWS_STATE': str(namespace),
        'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0'}
    # Preserve only the original local guidance/config locations, no Python or
    # loader overrides and no provider/credential environment.
    for key in ('HOME', 'XDG_CONFIG_HOME', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM'):
        if key in os.environ:
            environment[key] = os.environ[key]
    payload = admission.canonical({'version':1, 'kind':'repository-issue-reader-v1',
                                   'request':request, 'proof':proof})
    admission.require(len(payload) <= 1 << 20, 'repository_drafting', 'reader input exceeds bound')
    raw = _reader_process([sys.executable, '-B', str(helper)], payload,
        workspace=str(workspace), environment=environment, end_ns=transport.caller_end_ns())
    value = admission.load_json(raw)
    admission.fields(value, 'repository_drafting.reader', ('version','kind','result','landlock_abi'))
    admission.require(type(value['version']) is int and value['version'] == 1 and
        value['kind'] == 'repository-issue-reader-v1' and type(value['landlock_abi']) is int and
        value['landlock_abi'] >= 3, 'repository_drafting.reader', 'original kernel reader evidence differs')
    result = admission.fields(value['result'], 'repository_drafting.result',
        ('complete','ready','clean_review','provisional','local_draft','repository','logical_run','plan','reports','proof','publications','remote_observation'))
    admission.require(all(type(result[k]) is bool and result[k] is expected for k, expected in
        (('complete',True),('ready',False),('clean_review',False),('provisional',False))) and
        admission.canonical(result['proof']) == admission.canonical(proof) and
        result['repository'] == target['repository'] and result['logical_run'] == proof['logical_run'] and
        ('logical_run' not in target or result['logical_run'] == target['logical_run']) and
        result['plan'] == proof['plan'] and result['reports'] == proof['reports'] and
        isinstance(result['local_draft'], dict), 'repository_drafting.result', 'original current draft association differs')
    _publications(result, proof)
    admission.require(derived_package._files(root) == before and
        admission.read_file(workspace, 'agents.yml', 'engine_configuration') == config and
        transport.engine.package_identity(root=str(root)) == identity,
        'repository_drafting', 'captured original source changed during read')
    transport.caller_end_ns()
    return result

