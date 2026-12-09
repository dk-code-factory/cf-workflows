"""Installed workflow entry metadata, admission and input validation."""
import copy
import hashlib
from pathlib import Path

from . import admission, dk_pr_fix, entries
from .admission import AdmissionError, fields, require, text

NAME = 'dk-ci-flakes'
CONTEXT = ('workflow', 'job', 'test')
MAX_CONTEXTS = 200


def check_targets(value):
    """An explicit narrowing to exact {workflow, job, test, signature} contexts, or None."""
    if value is None:
        return None
    require(isinstance(value, list) and value and len(value) <= MAX_CONTEXTS, 'targets',
            'must be a nonempty bounded array of exact contexts')
    for number, item in enumerate(value):
        fields(item, f'targets[{number}]', (*CONTEXT, 'signature'))
        for key in (*CONTEXT, 'signature'):
            text(item[key], f'targets[{number}].{key}')
    return copy.deepcopy(value)


def check_selection(value):
    """A closed scan or saved-page request; saved evidence never becomes verification."""
    if value is None:
        return {'kind': 'scan'}
    fields(value, 'selection', ('kind',), ('context', 'offset', 'limit'))
    require(value['kind'] in ('scan', 'saved'), 'selection.kind', 'must be scan or saved')
    if value['kind'] == 'scan':
        fields(value, 'selection', ('kind',))
    else:
        fields(value, 'selection', ('kind', 'context', 'offset', 'limit'))
        context = value['context']
        if context is not None:
            fields(context, 'selection.context', CONTEXT)
            for key in CONTEXT:
                text(context[key], 'selection.context.' + key)
        require(type(value['offset']) is int and value['offset'] >= 0,
                'selection.offset', 'must be a nonnegative integer')
        require(type(value['limit']) is int and 1 <= value['limit'] <= 100,
                'selection.limit', 'must be an integer in 1..100')
    return copy.deepcopy(value)


WORKFLOW = 'workflows/flakes.yml'


def installed_preflight(*, request, deployment, repository, transport, options=None, targets=None, invocation=None,
                        selection=None, roots=None, home=None, install=dk_pr_fix.INSTALL):
    """Admit one run of the installed flakes workflow and return its declared inputs; writes nothing.

    Admission requires an exclusive PR/repository target. A saved
    selection reads only the existing Registry and requests no report session.
    Custom prompts remain refused; no remote write or waiver is admitted.
    """
    try:
        checked = check_targets(targets)
        selected = check_selection(selection)
        require(selected['kind'] != 'saved' or not options and targets is None, 'selection',
                'saved observations take no scan options or targets')
        require(invocation is None or isinstance(invocation, dict) and not invocation.get('prompts'),
                'invocation.prompts', 'the installed flake report session takes no custom prompts yet')
    except AdmissionError as error:
        return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
                'error': {'path': error.path, 'message': error.message}}
    admitted = entries.preflight(NAME, request=request, deployment=deployment, repository=repository,
                                 transport=transport, invocation=invocation, options=options, roots=roots,
                                 install=install)
    if admitted['preflight'] != 'admitted':
        return admitted
    snapshot = admitted['snapshot']
    pr = snapshot['request']['pr']
    target = pr['repository'] if pr else snapshot['request']['repository']
    home = Path(home) if home is not None else dk_pr_fix.state_home()
    try:
        namespace = dk_pr_fix.state_namespace(home, repository, repository=target)
    except (OSError, ValueError) as error:
        return {**admitted, 'preflight': 'rejected',
                'error': {'path': 'state', 'message': str(error)}}
    for other, name in ((repository, 'repository'), (install, 'installation')):
        if not dk_pr_fix._disjoint(namespace, other):
            return {**admitted, 'preflight': 'rejected',
                    'error': {'path': 'state', 'message': 'state namespace must be disjoint from the ' + name}}
    staged = {**({'pr': pr['url']} if pr else {'repository': target}),
              'instructions': snapshot['request']['original_instructions'],
              'logical_run': snapshot['request']['logical_run']}
    if selected['kind'] == 'saved':
        staged['flakes'] = selected
    reference = 'requests/' + hashlib.sha256(admission.canonical(staged)).hexdigest() + '.json'
    return {**admitted, 'workflow': entries.ENTRIES[NAME]['skill'],
            'installation': {'root': str(Path(install).resolve()), 'entry': WORKFLOW,
                             'closure_digest': dk_pr_fix.verify_preflight_installation(install, transport)},
            'inputs': {'request': reference,
                       'options': ({} if selected['kind'] == 'saved' else
                                   {key: value['value'] for key, value in admitted['entry']['options'].items()}),
                       'targets': [] if checked is None else checked,
                       'turns': snapshot['options']['turns']['value']},
            'state': {'namespace': str(namespace), 'mount': dk_pr_fix.STATE_MOUNT, 'request': reference,
                      'previous_namespace': str(dk_pr_fix.previous_state_namespace(home, target)),
                      'request_document': staged}}
