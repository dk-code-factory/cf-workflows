"""Installed workflow entry metadata, admission and input validation."""
import copy

from . import admission, dk_pr_fix
from .admission import AdmissionError, require

# Exact baseline role prompts (prompts/default.md at the pinned commit; digests in baselines/inventory.json).
ENTRIES = {
    'dk-plain-english': {
        'skill': 'cf-workflows:dk-plain-english', 'adapter': 'plain-english', 'references': False,
        'role_prompt': 'Favor short sentences, familiar words, active voice and explicit references. Name the actor '
                       'when the source establishes it. Split long sentences without losing logical connections. '
                       'Keep necessary technical terms and precise modal verbs. Do not invent an actor, strengthen a '
                       'recommendation into a requirement, remove a qualifier or simplify a technical distinction '
                       'away.\n',
        'baseline_prompt': 'claude/skills/dk-plain-english/prompts/default.md',
    },
    'dk-asd-ste100': {
        'skill': 'cf-workflows:dk-asd-ste100', 'adapter': 'asd-ste100', 'references': True,
        'role_prompt': 'Use concise, independently written guidance: keep terminology consistent, separate actions '
                       'into clear steps, make conditions explicit and prefer direct constructions with clear '
                       'subjects. Consult authoritative rules and dictionary entries when available, including their '
                       'approved meanings and parts of speech. Preserve required technical nouns and verbs. Do not '
                       'replace domain terminology merely to shorten it.\n',
        'baseline_prompt': 'claude/skills/dk-asd-ste100/prompts/default.md',
    },
}
BY_ADAPTER = {entry['adapter']: name for name, entry in ENTRIES.items()}
assert set(BY_ADAPTER) == set(admission.PROSE_ADAPTERS)

def preset(name):
    """The entry's selection for the shared plan: one prose finalizer and explicitly empty slots."""
    return {'tasks': [], 'finalizers': [ENTRIES[name]['adapter']], 'reviewers': []}


def _rejected(path, message):
    return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None,
            'error': {'path': path, 'message': message}}


# Installed entries: presets over the shared installed workflow. Each entry workflow calls
# workflows/main.yml with one prose finalizer and explicitly empty tasks and reviewers; the
# installed helpers (helpers/prfix/prose.py) bound and check the session's edits.
WORKFLOWS = {name: 'workflows/' + entry['adapter'] + '.yml' for name, entry in ENTRIES.items()}


def installed_preflight(name, *, request, configuration, deployment, repository, transport, invocation=None,
                        roots=None, home=None, install=dk_pr_fix.INSTALL):
    """Admit one run of an installed prose entry and return its declared workflow inputs; writes nothing.

    The preset is the invocation layer, so saved scopes cannot replace the entry's
    finalizer. Custom inputs (prompts, preferences) reject before any gate read: the
    entry workflows declare no prompt inputs (custom=False).
    """
    try:
        require(name in ENTRIES, 'entry', 'unknown prose entry')
        require(isinstance(request, dict) and not request.get('authorizations'), 'request.authorizations',
                'prose cleanup commits locally only; publication stays with authorized publication stages')
        invocation = {} if invocation is None else invocation
        require(isinstance(invocation, dict) and set(invocation) <= {'prompts'}, 'invocation',
                'the entry preset fixes tasks, finalizers, reviewers and permissions; only prompts may be added')
    except AdmissionError as error:
        return _rejected(error.path, error.message)
    result = dk_pr_fix.preflight(request=copy.deepcopy(request), configuration=configuration,
                                 invocation={'options': preset(name), **copy.deepcopy(invocation)},
                                 deployment=deployment, repository=repository, transport=transport, roots=roots,
                                 home=home, install=install, workflow=ENTRIES[name]['skill'], entry=WORKFLOWS[name],
                                 custom=False)
    result['entry'] = {'name': name, 'skill': ENTRIES[name]['skill']}
    if result['preflight'] == 'admitted':
        assert result['inputs']['finalizers'] == [ENTRIES[name]['adapter']]
        assert not any(result['inputs']['permissions'].values())
    return result
