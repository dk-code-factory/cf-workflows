"""Installed workflow entry metadata, admission and input validation."""
import hashlib
from pathlib import Path
import re

from . import admission, dk_pr_fix, entries
from .admission import AdmissionError, fields, require

NAME = 'dk-pr-approvers'
LOGIN = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})')
SLUG = re.compile(r'[A-Za-z0-9_-]{1,100}')
SHA = re.compile(r'[0-9a-f]{40}')


def _names(values, pattern, path):
    require(isinstance(values, list), path, 'must be an array')
    seen = set()
    for index, value in enumerate(values):
        require(isinstance(value, str) and pattern.fullmatch(value), f'{path}[{index}]',
                'a username without @ or a team slug without ORG/')
        require(value.lower() not in seen, f'{path}[{index}]', 'duplicate recipient')
        seen.add(value.lower())
    return list(values)


def check_override(value):
    """The publisher's exact recipient override, or None for discovery; never filtered."""
    if value is None:
        return None
    fields(value, 'override', ('reviewers', 'team_reviewers'))
    return {'reviewers': _names(value['reviewers'], LOGIN, 'override.reviewers'),
            'team_reviewers': _names(value['team_reviewers'], SLUG, 'override.team_reviewers')}


WORKFLOW = 'workflows/approvers.yml'


def installed_preflight(*, request, head, deployment, repository, transport, override=None, invocation=None,
                        roots=None, home=None, install=dk_pr_fix.INSTALL):
    """Admit one run of the installed approvers workflow and return its declared inputs; writes nothing.

    Custom prompts reject, since the installed
    session does not consume semantically admitted text yet. `override` None
    becomes the workflow's `{}` (discovery); an exact override, two empty lists
    included, is passed unchanged and the workflow reads nothing for it.
    """
    try:
        checked = check_override(override)
        require(isinstance(head, str) and SHA.fullmatch(head), 'head', 'the exact published head SHA')
        require(invocation is None or isinstance(invocation, dict) and not invocation.get('prompts'),
                'invocation.prompts', 'the installed approver session takes no custom prompts yet')
    except AdmissionError as error:
        return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
                'error': {'path': error.path, 'message': error.message}}
    admitted = entries.preflight(NAME, request=request, deployment=deployment, repository=repository,
                                 transport=transport, invocation=invocation, roots=roots, install=install)
    if admitted['preflight'] != 'admitted':
        return admitted
    snapshot = admitted['snapshot']
    pr = snapshot['request']['pr']
    if pr is None:
        return {**admitted, 'preflight': 'rejected',
                'error': {'path': 'request.pr', 'message': 'approvers need a pull request'}}
    home = Path(home) if home is not None else dk_pr_fix.state_home()
    try:
        namespace = dk_pr_fix.state_namespace(home, repository, repository=pr['repository'])
    except (OSError, ValueError) as error:
        return {**admitted, 'preflight': 'rejected',
                'error': {'path': 'state', 'message': str(error)}}
    for other, name in ((repository, 'repository'), (install, 'installation')):
        if not dk_pr_fix._disjoint(namespace, other):
            return {**admitted, 'preflight': 'rejected',
                    'error': {'path': 'state', 'message': 'state namespace must be disjoint from the ' + name}}
    staged = {'pr': pr['url'], 'instructions': snapshot['request']['original_instructions'],
              'logical_run': snapshot['request']['logical_run']}
    reference = 'requests/' + hashlib.sha256(admission.canonical(staged)).hexdigest() + '.json'
    return {**admitted, 'workflow': entries.ENTRIES[NAME]['skill'],
            'installation': {'root': str(Path(install).resolve()), 'entry': WORKFLOW,
                             'closure_digest': dk_pr_fix.verify_preflight_installation(install, transport)},
            'inputs': {'request': reference, 'head': head, 'override': {} if checked is None else checked,
                       'turns': snapshot['options']['turns']['value']},
            'state': {'namespace': str(namespace), 'mount': dk_pr_fix.STATE_MOUNT, 'request': reference,
                      'previous_namespace': str(dk_pr_fix.previous_state_namespace(home, pr['repository'])),
                      'request_document': staged}}
