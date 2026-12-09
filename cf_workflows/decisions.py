"""Installed workflow entry metadata, admission and input validation."""
from . import persistence

from . import configuration, dk_pr_fix
from .admission import AdmissionError, require, text

SKILL = 'cf-workflows:dk-pr-decisions'
ADAPTER = 'reconcile-decisions'
ACTION = 'edit_pr'
PRESET = {'tasks': [ADAPTER, {'stage': 'publication'}], 'finalizers': [], 'reviewers': []}
# Exact baseline bytes (claude/ and codex/ skills/dk-pr-decisions; digests in baselines/inventory.json).
BASELINE_CONFIG = (
    '{\n  "$schema": "./config.schema.json",\n  "reconciliation_prompt": "Reconcile sourced PR decisions with '
    'advised and selected alternatives before dependent implementation. Interpret the user\'s complete current '
    'instructions by meaning, including revisions, exceptions, conditions, exclusions and directions to reconsider '
    'earlier decisions; do not require special phrases or keywords. Apply explicit user direction within its stated '
    'scope and host instruction priority without asking for confirmation already supplied. Preserve unaffected '
    'decisions and original evidence. If an advised or selected alternative contradicts a settled user decision or '
    'a repository maintainer/admin decision, first look for an applicable sourced user resolution. Reuse that answer '
    'while its subject, scope, conditions and governing sources still apply; ordinary commits, fix cycles and new '
    'sessions alone are not reasons to ask again. Otherwise explain the concrete conflict and ask the user which '
    'direction to follow, blocking only dependent implementation. Do not treat recommendations, scores, recency or '
    'repository role alone as permission to override a decision. Retain the exact user answer or instruction and '
    'source references in the existing private managed result; reference original selections rather than copying '
    'their analysis. Pass effective commitments, scoped exceptions, unresolved conflicts and required changes to the '
    'fixing agent. Refresh affected reconciliation when relevant instructions, decisions, alternatives or conditions '
    'change, preserving unaffected analysis. Selection and reconciliation do not expand edit or publication '
    'permission.",\n  "language_review_passes": 3,\n  "section_heading": "Decisions"\n}\n')
# prompts/language-review.md, the baseline language-review role (sha256 6310fb71...3367).
OPTIONS = {key: value for key, value in persistence.loads(BASELINE_CONFIG).items() if key != '$schema'}

def check_options(options):
    """The entry's baseline options with provenance; unknown options reject."""
    options = {} if options is None else options
    require(isinstance(options, dict), 'options', 'must be an object')
    result = {key: {'value': value, 'source': 'default'} for key, value in OPTIONS.items()}
    for key, value in options.items():
        where = 'options.' + str(key)
        require(key in OPTIONS, where, 'unsupported option for ' + SKILL)
        if key == 'reconciliation_prompt':
            text(value, where)
        elif key == 'language_review_passes':
            require(type(value) is int and 1 <= value <= 3, where, 'must be an integer in 1..3')
        else:
            text(value, where, 256)
            require(not set(value) & set('\r\n#'), where, 'heading text without newlines or Markdown markers')
            require(value == value.strip(), where, 'heading text without surrounding whitespace')
        result[key] = {'value': value, 'source': 'invocation'}
    return result


ENTRY = 'workflows/decisions.yml'


def installed(*, request, configuration, deployment, repository, transport, invocation=None, options=None,
              roots=None, home=None, install=dk_pr_fix.INSTALL):
    """Admit one run of the installed entry (workflows/decisions.yml) and return its declared inputs.

    The installed preset runs main.yml with the same tasks, finalizers and
    reviewers as PRESET. Non-default language passes and heading are passed as
    settings.decisions, which the installed helper validates again. The
    installed workflow does not run the shared semantic validator, so a custom
    reconciliation prompt and any invocation prompt reject here. Writes nothing.
    """
    failure = {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None}
    try:
        entry_options = check_options(options)
        require(isinstance(request, dict) and 'pr' in request, 'request.pr', 'decisions require one pull request')
        authorizations = request.get('authorizations') or {}
        require(isinstance(authorizations, dict) and set(authorizations) <= {ACTION}, 'request.authorizations',
                SKILL + ' publishes only its bounded section (edit_pr)')
        require(not invocation, 'invocation', 'the installed entry fixes its preset and runs no custom prompts yet')
        prompt = entry_options['reconciliation_prompt']
        require(prompt['value'] == OPTIONS['reconciliation_prompt'], 'options.reconciliation_prompt',
                'a custom reconciliation prompt needs the shared semantic validator, which the installed workflow '
                'does not run yet; use preflight() for the library procedure')
    except AdmissionError as error:
        return {**failure, 'error': {'path': error.path, 'message': error.message}}
    result = dk_pr_fix.preflight(request=request, configuration=configuration, invocation=None,
                                 deployment=deployment, repository=repository, transport=transport, roots=roots,
                                 home=home, install=install, defaults=PRESET, workflow=SKILL, entry=ENTRY)
    if result['preflight'] != 'admitted':
        return result
    chosen = {key: value['value'] for key, value in entry_options.items()
              if value['source'] == 'invocation' and key != 'reconciliation_prompt'}
    if chosen:
        result['inputs']['settings'] = {**result['inputs']['settings'], 'decisions': chosen}
    result['entry'] = {'skill': SKILL, 'options': entry_options}
    return result
