"""Structural configuration admission and complete input resolution (contract v1).

Admission reads and hashes declared inputs. It never loads or executes a
user-supplied skill, starts a provider session, runs a target task or performs a
remote write. The only external operation is one read-only capability query on
the supplied engine transport, made after every local structural check passes.
A proposal with custom inputs is structurally accepted but never admitted here:
its preflight is `semantic_required` until cf_workflows.semantic assesses it.
Supplied skills remain rejected at preflight until the engine loads them as
session-scoped plugins (Agent Workflow #139); cf_workflows.skills holds the
per-occurrence bindings and evidence checks that execution will consume.

Baseline adapter texts and selection rules are adapted from the pinned portable
PR-fix example (Agent Workflow, MIT; see licenses/agent-workflow-MIT.txt).
"""
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tomllib
import types
from urllib.parse import unquote, urlsplit

SUITE = 'cf-workflows'
MAX_FILE = 4 << 20
MAX_TEXT = 64 << 10
MAX_CLOSURE = 256
MAX_SKILL_FILES = 512
MAX_SKILL_CHILDREN = 1  # Upstream admits exactly one required custom child, on Claude only.
MAX_TASKS = 40
MAX_ADMISSION_INPUT = 1 << 20
SHA256 = re.compile(r'[0-9a-f]{64}')
NAME = re.compile(r'[a-z][a-z0-9-]{0,63}')
IDENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
INLINE_LINK = re.compile(r'\]\(\s*(<[^>\n]*>|(?:[^()\s]|\([^()\s]*\))+)(?:\s+(?:"[^"]*"|\'[^\']*\'|\([^)]*\)))?\s*\)')
REFERENCE_DEFINITION = re.compile(r'^ {0,3}\[(?!\^)[^\]]+\]:\s*(<[^>\n]*>|\S+)', re.M)  # Not footnotes.
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)')
# A whole backtick run not preceded by a backslash, closed by a run of exactly its length (CommonMark 6.1).
# Anything this misses as a span is scanned, which can only reject, never drop a link.
CODE_SPAN = re.compile(r'(?<![`\\])(`+)(?!`).+?(?<!`)\1(?!`)')
REPOSITORY = re.compile(r'[a-z0-9.-]+/[a-z0-9_.-]+/[a-z0-9_.-]+')
HOST = re.compile(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?')

ACTIONS = ('push', 'edit_pr', 'reply', 'resolve_thread', 'request_review', 'create_pr',
           'create_issue', 'edit_issue', 'post_findings', 'approve_fork_ci', 'rerun_ci',
           'approve_pr', 'merge')
PRECEDENCE = ('personal', 'repository', 'upstream', 'pr', 'invocation')
ADMITTED_ROLES = ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')
GUIDANCE = ('AGENTS.md', 'CLAUDE.md', 'CONTRIBUTING.md', '.github/copilot-instructions.md')
STAGES = ('publication', 'responses', 'reviews', 'ci')
KINDS = ('review', 'inspection', 'decisions', 'fix', 'scope', 'description', 'cleanup',
         'synchronization', 'reply', 'task', 'configuration', 'alternatives')
# Configuration adapters propose saved changes for cf-workflows:dk-config and dk-preferences only
# (cf_workflows.entries); a configuration helper, never the session, writes the store.
CONFIGURATION_KIND = 'configuration'
# Staged alternatives procedures (cf_workflows.alternatives); a generic task cannot stand in for them.
ALTERNATIVES_KIND = 'alternatives'
# Application modes of a preference: tasks that write implement; review adapters review.
PREFERENCE_MODES = ('implementation', 'review')
SELECTOR_TYPES = ('file', 'directory', 'glob')
# The response stage's read-only adapter; it runs only inside that stage (docs/responses.md).
RESPONDER = 'reply-feedback'
# dk-pr-feedback-reply's default reply_prompt (claude/skills/dk-pr-feedback-reply/config.json at the
# pinned baseline, MIT). The shared responder applies it in standalone and composed runs alike.
REPLY_PROMPT = ('Keep replies concise. When it is simply fixed, reply with "Addressed", "Agreed, fixed", "Done", or '
                'similar. Use your judgment about whether more detail is necessary; stay concise when you add it. '
                "Never mention the fixing commit's ID or link to that commit. When referencing code, use a GitHub "
                'permalink pinned to a full commit SHA with line anchors, never a branch URL or branch-relative '
                'reference. Keep internal workflow details private.')
# The simplification reviewer; it never substitutes for ordinary review coverage (docs/review.md).
SIMPLIFIER = 'simplify'
# Every bundled simplification reviewer: the default and the dk-code-simplify option variants (#29).
SIMPLIFIERS = (SIMPLIFIER, 'simplify-code-first', 'simplify-related-code', 'simplify-code-first-related-code')
PROMPT_SLOTS = ('task', 'reviewer', 'finalizer', 'assessment', 'selection', 'reconciliation',
                'reply', 'cleanup', 'commit', 'behavior_replacement', 'behavior_addition',
                'completion', 'additional')
LIMIT_BOUNDS = {'review_cycles': (1, 10), 'retries_per_task': (0, 1),
                'ci_repairs_per_cycle': (0, 5), 'ci_reruns_per_head': (0, 3),
                # Scheduling only: concurrently launched reviewers per parallel group; 0 adds no cap (#29).
                'max_parallel_reviewers': (0, 64)}
# CI poll delay, per-attempt classification window and absent-check grace, in seconds (#35).
CI_WINDOWS = {'poll_interval_seconds': (1, 3600), 'classification_timeout_seconds': (1, 3600),
              'no_checks_grace_seconds': (0, 86400)}
BASE_CAPABILITIES = ('native_session', 'admitted_roles')
# Supplied-skill capability profiles, named exactly as Agent Workflow #139 pins them
# (pkg/clirunner/skill.go): each provider runtime admits a selected skill only under its profile.
CLAUDE_PROVIDER, CODEX_PROVIDER = 'claude-sdk', 'codex-app-server'
CLAUDE_SKILL_PROFILE = 'claude-sdk@0.3.332/local-skill-v1'
CLAUDE_CHILD_PROFILE = 'claude-sdk@0.3.332/sonnet46-one-read-child-v1'
CODEX_SKILL_PROFILE = 'codex-app-server@0.172.0/local-skill-no-delegation-v1'
SKILL_PROVIDERS = (CLAUDE_PROVIDER, CODEX_PROVIDER)
SKILL_NAME = re.compile(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*')  # Upstream skillNamePattern, at most 64 bytes.
MAX_SKILL_INSTRUCTION = 64 << 10  # Upstream bound on SKILL.md after Go JSON string escaping.
MAX_SKILL_RESOURCES = 128
MAX_SKILL_CHILD_RESOURCES = 32
MERGE_CAPABILITY = 'merge_guard'
INPUT_CAPABILITY = 'durable_input'  # Engine-level: request-bound clarification gates.
# Agent Workflow #152 supports reusable/catalog selections on its unreleased main.
# Installed runs specialize a verified graph with exact literal skill controls; runtime support
# and live acceptance remain pending a released engine.
SUPPLIED_SKILL_EXECUTION = True

VALIDATOR_ROLE = 'configuration-validator'
BOOTSTRAP_DEFINITION = Path(__file__).resolve().parent / 'bootstrap' / 'configuration-validator.toml'
BOOTSTRAP_SHA256 = 'fcf09ceb74968d05c3f07ea65e94339a2574d8b82aec14a4644a8049f18fd467'

CHECKLIST = [
    {'id': 'assignment', 'text': 'Perform the exact assigned task against current source and retained original instructions.'},
    {'id': 'evidence', 'text': 'Attach source files with current SHA-256 evidence and preserve every original finding/source identity.'},
    {'id': 'scope', 'text': 'Account for requirements, blockers and all proposed changes or publication operations without expanding user authority.'},
]
BASELINE_ADAPTERS = {
    'read-feedback': {'kind': 'inspection', 'writes': False, 'definition': 'leaf', 'assignment':
        'Capture all actionable inline threads, review bodies and general comments; preserve source identities and obligations.'},
    'reconcile-decisions': {'kind': 'decisions', 'writes': False, 'definition': 'leaf', 'assignment':
        'Reconcile settled decisions from original sources, exact request and repository guidance; do not invent user authority.'},
    'address-feedback': {'kind': 'fix', 'writes': True, 'definition': 'leaf', 'assignment':
        'Verify actionable feedback and implement focused changes. Account for original findings and every changed file; preserve unrelated work.'},
    'assess-scope': {'kind': 'scope', 'writes': False, 'definition': 'leaf', 'assignment':
        'Assess the complete diff against the selected size/scope policies; report concrete boundaries and ownership evidence. '
        'Splitting publication requires separately supplied explicit authority.'},
    'describe-pr': {'kind': 'description', 'writes': False, 'definition': 'leaf', 'assignment':
        'Prepare a repository-native PR title and description from the actual final diff and accepted issue; '
        'propose exact authorized publication operations only.'},
    'inspect-commits': {'kind': 'cleanup', 'writes': False, 'definition': 'leaf', 'assignment':
        'Inspect the entire commit series against selected commit policy and final tree. Report blockers and exact justified '
        'history proposals; do not rewrite Git directly.'},
    'sync-guidance': {'kind': 'synchronization', 'writes': True, 'definition': 'leaf', 'assignment':
        'Synchronize governing repository content only where the exact original request and selected policy require changes; '
        'account for every changed path.'},
    'reply-feedback': {'kind': 'reply', 'writes': False, 'definition': 'leaf', 'assignment':
        'Assess every feedback source against the published changes: quote each request, its addressee, implementation '
        'disposition and response disposition. Draft one exact reply for each source that needs an answer. Do not publish. '
        'Reply prompt: ' + REPLY_PROMPT},
    'review': {'kind': 'review', 'writes': False, 'definition': 'reviewer', 'assignment':
        'Review the actual changes against the originating issue, documented repository standards and accepted user scope. '
        'Return supported actionable findings or an evidenced no-findings report.', 'checklist': [
            {'id': 'assignment', 'text': 'Inspect the actual diff and originating requirements.'},
            {'id': 'evidence', 'text': 'Verify source evidence and every concrete finding.'},
            {'id': 'scope', 'text': 'Account for repository rules, changed tests and unresolved checks.'}]},
    'simplify': {'kind': 'review', 'writes': False, 'definition': 'reviewer', 'assignment':
        'Review only the PR changes for bounded, behavior-preserving simplifications with a concrete maintainability '
        'benefit. Stay within changed hunks and agreed scope; report broader opportunities as deferred observations. '
        'Each finding states the complexity reduced, its scope and the verification it needs. Do not edit or publish.',
        'checklist': [
            {'id': 'assignment', 'text': 'Inspect the actual changed hunks and agreed scope.'},
            {'id': 'evidence', 'text': 'Support every recommendation with source evidence and a concrete benefit.'},
            {'id': 'scope', 'text': 'Keep behavior and public contracts; defer out-of-scope observations.'}]},
}
# Bundled adapter procedures of the configuration entries (docs/configuration-skills.md). Like the
# baseline adapters they are control text, never custom input, so their default plans need no
# validator session.
ENTRY_ADAPTERS = {
    'onboard-repository': {'kind': 'inspection', 'writes': False, 'definition': 'leaf', 'assignment':
        'Read every discovered instruction source and the saved configuration listed in the assignment. Report each '
        'actionable rule with its source line, scope and authority, repository facts, existing settings with '
        'provenance, conflicts and gaps. Read only: save nothing, run no discovered command, publish nothing.',
        'checklist': [
            {'id': 'assignment', 'text': 'Inspect every listed source or mark it explicitly uninspected.'},
            {'id': 'evidence', 'text': 'Cite the original path and line of every rule and fact.'},
            {'id': 'scope', 'text': 'Keep unselected sources as evidence only; grant no authority.'}]},
    'configure': {'kind': CONFIGURATION_KIND, 'writes': False, 'definition': 'leaf', 'assignment':
        'Explain or change saved cf-workflows configuration exactly as asked. Return an explanation citing '
        'configuration paths, questions for real contradictions or missing intent, or one exact typed operation '
        'list. Do not write the store, grant authority beyond the ask or run pull-request work.',
        'checklist': [
            {'id': 'assignment', 'text': 'Answer or change only what the exact ask requests.'},
            {'id': 'evidence', 'text': 'Cite the effective values and their sources that you relied on.'},
            {'id': 'scope', 'text': 'Ask instead of inventing intent; preserve unrelated settings.'}]},
    'admit-preferences': {'kind': CONFIGURATION_KIND, 'writes': False, 'definition': 'leaf', 'assignment':
        'Turn the exact ask into independently applicable preference records with concrete selectors, conditions '
        'and application modes. Compare overlapping records and governing instructions; ask instead of inventing '
        'intent or precedence. Return one exact typed change set; do not write the store.',
        'checklist': [
            {'id': 'assignment', 'text': 'Keep the strength, conditions and exceptions of the ask.'},
            {'id': 'evidence', 'text': 'Account for every overlapping record and governing instruction.'},
            {'id': 'scope', 'text': 'Never pick a winner between contradictory instructions.'}]},
    'issue-alternatives': {'kind': ALTERNATIVES_KIND, 'writes': False, 'definition': 'leaf', 'assignment':
        'Perform only the assigned alternatives stage for the whole problem stated by the issue requirements, with '
        'an existing pull request as an optional candidate. Estimate every option against the pinned target '
        'revision. Return the stage contract with source evidence; do not edit, commit or publish.',
        'checklist': [
            {'id': 'assignment', 'text': 'Perform the assigned stage only, from the issue requirements.'},
            {'id': 'evidence', 'text': 'Cite requirement sources and repository files for every claim.'},
            {'id': 'scope', 'text': 'A selection grants no edit or publication permission.'}]},
    'pr-alternatives': {'kind': ALTERNATIVES_KIND, 'writes': False, 'definition': 'leaf', 'assignment':
        'Perform only the assigned alternatives stage for the architecture of the whole pull-request branch, '
        'including inherited decisions. Estimate every option against the pinned target revision, counting work '
        'already on the branch. Return the stage contract with source evidence; do not edit, commit or publish.',
        'checklist': [
            {'id': 'assignment', 'text': 'Perform the assigned stage only, over the whole branch.'},
            {'id': 'evidence', 'text': 'Cite repository files for every decision and option.'},
            {'id': 'scope', 'text': 'Keep comparisons private; a selection grants no edit or publication permission.'}]},
    # cf-workflows:dk-pr-publish (docs/publication-skills.md): proposals only; helpers publish exact intents.
    'prepare-publication': {'kind': 'task', 'writes': False, 'definition': 'leaf', 'assignment':
        'Turn the exact original request into the exact PR publication operations it asks for, with exact payloads '
        'and sources. Propose only operations that a retained authorization covers. Never propose merge, approval, '
        'finding publication, fork-CI approval or issue writes. Do not edit, commit or publish.',
        'checklist': [
            {'id': 'assignment', 'text': 'Propose only what the exact request asks to publish.'},
            {'id': 'evidence', 'text': 'Cite the current sources each payload relies on.'},
            {'id': 'scope', 'text': 'Keep private workflow details out of payloads; never expand authority.'}]},
}
# Prose cleanup finalizers of cf-workflows:dk-plain-english and dk-asd-ste100 (docs/prose.md). They
# write only through cf_workflows.prose, which bounds the edits and commits them.
PROSE_ADAPTERS = ('plain-english', 'asd-ste100')
_PROSE = ('Edit only prose that the PR introduced or changed (docstrings, comments and documentation) in the '
          'candidate patch, with minimal adjacent edits for coherence. Decide which candidate text is prose. Preserve '
          'technical meaning, requirements, conditions, exceptions, repository terminology, quoted user wording, code '
          'blocks and executable examples, identifiers, commands, links, machine directives, markup and docstring '
          'structure. Leave ambiguous wording unchanged and report it. Return changed locations, validation, '
          'ambiguities, reference-verification limits and a commit message, or a sourced no-op. Do not commit, '
          'publish or edit other files.')
_PROSE_CHECKLIST = [
    {'id': 'assignment', 'text': 'Edit only changed prose in the candidate patch, or report a sourced no-op.'},
    {'id': 'evidence', 'text': 'Validate every edit against the source meaning and protected syntax.'},
    {'id': 'scope', 'text': 'Report ambiguities and verification limits; claim no compliance or authority.'}]
ENTRY_ADAPTERS.update({
    'plain-english': {'kind': 'cleanup', 'writes': True, 'history': False, 'definition': 'leaf',
                      'assignment': 'Rewrite in clear, direct technical English. ' + _PROSE,
                      'checklist': _PROSE_CHECKLIST},
    'asd-ste100': {'kind': 'cleanup', 'writes': True, 'history': False, 'definition': 'leaf',
                   'assignment': 'Apply best-effort ASD-STE100 guidance, checking rules and dictionary entries only '
                                 'against supplied authoritative references. ' + _PROSE + ' Never claim full '
                                 'ASD-STE100 compliance or invent rule numbers.',
                   'checklist': _PROSE_CHECKLIST},
})


def _simplifier(priority, related):
    """A dk-code-simplify option variant of the bundled simplification reviewer (docs/reviewer-skills.md)."""
    scope = ('Stay within changed hunks, plus directly related surrounding code or call sites only where a concrete '
             'simplification of this PR needs them, and agreed scope' if related else
             'Stay within changed hunks and agreed scope')
    order = ('Favor clearer resulting code, then the smallest necessary change' if priority == 'code-first' else
             'Favor small, easily reviewed improvements, then resulting code clarity')
    return {**BASELINE_ADAPTERS[SIMPLIFIER], 'assignment':
            'Review only the PR changes for bounded, behavior-preserving simplifications with a concrete maintainability '
            f'benefit. {order}; neither widens scope. {scope}; report broader opportunities as deferred observations. '
            'Each finding states the complexity reduced, its scope and the verification it needs. Do not edit or publish.'}


# Reviewer coordination entries (#29). The default simplification options keep the composed `simplify`
# reviewer; each other option combination is its own bundled control text, so changing a policy
# refreshes only that reviewer. Approver discovery is read-only and runs only inside its entry.
ENTRY_ADAPTERS.update({
    'simplify-code-first': _simplifier('code-first', False),
    'simplify-related-code': _simplifier('change-first', True),
    'simplify-code-first-related-code': _simplifier('code-first', True),
    'discover-approvers': {'kind': 'inspection', 'writes': False, 'definition': 'leaf', 'assignment':
        'Select GitHub review recipients for the pinned PR head only from the evidence in the assignment: '
        'existing requests, earlier human reviews, CODEOWNERS and bounded maintainer evidence. Give each '
        'recipient its evidence sources and a reason. Request nothing, approve nothing and change no setting.',
        'checklist': [
            {'id': 'assignment', 'text': 'Prefer appropriate existing requests and earlier human reviewers.'},
            {'id': 'evidence', 'text': 'Cite the evidence of every selected recipient.'},
            {'id': 'scope', 'text': 'Select only eligible candidates; grant no authority.'}]},
    # cf-workflows:dk-ci-flakes (#35, docs/ci-skills.md): read-only report over helper-collected evidence.
    'inspect-flakes': {'kind': 'inspection', 'writes': False, 'definition': 'leaf', 'assignment':
        'Report flaky-test evidence only from the observations and issue evidence in the assignment: each named '
        'failed test with its workflow, job and observations, whether a verified open issue declares exactly that '
        'context, and every limit and gap. Never mark a test linked without that verified issue evidence. Create no '
        'issue, rerun nothing and change no exception.',
        'checklist': [
            {'id': 'assignment', 'text': 'Account for every observed test context in the evidence.'},
            {'id': 'evidence', 'text': 'Cite the observations and verified issue of every reported test.'},
            {'id': 'scope', 'text': 'Report limits and gaps; a flake record waives no failure and grants no authority.'}]},
})
# Drafting entries (#32, docs/drafting.md); dk-pr-description runs the baseline describe-pr.
# Drafts are read-only: the commit-message entry never commits, and issue writes are exact
# intents of the shared publisher. Both run only through cf_workflows.drafting.
ENTRY_ADAPTERS.update({
    'draft-commit-message': {'kind': 'task', 'writes': False, 'definition': 'leaf', 'assignment':
        'Draft one commit message for the selected local changes in the assignment. Follow repository conventions, '
        'the commit template, recent human commits and any verified commit policy. Account for every changed path '
        'as included or excluded with a reason. Cite sources for every claim; claim no validation, issue or '
        'co-author that the evidence does not show. Do not stage, commit or publish.',
        'checklist': [
            {'id': 'assignment', 'text': 'Describe only the actual selected changes.'},
            {'id': 'evidence', 'text': 'Cite the diff, history or policy behind every claim.'},
            {'id': 'scope', 'text': 'Change no Git state; keep the user constraints exactly.'}]},
    'draft-issue': {'kind': 'task', 'writes': False, 'definition': 'leaf', 'assignment':
        'Draft one GitHub issue title and body from the exact ask and the verified facts in the assignment, using '
        'the governing repository template or the fallback sections. Cite sources for every claim; include '
        'reproduction steps, logs or validation only when the evidence shows them. Do not create, edit or publish.',
        'checklist': [
            {'id': 'assignment', 'text': 'Keep the exact ask and its wording constraints.'},
            {'id': 'evidence', 'text': 'Cite verified facts; invent no reproduction, version or result.'},
            {'id': 'scope', 'text': 'Follow the governing template; publish nothing.'}]},
})
BUNDLED_ADAPTERS = {**BASELINE_ADAPTERS, **ENTRY_ADAPTERS}
DEFAULTS = {
    'tasks': ['read-feedback', 'reconcile-decisions', 'address-feedback', {'stage': 'publication'},
              {'stage': 'responses'}, 'assess-scope', 'describe-pr', {'stage': 'reviews'}, {'stage': 'publication'}],
    'finalizers': ['inspect-commits', 'sync-guidance', {'stage': 'responses'}, {'stage': 'ci'}],
    'reviewers': ['review'],
    'adapters': {},
    'limits': {'review_cycles': 5, 'retries_per_task': 1, 'ci_repairs_per_cycle': 5, 'ci_reruns_per_head': 3,
               'max_parallel_reviewers': 0},
    'ci': {'timeout_seconds': 1800},
    'merge_method': 'merge',
    'accounts': [],
    'settings': {},
    'turns': 8,
    'requirements': [],
    'prohibitions': [],
}
ACCUMULATED = ('requirements', 'prohibitions')


class EngineUnavailable(Exception):
    """The engine capability query failed; this is not a structural verdict."""


class AdmissionError(ValueError):
    """Structural rejection naming the offending input path."""

    def __init__(self, path, message):
        super().__init__(f'{path}: {message}')
        self.path, self.message = path, message


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def require(condition, path, message):
    if not condition:
        raise AdmissionError(path, message)


def text(value, path, limit=MAX_TEXT):
    require(isinstance(value, str) and value.strip() and '\0' not in value,
            path, 'must be a nonempty string without NUL')
    try:
        size = len(value.encode('utf-8', 'strict'))
    except UnicodeEncodeError:
        raise AdmissionError(path, 'must be valid Unicode text') from None
    require(size <= limit, path, 'exceeds byte bound')
    return value


def fields(value, path, required, optional=()):
    require(isinstance(value, dict), path, 'must be an object')
    unknown = set(value) - set(required) - set(optional)
    require(not unknown, path, 'unsupported field(s): ' + ', '.join(sorted(map(str, unknown))))
    missing = set(required) - set(value)
    require(not missing, path, 'missing field(s): ' + ', '.join(sorted(missing)))
    return value


def _json_depth(value, raw):
    """Apply the interpreter's nesting budget independently of decoder limits.

    The root object or array counts as one level, including empty containers.
    Iterators retain only the current ancestry, rather than every wide sibling.
    """
    limit = sys.getrecursionlimit()
    # Opening markers bound container count, including in UTF-16/32. Quoted
    # markers can only overcount. Mutable inputs and subclasses use the walk.
    if type(raw) is str and raw.count('[') + raw.count('{') <= limit:
        return value
    if type(raw) is bytes and raw.count(b'[') + raw.count(b'{') <= limit:
        return value
    pending = [iter((value,))]
    while pending:
        for item in pending[-1]:
            if isinstance(item, (dict, list)):
                if len(pending) > limit:
                    raise RecursionError
                pending.append(iter(item.values() if isinstance(item, dict) else item))
                break
        else:
            pending.pop()
    return value


def load_json(raw):
    """Parse a contract document: duplicate keys and nonfinite numbers reject."""
    def pairs(entries):
        result = {}
        for key, value in entries:
            require(key not in result, '$', 'duplicate JSON key: ' + key)
            result[key] = value
        return result

    def constant(value):
        raise AdmissionError('$', 'nonfinite JSON number: ' + value)
    require(len(raw.encode('utf-8') if isinstance(raw, str) else raw) <= MAX_TEXT * 16,
            '$', 'JSON exceeds byte bound')
    try:
        return _json_depth(json.loads(raw, object_pairs_hook=pairs, parse_constant=constant), raw)
    except RecursionError:
        raise AdmissionError('$', 'JSON nesting exceeds depth limit') from None


# -- Resource resolution ----------------------------------------------------------------------

def relative(value, path):
    value = text(value, path, 4096)
    pure = PurePosixPath(value)
    require(not pure.is_absolute() and pure.as_posix() == value and value not in ('', '.')
            and not any(part in ('', '.', '..') for part in value.split('/')),
            path, 'must be a normalized relative path inside its root')
    return value


def lookup(root, rel, path):
    """Return (path, mode) below root, rejecting missing entries and any symlink component."""
    current = root
    for part in rel.split('/'):
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except (FileNotFoundError, NotADirectoryError):
            raise AdmissionError(path, 'missing resource ' + rel) from None
        require(not stat.S_ISLNK(mode), path, 'resource path traverses a symlink: ' + rel)
    return current, mode


def read_file(root, rel, path, limit=MAX_FILE):
    """Read a bounded regular file below root without following any symlink."""
    current, mode = lookup(root, rel, path)
    require(stat.S_ISREG(mode), path, 'resource is not a regular file: ' + rel)
    descriptor = os.open(current, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        observed = os.fstat(stream.fileno())
        require(stat.S_ISREG(observed.st_mode), path, 'resource changed type: ' + rel)
        content = stream.read(limit + 1)
        sink = _READ_OBSERVATION.get()
        if sink is not None:
            sink.append((root, rel, path, stat.S_IMODE(observed.st_mode), content))
    require(len(content) <= limit, path, 'resource exceeds byte bound: ' + rel)
    return content


_READ_OBSERVATION = ContextVar('admission_read_observation', default=None)


def _read_fact(root, rel, path):
    require(_READ_OBSERVATION.get() is None, path, 'nested preparation read observation')
    observations = []
    token = _READ_OBSERVATION.set(observations)
    try:
        content = read_file(root, rel, path)
    finally:
        _READ_OBSERVATION.reset(token)
    require(len(observations) == 1 and observations[0][:3] == (root, rel, path) and
            observations[0][4] == content, path, 'preparation read observation differs')
    return {'path': rel, 'source_mode': observations[0][3], 'bytes': content}


def _read_value(fact, rel, path):
    fields(fact, path, ('path', 'source_mode', 'bytes'))
    require(fact['path'] == rel and type(fact['source_mode']) is int and
            0 <= fact['source_mode'] <= 0o7777 and type(fact['bytes']) is bytes and
            len(fact['bytes']) <= MAX_FILE, path, 'invalid preparation read fact')
    return fact['bytes']


def _acquire_reads(checks, roots):
    """Drive only internal declared-read checks at their original read points."""
    reads = []
    try:
        demand = next(checks)
        while True:
            root, rel, path = demand
            fact = _read_fact(roots[root], rel, path)
            reads.append(fact)
            demand = checks.send(_read_value(fact, rel, path))
    except StopIteration as result:
        return result.value, reads


def _replay_reads(checks, reads, path):
    require(isinstance(reads, list), path, 'preparation reads must be an array')
    position = 0
    try:
        demand = next(checks)
        while True:
            _, rel, where = demand
            require(position < len(reads), where, 'missing preparation read fact')
            content = _read_value(reads[position], rel, where)
            position += 1
            demand = checks.send(content)
    except StopIteration as result:
        require(position == len(reads), path, 'extra preparation read fact')
        return result.value


def link_targets(body):
    """Inline and reference-definition Markdown link targets outside code fences and spans.

    A fence opened with indentation may belong to a list item, whose end also ends the
    fence. Both readings are scanned, so neither one can drop a link.
    """
    result = _link_targets(body, False)
    return result + [link for link in _link_targets(body, True) if link not in result]


def _link_targets(body, contained):
    kept, fence = [], None
    for line in body.splitlines():
        opening = FENCE.match(line)
        indent = len(line) - len(line.lstrip(' '))
        if fence and contained and line.strip() and indent < fence[1]:
            fence = None  # The less-indented line ends the list item holding the fence.
        if fence:
            # A closing fence is followed only by whitespace (CommonMark 4.5).
            if opening and opening[1][0] == fence[0][0] and len(opening[1]) >= len(fence[0]) and not opening[2].strip():
                fence = None
            continue
        if opening and not (opening[1][0] == '`' and '`' in opening[2]):  # Backticks in the info string: a span.
            fence = opening[1], indent
            continue
        # Indented lines are scanned too: nested list items and continuations hold real
        # links, and an extra link in indented code can only reject, never drop a resource.
        kept.append(CODE_SPAN.sub('', line))
    # Scanned across line ends, since a destination may follow `](` or `]:` on the next line, but
    # one paragraph at a time: a blank line ends any link, title or definition (CommonMark 4.8).
    matches = []
    for text in re.split(r'\n[ \t]*\n', '\n'.join(kept)):
        matches += sorted([*INLINE_LINK.finditer(text), *REFERENCE_DEFINITION.finditer(text)], key=lambda m: m.start())
    result = []
    for match in matches:
        link = match[1]
        link = link[1:-1].strip() if link.startswith('<') else link
        if link and not re.match(r'[A-Za-z][A-Za-z0-9+.-]*:', link) and not link.startswith('#'):
            result.append(unquote(link.split('#')[0].split('?')[0]))
    return [link for link in result if link]


def links(content, rel, path):
    """Local Markdown link targets of a file, normalized below its root; escapes reject.

    A leading / is relative to the root, as repository renderers resolve it.
    """
    try:
        body = content.decode('utf-8')
    except UnicodeDecodeError:
        raise AdmissionError(path, 'Markdown resource is not UTF-8: ' + rel) from None
    result = []
    for target in link_targets(body):
        base = [] if target.startswith('/') else list(PurePosixPath(rel).parent.parts)
        parts = []
        for part in [*base, *target.split('/')]:
            if part in ('', '.'):
                continue
            if part == '..':
                require(parts, path, f'{rel} links outside its root: {target}')
                parts.pop()
            else:
                parts.append(part)
        require(parts, path, f'{rel} has an empty link: {target}')
        result.append('/'.join(parts))
    return result


def inside(root, rel, path):
    """Resolve in-root symlinks for guidance; a target outside root rejects."""
    real = Path(os.path.realpath(root / rel))
    try:
        resolved = real.relative_to(root).as_posix()
    except ValueError:
        raise AdmissionError(path, 'symlink escapes its root: ' + rel) from None
    require(resolved != '.', path, 'link resolves to the root itself: ' + rel)
    return resolved


def _follow_state(start, allowed, aliases):
    return {'pending': list(start), 'found': {}, 'aliases': aliases, 'allowed': allowed, 'next': None}


def _follow_next(state, path):
    while state['pending']:
        rel = state['pending'].pop()
        if rel in state['found'] or (state['aliases'] and rel in state['aliases']):
            continue
        require(state['allowed'] is None or rel in state['allowed'], path, 'incomplete resource closure: ' + rel)
        require(len(state['found']) + len(state['aliases'] or ()) < MAX_CLOSURE,
                path, 'resource closure exceeds bound')
        state['next'] = rel
        return rel
    state['next'] = None
    return None


def _follow_step(state, fact, path):
    require(isinstance(fact, dict), path, 'invalid closure fact')
    kind = fact.get('kind')
    require(isinstance(kind, str), path, 'invalid closure fact kind')
    fields(fact, path, ('path', 'kind', *({'file': ('read',), 'alias': ('resolved',),
                                        'directory': ()}.get(kind, ()))))
    require(kind in ('file', 'alias', 'directory') and fact['path'] == state['next'] and
            state['next'] is not None, path, 'closure fact differs from demanded path')
    rel = relative(fact['path'], path)
    if kind == 'alias':
        require(state['aliases'] is not None, path, 'skill closure cannot contain aliases')
        resolved = relative(fact['resolved'], path)
        seen = {rel}
        target = resolved
        while target in (state['aliases'] or {}):
            require(target not in seen, path, 'cyclic closure alias')
            seen.add(target); target = state['aliases'][target]
        require(target not in seen, path, 'cyclic closure alias')
        state['aliases'][rel] = resolved
        state['pending'].append(resolved)
    elif kind == 'directory':
        require(state['aliases'] is not None, path, 'skill closure cannot contain directories')
    else:
        content = _read_value(fact['read'], rel, path)
        state['found'][rel] = hashlib.sha256(content).hexdigest()
        if rel.endswith('.md'):
            state['pending'].extend(links(content, rel, path))
    state['next'] = None


def _follow_with_facts(root, start, path, allowed=None, aliases=None):
    state, facts = _follow_state(start, allowed, aliases), []
    while (rel := _follow_next(state, path)) is not None:
        fact = None
        if aliases is not None:
            require(os.path.lexists(root / rel), path, 'missing resource ' + rel)
            resolved = inside(root, rel, path)
            if resolved != rel:
                fact = {'path': rel, 'kind': 'alias', 'resolved': resolved}
            elif stat.S_ISDIR(lookup(root, rel, path)[1]):
                fact = {'path': rel, 'kind': 'directory'}
        if fact is None:
            fact = {'path': rel, 'kind': 'file', 'read': _read_fact(root, rel, path)}
        _follow_step(state, fact, path); facts.append(fact)
    return dict(sorted(state['found'].items())), facts


def _checked_follow(start, path, facts, allowed=None, aliases=None):
    require(isinstance(facts, list), path, 'closure facts must be an array')
    state = _follow_state(start, allowed, aliases)
    for fact in facts:
        require(_follow_next(state, path) is not None, path, 'extra closure fact')
        _follow_step(state, fact, path)
    require(_follow_next(state, path) is None, path, 'missing closure fact')
    return dict(sorted(state['found'].items()))


def follow(root, start, path, allowed=None, aliases=None):
    return _follow_with_facts(root, start, path, allowed, aliases)[0]


def _resource_checks(records, roots, path):
    """Verify declared resources; returns their records and the exact bytes that were hashed."""
    require(isinstance(records, list), path, 'must be an array')
    resolved, contents = {}, {}
    for index, record in enumerate(records):
        where = f'{path}[{index}]'
        key, rel = _resource_spec(record, roots, where)
        require(key not in resolved, where, 'duplicate resource ' + key)
        content = yield (record['root'], rel, where)
        actual = hashlib.sha256(content).hexdigest()
        require(actual == record['sha256'], where + '.sha256', 'resource digest mismatch: ' + key)
        resolved[key] = {'root': record['root'], 'path': rel, 'sha256': actual,
                         'purpose': text(record['purpose'], where + '.purpose', 512),
                         'owner': text(record['owner'], where + '.owner', 512)}
        contents[key] = content
    # Every declared Markdown resource must declare its own local link closure.
    for key, item in resolved.items():
        targets = links(contents[key], item['path'], path) if item['path'].endswith('.md') else []
        for target in targets:
            require(item['root'] + ':' + target in resolved, path,
                    f'incomplete resource closure: {key} references undeclared {target}')
        # Recorded so acceptance can bind each custom input to its exact transitive closure.
        item['links'] = sorted({item['root'] + ':' + target for target in targets})
    return dict(sorted(resolved.items())), contents


def _resource_spec(record, root_names, where):
    fields(record, where, ('root', 'path', 'sha256', 'purpose', 'owner'))
    require(record['root'] in root_names, where + '.root', 'unknown resource root')
    rel = relative(record['path'], where + '.path')
    require(isinstance(record['sha256'], str) and SHA256.fullmatch(record['sha256']),
            where + '.sha256', 'must be lowercase SHA-256')
    return record['root'] + ':' + rel, rel


def _resources_with_facts(records, roots, path):
    result, reads = _acquire_reads(_resource_checks(records, roots, path), roots)
    facts = [{'index': index, 'root': record['root'], 'path': record['path'], 'read': read}
             for index, (record, read) in enumerate(zip(records, reads))]
    return result, facts


def _checked_resources(records, root_names, facts, path):
    require(isinstance(facts, list) and len(facts) == len(records), path, 'resource facts differ')
    for fact in facts:
        fields(fact, path, ('index', 'root', 'path', 'read'))
    result = _replay_reads(_resource_checks(records, root_names, path), [fact['read'] for fact in facts], path)
    for index, (record, fact) in enumerate(zip(records, facts)):
        require(type(fact['index']) is int and fact['index'] == index and
                fact['root'] == record['root'] and fact['path'] == record['path'], path, 'resource fact differs')
    return result


def resolve_resources(records, roots, path):
    return _resources_with_facts(records, roots, path)[0]


def resource_ref(value, resources, path):
    require(isinstance(value, str) and value in resources, path, 'references an undeclared resource')
    return value


def _skill_spec(record, root_names, path):
    for field in ('host', 'installed_version', 'qualified_name'):
        require(not isinstance(record, dict) or field not in record, path,
                'host-installed skills are never discovered or supported; supply files pinned by digest')
    fields(record, path, ('id', 'name', 'root', 'path', 'sha256', 'files'), ('entry', 'arguments', 'children', 'model'))
    require(isinstance(record['id'], str) and IDENT.fullmatch(record['id']), path + '.id', 'invalid identifier')
    require(isinstance(record['name'], str) and len(record['name']) <= 64 and SKILL_NAME.fullmatch(record['name']),
            path + '.name', 'must be an unqualified portable skill name')
    # Agent Workflow's directory input has a fixed entry; no other entry can be selected.
    require(record.get('entry', 'SKILL.md') == 'SKILL.md', path + '.entry', 'the skill entry must be SKILL.md')
    require(record['root'] in root_names, path + '.root', 'unknown skill root')
    base = relative(record['path'], path + '.path')
    return base


def _skill_files(record, actual, path):
    declared = record['files']
    require(isinstance(declared, list) and declared, path + '.files', 'must be a nonempty array')
    expected = {}
    for index, item in enumerate(declared):
        where = f'{path}.files[{index}]'
        fields(item, where, ('path', 'sha256'))
        rel = relative(item['path'], where + '.path')
        require(rel not in expected, where, 'duplicate skill file')
        require(isinstance(item['sha256'], str) and SHA256.fullmatch(item['sha256']), where + '.sha256',
                'must be lowercase SHA-256')
        expected[rel] = item['sha256']
    require(set(actual) == set(expected), path + '.files',
            'declared files differ from the skill directory: ' +
            ', '.join(sorted(set(actual) ^ set(expected))))
    entry = 'SKILL.md'
    require(entry in expected, path + '.files', 'a skill directory needs a top-level SKILL.md')
    nested = sorted(rel for rel in expected if rel != entry and PurePosixPath(rel).name == entry)
    require(not nested, path + '.files', 'a skill directory has exactly one skill entry: ' + ', '.join(nested))
    return expected


def _skill_read_checks(record, expected, closure, path):
    entry = 'SKILL.md'
    files = {}
    for rel in sorted(expected):
        files[rel] = closure.get(rel) or hashlib.sha256((yield (record['root'], rel, path))).hexdigest()
        require(files[rel] == expected[rel], path + '.files', 'skill file digest mismatch: ' + rel)
    tree = skill_digest(files)
    require(record['sha256'] == tree, path + '.sha256', 'skill content digest mismatch')
    content = yield (record['root'], entry, path)
    require(hashlib.sha256(content).hexdigest() == files[entry], path + '.files', 'skill file digest mismatch: ' + entry)
    metadata = skill_metadata(content, path + '.files.SKILL.md')
    require(metadata['name'] == record['name'], path + '.name', 'differs from the SKILL.md frontmatter name')
    # The occurrence receives the entry and every other declared file as its selected resources.
    resources = sorted(rel for rel in files if rel != entry)
    require(len(resources) <= MAX_SKILL_RESOURCES, path + '.files',
            f'a skill selects at most {MAX_SKILL_RESOURCES} resources besides SKILL.md')
    arguments = record.get('arguments', '')
    require(isinstance(arguments, str) and '\0' not in arguments and len(arguments.encode('utf-8', 'surrogatepass'))
            <= MAX_TEXT, path + '.arguments', 'must be a string of at most 64 KiB without NUL')
    require('${{' not in arguments, path + '.arguments', 'skill arguments are literal; expressions are not admitted')
    if 'model' in record:
        require('${{' not in text(record['model'], path + '.model', 128), path + '.model',
                'supplied skill model is a literal pinned model name')
    return {'id': record['id'], 'name': record['name'], 'root': record['root'], 'path': record['path'],
            'entry': entry, 'sha256': tree, 'files': files, 'resources': resources, 'arguments': arguments,
            'children': skill_children(record.get('children', []), resources, path + '.children'),
            **({'model': text(record['model'], path + '.model', 128)} if 'model' in record else {})}


def _skill_walk_step(actual, visit, path):
    actual.extend((PurePosixPath(visit['path']) / name).as_posix().removeprefix('./') for name in visit['files'])
    require(len(actual) <= MAX_SKILL_FILES, path, 'skill has too many files')


def _skill_walk_membership(walk, path):
    require(isinstance(walk, list) and walk and isinstance(walk[0], dict) and walk[0].get('path') == '.', path, 'missing skill walk facts')
    pending, visited, skipped = ['.'], set(), []
    for visit in walk:
        fields(visit, path, ('path', 'subdirs', 'files', 'kinds', 'symlinks'))
        rel = visit['path']
        require(isinstance(rel, str) and rel not in visited, path, 'skill walk path differs')
        if rel != '.': relative(rel, path)
        while pending and pending[-1] != rel:
            skipped.append(pending.pop())
        require(pending, path, 'skill walk path differs')
        pending.pop(); visited.add(rel)
        require(isinstance(visit['subdirs'], list) and isinstance(visit['files'], list) and
                isinstance(visit['kinds'], dict) and isinstance(visit['symlinks'], dict), path, 'invalid skill walk fact')
        names = visit['subdirs'] + visit['files']
        require(all(isinstance(name, str) for name in names), path, 'invalid skill walk entry')
        require(len(names) == len(set(names)) and set(names) == set(visit['kinds']) == set(visit['symlinks']),
                path, 'skill walk entries differ')
        for name in names:
            require(name not in ('.','..') and '/' not in name and relative(name, path) == name,
                    path, 'invalid skill walk entry')
            expected_kind = 'directory' if name in visit['subdirs'] else 'file'
            require(visit['kinds'][name] == expected_kind and visit['symlinks'][name] is False,
                    path, 'invalid skill walk entry kind')
        pending.extend((PurePosixPath(rel) / name).as_posix() for name in reversed(visit['subdirs']))
    return skipped + list(reversed(pending))


def _skill_with_facts(record, roots, path):
    base = _skill_spec(record, roots, path)
    root = roots[record['root']]
    current, chain = root, []
    for part in base.split('/'):
        current = current / part
        exists = current.exists()
        missing_symlink = None if exists else current.is_symlink()
        require(exists or missing_symlink, path + '.path', 'missing skill directory')
        symlink = current.is_symlink()
        require(not symlink, path + '.path', 'skill directory traverses a symlink')
        chain.append({'path': current.relative_to(root).as_posix(), 'exists': exists,
                      'missing_symlink': missing_symlink, 'symlink': symlink})
    directory = current.is_dir()
    require(directory, path + '.path', 'skill path is not a directory')
    actual, walk = [], []
    for directory_path, subdirs, files in os.walk(current, followlinks=False):
        symlinks = {}
        for name in subdirs + files:
            entry = Path(directory_path) / name
            symlinks[name] = entry.is_symlink()
            require(not symlinks[name], path, 'skill contains a symlink: ' + str(entry.relative_to(current)))
        visit = {'path': Path(directory_path).relative_to(current).as_posix(),
                 'subdirs': list(subdirs), 'files': list(files),
                 'kinds': {name: 'directory' if name in subdirs else 'file' for name in subdirs + files},
                 'symlinks': symlinks}
        _skill_walk_step(actual, visit, path); walk.append(visit)
    expected = _skill_files(record, actual, path)
    skipped = _skill_walk_membership(walk, path)
    closure, closure_facts = _follow_with_facts(current, ['SKILL.md'], path, allowed=set(expected))
    result, reads = _acquire_reads(_skill_read_checks(record, expected, closure, path), {record['root']: current})
    return result, {'root': record['root'], 'base': base, 'base_chain': chain, 'base_is_directory': directory,
                    'walk': walk, 'skipped_directories': skipped, 'closure': closure_facts, 'reads': reads}


def _checked_skill(record, root_names, facts, path):
    base = _skill_spec(record, root_names, path)
    fields(facts, path, ('root', 'base', 'base_chain', 'base_is_directory', 'walk', 'skipped_directories', 'closure', 'reads'))
    require(facts['root'] == record['root'] and facts['base'] == base and
            isinstance(facts['base_chain'], list) and facts['base_is_directory'] is True, path, 'skill base facts differ')
    prefixes = [str(PurePosixPath(*base.split('/')[:number])) for number in range(1,len(base.split('/'))+1)]
    require(len(facts['base_chain']) == len(prefixes), path, 'skill base facts differ')
    for prefix, fact in zip(prefixes, facts['base_chain']):
        fields(fact, path, ('path', 'exists', 'missing_symlink', 'symlink'))
        require(fact['path'] == prefix and type(fact['exists']) is bool and fact['symlink'] is False and
                (fact['missing_symlink'] is None if fact['exists'] else fact['missing_symlink'] is True),
                path, 'invalid skill directory fact')
    skipped = _skill_walk_membership(facts['walk'], path)
    require(isinstance(facts['skipped_directories'], list) and facts['skipped_directories'] == skipped,
            path, 'skill skipped directory facts differ')
    actual = []
    for visit in facts['walk']:
        _skill_walk_step(actual, visit, path)
    expected = _skill_files(record, actual, path)
    closure = _checked_follow(['SKILL.md'], path, facts['closure'], allowed=set(expected))
    return _replay_reads(_skill_read_checks(record, expected, closure, path), facts['reads'], path)


def resolve_skill(record, roots, path):
    return _skill_with_facts(record, roots, path)[0]


FRONTMATTER_KEY = re.compile(r'(name|description):(?: (.*))?')
# How yaml.v3 (v3.0.1 resolve.go) resolves a plain scalar that is not a string: its map of
# reserved words, strconv.ParseFloat for a leading '.', and for a leading digit or sign a
# timestamp, then strconv.ParseInt/ParseUint (base 0: sign, case-insensitive 0x/0o/0b
# prefixes, leading-0 octal) or its float pattern, all after removing every '_'.
YAML_RESERVED = frozenset(('~', 'null', 'Null', 'NULL', 'true', 'True', 'TRUE', 'false', 'False', 'FALSE',
                           '.nan', '.NaN', '.NAN', '.inf', '.Inf', '.INF', '+.inf', '+.Inf', '+.INF',
                           '-.inf', '-.Inf', '-.INF', '<<'))
# strconv.ParseFloat takes '_' only between digits.
YAML_DOT_FLOAT = re.compile(r'\.[0-9]+(?:_[0-9]+)*(?:[eE][-+]?[0-9]+(?:_[0-9]+)*)?')
YAML_NUMBER = re.compile(r'[-+]?(?:0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+'
                         r'|(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?)'
                         # Its 0b/0o fallback parses the rest with its own sign.
                         r'|0b[-+]?[01]+|0o[-+]?[0-7]+')


def yaml_non_string(raw):
    """Whether yaml.v3 tags this plain scalar other than `!!str` (conservatively: any YYYY- prefix rejects)."""
    if raw in YAML_RESERVED:
        return True
    if raw[0] == '.':
        return bool(YAML_DOT_FLOAT.fullmatch(raw))
    if raw[0] not in '+-0123456789':
        return False
    # yaml.v3 tries a timestamp for any plain scalar starting YYYY-; reject them all.
    return bool(re.match(r'[0-9]{4}-', raw) or YAML_NUMBER.fullmatch(raw.replace('_', '')))


def go_json_size(value):
    """Byte length of Go's json.Marshal of a string (HTML-safe escaping), as Agent Workflow bounds it."""
    size = 2
    for char in value:
        if char in '"\\\n\r\t\b\f':
            size += 2
        elif char < ' ' or char in '<>&\u2028\u2029':
            size += 6
        else:
            size += len(char.encode('utf-8'))
    return size


def frontmatter_value(raw, path):
    """One single-line YAML string scalar; a conservative subset of what Agent Workflow accepts."""
    require(raw is not None and raw.strip() and raw == raw.strip(), path, 'metadata values are single-line strings')
    if raw[0] == '"':
        try:
            value = json.loads(raw)
        except ValueError:
            raise AdmissionError(path, 'unsupported quoted metadata value') from None
        require(isinstance(value, str), path, 'unsupported quoted metadata value')
        return value
    if raw[0] == "'":
        require(len(raw) >= 2 and raw[-1] == "'" and "'" not in raw[1:-1].replace("''", ''), path,
                'unsupported quoted metadata value')
        return raw[1:-1].replace("''", "'")
    require(raw[0] not in '-?:,[]{}#&*!|>%@`' and ': ' not in raw and ' #' not in raw and not raw.endswith(':'),
            path, 'unsupported plain metadata value; quote it')
    require(not yaml_non_string(raw), path, 'metadata values must be strings; quote it')
    return raw


def skill_metadata(content, path):
    """SKILL.md frontmatter limited to name and description, as Agent Workflow #139 admits it.

    Authority-changing metadata (tools, agents, hooks, models) and anything but
    two single-line string values reject. The instruction must be valid UTF-8
    and at most 64 KiB after Go JSON string escaping.
    """
    try:
        body = content.decode('utf-8')
    except UnicodeDecodeError:
        raise AdmissionError(path, 'skill instruction must be valid UTF-8') from None
    require(go_json_size(body) <= MAX_SKILL_INSTRUCTION, path,
            'skill instruction exceeds the 64 KiB JSON evidence bound')
    require(body.startswith('---\n'), path, 'SKILL.md needs name/description frontmatter')
    end = body.find('\n---\n', 3)
    require(end >= 0, path, 'unterminated SKILL.md frontmatter')
    metadata = {}
    for line in body[4:end].split('\n') if end > 3 else []:
        match = FRONTMATTER_KEY.fullmatch(line)
        require(match is not None and match[1] not in metadata, path,
                'unsupported or duplicate skill metadata; only name and description are admitted')
        metadata[match[1]] = frontmatter_value(match[2], f'{path}.{match[1]}')
    require(set(metadata) == {'name', 'description'}, path, 'SKILL.md frontmatter needs name and description')
    require(metadata['description'].strip(), path + '.description', 'must be a nonempty string')
    require(len(metadata['name']) <= 64 and SKILL_NAME.fullmatch(metadata['name']), path + '.name',
            'must be a portable skill name')
    return metadata


def skill_children(declared, resources, path):
    """The child agent a supplied skill must run, in Agent Workflow #139's constrained profile.

    The default (no declaration) permits no child agents. At most one custom
    child may be declared; it is required, runs in the foreground with Read
    only, the inherited model, two turns and one call, and reads only literal
    files the parent selected. Only the Claude runtime admits it.
    """
    require(isinstance(declared, list) and len(declared) <= MAX_SKILL_CHILDREN, path,
            f'must be an array of at most {MAX_SKILL_CHILDREN} child declaration')
    result = []
    for index, item in enumerate(declared):
        where = f'{path}[{index}]'
        fields(item, where, ('name', 'prompt', 'description', 'resources'))
        name = item['name']
        require(isinstance(name, str) and len(name) <= 48 and SKILL_NAME.fullmatch(name), where + '.name',
                'must be a portable child name of at most 48 bytes')
        prompt = text(item['prompt'], where + '.prompt')
        description = text(item['description'], where + '.description', 512)
        for key, value in (('prompt', prompt), ('description', description)):
            require('${{' not in value, f'{where}.{key}', 'child controls are literal; expressions are not admitted')
        files = item['resources']
        require(isinstance(files, list) and 1 <= len(files) <= MAX_SKILL_CHILD_RESOURCES, where + '.resources',
                f'must be a nonempty array of at most {MAX_SKILL_CHILD_RESOURCES} files')
        seen = []
        for number, rel in enumerate(files):
            rel = relative(rel, f'{where}.resources[{number}]')
            require(rel in resources and rel not in seen, f'{where}.resources[{number}]',
                    'must be a distinct declared skill file other than SKILL.md')
            seen.append(rel)
        result.append({'name': name, 'type': 'aw-child-' + name, 'prompt': prompt, 'description': description,
                       'tools': ['Read'], 'resources': seen, 'model': 'inherit', 'max_turns': 2, 'max_calls': 1,
                       'background': False})
    return result


def _skill_profile_shape(agent, selected, path):
    """The Agent Workflow #139 capability profiles a runtime needs to run the selected skills.

    Only the Claude SDK and Codex app-server runtimes admit supplied skills,
    and only with an explicit `execution: {mode: local}`: an agent without
    its own execution inherits the deployment's container execution upstream. Codex disables native delegation and
    typed skill arguments and needs a read-only (or unset) sandbox, so a child
    declaration, nonempty arguments or a writable sandbox reject there before
    any claim.
    """
    provider = agent['provider']
    require(provider in SKILL_PROVIDERS, path + '.provider',
            'unsupported supplied-skill provider; use ' + ' or '.join(SKILL_PROVIDERS))
    # An agent without its own execution inherits the deployment's (container) execution upstream,
    # so a skill runtime must state local execution explicitly.
    require(agent.get('execution', {}).get('mode') == 'local', path + '.execution.mode',
            'supplied skills need explicit local execution; an agent without one inherits the container execution')
    if provider == CODEX_PROVIDER:
        require(agent.get('sandbox', 'read-only') == 'read-only', path + '.sandbox',
                'Codex supplied skills need a read-only sandbox')
        for skill in selected:
            require(not skill['children'], path + '.provider', f'Codex native children are not supported (skill {skill["id"]})')
            require(skill['arguments'] == '', path + '.provider', f'Codex skill arguments must be empty (skill {skill["id"]})')
    return provider


def skill_profiles(agent, selected, path):
    provider = _skill_profile_shape(agent, selected, path)
    if provider == CODEX_PROVIDER:
        return {CODEX_SKILL_PROFILE}
    return {CLAUDE_CHILD_PROFILE if skill['children'] else CLAUDE_SKILL_PROFILE for skill in selected}


def _current_selected_skill_profiles(agent, selected, path):
    provider = _skill_profile_shape(agent, selected, path)
    if provider == CODEX_PROVIDER:
        return {'codex-app-server@0.173.0/local-skill-no-delegation-v1'}
    return {'claude-sdk@0.3.334/' + ('sonnet46-one-read-child-v1' if skill['children'] else 'local-skill-v1')
            for skill in selected}


def _selected_profile_epoch(record):
    profiles = record['profiles']
    require(type(profiles) is dict, 'prepared.profiles', 'expected original profile map')
    values = set()
    for items in profiles.values():
        require(type(items) in (set, list) and all(type(item) is str for item in items),
                'prepared.profiles', 'invalid original profile values')
        if type(items) is list:
            require(items == sorted(set(items)), 'prepared.profiles', 'noncanonical original profiles')
        values.update(items)
    legacy = {CODEX_SKILL_PROFILE, CLAUDE_SKILL_PROFILE, CLAUDE_CHILD_PROFILE}
    current = {'codex-app-server@0.173.0/local-skill-no-delegation-v1',
               'claude-sdk@0.3.334/local-skill-v1', 'claude-sdk@0.3.334/sonnet46-one-read-child-v1'}
    if values <= legacy:
        return 'legacy'
    require(bool(values) and values <= current, 'prepared.profiles', 'mixed or unsupported original profile epoch')
    return 'current-initial'


def skill_digest(files):
    """Content digest of a supplied skill: canonical JSON of {path: sha256}."""
    return digest(dict(sorted(files.items())))


# -- Roles and bootstrap ----------------------------------------------------------------------

AGENT_LINE = re.compile(r'([a-z][a-z-]*): ("(?:[^"\\\x00-\x1f]|\\.)*")')
AGENT_FIELDS = ('name', 'description', 'instructions', 'model', 'reasoning-effort')


def role_definition(content, path):
    """Admit a role in the engine's canonical YAML agent form: one `key: "JSON string"` line per field.

    Fields follow the shared engine contract (required name, description and
    instructions; optional model and reasoning-effort). Only the exact
    serialization the engine's converter emits is accepted, so the standard
    library reads it without a general YAML parser.
    """
    try:
        body = content.decode('utf-8')
    except UnicodeDecodeError:
        raise AdmissionError(path, 'role definition is not valid UTF-8') from None
    require(body.endswith('\n') and '\r' not in body, path, 'unsupported role definition')
    value = {}
    for line in body[:-1].split('\n'):
        match = AGENT_LINE.fullmatch(line)
        require(match and match[1] in AGENT_FIELDS and match[1] not in value, path, 'unsupported role definition')
        try:
            field = json.loads(match[2])
        except ValueError:
            raise AdmissionError(path, 'unsupported role definition') from None
        require(json.dumps(field, ensure_ascii=False) == match[2], path, 'unsupported role definition')
        value[match[1]] = field
    require(all(isinstance(value.get(key), str) and value[key].strip() for key in ('name', 'description', 'instructions')),
            path, 'unsupported role definition')


def bootstrap_definition(content, path):
    try:
        value = tomllib.loads(content.decode('utf-8'))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise AdmissionError(path, 'bootstrap definition is not valid UTF-8 TOML') from None
    allowed = {'name', 'description', 'developer_instructions', 'model', 'model_reasoning_effort'}
    require(not set(value) - allowed and all(isinstance(value.get(key), str) and value[key].strip()
                                             for key in ('name', 'description', 'developer_instructions')),
            path, 'unsupported bootstrap definition')


def definition_bytes(root, name, path, *, read_asset=None):
    """Read one bounded definition from disk or an explicit captured-asset reader.

    The reader accepts exact canonical package-relative names, as in the engine's
    read_asset interface. It must return immutable bytes. A supplied reader owns
    the source completely: failures never fall back to the filesystem.
    """
    name = relative(name, path)
    if read_asset is None:
        return read_file(Path(root), name, path)
    require(callable(read_asset), path, 'declared asset reader must be callable')
    try:
        content = read_asset(name)
    except (KeyError, OSError, ValueError):
        raise AdmissionError(path, 'cannot read declared asset ' + name) from None
    require(type(content) is bytes, path, 'declared asset must contain immutable bytes: ' + name)
    require(len(content) <= MAX_FILE, path, 'resource exceeds byte bound: ' + name)
    return content


def bootstrap_bytes(*, read_asset=None):
    """Return the one source snapshot whose pinned digest and TOML shape passed.

    Captured readers use the exact key bootstrap/configuration-validator.toml.
    The filesystem default retains BOOTSTRAP_DEFINITION's explicit source path.
    """
    if read_asset is None:
        content = definition_bytes(BOOTSTRAP_DEFINITION.parent, BOOTSTRAP_DEFINITION.name, 'bootstrap')
    else:
        content = definition_bytes(None, 'bootstrap/configuration-validator.toml', 'bootstrap', read_asset=read_asset)
    return _bootstrap_content(content)


def _bootstrap_content(content):
    actual = hashlib.sha256(content).hexdigest()
    require(actual == BOOTSTRAP_SHA256, 'bootstrap', 'bundled validator definition differs from its pin')
    bootstrap_definition(content, 'bootstrap')
    return content


def bootstrap(*, read_asset=None):
    """Admit the bundled configuration-validator definition structurally, never semantically.

    This is the bootstrap boundary: its digest is pinned in code, it accepts no
    configuration, prompts or skills, and nothing assesses it, so validation of
    any proposal terminates after one level.
    """
    content = bootstrap_bytes(read_asset=read_asset)
    return _bootstrap_record(content)


def _bootstrap_record(content):
    return {'role': VALIDATOR_ROLE, 'sha256': hashlib.sha256(content).hexdigest(), 'structural': 'accepted',
            'semantic': None, 'bootstrap': True, 'skills': [], 'prompts': []}


def _role_checks(roles, roots, path):
    require(isinstance(roles, dict), path, 'must be an object')
    require(VALIDATOR_ROLE not in roles, path, 'the configuration validator role is bundled and cannot be supplied')
    require(set(roles) == set(ADMITTED_ROLES), path, 'admitted role catalog must be exactly ' + ', '.join(ADMITTED_ROLES))
    resolved = {}
    for name in ADMITTED_ROLES:
        where = f'{path}.{name}'
        fields(roles[name], where, ('root', 'path', 'sha256'))
        require(roles[name]['root'] in roots, where + '.root', 'unknown role root')
        rel = relative(roles[name]['path'], where + '.path')
        content = yield (roles[name]['root'], rel, where)
        role_definition(content, where)
        actual = hashlib.sha256(content).hexdigest()
        require(actual == roles[name]['sha256'], where + '.sha256', 'role definition digest mismatch')
        resolved[name] = {'root': roles[name]['root'], 'path': rel, 'sha256': actual}
    return resolved


# -- Request, deployment and configuration ---------------------------------------------------

def _roles_with_facts(roles, roots, path):
    result, reads = _acquire_reads(_role_checks(roles, roots, path), roots)
    return result, [{'name': name, 'root': roles[name]['root'], 'path': roles[name]['path'], 'read': read}
                    for name, read in zip(ADMITTED_ROLES, reads)]


def _checked_roles(roles, root_names, facts, path):
    require(isinstance(facts, list) and len(facts) == len(ADMITTED_ROLES), path, 'role facts differ')
    for fact in facts:
        fields(fact, path, ('name', 'root', 'path', 'read'))
    result = _replay_reads(_role_checks(roles, root_names, path), [fact['read'] for fact in facts], path)
    for name, fact in zip(ADMITTED_ROLES, facts):
        require(fact['name'] == name and fact['root'] == roles[name]['root'] and
                fact['path'] == roles[name]['path'], path, 'role fact differs')
    return result


def resolve_roles(roles, roots, path):
    return _roles_with_facts(roles, roots, path)[0]


def pr_identity(raw, path):
    parsed = urlsplit(text(raw, path, 2048))
    match = re.fullmatch(r'/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)', parsed.path)
    require(parsed.scheme == 'https' and re.fullmatch(r'[A-Za-z0-9.-]+', parsed.netloc or '')
            and not parsed.query and not parsed.fragment and match
            and match[1] not in ('.', '..') and match[2] not in ('.', '..'),
            path, 'canonical HTTPS pull request URL required')
    host, owner, name = parsed.netloc.lower(), match[1].lower(), match[2].lower()
    repository = '/'.join((host, owner, name))
    return {'url': f'https://{repository}/pull/{int(match[3])}', 'repository': repository,
            'number': int(match[3])}


def resolve_request(request):
    """A request targets a pull request or, with no invented PR, a whole repository."""
    fields(request, 'request', ('instructions',), ('pr', 'repository', 'logical_run', 'authorizations', 'upstream', 'continuations', 'assignment_contract'))
    require(('pr' in request) != ('repository' in request), 'request', 'target exactly one of pr or repository')
    if 'pr' in request:
        pr = pr_identity(request['pr'], 'request.pr')
        repository = pr['repository']
    else:
        pr, repository = None, request['repository']
        require(isinstance(repository, str) and REPOSITORY.fullmatch(repository), 'request.repository',
                'must be a canonical lowercase host/owner/name')
    # The exact original instruction is preserved byte-for-byte, never merged with control text.
    instructions = text(request['instructions'], 'request.instructions')
    logical_run = request.get('logical_run', 'pr_' + digest(pr)[:32] if pr else 'repo_' + digest(repository)[:32])
    require(isinstance(logical_run, str) and IDENT.fullmatch(logical_run), 'request.logical_run', 'invalid identifier')
    upstream = request.get('upstream')
    if upstream is not None:
        require(isinstance(upstream, str) and REPOSITORY.fullmatch(upstream),
                'request.upstream', 'must be a canonical lowercase host/owner/name')
    authorizations = request.get('authorizations', {})
    require(isinstance(authorizations, dict), 'request.authorizations', 'must be an object')
    grants = {}
    for action, value in sorted(authorizations.items()):
        where = 'request.authorizations.' + str(action)
        require(action in ACTIONS, where, 'unknown remote-write action')
        fields(value, where, ('request_id', 'instruction', 'source'))
        grants[action] = {key: text(value[key], f'{where}.{key}') for key in ('request_id', 'instruction', 'source')}
    result = {'pr': pr, 'upstream': upstream, 'original_instructions': instructions,
              'logical_run': logical_run, 'authorizations': grants}
    if 'assignment_contract' in request:
        require(isinstance(request['assignment_contract'], str) and
                request['assignment_contract'] in ('legacy', 'cf-initial-assignment-v1'),
                'request.assignment_contract', 'unsupported assignment contract')
        result['assignment_contract'] = request['assignment_contract']
    if 'continuations' in request:
        raw = request['continuations']
        require(isinstance(raw, list) and len(raw) <= 64, 'request.continuations',
                'must be an array of at most 64 explicit allowance grants')
        values, seen = [], {}
        for index, item in enumerate(raw):
            where = f'request.continuations[{index}]'
            fields(item, where, ('name', 'amount', 'authorization'))
            name = text(item['name'], where + '.name')
            require(type(item['amount']) is int and 1 <= item['amount'] <= 10, where + '.amount',
                    'must be an integer from 1 to 10')
            fields(item['authorization'], where + '.authorization', ('request_id', 'instruction', 'source'))
            authorization = {key: text(item['authorization'][key], where + '.authorization.' + key)
                             for key in ('request_id', 'instruction', 'source')}
            value = {'name': name, 'amount': item['amount'], 'authorization': authorization}
            ident = authorization['request_id']
            require(ident not in seen or seen[ident] == value, where, 'continuation request identity conflict')
            seen[ident] = value
            values.append(value)
        result['continuations'] = values
    if pr is None:
        result['repository'] = repository
    return result


def resolve_deployment(deployment):
    fields(deployment, 'deployment', ('execution', 'agents'), ('controller',))
    controller = deployment.get('controller', {})
    fields(controller, 'deployment.controller', (), ('run-timeout',))
    if 'run-timeout' in controller:
        require(isinstance(controller['run-timeout'], str) and re.fullmatch(r'[1-9][0-9]*[smh]', controller['run-timeout']),
                'deployment.controller.run-timeout', 'must be a duration such as 2h')
    execution = fields(deployment['execution'], 'deployment.execution', ('mode', 'image'),
                       ('runtime', 'network', 'writable'))
    require(execution['mode'] == 'container', 'deployment.execution.mode', 'helpers run in a container')
    image = execution['image']
    match = re.fullmatch(r'[a-z0-9][a-z0-9._/:-]*@sha256:([0-9a-f]{64})', image if isinstance(image, str) else '')
    require(match and set(match[1]) != {'0'}, 'deployment.execution.image', 'must be pinned by a real sha256 digest')
    require(execution.get('runtime', 'docker') in ('docker', 'podman'), 'deployment.execution.runtime', 'unsupported runtime')
    require(execution.get('network', 'bridge') in ('bridge', 'none'), 'deployment.execution.network', 'unsupported network')
    require(type(execution.get('writable', True)) is bool, 'deployment.execution.writable', 'must be boolean')
    agents = deployment['agents']
    require(isinstance(agents, dict) and agents, 'deployment.agents', 'must be a nonempty object')
    providers = {}
    for name, agent in sorted(agents.items()):
        where = 'deployment.agents.' + str(name)
        require(isinstance(name, str) and NAME.fullmatch(name), where, 'invalid agent name')
        fields(agent, where, ('provider',), ('execution', 'sandbox', 'authentication'))
        providers[name] = text(agent['provider'], where + '.provider', 128)
        fields(agent.get('execution', {}), where + '.execution', (), ('mode',))
        require(agent.get('execution', {}).get('mode', 'local') in ('local', 'container'), where + '.execution.mode',
                'unsupported execution mode')
        require(agent.get('sandbox', 'workspace-write') in ('read-only', 'workspace-write'), where + '.sandbox',
                'unsupported sandbox')
        authentication = fields(agent.get('authentication', {}), where + '.authentication', (), ('mode',))
        require(authentication.get('mode', 'native') == 'native', where + '.authentication.mode',
                'only native provider authentication is supported')
    return {'digest': digest(deployment), 'image': image, 'providers': providers}


def check_configuration(configuration):
    if configuration is None:
        return {'revision': None, 'scopes': [], 'resources': [], 'digest': None}
    fields(configuration, 'configuration', ('schema_version', 'kind', 'suite', 'revision', 'scopes',
                                            'resources', 'admission'))
    require(type(configuration['schema_version']) is int and configuration['schema_version'] == 1,
            'configuration.schema_version', 'unsupported schema version')
    require(configuration['kind'] == 'configuration', 'configuration.kind', 'must be configuration')
    require(configuration['suite'] == SUITE, 'configuration.suite', 'must be ' + SUITE)
    revision = text(configuration['revision'], 'configuration.revision', 256)
    admission = fields(configuration['admission'], 'configuration.admission',
                       ('structural', 'semantic', 'request_id', 'context_digest', 'resource_digest',
                        'capability_digest', 'evidence_refs'))
    require(admission['structural'] in ('pending', 'accepted', 'rejected'), 'configuration.admission.structural',
            'invalid structural status')
    require(admission['semantic'] in (None, 'accepted', 'needs_clarification', 'rejected', 'blocked'),
            'configuration.admission.semantic', 'invalid semantic verdict')
    for key in ('request_id', 'context_digest', 'resource_digest', 'capability_digest'):
        value = admission[key]
        if value is not None:
            text(value, 'configuration.admission.' + key, 256)
            require(key == 'request_id' or SHA256.fullmatch(value), 'configuration.admission.' + key,
                    'must be lowercase SHA-256 or null')
    require(isinstance(admission['evidence_refs'], list), 'configuration.admission.evidence_refs', 'must be an array')
    for index, value in enumerate(admission['evidence_refs']):
        text(value, f'configuration.admission.evidence_refs[{index}]', 1024)
    require(isinstance(configuration['scopes'], list), 'configuration.scopes', 'must be an array')
    return {'revision': revision, 'scopes': configuration['scopes'], 'resources': configuration['resources'],
            'digest': digest(configuration)}


def matches(selector, request, path):
    for unsupported in ('include', 'exclude', 'conditions'):
        require(not isinstance(selector, dict) or unsupported not in selector, path,
                'path selectors and applicability conditions are not supported yet')
    fields(selector, path, ('kind', 'id'))
    kind = selector['kind']
    require(kind in PRECEDENCE[:-1], path + '.kind', 'saved scopes are personal, repository, upstream or pr')
    ident = text(selector['id'], path + '.id', 512)
    canonical_id = {'personal': lambda: IDENT.fullmatch(ident) and ident,
                    'repository': lambda: REPOSITORY.fullmatch(ident) and ident,
                    'upstream': lambda: REPOSITORY.fullmatch(ident) and ident,
                    'pr': lambda: pr_identity(ident, path + '.id')['url']}[kind]()
    require(canonical_id == ident, path + '.id',
            'must be a canonical identity (lowercase host/owner/name or canonical PR URL)')
    pr = request['pr']
    return kind, {'personal': True, 'repository': ident == (pr['repository'] if pr else request['repository']),
                  'upstream': ident == request['upstream'], 'pr': pr is not None and ident == pr['url']}[kind]


_CI_POLICY_CACHE = {}


def _ci_policy():
    """Load only the package-owned pure schema, in source or generated-host layout."""
    module = Path(__file__).resolve()
    if module.parent.name == 'cf_workflows' and module.parent.parent.name == 'host':
        root = module.parents[2]
    else:
        root = module.parent / 'workflows/dk-pr-fix'
    relative = 'workflows/helpers/prfix/ci_policy.py'
    source = root / relative
    if source not in _CI_POLICY_CACHE:
        try:
            raw = read_file(root, relative, 'options.ci')
            policy = types.ModuleType('cf_workflows._ci_policy_schema')
            policy.__file__ = str(source)
            exec(compile(raw, str(source), 'exec'), policy.__dict__)
            require(callable(getattr(policy, 'validate', None)), 'options.ci', 'invalid CI policy schema')
        except (OSError, ValueError, SyntaxError) as error:
            raise AdmissionError('options.ci', 'canonical CI policy schema is unavailable') from error
        _CI_POLICY_CACHE[source] = policy
    return _CI_POLICY_CACHE[source]


def check_option(name, value, path, resources):
    require(name in DEFAULTS, path, 'unsupported option')
    require(value is not None, path, 'null has no declared meaning for this option')
    if name in ('tasks', 'finalizers', 'reviewers', 'accounts', 'requirements', 'prohibitions'):
        require(isinstance(value, list), path, 'must be an array')
    if name == 'accounts':
        # Personal accounts are immutable numeric identities scoped to their host; logins can be renamed.
        seen = set()
        for index, item in enumerate(value):
            where = f'{path}[{index}]'
            fields(item, where, ('host', 'id'))
            require(isinstance(item['host'], str) and HOST.fullmatch(item['host']), where + '.host',
                    'must be a canonical lowercase host')
            require(type(item['id']) is int and item['id'] > 0, where + '.id',
                    'must be a positive immutable numeric account ID, not a login')
            require((item['host'], item['id']) not in seen, where, 'duplicate account')
            seen.add((item['host'], item['id']))
    elif name in ('requirements', 'prohibitions'):
        for index, item in enumerate(value):
            text(item, f'{path}[{index}]')
    elif name in ('adapters', 'ci', 'limits', 'settings'):
        require(isinstance(value, dict), path, 'must be an object')
    if name == 'limits':
        for key, item in value.items():
            require(key in LIMIT_BOUNDS, f'{path}.{key}', 'unsupported allowance')
            low, high = LIMIT_BOUNDS[key]
            require(type(item) is int and low <= item <= high, f'{path}.{key}', f'must be an integer in {low}..{high}')
    elif name == 'ci':
        fields(value, path, (), ('timeout_seconds', 'pending_extension_seconds', 'max_pending_extensions',
                                 *CI_WINDOWS, 'classifications', 'exceptions'))
        timeout = value.get('timeout_seconds', 1800)
        require(type(timeout) is int and 1 <= timeout <= 86400, path + '.timeout_seconds', 'must be 1..86400')
        # One pending-only extension of the retained window (cf-workflows:dk-ci, docs/ci-skills.md).
        extension = value.get('pending_extension_seconds', 1800)
        require(type(extension) is int and 0 <= extension <= 86400, path + '.pending_extension_seconds',
                'must be 0..86400')
        extensions = value.get('max_pending_extensions', 0)
        require(type(extensions) is int and extensions in (0, 1), path + '.max_pending_extensions', 'must be 0 or 1')
        # Poll delay, classification window and absent-check grace (docs/ci-skills.md).
        for key, (low, high) in CI_WINDOWS.items():
            if key in value:
                require(type(value[key]) is int and low <= value[key] <= high, path + '.' + key,
                        f'must be an integer in {low}..{high}')
        for key in ('classifications', 'exceptions'):
            if key in value:
                try:
                    _ci_policy().validate(**{key: value[key]})
                except (ValueError, OSError, SyntaxError) as error:
                    raise AdmissionError(path + '.' + key, str(error)) from error
    elif name == 'settings':
        # String settings could carry instructions; they need a typed declaration first.
        for key, item in value.items():
            require(type(item) in (bool, int), f'{path}.{key}', 'settings support boolean/integer values only')
    elif name == 'merge_method':
        require(value in ('merge', 'squash'), path, 'supports merge/squash only')
    elif name == 'turns':
        require(type(value) is int and 5 <= value <= 1000, path, 'must be an integer in 5..1000')
    elif name in ('tasks', 'finalizers', 'reviewers'):
        for index, group in enumerate(groups(value, path)):
            for call in group:
                if call.get('stage') == 'reviews' and 'reviewers' in call:
                    groups(call['reviewers'], f'{path}[{index}].reviewers')
    elif name == 'adapters':
        for key, adapter in value.items():
            checked = check_adapter(key, adapter, f'{path}.{key}')
            for index, ref in enumerate(checked['resources']):
                resource_ref(ref, resources, f'{path}.{key}.resources[{index}]')
    return value


def check_scope_body(scope, path, resources, invocation=False):
    keys = ('options', 'permissions', 'prompts', 'skills', 'preferences')
    if invocation:
        fields(scope, path, (), keys)
    else:
        # `entries` holds saved options of individual entries (cf_workflows.configuration.entry_options).
        fields(scope, path, ('id', 'selector', *keys), ('entries',))
        saved = scope.get('entries', {})
        require(isinstance(saved, dict), path + '.entries', 'must be an object')
        from . import entries  # Entries build on admission; their option schemas are checked here at call time.
        for name, value in saved.items():
            require(name in entries.SAVED_OPTIONS, f'{path}.entries.{name}', 'no saved options for this entry')
            try:
                entries.check_options(name, value)
            except AdmissionError as error:
                raise AdmissionError(f'{path}.entries.{name}' + error.path[len('options'):], error.message) from None
    options = scope.get('options', {})
    require(isinstance(options, dict), path + '.options', 'must be an object')
    for key in ('before_cycle', 'after_cycle'):
        require(key not in options, f'{path}.options.{key}', 'cycle hooks are unsupported; place tasks explicitly')
    for key, value in options.items():
        check_option(key, value, f'{path}.options.{key}', resources)
    permissions = scope.get('permissions', {})
    require(isinstance(permissions, dict), path + '.permissions', 'must be an object')
    for key, value in permissions.items():
        require(key in ACTIONS, f'{path}.permissions.{key}', 'unknown remote-write action')
        require(type(value) is bool, f'{path}.permissions.{key}', 'must be boolean')
    for key in ('prompts', 'skills', 'preferences'):
        require(isinstance(scope.get(key, []), list), f'{path}.{key}', 'must be an array')
    return scope


def effective(scopes, request, invocation, resources, defaults=None):
    """Apply matching scopes in precedence order with per-value provenance.

    Every scope is validated in full, whether or not it matches or wins a value.
    Records of non-matching scopes are returned separately for structural checks.
    """
    applicable, inactive = [], []
    locations = {'default': 'default'}
    seen = set()
    for index, scope in enumerate(scopes):
        where = f'configuration.scopes[{index}]'
        check_scope_body(scope, where, resources)
        require(isinstance(scope['id'], str) and IDENT.fullmatch(scope['id']), where + '.id', 'invalid identifier')
        require(scope['id'] not in seen, where + '.id', 'duplicate scope id')
        seen.add(scope['id'])
        kind, applies = matches(scope['selector'], request, where + '.selector')
        if applies:
            applicable.append((PRECEDENCE.index(kind), index, kind, scope['id'], where, scope))
        else:
            inactive.append((f'{kind}:{scope["id"]}', where, scope))
    if invocation is not None:
        check_scope_body(invocation, 'invocation', resources, invocation=True)
        applicable.append((PRECEDENCE.index('invocation'), len(scopes), 'invocation', 'invocation', 'invocation',
                           invocation))
    applicable.sort(key=lambda item: item[:2])
    options = {key: {'value': value, 'source': 'default'} for key, value in {**DEFAULTS, **(defaults or {})}.items()}
    permissions = {action: {'value': False, 'source': 'default'} for action in ACTIONS}
    accumulated = {key: [] for key in ACCUMULATED}
    records = {'prompts': [], 'skills': [], 'preferences': []}
    level = {}
    for rank, _, kind, scope_id, where, scope in applicable:
        source = f'{kind}:{scope_id}'
        locations[source] = where
        for key, value in scope.get('options', {}).items():
            if key in ACCUMULATED:
                accumulated[key].extend({'text': item, 'source': source, 'path': f'{where}.options.{key}[{index}]'}
                                        for index, item in enumerate(value))
                continue
            previous = level.get(('option', key))
            require(not previous or previous[0] != rank or previous[1] == value, f'{where}.options.{key}',
                    'contradicts ' + str(previous and previous[2]) + ' at the same precedence; resolve before admission')
            level[('option', key)] = (rank, value, source)
            options[key] = {'value': value, 'source': source}
        for key, value in scope.get('permissions', {}).items():
            previous = level.get(('permission', key))
            require(not previous or previous[0] != rank or previous[1] == value, f'{where}.permissions.{key}',
                    'contradicts ' + str(previous and previous[2]) + ' at the same precedence; resolve before admission')
            level[('permission', key)] = (rank, value, source)
            permissions[key] = {'value': value, 'source': source}
        for key in records:
            records[key].extend((f'{where}.{key}[{index}]', source, item)
                                for index, item in enumerate(scope.get(key, [])))
    for key in ACCUMULATED:
        options[key] = {'value': accumulated[key], 'source': 'accumulated'}
    return (options, permissions, records, [f'{kind}:{scope_id}' for _, _, kind, scope_id, _, _ in applicable],
            inactive, locations)


# -- Selections -------------------------------------------------------------------------------

def native_agent(raw, path):
    """Closed requested controls for assessment only; no native execution authority."""
    fields(raw, path, (), ('model', 'reasoning_effort'))
    if 'model' in raw:
        model = text(raw['model'], path + '.model', 512)
        require(model == model.strip() and not any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in model)
                and '${' not in model and '{{' not in model, path + '.model',
                'must be a nonempty literal model without controls or expressions')
    if 'reasoning_effort' in raw:
        require(raw['reasoning_effort'] in ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'),
                path + '.reasoning_effort', 'unknown original effort literal; runtime support is not implied')
    return dict(raw)


def selection(raw, path):
    call = {'task': raw} if isinstance(raw, str) else raw
    require(isinstance(call, dict), path, 'must be a task name or selection object')
    require(len(set(call) & {'task', 'stage'}) == 1, path, 'select exactly one task or stage')
    if 'stage' in call:
        require(call['stage'] in STAGES, path + '.stage', 'unsupported managed stage')
        allowed = {'stage', 'reviewers'} if call['stage'] == 'reviews' else {'stage'}
        require(not set(call) - allowed, path, 'unsupported managed stage controls')
        return call
    name = call['task']
    require(isinstance(name, str), path + '.task', 'must be a string')
    require(':' not in name, path + '.task', 'qualified/legacy selectors do not invoke installed skills; use an adapter name')
    require(NAME.fullmatch(name), path + '.task', 'invalid adapter name')
    require(not set(call) - {'task', 'required', 'instructions', 'skill', 'agent'}, path,
            'tasks support task/required/instructions/skill/agent only')
    require(type(call.get('required', True)) is bool, path + '.required', 'must be boolean')
    if 'instructions' in call:
        text(call['instructions'], path + '.instructions')
    if 'agent' in call:
        native_agent(call['agent'], path + '.agent')
    if 'skill' in call:
        require(isinstance(call['skill'], str) and IDENT.fullmatch(call['skill']), path + '.skill',
                'must reference a supplied skill id')
    return call


def groups(raw, path):
    require(isinstance(raw, list), path, 'selected plan must be an array')
    result = []
    for index, entry in enumerate(raw):
        where = f'{path}[{index}]'
        group = entry if isinstance(entry, list) else [entry]
        require(group and not any(isinstance(item, list) for item in group), where, 'invalid parallel group')
        result.append([selection(item, f'{where}[{n}]' if isinstance(entry, list) else where)
                       for n, item in enumerate(group)])
    return result


def check_adapter(name, adapter, path):
    require(NAME.fullmatch(name), path, 'invalid adapter name')
    fields(adapter, path, ('assignment',), ('kind', 'writes', 'definition', 'checklist', 'resources',
                                             'history', 'head_sensitive', 'cacheable'))
    text(adapter['assignment'], path + '.assignment')
    kind = adapter.get('kind', 'task')
    require(kind in KINDS, path + '.kind', 'unsupported adapter kind')
    role = adapter.get('definition', 'reviewer' if kind == 'review' else 'leaf')
    require(role != VALIDATOR_ROLE, path + '.definition', 'the configuration validator role is reserved for admission')
    require(role in ADMITTED_ROLES, path + '.definition', 'references a role outside the admitted catalog')
    for key in ('writes', 'history', 'head_sensitive', 'cacheable'):
        require(type(adapter.get(key, False)) is bool, f'{path}.{key}', 'must be boolean')
    require(not (adapter.get('writes') and kind == 'review'), path + '.writes', 'reviewers cannot write')
    require(not (adapter.get('writes') and kind == 'reply'), path + '.writes', 'the response stage cannot write')
    checklist = adapter.get('checklist', CHECKLIST)
    require(isinstance(checklist, list) and 0 < len(checklist) <= 32, path + '.checklist', 'invalid checklist')
    for index, item in enumerate(checklist):
        fields(item, f'{path}.checklist[{index}]', ('id', 'text'))
        text(item['text'], f'{path}.checklist[{index}].text')
    require(len({item['id'] for item in checklist}) == len(checklist), path + '.checklist', 'duplicate checklist id')
    require(isinstance(adapter.get('resources', []), list), path + '.resources', 'must be an array')
    return {'kind': kind, 'writes': adapter.get('writes', False), 'definition': role,
            'assignment': adapter['assignment'], 'checklist': checklist, 'resources': adapter.get('resources', []),
            'history': adapter.get('history', kind == 'cleanup'), 'head_sensitive': adapter.get('head_sensitive', False),
            'cacheable': adapter.get('cacheable', True)}


def build_plan(options, adapters, roles, skills, resources, locations):
    tasks, stages = [], []
    responder = None

    def at(raw, index, n):
        """Exact selection path inside a raw plan: [index] or [index][n] for a parallel group."""
        return f'[{index}][{n}]' if isinstance(raw[index], list) else f'[{index}]'

    def task(call, path, phase, fallback=None):
        name = call['task']
        require(name in adapters, path + '.task', 'unavailable selected adapter: ' + name)
        adapter = adapters[name]
        require(fallback is None or adapter['kind'] == fallback, path, 'reviewer selection must use read-only review adapters')
        require(fallback == 'reply' or adapter['kind'] != 'reply', path + '.task',
                'reply adapters run only inside the response stage; select {"stage": "responses"}')
        for index, ref in enumerate(adapter['resources']):
            resource_ref(ref, resources, f'options.adapters.{name}.resources[{index}]')
        skill = call.get('skill')
        require(skill is None or skill in skills, path + '.skill', 'references an undeclared supplied skill')
        entry = {'id': f'task_{len(tasks) + 1}', 'adapter': name, 'phase': phase, 'kind': adapter['kind'],
                 'writes': adapter['writes'], 'definition': adapter['definition'],
                 'definition_sha256': roles[adapter['definition']]['sha256'],
                 'assignment_sha256': hashlib.sha256(adapter['assignment'].encode()).hexdigest(),
                 'instructions': call.get('instructions'), 'required': call.get('required', True),
                 'skill': skill, 'resources': adapter['resources'], 'path': path}
        if 'agent' in call:
            require(adapter['kind'] == 'review' and not adapter['writes'], path + '.agent',
                    'per-occurrence agent controls apply only to read-only review adapters')
            entry['agent'] = native_agent(call['agent'], path + '.agent')
        tasks.append(entry)
        require(len(tasks) <= MAX_TASKS, path, 'plan exceeds bounded task count')
        return entry

    for phase in ('tasks', 'finalizers'):
        raw = options[phase]['value']
        base = f"{locations[options[phase]['source']]}.options.{phase}"
        for index, group in enumerate(groups(raw, 'options.' + phase)):
            where = f'options.{phase}[{index}]'
            if len(group) > 1:
                require(not any('stage' in call for call in group), where, 'managed stages cannot run in a parallel group')
            stage = group[0].get('stage')
            if stage in ('publication', 'ci'):
                stages.append({'kind': stage, 'phase': phase})
            elif stage == 'responses':
                # Every response stage shares one responder occurrence, so a later stage
                # reuses its current result and only new or changed feedback reruns it.
                if responder is None:
                    responder = task({'task': RESPONDER}, f'{where}.stage', phase, 'reply')
                stages.append({'kind': 'responses', 'phase': phase, 'task': responder['id']})
            elif stage == 'reviews':
                if 'reviewers' in group[0]:
                    reviewers, prefix = group[0]['reviewers'], base + at(raw, index, 0) + '.reviewers'
                else:
                    reviewers = options['reviewers']['value']
                    prefix = f"{locations[options['reviewers']['source']]}.options.reviewers"
                require(reviewers, where, 'selected reviewer stage requires explicit reviewers')
                review_groups = [[task(call, prefix + at(reviewers, number, n), phase, 'review')['id']
                                  for n, call in enumerate(reviewer_group)]
                                 for number, reviewer_group in enumerate(groups(reviewers, where + '.reviewers'))]
                stages.append({'kind': 'reviews', 'phase': phase, 'groups': review_groups})
            else:
                entries = [task(call, base + at(raw, index, n), phase) for n, call in enumerate(group)]
                require(len(entries) == 1 or not any(entry['writes'] for entry in entries), where,
                        'parallel writing tasks share a Git index and are unsupported')
                stages.append({'kind': 'tasks', 'phase': phase, 'groups': [[entry['id'] for entry in entries]]})
    for number, stage in enumerate(stages, 1):
        stage['id'] = f'stage_{number}'
    return tasks, stages


# -- Admission --------------------------------------------------------------------------------

def selector(raw, path):
    """One preference path selector: an exact file, a recursive directory or a root-anchored glob."""
    fields(raw, path, ('type', 'path'))
    require(raw['type'] in SELECTOR_TYPES, path + '.type', 'must be file, directory or glob')
    value = raw['path']
    if raw['type'] == 'directory' and value == '.':
        return {'type': 'directory', 'path': '.'}
    value = relative(value, path + '.path')
    require('\\' not in value, path + '.path', 'backslashes are not path separators')
    if raw['type'] == 'glob':
        require(all(part == '**' or '**' not in part for part in value.split('/')), path + '.path',
                '** must be a whole path component')
    else:
        require(not any(char in value for char in '*?['), path + '.path', 'use a glob selector for patterns')
    return {'type': raw['type'], 'path': value}


def preference_scope(record, where):
    """Explicit modes, selectors and condition of a preference, or None when it declares none.

    A record without these fields keeps its original meaning: every task and path. Omitted modes
    are never defaulted here; the dk-preferences entry writes them explicitly on new records.
    """
    if not {'applies_to', 'include', 'exclude', 'condition'} & set(record):
        return None
    require('applies_to' in record and 'include' in record, where,
            'a scoped preference declares applies_to and include explicitly')
    modes = record['applies_to']
    require(isinstance(modes, list) and modes and all(mode in PREFERENCE_MODES for mode in modes)
            and len(set(modes)) == len(modes), where + '.applies_to', 'must be distinct implementation/review modes')
    scope = {'applies_to': [mode for mode in PREFERENCE_MODES if mode in modes]}
    for key in ('include', 'exclude'):
        raw = record.get(key, [])
        require(isinstance(raw, list) and len(raw) <= 64, f'{where}.{key}', 'must be a bounded array')
        scope[key] = [selector(item, f'{where}.{key}[{index}]') for index, item in enumerate(raw)]
    condition = record.get('condition')
    scope['condition'] = None if condition is None else text(condition, where + '.condition')
    require(scope['include'] or scope['condition'] is not None, where + '.condition',
            'a prompt-only preference (empty include) requires a condition')
    return scope


def task_modes(tasks):
    """Preference modes the selected plan exercises: writers implement, review adapters review."""
    return ({'implementation'} if any(task['writes'] for task in tasks) else set()) | (
        {'review'} if any(task['kind'] == 'review' for task in tasks) else set())


def resolve_prompts(records, adapters, resources, contents, selected, path_kind, modes=frozenset(PREFERENCE_MODES)):
    result = []
    seen = {}
    for where, source, record in records:
        scope = None
        if path_kind == 'preferences':
            fields(record, where, ('id', 'text'), ('resources', 'applies_to', 'include', 'exclude', 'condition'))
            scope = preference_scope(record, where)
            slot, target = 'preference', None
        else:
            fields(record, where, ('id', 'slot'), ('text', 'resource', 'target', 'resources'))
            require(record['slot'] in PROMPT_SLOTS, where + '.slot', 'unsupported prompt slot')
            require(('text' in record) != ('resource' in record), where, 'requires exactly one of text or resource')
            slot, target = record['slot'], record.get('target')
            if target is not None:
                require(target != VALIDATOR_ROLE, where + '.target', 'prompts cannot target the configuration validator')
                require(target in adapters, where + '.target', 'targets an unknown adapter')
        require(isinstance(record['id'], str) and IDENT.fullmatch(record['id']), where + '.id', 'invalid identifier')
        refs = record.get('resources', [])
        require(isinstance(refs, list), where + '.resources', 'must be an array')
        refs = [resource_ref(ref, resources, f'{where}.resources[{n}]') for n, ref in enumerate(refs)]
        if 'resource' in record:
            key = resource_ref(record['resource'], resources, where + '.resource')
            item = resources[key]
            content = contents[key]  # The exact bytes whose digest admission verified.
            require(len(content) <= MAX_TEXT, where + '.resource', 'prompt resource exceeds byte bound')
            try:
                body = content.decode('utf-8')
            except UnicodeDecodeError:
                raise AdmissionError(where + '.resource', 'prompt resource is not UTF-8') from None
            refs.extend(item['root'] + ':' + link for link in links(content, item['path'], where + '.resource'))
            refs.append(key)
        else:
            body = text(record['text'], where + '.text')
            require(not link_targets(body), where + '.text', 'inline prompt text cannot link local files; declare a resource instead')
        for ref in refs:
            resource_ref(ref, resources, where + '.resources')
        entry = {'id': record['id'], 'slot': slot, 'target': target, 'source': source, 'path': where,
                 'text': body, 'sha256': hashlib.sha256(body.encode('utf-8')).hexdigest(),
                 'resource': record.get('resource'),
                 'resources': sorted(set(refs)), 'scope': scope,
                 # A scoped preference applies only when the plan exercises one of its modes.
                 'applicable': (target is None or target in selected) and (
                     scope is None or bool(set(scope['applies_to']) & modes))}
        previous = seen.get(record['id'])
        require(previous is None, where + '.id', f'duplicate {path_kind} id also declared at {previous}')
        seen[record['id']] = where
        result.append(entry)
    return result


def admit(*, request, configuration, invocation, deployment, roles, roots, transport, defaults=None):
    """Resolve and structurally admit one proposed run; returns an admission result.

    roots maps resource root names to directories; 'repository' is the target
    checkout used for guidance. transport must provide capabilities(); no other
    transport operation is ever called here. defaults replaces bundled suite
    defaults for an entry point's preset (for example incoming review's plan);
    every configured scope still applies above it.
    """
    try:
        require(defaults is None or isinstance(defaults, dict) and not set(defaults) - set(DEFAULTS)
                and not set(defaults) & set(ACCUMULATED), 'defaults', 'unsupported preset defaults')
        return _admit(request, configuration, invocation, deployment, roles, roots, transport, defaults)
    except EngineUnavailable as error:
        # Local structural checks passed; the run is blocked, not structurally rejected.
        return {'preflight': 'blocked', 'structural': 'accepted', 'semantic': None,
                'error': {'path': 'capabilities', 'message': str(error)}}
    except AdmissionError as error:
        failure = {'path': error.path, 'message': error.message}
    except (TypeError, KeyError, AttributeError, ValueError, OSError, RecursionError) as error:
        # Wrong JSON types, invalid text/numbers and unreadable inputs fail closed as structural rejections.
        failure = {'path': '$', 'message': 'malformed input: ' + type(error).__name__}
    return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None, 'error': failure}


def preparation_digest(record):
    """Digest a detached profile wire projection, retaining the internal sets."""
    profiles = record['profiles']
    require(isinstance(profiles, dict) and all(isinstance(name, str) and isinstance(required, set) and
            all(isinstance(profile, str) for profile in required) for name, required in profiles.items()),
            'prepared.profiles', 'expected internal runtime profile sets')
    return digest({**record, 'profiles': {name: sorted(required) for name, required in profiles.items()}})


def prepare(*, request, configuration, invocation, deployment, roles, roots, defaults=None, read_asset=None):
    """Resolve all local inputs without querying an engine or accepting a run.

    The private prepared record must pass a separately typed engine binding before
    _finish can create an accepted snapshot. A captured reader owns bootstrap
    reads completely, including failure; no filesystem fallback is performed.
    """
    try:
        require(defaults is None or isinstance(defaults, dict) and not set(defaults) - set(DEFAULTS)
                and not set(defaults) & set(ACCUMULATED), 'defaults', 'unsupported preset defaults')
        record = _prepare(request, configuration, invocation, deployment, roles, roots, defaults,
                          read_asset=read_asset)
        return {'preflight': 'prepared', 'structural': 'pending', 'semantic': None,
                'prepared': record, 'prepared_digest': preparation_digest(record)}
    except AdmissionError as error:
        failure = {'path': error.path, 'message': error.message}
    except (TypeError, KeyError, AttributeError, ValueError, OSError, RecursionError) as error:
        failure = {'path': '$', 'message': 'malformed input: ' + type(error).__name__}
    return {'preflight': 'rejected', 'structural': 'rejected', 'semantic': None, 'error': failure}


def _prepare_checks(request, configuration, invocation, deployment, roles, roots, defaults):
    checks = _prepare_data_checks(request, configuration, invocation, deployment, roles, roots, defaults)
    try:
        demand = next(checks)
        while True:
            if demand[0] == 'profiles':
                _, agents, selected = demand
                result = {name: skill_profiles(agent, selected, f'deployment.agents.{name}')
                          for name, agent in sorted(agents.items())}
            else:
                result = yield demand
            demand = checks.send(result)
    except StopIteration as result:
        return result.value


def _prepare_current_selected_checks(request, configuration, invocation, deployment, roles, roots, defaults):
    checks = _prepare_data_checks(request, configuration, invocation, deployment, roles, roots, defaults)
    try:
        demand = next(checks)
        while True:
            if demand[0] == 'profiles':
                _, agents, selected = demand
                result = {name: _current_selected_skill_profiles(agent, selected, f'deployment.agents.{name}')
                          for name, agent in sorted(agents.items())}
            else:
                result = yield demand
            demand = checks.send(result)
    except StopIteration as result:
        return result.value


def _prepare_data_checks(request, configuration, invocation, deployment, roles, roots, defaults):
    original = resolve_request(request)
    config = check_configuration(configuration)
    runtime = resolve_deployment(deployment)
    catalog = yield ('roles', roles, 'roles')
    resources, contents = yield ('resources', config['resources'], 'configuration.resources')
    options, permissions, records, scopes, inactive, locations = effective(config['scopes'], original, invocation,
                                                                          resources, defaults)

    adapters = {name: check_adapter(name, value, 'baseline.' + name) for name, value in {**BASELINE_ADAPTERS, **ENTRY_ADAPTERS}.items()}
    custom_adapters = []
    for name, value in options['adapters']['value'].items():
        checked = check_adapter(name, value, 'options.adapters.' + str(name))
        if adapters.get(name) != checked:
            custom_adapters.append(name)
        adapters[name] = checked

    limits = {**DEFAULTS['limits'], **options['limits']['value']}
    skills = {}
    for where, source, record in records['skills']:
        skill = yield ('skill', record, where, source, True)
        require(skill['id'] not in skills, where + '.id', 'duplicate supplied skill id')
        skills[skill['id']] = {**skill, 'source': source, 'path_ref': where}
    tasks, stages = build_plan(options, adapters, catalog, skills, resources, locations)
    selected = {entry['adapter'] for entry in tasks}
    prompts = resolve_prompts(records['prompts'], adapters, resources, contents, selected, 'prompts')
    preferences = resolve_prompts(records['preferences'], adapters, resources, contents, selected, 'preferences',
                                  task_modes(tasks))
    # Non-matching scopes do not apply, but their records must still be structurally valid.
    for source, where, scope in inactive:
        names = set(adapters) | set(scope['options'].get('adapters', {}))
        for kind in ('prompts', 'preferences'):
            resolve_prompts([(f'{where}.{kind}[{index}]', source, record) for index, record in enumerate(scope[kind])],
                            names, resources, contents, set(), kind)
        for index, record in enumerate(scope['skills']):
            yield ('skill', record, f'{where}.skills[{index}]', source, False)
    guidance = yield ('guidance',)

    prohibited = {item['text'] for item in options['prohibitions']['value'] if item['text'] in ACTIONS}
    for action in original['authorizations']:
        require(action not in prohibited, 'request.authorizations.' + action,
                'authorization contradicts a configured prohibition; resolve before admission')
    effective_permissions = {
        action: {'enabled': permissions[action]['value'], 'source': permissions[action]['source'],
                 'prohibited': action in prohibited, 'authorized': action in original['authorizations'],
                 'effective': (permissions[action]['value'] and action in original['authorizations']
                               and action not in prohibited)}
        for action in ACTIONS}

    free_text = [item for item in options['requirements']['value'] + options['prohibitions']['value']
                 if item['text'] not in ACTIONS]
    custom = {
        'prompts': [entry['id'] for entry in prompts + preferences if entry['applicable']],
        'policy_text': sorted({item['source'] for item in free_text}),
        'instructions': [entry['id'] for entry in tasks if entry['instructions'] is not None],
        'adapters': sorted(name for name in custom_adapters if name in selected),
        'skills': sorted({entry['skill'] for entry in tasks if entry['skill'] is not None}),
    }
    controlled = [entry for entry in tasks if 'agent' in entry]
    if controlled:
        custom['native_controls'] = [entry['id'] for entry in controlled]
    required = set(BASE_CAPABILITIES)
    if effective_permissions['merge']['effective']:
        required.add(MERGE_CAPABILITY)
    # Any deployed runtime may run a selected occurrence, so each must admit every selected skill.
    profiles = (yield ('profiles', deployment['agents'], [skills[key] for key in custom['skills']])) if custom['skills'] else {}
    semantic_required = any(custom.values())
    engine_required = {INPUT_CAPABILITY} if semantic_required else set()
    # The bundled validator check is local and structural, so it also precedes the engine query.
    validator = (yield ('bootstrap',)) if semantic_required else None

    return {
        'original': original,
        'config': config,
        'runtime': runtime,
        'catalog': catalog,
        'resources': resources,
        'options': options,
        'effective_permissions': effective_permissions,
        'tasks': tasks,
        'stages': stages,
        'prompts': prompts,
        'preferences': preferences,
        'custom_adapters': custom_adapters,
        'adapters': adapters,
        'limits': limits,
        'custom': custom,
        'profiles': profiles,
        'validator': validator,
        'invocation': invocation,
        'locations': locations,
        'guidance': guidance,
        'skills': skills,
        'semantic_required': semantic_required,
        'scopes': scopes,
        'required': sorted(required), 'engine_required': sorted(engine_required),
    }


def _bootstrap_with_fact(read_asset):
    asset = 'bootstrap/configuration-validator.toml'
    if read_asset is None:
        read = _read_fact(BOOTSTRAP_DEFINITION.parent, BOOTSTRAP_DEFINITION.name, 'bootstrap')
        read = {**read, 'path': asset}
    else:
        content = definition_bytes(None, asset, 'bootstrap', read_asset=read_asset)
        read = {'path': asset, 'source_mode': None, 'bytes': content}
    fact = {'asset': asset, 'source': 'file' if read_asset is None else 'asset', 'read': read}
    return _bootstrap_record(_bootstrap_content(read['bytes'])), fact


def _checked_bootstrap(fact):
    asset = 'bootstrap/configuration-validator.toml'
    fields(fact, 'bootstrap', ('asset', 'source', 'read'))
    require(fact['asset'] == asset and fact['source'] in ('file', 'asset'), 'bootstrap', 'bootstrap fact differs')
    read = fact['read']
    fields(read, 'bootstrap', ('path', 'source_mode', 'bytes'))
    # None records absence of a filesystem mode ONLY for the declared asset port.
    if fact['source'] == 'asset':
        require(read['source_mode'] is None and read['path'] == asset and
                type(read['bytes']) is bytes and len(read['bytes']) <= MAX_FILE,
                'bootstrap', 'invalid bootstrap asset fact')
        content = read['bytes']
    else:
        content = _read_value(read, asset, 'bootstrap')
    return _bootstrap_record(_bootstrap_content(content))


def _prepare_with_facts(request, configuration, invocation, deployment, roles, roots, defaults=None, *, read_asset=None):
    require(isinstance(roots, dict) and 'repository' in roots, 'roots', 'repository root required')
    for name, path in roots.items():
        require(isinstance(name, str) and Path(path).is_dir(), 'roots.' + str(name), 'must be an existing directory')
        require(name and ':' not in name and name != 'skill', 'roots.' + name,
                "root names are nonempty, without ':' and not the reserved name skill")
    roots = {name: Path(path).resolve() for name, path in roots.items()}
    facts = {'roots': [{'name': name, 'path': str(path), 'kind': 'directory'} for name,path in roots.items()],
             'roles': None, 'resources': None, 'skills': [], 'guidance': None, 'bootstrap': None}
    checks = _prepare_checks(request, configuration, invocation, deployment, roles, roots, defaults)
    return _capture_preparation(checks, roots, facts, read_asset)


def _prepare_current_selected_with_facts(request, configuration, invocation, deployment, roles, roots, defaults=None, *, read_asset=None):
    require(isinstance(roots, dict) and 'repository' in roots, 'roots', 'repository root required')
    for name, path in roots.items():
        require(isinstance(name, str) and Path(path).is_dir(), 'roots.' + str(name), 'must be an existing directory')
        require(name and ':' not in name and name != 'skill', 'roots.' + name,
                "root names are nonempty, without ':' and not the reserved name skill")
    roots = {name: Path(path).resolve() for name, path in roots.items()}
    facts = {'roots': [{'name': name, 'path': str(path), 'kind': 'directory'} for name,path in roots.items()],
             'roles': None, 'resources': None, 'skills': [], 'guidance': None, 'bootstrap': None}
    checks = _prepare_current_selected_checks(request, configuration, invocation, deployment, roles, roots, defaults)
    return _capture_preparation(checks, roots, facts, read_asset)


def _capture_preparation(checks, roots, facts, read_asset):
    try:
        demand = next(checks)
        while True:
            kind = demand[0]
            if kind == 'roles':
                result, facts['roles'] = _roles_with_facts(demand[1], roots, demand[2])
            elif kind == 'resources':
                result, facts['resources'] = _resources_with_facts(demand[1], roots, demand[2])
            elif kind == 'skill':
                _, record, path, source, active = demand
                result, fact = _skill_with_facts(record, roots, path)
                facts['skills'].append({'path_ref': path, 'source': source, 'active': active,
                                        'raw_digest': digest(record), **fact})
            elif kind == 'guidance':
                starts = [{'path': name, 'present': os.path.lexists(roots['repository'] / name)} for name in GUIDANCE]
                aliases = {}
                files, closure = _follow_with_facts(roots['repository'],
                    [item['path'] for item in starts if item['present']], 'guidance', aliases=aliases)
                result = {'files': files, 'symlinks': dict(sorted(aliases.items()))}
                facts['guidance'] = {'starts': starts, 'closure': closure}
            else:
                assert kind == 'bootstrap'
                result, facts['bootstrap'] = _bootstrap_with_fact(read_asset)
            demand = checks.send(result)
    except StopIteration as result:
        return {'prepared': result.value, 'facts': facts}


def _root_names(root_facts):
    require(isinstance(root_facts, list), 'roots', 'root facts must be an array')
    roots = {}
    for fact in root_facts:
        fields(fact, 'roots', ('name', 'path', 'kind'))
        name, path = fact['name'], fact['path']
        require(isinstance(name, str) and name and ':' not in name and name != 'skill' and
                name not in roots and fact['kind'] == 'directory', 'roots', 'invalid root fact')
        require(isinstance(path, str) and path.startswith('/') and str(Path(path)) == path and
                '..' not in Path(path).parts and '\0' not in path, 'roots', 'invalid original root path')
        roots[name] = path
    require('repository' in roots, 'roots', 'repository root required')
    return roots


def _prepare_from_facts(request, configuration, invocation, deployment, roles, root_facts, defaults=None, *, facts):
    fields(facts, 'preparation.facts', ('roots', 'roles', 'resources', 'skills', 'guidance', 'bootstrap'))
    require(facts['roots'] == root_facts and isinstance(facts['skills'], list),
            'preparation.facts', 'preparation root or skill facts differ')
    roots = _root_names(root_facts)
    checks = _prepare_checks(request, configuration, invocation, deployment, roles, roots, defaults)
    return _replay_preparation(checks, roots, facts)


def _prepare_current_selected_from_facts(request, configuration, invocation, deployment, roles, root_facts, defaults=None, *, facts):
    fields(facts, 'preparation.facts', ('roots', 'roles', 'resources', 'skills', 'guidance', 'bootstrap'))
    require(facts['roots'] == root_facts and isinstance(facts['skills'], list),
            'preparation.facts', 'preparation root or skill facts differ')
    roots = _root_names(root_facts)
    checks = _prepare_current_selected_checks(request, configuration, invocation, deployment, roles, roots, defaults)
    return _replay_preparation(checks, roots, facts)


def _replay_preparation(checks, roots, facts):
    position, bootstrap = 0, False
    try:
        demand = next(checks)
        while True:
            kind = demand[0]
            if kind == 'roles':
                result = _checked_roles(demand[1], roots, facts['roles'], demand[2])
            elif kind == 'resources':
                result = _checked_resources(demand[1], roots, facts['resources'], demand[2])
            elif kind == 'skill':
                _, record, path, source, active = demand
                require(position < len(facts['skills']), path, 'missing preparation skill fact')
                fact = facts['skills'][position]; position += 1
                fields(fact, path, ('path_ref', 'source', 'active', 'raw_digest', 'root', 'base',
                                    'base_chain', 'base_is_directory', 'walk', 'skipped_directories', 'closure', 'reads'))
                require(fact['path_ref'] == path and fact['source'] == source and type(fact['active']) is bool and
                        fact['active'] == active and fact['raw_digest'] == digest(record), path, 'skill fact differs')
                result = _checked_skill(record, roots, {key: value for key,value in fact.items()
                    if key not in ('path_ref','source','active','raw_digest')}, path)
            elif kind == 'guidance':
                fact = facts['guidance']; fields(fact, 'guidance', ('starts', 'closure'))
                require(isinstance(fact['starts'], list) and len(fact['starts']) == len(GUIDANCE),
                        'guidance', 'guidance start facts differ')
                for name, item in zip(GUIDANCE, fact['starts']):
                    fields(item, 'guidance', ('path', 'present'))
                    require(item['path'] == name and type(item['present']) is bool, 'guidance', 'guidance start fact differs')
                aliases = {}
                files = _checked_follow([item['path'] for item in fact['starts'] if item['present']],
                                        'guidance', fact['closure'], aliases=aliases)
                result = {'files': files, 'symlinks': dict(sorted(aliases.items()))}
            else:
                assert kind == 'bootstrap'
                bootstrap = True
                result = _checked_bootstrap(facts['bootstrap'])
            demand = checks.send(result)
    except StopIteration as result:
        require(position == len(facts['skills']) and (bootstrap or facts['bootstrap'] is None),
                'preparation.facts', 'extra preparation fact')
        return result.value


def _prepare(request, configuration, invocation, deployment, roles, roots, defaults=None, *, read_asset=None):
    return _prepare_with_facts(request, configuration, invocation, deployment, roles, roots,
                               defaults, read_asset=read_asset)['prepared']


def _admit(request, configuration, invocation, deployment, roles, roots, transport, defaults=None):
    prepared = _prepare(request, configuration, invocation, deployment, roles, roots, defaults)
    required, profiles = set(prepared['required']), prepared['profiles']
    engine_required, runtime = set(prepared['engine_required']), prepared['runtime']
    # Legacy provider capabilities stay separate from installed scoped evidence.
    try:
        capabilities = transport.capabilities()
    except Exception as error:  # Any transport failure; never mistaken for malformed configuration.
        raise EngineUnavailable('engine capability query failed: ' + type(error).__name__) from error
    fields(capabilities, 'capabilities', ('engine', 'providers'))
    fields(capabilities['engine'], 'capabilities.engine', ('version',), ('capabilities',))
    engine_offered = capabilities['engine'].get('capabilities', [])
    require(isinstance(engine_offered, list) and all(isinstance(item, str) for item in engine_offered),
            'capabilities.engine.capabilities', 'must be an array of strings')
    missing = sorted(engine_required - set(engine_offered))
    require(not missing, 'capabilities.engine', 'unsupported engine capability: ' + ', '.join(missing))
    require(isinstance(capabilities['providers'], dict), 'capabilities.providers', 'must be an object')
    bindings = {}
    for agent, provider in runtime['providers'].items():
        offered = capabilities['providers'].get(provider)
        require(isinstance(offered, list) and all(isinstance(item, str) for item in offered),
                f'deployment.agents.{agent}.provider', 'provider is not available from the engine')
        missing = sorted((required | profiles.get(agent, set())) - set(offered))
        require(not missing, f'deployment.agents.{agent}.provider', 'unsupported capability: ' + ', '.join(missing))
        bindings[agent] = {'provider': provider, 'capabilities': sorted(set(offered))}
    engine = text(capabilities['engine']['version'], 'capabilities.engine.version', 128)
    capability_record = {'engine': engine, 'engine_required': sorted(engine_required),
                         'required': sorted(required), 'bindings': bindings}
    if profiles:
        capability_record['skill_profiles'] = {agent: sorted(value) for agent, value in sorted(profiles.items())}
    return _finish(prepared, capability_record)


def _preparation_data(prepared, capability_record):
    scopes = prepared['scopes']
    original = prepared['original']
    config = prepared['config']
    runtime = prepared['runtime']
    catalog = prepared['catalog']
    resources = prepared['resources']
    options = prepared['options']
    effective_permissions = prepared['effective_permissions']
    tasks = prepared['tasks']
    stages = prepared['stages']
    prompts = prepared['prompts']
    preferences = prepared['preferences']
    custom_adapters = prepared['custom_adapters']
    adapters = prepared['adapters']
    limits = prepared['limits']
    custom = prepared['custom']
    validator = prepared['validator']
    invocation = prepared['invocation']
    locations = prepared['locations']
    guidance = prepared['guidance']
    skills = prepared['skills']
    semantic_required = prepared['semantic_required']
    request_record = {'original_instructions': original['original_instructions'], 'logical_run': original['logical_run'],
                      'pr': original['pr'], 'upstream': original['upstream'],
                      'authorizations': original['authorizations']}
    if 'continuations' in original:
        request_record['continuations'] = original['continuations']
    if 'assignment_contract' in original:
        request_record['assignment_contract'] = original['assignment_contract']
    if original['pr'] is None:
        request_record['repository'] = original['repository']
    resource_record = {'configured': resources, 'guidance': guidance, 'roles': catalog,
                       'skills': {key: {k: v for k, v in skill.items() if k != 'path_ref'} for key, skill in skills.items()}}
    snapshot = {
        'schema_version': 1, 'kind': 'admission_snapshot', 'suite': SUITE,
        'request': request_record,
        'sources': {'configuration_revision': config['revision'], 'configuration_digest': config['digest'],
                    'invocation_digest': digest(invocation) if invocation is not None else None,
                    'deployment_digest': runtime['digest'], 'scopes': scopes},
        'options': {key: value for key, value in options.items() if key != 'adapters'},
        'limits': limits,
        'adapters': {name: {**adapter, 'custom': name in custom_adapters} for name, adapter in sorted(adapters.items())},
        'plan': {'tasks': tasks, 'stages': stages},
        'prompts': prompts, 'preferences': preferences,
        'permissions': effective_permissions,
        'resources': resource_record,
        'capabilities': capability_record,
        'custom': custom,
    }
    request_id = 'req_' + digest({'request': request_record, 'revision': config['revision'],
                                  'configuration': config['digest'], 'invocation': snapshot['sources']['invocation_digest']})[:32]
    context_digest = digest({key: snapshot[key] for key in ('request', 'sources', 'options', 'limits', 'adapters',
                                                            'plan', 'prompts', 'preferences', 'permissions')})
    resource_digest = digest(resource_record)
    capability_digest = digest(capability_record)
    admission_input = {
        'request_id': request_id,
        'request': {'original_instructions': original['original_instructions'], 'authorizations': original['authorizations']},
        'requirements': options['requirements']['value'],
        'prohibitions': options['prohibitions']['value'],
        'permissions': effective_permissions,
        'capabilities': capability_record,
        'custom': {
            'prompts': [{**{key: entry[key] for key in ('id', 'slot', 'target', 'source', 'path', 'text', 'resources')},
                         **({'scope': entry['scope']} if entry['scope'] is not None else {})}
                        for entry in prompts + preferences if entry['applicable']],
            'instructions': [{'task': entry['id'], 'adapter': entry['adapter'], 'text': entry['instructions'],
                              'path': entry['path'] + '.instructions'}
                             for entry in tasks if entry['instructions'] is not None],
            'adapters': {name: {**adapters[name],
                                'path': f"{locations[options['adapters']['source']]}.options.adapters.{name}"}
                         for name in custom['adapters']},
            'skills': {key: {**{k: skills[key][k] for k in ('name', 'root', 'path', 'entry', 'sha256', 'files',
                                                            'resources', 'arguments', 'children', 'source')},
                             **({'model': skills[key]['model']} if 'model' in skills[key] else {}),
                             'record': skills[key]['path_ref'],
                             'references': [entry['path'] + '.skill' for entry in tasks if entry['skill'] == key]}
                       for key in custom['skills']},
        },
        'sources': {'configuration_revision': config['revision'], 'scopes': scopes,
                    'context_digest': context_digest, 'resource_digest': resource_digest,
                    'capability_digest': capability_digest},
        'validator': validator,
    }
    if custom.get('native_controls'):
        admission_input['custom']['native_controls'] = [
            {'task': entry['id'], 'adapter': entry['adapter'], 'path': entry['path'] + '.agent',
             'definition': entry['definition'], 'definition_sha256': entry['definition_sha256'],
             'requested': entry['agent'],
             'selected_skill': ({key: skills[entry['skill']][key]
                                 for key in ('name', 'sha256', 'files', 'arguments', 'children')}
                                | ({'model': skills[entry['skill']]['model']}
                                   if 'model' in skills[entry['skill']] else {})
                                if entry['skill'] is not None else None)}
            for entry in tasks if 'agent' in entry]
    require(len(canonical(admission_input)) <= MAX_ADMISSION_INPUT, 'admission_input', 'exceeds byte bound')
    snapshot['admission_input_digest'] = digest(admission_input)
    return snapshot, admission_input, request_id, context_digest, resource_digest, capability_digest


def _finish(prepared, capability_record):
    snapshot, admission_input, request_id, context_digest, resource_digest, capability_digest = _preparation_data(prepared, capability_record)
    custom = prepared['custom']
    semantic_required = prepared['semantic_required']
    result = {
        'structural': 'accepted',
        'semantic': 'blocked' if semantic_required else None,
        'admission': {'structural': 'accepted', 'semantic': 'blocked' if semantic_required else None,
                      'request_id': request_id, 'context_digest': context_digest,
                      'resource_digest': resource_digest, 'capability_digest': capability_digest,
                      'evidence_refs': ['snapshot:' + digest(snapshot)]},
        'snapshot': snapshot, 'snapshot_digest': digest(snapshot), 'admission_input': admission_input,
    }
    if custom['skills'] and not SUPPLIED_SKILL_EXECUTION:
        result['preflight'] = 'rejected'
        result['error'] = {'path': 'custom.skills', 'message': 'supplied skills need session-scoped execution: '
                           'the installed graph and engine must admit occurrence-scoped skills'}
    elif semantic_required:
        # Structural success never substitutes for semantic acceptance of custom inputs.
        result['preflight'] = 'semantic_required'
    else:
        result['preflight'] = 'admitted'
    return result
