"""Validate YAML selections and prepare immutable application evidence.

No workflow/configuration files, agent dispatch, publication or execution loops
belong here. The checked-in YAML owns all orchestration.

Adapted from Agent Workflow's portable PR-fix example (MIT; see LICENSE).
"""
from . import persistence
import hashlib
import json
import os
from pathlib import Path
import re

from .core import (FORMAT, Ledger, artifact, auth, digest,
                   identity, state_directory, text)
from . import preferences
from .decisions import DEPENDENT, options as options_of

CHECKLIST = [
    {"id": "assignment", "text": "Perform the exact assigned task against current source and retained original instructions."},
    {"id": "evidence", "text": "Attach source files with current SHA-256 evidence and preserve every original finding/source identity."},
    {"id": "scope", "text": "Account for requirements, blockers and all proposed changes or publication operations without expanding user authority."},
]

# Legacy names remain selectors, not installed plugin invocations.
TASK_ALIASES = {
    "dk-workflows:dk-pr-feedback-read": "read-feedback",
    "dk-workflows:dk-pr-decisions": "reconcile-decisions",
    "dk-workflows:dk-pr-feedback-address": "address-feedback",
    "dk-workflows:dk-pr-split": "assess-scope",
    "dk-workflows:dk-pr-description": "describe-pr",
    "dk-workflows:dk-commit-split": "inspect-commits",
    "dk-workflows:dk-preferences": "sync-guidance",
    "local:review": "review",
}
ADAPTER_ALIASES = {**TASK_ALIASES, **{name: legacy for legacy, name in TASK_ALIASES.items()}}
STAGE_ALIASES = {"dk-workflows:dk-pr-publish": "publication", "dk-workflows:dk-ci": "ci",
                 "dk-workflows:dk-pr-reviewers-run": "reviews",
                 "dk-workflows:dk-pr-feedback-reply": "responses"}
# The response stage's read-only adapter. It runs only inside that stage, and
# every response stage of a plan shares its one occurrence (see responses.py).
RESPONDER = "reply-feedback"
# Plan modes. "review" is incoming review of a PR (cf-workflows:dk-pr-review):
# read-only tasks and reviewers, independent verification and no finding fixes.
MODES = ("fix", "review")
# Additional validation commands (dk-pr-feedback-address's additional_validation_commands):
# argument arrays the address session runs in the checkout besides its relevant checks.
VALIDATION_LIMITS = {"commands": 32, "arguments": 256, "bytes": 64 << 10}


# Semantically accepted custom inputs (cf_workflows.semantic, docs/semantic.md#installed-workflow).
# Prompts reach the occurrences they target (every occurrence when untargeted); these
# slots also narrow them to one phase or kind. Other slots apply to any occurrence.
PROMPT_SLOTS = {"task": lambda phase, kind: phase == "tasks" and kind != "review",
                "reviewer": lambda phase, kind: kind == "review",
                "finalizer": lambda phase, kind: phase == "finalizers",
                "reply": lambda phase, kind: kind == "reply"}
PROMPT_LIMITS = {"prompts": 256, "bytes": 1 << 20}
POLICY_KEYS = ("requirements", "prohibitions")


def custom_prompts(raw):
    """The exact accepted prompt records: {id, slot, target, text} plus a preference's scope."""
    if not isinstance(raw, list) or len(raw) > PROMPT_LIMITS["prompts"]:
        raise ValueError("prompts are an array of at most 256 accepted prompt records")
    seen, replaced = set(), set()
    for item in raw:
        if (not isinstance(item, dict) or not {"id", "slot", "target", "text"} <= set(item)
                or set(item) - {"id", "slot", "target", "text", "scope"}
                or not all(isinstance(item[key], str) and item[key].strip() for key in ("id", "slot", "text"))
                or not (item["target"] is None or isinstance(item["target"], str) and item["target"].strip())
                or not isinstance(item.get("scope", {}), dict)):
            raise ValueError("prompt records are {id, slot, target, text} with an optional preference scope")
        if item["id"] in seen:
            raise ValueError("duplicate prompt id")
        seen.add(item["id"])
        if item["slot"] == "behavior_replacement":
            if item["target"] is None or item["target"] in replaced:
                raise ValueError("a behavior replacement names one adapter, at most once")
            replaced.add(item["target"])
    if len(persistence.dumps(raw).encode()) > PROMPT_LIMITS["bytes"]:
        raise ValueError("prompts exceed 1 MiB")
    return [dict(item) for item in raw]


def custom_policy(raw):
    """Free-text requirements and prohibitions; an absent kind is omitted."""
    if (not isinstance(raw, dict) or set(raw) - set(POLICY_KEYS)
            or any(not isinstance(value, list) or not value
                   or any(not isinstance(item, str) or not item.strip() for item in value) for value in raw.values())):
        raise ValueError("policy is {requirements, prohibitions}: nonempty arrays of text")
    return {key: list(raw[key]) for key in POLICY_KEYS if key in raw}


def customize(task, adapter, phase, prompts, policy):
    """Apply accepted prompts and policy to one occurrence; nothing changes without them.

    A default plan adds no keys, so its occurrence fingerprints are unchanged.
    """
    applicable = [item for item in prompts if item["target"] in (None, adapter)
                  and PROMPT_SLOTS.get(item["slot"], lambda *_: True)(phase, task["kind"])
                  and preferences.applies(item, task)]
    for item in applicable:
        if item["slot"] == "behavior_replacement":
            # The accepted replacement stands in for the adapter's assignment; instructions still follow it.
            task["assignment"] = item["text"] + task["assignment"][len(task.pop("base_assignment")):]
            task["behavior"] = "prompt:" + item["id"]
    task.pop("base_assignment", None)
    additions = [{key: item[key] for key in ("id", "slot", "text", "scope") if key in item}
                 for item in applicable if item["slot"] != "behavior_replacement"]
    if additions:
        task["prompts"] = additions
    if policy:
        task["policy"] = policy
    return task


def validation_commands(raw):
    """The exact validated argument arrays: no shell string and no empty argument.

    Admission (dk_pr_feedback.check_options) also rejects a command that launches a provider CLI.
    """
    if (not isinstance(raw, list) or len(raw) > VALIDATION_LIMITS["commands"]
            or any(not isinstance(command, list) or not 1 <= len(command) <= VALIDATION_LIMITS["arguments"]
                   or any(not isinstance(argument, str) or not argument.strip() or "\0" in argument
                          for argument in command) for command in raw)):
        raise ValueError("validation commands are arrays of 1-256 nonempty argument strings, at most 32 commands")
    if len(persistence.dumps(raw).encode()) > VALIDATION_LIMITS["bytes"]:
        raise ValueError("validation commands exceed 64 KiB")
    return [list(command) for command in raw]


# Direct publication entries (#31; docs/publication-skills.md): every public action
# they publish belongs to one entry and one preset, and each preset runs in one
# mode with one stage shape. entry_preset and prepare reject an undeclared,
# foreign or mixed action inside the installed package, before any effect.
ENTRY_ACTIONS = {
    "dk-pr-publish": {"push": "changes", "edit_pr": "changes", "reply": "changes", "resolve_thread": "changes",
                      "request_review": "changes", "create_pr": "changes", "rerun_ci": "changes",
                      "merge": "merge"},
    "dk-pr-review-post": {"post_findings": "review-post", "approve_pr": "review-post"},
    # Fork workflow approval (#35; docs/ci-skills.md): incoming review, then the main.yml fork_ci job.
    "dk-ci-approve": {"approve_fork_ci": "fork-ci"},
}
# Each preset: its mode, its stage kinds in order and the adapters of its leading task stage.
ENTRY_PRESETS = {"changes": ("fix", ["tasks", "publication"], ["prepare-publication"]),
                 "merge": ("review", ["tasks", "reviews"], ["read-feedback"]),
                 "review-post": ("review", ["tasks", "reviews"], ["read-feedback"]),
                 "fork-ci": ("review", ["tasks", "reviews"], ["read-feedback"])}
# The standalone-to-merge bridge (#35): another entry's action a preset may carry beside its own
# required action, each with its own explicit grant and permission; never implied by it.
ENTRY_BRIDGES = {"dk-pr-publish": {"approve_fork_ci": "merge"}}
# cf-workflows:dk-ci (#35; docs/ci-skills.md): exactly one CI stage, no task, no repair allowance,
# no authorization and no enabled permission. It observes only.
OBSERVE_ENTRY = "dk-ci"
# Read-only reviewer entries (#29; docs/reviewer-skills.md): one reviewer stage in review
# mode, no finalizers, no authorization and no enabled permission. dk-code-simplify runs
# exactly one bundled simplification reviewer (app.SIMPLIFIERS). The plan and its
# occurrence identities are incoming review's, so the shape is checked, never changed.
REVIEW_ENTRIES = ("dk-pr-reviewers-run", "dk-code-simplify")
# Drafting entries (#32; docs/drafting.md): each runs exactly its adapter, then the
# shared publication stage when it can write, and accepts only its own actions.
# Issue writes belong to dk-issue alone; dk-commit-message drafts the checkout's
# uncommitted changes, so only its plan starts from a checkout with local changes.
DRAFTING_ENTRIES = {
    "dk-pr-description": ("describe-pr", ["tasks", "publication"], ("edit_pr",)),
    "dk-commit-message": ("draft-commit-message", ["tasks"], ()),
    "dk-issue": ("draft-issue", ["tasks", "publication"], ("create_issue", "edit_issue")),
}
ISSUE_ACTIONS = ("create_issue", "edit_issue")
# Splitting entries (#34; docs/splitting.md): each runs exactly its adapter, then the
# shared publication stage, which first builds, validates and applies the local
# operation (workflows/splitting.yml). Each accepts only its own actions and enables
# only the permission inputs its intents need. History rewrites belong to
# dk-commit-split alone.
SPLITTING_ENTRIES = {
    "dk-commit-split": ("inspect-commits", ("push",), ("rewrite_commits",)),
    "dk-pr-split": ("assess-scope", ("create_pr", "push"), ("create_draft_prs", "push_commits")),
}
# Alternatives entries (#27; docs/alternatives.md): each runs exactly one alternatives
# occurrence through its staged procedure (workflows/alternatives.yml), in review mode
# (read-only, never maintaining the PR) with no reviewer stage and no other task,
# finalizer, permission or authorization (alternatives.py).
ALTERNATIVES_ENTRIES = ("dk-issue-alternatives", "dk-pr-alternatives", "dk-alternatives-review",
                        "dk-pr-review-alternatives")
# Actions that other entries own; no publication entry dispatches them.
ENTRY_OWNERS = {
    "create_issue": "issue creation belongs to cf-workflows:dk-issue (#32)",
    "edit_issue": "issue edits belong to cf-workflows:dk-issue (#32)",
}


def entry_preset(entry, authorizations):
    """The preset of a direct publication entry for the requested actions; anything else rejects."""
    if entry not in ENTRY_ACTIONS:
        raise ValueError("unknown publication entry")
    if not isinstance(authorizations, dict) or not authorizations:
        raise ValueError("cf-workflows:" + entry + " needs an explicit authorization for each action it publishes; "
                         "a configured permission never supplies one")
    presets = set()
    bridged = ENTRY_BRIDGES.get(entry, {})
    for action in sorted(authorizations):
        if action in bridged and bridged[action] in authorizations:
            continue  # Runs inside the bridging action's preset, under its own grant and permission.
        if action in ENTRY_OWNERS:
            raise ValueError(action + ": " + ENTRY_OWNERS[action])
        owner = next((name for name, actions in ENTRY_ACTIONS.items() if action in actions), None)
        if owner is None:
            raise ValueError(str(action) + ": no declared publication capability")
        if owner != entry:
            raise ValueError(action + " belongs to cf-workflows:" + owner)
        presets.add(ENTRY_ACTIONS[entry][action])
    if len(presets) != 1:
        raise ValueError("merge needs current independent review of the published head; publish changes and merge "
                         "in separate invocations")
    return presets.pop()


def _selection(raw):
    call = {"task": raw} if isinstance(raw, str) else raw
    if not isinstance(call, dict) or len(set(call) & {"task", "skill", "stage"}) != 1:
        raise ValueError("select exactly one task or stage")
    if "skill" in call:
        name = call["skill"]
        if isinstance(name, str) and name in STAGE_ALIASES:
            allowed = {"reviewers"} if STAGE_ALIASES[name] == "reviews" else set()
            options = call.get("options", {})
            if (set(call) - {"skill", "options", "required", "instructions"}
                    or not isinstance(options, dict) or set(options) - allowed
                    or call.get("required", True) is not True or call.get("instructions", "") != ""):
                raise ValueError("unsupported managed stage controls")
            call = {"stage": STAGE_ALIASES[name], **options}
        else:
            call = {"task": name, **{key: value for key, value in call.items() if key != "skill"}}
    elif "task" in call and isinstance(call["task"], str) and call["task"] in STAGE_ALIASES:
        # Bare legacy strings were historically accepted alongside skill objects.
        return _selection({"skill": call["task"], **{key: value for key, value in call.items() if key != "task"}})
    if "stage" in call:
        stage = call["stage"]
        if not isinstance(stage, str) or stage not in {"publication", "responses", "reviews", "ci"}:
            raise ValueError("unsupported managed stage")
        if set(call) - ({"stage", "reviewers"} if stage == "reviews" else {"stage"}):
            raise ValueError("unsupported managed stage controls")
    elif set(call) - {"task", "options", "required", "instructions", "agent"}:
        raise ValueError("portable tasks support task/options/required/instructions only")
    if "agent" in call:
        from . import native_controls
        native_controls.agent(call['agent'])
    return call


def _groups(raw):
    if not isinstance(raw, list):
        raise ValueError("selected plan must be an array")
    result = []
    for entry in raw:
        group = entry if isinstance(entry, list) else [entry]
        if not group or any(isinstance(item, list) for item in group):
            raise ValueError("invalid parallel group")
        result.append([_selection(item) for item in group])
    return result


def _definition(root, raw):
    path = Path(text(raw, "native definition"))
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("native definitions must be workspace-relative")
    path = root / path
    for parent in [path, *path.parents]:
        if parent == root:
            break
        if parent.is_symlink():
            raise ValueError("native definition must not traverse symlinks")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1 << 20:
        raise ValueError("native definition must be a bounded regular file")
    data = path.read_bytes()
    agent_definition(data)
    return data


def agent_definition(data):
    """Parse the canonical YAML agent definition form: one `key: "JSON string"` line per field.

    This is the engine's shared YAML contract (required name, description and
    instructions; optional model and reasoning-effort) restricted to the exact
    serialization its converter produces, so the standard library can read it.
    """
    try:
        body = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("unsupported native definition") from None
    if not body.endswith("\n") or "\r" in body:
        raise ValueError("unsupported native definition")
    value = {}
    for line in body[:-1].split("\n"):
        match = re.fullmatch(r'([a-z][a-z-]*): ("(?:[^"\\\x00-\x1f]|\\.)*")', line)
        if not match or match[1] in value:
            raise ValueError("unsupported native definition")
        try:
            field = persistence.loads(match[2])
        except ValueError:
            raise ValueError("unsupported native definition") from None
        if persistence.dumps(field, ensure_ascii=False) != match[2]:
            raise ValueError("unsupported native definition")
        value[match[1]] = field
    if (set(value) - {"name", "description", "instructions", "model", "reasoning-effort"}
            or not all(isinstance(value.get(key), str) and value[key].strip()
                       for key in ("name", "description", "instructions"))):
        raise ValueError("unsupported native definition")
    return value


def _helper_manifest(source):
    result = {}
    for path in sorted(source.rglob("*")):
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        if path.is_symlink():
            raise ValueError("helper bundle must not contain symlinks")
        if path.is_file():
            if path.stat().st_size > 4 << 20:
                raise ValueError("helper file too large")
            result[path.relative_to(source).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if len(result) > 4096:
        raise ValueError("helper bundle has too many files")
    return result


def _validate_commit_identity(root):
    from .capture import run
    # Helpers have a private HOME and receive no host Git identity overrides.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("GIT_CONFIG", "GIT_AUTHOR", "GIT_COMMITTER")) and key != "EMAIL"}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    try:
        for key in ("user.name", "user.email"):
            text(run(root, ["git", "config", "--local", "--get", key],
                     env=env, limit=4096).decode("utf-8"), key)
        for variable in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            run(root, ["git", "-c", "user.useConfigOnly=true", "var", variable],
                env=env, limit=4096)
    except (RuntimeError, ValueError, UnicodeError) as error:
        raise ValueError("writing tasks require valid repository-local Git user.name and user.email; "
                         "configure both before preparation") from error



def prepare(root, request, controls, execution_fingerprint, provider=None, definitions=None, *, issue_subject=None,
            drafting_subject=None, controlled_source=None, repository_issue_subject=None):
    if controlled_source is not None:
        from .retained_source import ControlledSourceContext
        if type(controlled_source) is not ControlledSourceContext:
            raise ValueError('controlled preparation requires authenticated retained source')
    root = Path(root).resolve(strict=True)
    if sum(value is not None for value in (issue_subject, drafting_subject, repository_issue_subject)) > 1:
        raise ValueError("private preparation subjects are mutually exclusive")
    allowed = {"pr", "logical_run", "instructions", "authorizations", "maintain_other", "continuations"}
    if issue_subject is None and drafting_subject is None and repository_issue_subject is None:
        if not isinstance(request, dict) or set(request) - allowed:
            raise ValueError("request supports PR identity, instructions, logical_run, authorizations and continuations only; move orchestration to YAML inputs")
        from .core import continuations
        grants = continuations(request.get("continuations", []))
        pr = identity(request["pr"])
    elif repository_issue_subject is not None:
        from . import repository_issue as remote_issue
        if provider is None or definitions is not None:
            raise ValueError('repository issue subject requires its source-owned provider and fixed definitions')
        remote_issue.validate_subject(root, provider, request, controls, execution_fingerprint, repository_issue_subject)
        grants, pr = [], None
    elif drafting_subject is not None:
        from . import repository_drafting as local
        local.validate_subject(root, request, controls, execution_fingerprint, drafting_subject)
        if definitions is not None:
            raise ValueError("drafting subject uses the fixed checked-in native definitions")
        grants, pr = [], None
    else:
        from . import issue_alternatives as issue
        issue.validate_subject(root, request, controls, execution_fingerprint, issue_subject)
        if definitions is not None:
            raise ValueError("issue subject uses the fixed checked-in native definitions")
        grants, pr = [], None
    instructions = text(request.get("instructions"), "exact original instruction")
    execution_fingerprint = text(execution_fingerprint, "admitted execution fingerprint")
    if not isinstance(controls, dict) or set(controls) - {"tasks", "finalizers", "reviewers", "limits", "permissions", "accounts", "ci", "merge_method", "settings", "resources", "adapters", "turns", "mode", "validation_commands", "entry", "prompts", "policy", "supplied_bindings", "assignment_contract"}:
        raise ValueError("unsupported YAML preparation input")
    from .initial_candidate import CONTRACT, version, validate_plan
    assignment_contract = version(controls.get("assignment_contract", "legacy"))
    mode = controls.get("mode", "fix")
    if mode not in MODES:
        raise ValueError("unsupported plan mode")
    entry = controls.get("entry", "")
    preset = drafting_entry = splitting_entry = None
    requested = request.get("authorizations", {})
    if entry in REVIEW_ENTRIES:
        if mode != "review":
            raise ValueError("cf-workflows:" + entry + " runs in review mode only")
        if request.get("authorizations") or request.get("maintain_other"):
            raise ValueError("cf-workflows:" + entry + " is read-only review; it has no publication, approval "
                             "or merge authority")
    elif entry in DRAFTING_ENTRIES:
        drafting_entry = DRAFTING_ENTRIES[entry]
        if mode != "fix":
            raise ValueError("cf-workflows:" + entry + " runs in fix mode only")
        if not isinstance(requested, dict) or set(requested) - set(drafting_entry[2]):
            raise ValueError("cf-workflows:" + entry + " accepts only " + (", ".join(drafting_entry[2]) or "no")
                             + " authorization")
    elif entry in SPLITTING_ENTRIES:
        splitting_entry = SPLITTING_ENTRIES[entry]
        if mode != "fix":
            raise ValueError("cf-workflows:" + entry + " runs in fix mode only")
        if not isinstance(requested, dict) or set(requested) - set(splitting_entry[1]):
            raise ValueError("cf-workflows:" + entry + " accepts only " + ", ".join(splitting_entry[1])
                             + " authorization")
    elif entry == OBSERVE_ENTRY:
        if mode != "fix":
            raise ValueError("cf-workflows:dk-ci runs in fix mode only")
        if request.get("authorizations") or request.get("maintain_other"):
            raise ValueError("cf-workflows:dk-ci observes only; reruns publish through cf-workflows:dk-pr-publish "
                             "(rerun_ci)")
    elif entry in ALTERNATIVES_ENTRIES:
        # Read-only analysis of any PR, like incoming review: it never maintains the PR.
        if mode != "review":
            raise ValueError("cf-workflows:" + entry + " runs in review mode only")
        if request.get("authorizations") or request.get("maintain_other"):
            raise ValueError("cf-workflows:" + entry + " is read-only analysis; it has no publication authority")
    elif isinstance(requested, dict) and set(requested) & set(ISSUE_ACTIONS):
        action = sorted(set(requested) & set(ISSUE_ACTIONS))[0]
        raise ValueError(action + ": " + ENTRY_OWNERS[action])
    elif entry:
        # A direct publication entry runs exactly its preset (publish.yml, review-post.yml).
        preset = entry_preset(entry, request.get("authorizations", {}))
        if ENTRY_PRESETS[preset][0] != mode:
            raise ValueError("cf-workflows:" + entry + " runs its " + preset + " preset in "
                             + ENTRY_PRESETS[preset][0] + " mode only")
    turns = controls.get("turns", 8)
    if type(turns) is not int or not 5 <= turns <= 2147483647:
        raise ValueError("turn allowance must support at least five retained turns")
    source = Path(__file__).resolve().parent.parent
    definitions = definitions or {role: _definition(source.parent, "agents/" + role + ".yaml")
                                  for role in ("leaf", "reviewer", "verifier", "fixer", "audience")}
    if set(definitions) != {"leaf", "reviewer", "verifier", "fixer", "audience"}:
        raise ValueError("five explicit native definitions required")
    options = {key: value for key, value in controls.items()
               if key not in {"settings", "resources", "adapters", "turns", "mode", "validation_commands", "entry",
                              "prompts", "policy", "supplied_bindings", "assignment_contract"}}
    prompts = custom_prompts(controls.get("prompts", []))
    policy = custom_policy(controls.get("policy", {}))
    allowed_options = {"tasks", "finalizers", "reviewers", "limits", "permissions", "accounts", "ci", "merge_method",
                       "ci_timeout_seconds", "ci_classifications", "ci_exceptions", "before_cycle", "after_cycle"}
    if set(options) - allowed_options:
        raise ValueError("unsupported portable option: " + ", ".join(sorted(set(options) - allowed_options)))
    from .ci import configuration
    configuration(options)
    from .publication import PERMISSION_INPUTS
    permissions = options.get("permissions", {})
    if (not isinstance(permissions, dict) or set(permissions) - set(PERMISSION_INPUTS)
            or any(type(value) is not bool for value in permissions.values())):
        raise ValueError("permissions accept only the declared boolean publication inputs")
    accounts = options.get("accounts", [])
    # Personal accounts are immutable host-scoped numeric identities, never logins.
    if (not isinstance(accounts, list) or any(not isinstance(item, dict) or set(item) != {"host", "id"}
            or not isinstance(item["host"], str) or type(item["id"]) is not int or item["id"] <= 0
            for item in accounts)):
        raise ValueError("accounts are {host, id} immutable numeric identities")
    if mode == "review" and any(permissions.get(name) for name in PERMISSION_INPUTS
                                if name not in ("merge", "post_findings", "approve_pr", "approve_fork_ci")):
        raise ValueError("incoming review enables no branch or feedback publication input")
    if entry != "dk-issue" and any(permissions.get(name) for name in ISSUE_ACTIONS):
        raise ValueError("issue writes belong to cf-workflows:dk-issue; no other plan enables them")
    if entry != "dk-commit-split" and permissions.get("rewrite_commits"):
        raise ValueError("history rewrites belong to cf-workflows:dk-commit-split; no other plan enables them")
    if splitting_entry and any(value for name, value in permissions.items() if name not in splitting_entry[2]):
        raise ValueError("cf-workflows:" + entry + " enables only " + ", ".join(splitting_entry[2]))
    if entry not in SPLITTING_ENTRIES and "splitting" in controls.get("settings", {}):
        raise ValueError("settings.splitting belongs to cf-workflows:dk-commit-split and dk-pr-split")
    if mode != "review" and permissions.get("approve_pr"):
        raise ValueError("approval belongs to incoming review; a maintained PR is never approved by its maintainer run")
    if mode != "review" and permissions.get("approve_fork_ci"):
        raise ValueError("fork workflow approval belongs to incoming review; dk-pr-fix never approves it")
    if options.get("merge_method", "merge") not in ("merge", "squash"):
        raise ValueError("merge_method supports merge/squash only")
    validation = validation_commands(controls.get("validation_commands", []))
    if validation and mode == "review":
        raise ValueError("incoming review addresses no feedback, so it runs no validation commands")
    limits = {"review_cycles": 5, "retries_per_task": 1, "ci_repairs_per_cycle": 5, "ci_reruns_per_head": 3,
              "max_parallel_reviewers": 0, **options.get("limits", {})}
    # max_parallel_reviewers only schedules: it caps each reviewer group's concurrency (0: no cap)
    # and never removes, merges or reorders an occurrence.
    bounds = {"review_cycles": (1, 10), "retries_per_task": (0, 1), "ci_repairs_per_cycle": (0, 5), "ci_reruns_per_head": (0, 3),
              "max_parallel_reviewers": (0, 64)}
    if set(limits) != set(bounds) or any(type(limits[key]) is not int or not low <= limits[key] <= high for key, (low, high) in bounds.items()):
        raise ValueError("unsupported retained allowance")
    authorizations = {key: auth(value) for key, value in request.get("authorizations", {}).items()}
    if request.get("maintain_other"):
        authorizations["maintain_other"] = auth(request["maintain_other"])
    logical_run = request.get("logical_run", "drafting_" + digest([drafting_subject["target"], execution_fingerprint])[:64]
                              if drafting_subject is not None else "pr_" + digest(pr)[:32] if issue_subject is None
                              else "issue_" + digest(issue_subject)[:64])
    if repository_issue_subject is not None:
        logical_run = remote_issue.logical_run(repository_issue_subject['target'], execution_fingerprint)
    # Presence only: defaults keep their original state/validation ordering.
    # Controlled calls use the SAME task compiler below before any Ledger open.
    def controlled_presence(value, depth=0):
        if depth > 64:
            raise ValueError('native control selection nesting exceeds bound')
        if isinstance(value, dict):
            return 'agent' in value or 'native_control' in value or (
                'reviewers' in value and controlled_presence(value['reviewers'], depth + 1))
        return isinstance(value, list) and any(controlled_presence(item, depth + 1) for item in value)
    controlled = any(controlled_presence(options.get(key, [])) for key in ('tasks', 'finalizers', 'reviewers'))
    if assignment_contract == "legacy" and issue_subject is None and drafting_subject is None and repository_issue_subject is None and not controlled:
        state_directory(root, create=True)
        ledger = Ledger(root, logical_run, pr["url"])
        ledger.close()
    adapters = controls.get("adapters", {})
    tasks, stages = [], []
    if mode == "review" and request.get("maintain_other"):
        raise ValueError("incoming review never maintains the PR")
    occurrences = {}

    def occurrence(phase, context, name, call):
        # A stable identity survives reordering, unrelated insertions and new
        # runs. Repeated identical selections are told apart by their ordinal.
        key = digest([phase, context, TASK_ALIASES.get(name, name),
                      call.get("instructions", ""), call.get("options", {})])
        ordinal = occurrences.get(key, 0)
        occurrences[key] = ordinal + 1
        return "task_" + digest([key, ordinal])[:24]

    def task_call(call, phase, context, fallback=None):
        if "stage" in call:
            raise ValueError("reviewer selection must use read-only review adapters")
        name = text(call.get("task"), "selected task")
        adapter_name = name if name in adapters else ADAPTER_ALIASES.get(name, name)
        if adapter_name in adapters:
            adapter = adapters[adapter_name]
            if not isinstance(adapter, dict) or set(adapter) - {"kind", "writes", "assignment", "definition", "checklist", "resources", "history", "head_sensitive", "cacheable"}:
                raise ValueError("unsupported adapter fields")
        else:
            raise ValueError("unavailable selected adapter: " + name)
        kind = adapter.get("kind", fallback or "task")
        if kind not in {"review", "inspection", "decisions", "fix", "scope", "description", "cleanup", "synchronization", "reply", "task", "alternatives"}:
            raise ValueError("unsupported adapter kind")
        if (kind == "reply") != (context == "responses"):
            raise ValueError("reply adapters run only inside the response stage")
        role = adapter.get("definition", "reviewer" if kind == "review" else "leaf")
        if role not in definitions:
            raise ValueError("adapter references undeclared native definition")
        task = {"id": occurrence(phase, context, name, call), "skill": name, "kind": kind,
                "definition": role, "definition_digest": hashlib.sha256(definitions[role]).hexdigest(),
                "assignment": text(adapter.get("assignment"), "adapter assignment") + "\n" + call.get("instructions", ""),
                "required": call.get("required", True), "writes": bool(adapter.get("writes", False)),
                "checklist": adapter.get("checklist", CHECKLIST), "options": call.get("options", {}),
                "resources": adapter.get("resources", []), "history": bool(adapter.get("history", kind == "cleanup")),
                "head_sensitive": bool(adapter.get("head_sensitive", False)), "cacheable": bool(adapter.get("cacheable", True))}
        task["base_assignment"] = text(adapter.get("assignment"), "adapter assignment")
        customize(task, adapter_name, phase, prompts, policy)
        if type(task["required"]) is not bool or not isinstance(task["options"], dict):
            raise ValueError("invalid task controls")
        if not task["checklist"] or len(task["checklist"]) > 32 or len({item["id"] for item in task["checklist"]}) != len(task["checklist"]):
            raise ValueError("invalid task checklist")
        if task["writes"] and kind == "review":
            raise ValueError("reviewers cannot write")
        if task["writes"] and kind == "reply":
            raise ValueError("the response stage cannot write")
        if task["writes"] and mode == "review":
            raise ValueError("incoming review tasks cannot write")
        if kind == "alternatives" and (task["writes"] or role != "leaf" or phase != "tasks"):
            raise ValueError("an alternatives occurrence is a read-only leaf task of the tasks phase")
        if 'agent' in call:
            from . import native_controls
            task['agent'] = native_controls.agent(call['agent'])
            if controlled_source is None:
                task['native_control'] = native_controls.project(task, task['agent'], base_assignment=adapter['assignment'])
            else:
                task['native_control'] = controlled_source.project(task, task['agent'], base_assignment=adapter['assignment'])
        if kind == "alternatives":
            from .alternatives import stage_definitions
            task["stage_definitions"] = stage_definitions()
        tasks.append(task)
        return task["id"]

    responder = []
    selections = [("tasks", options.get("tasks", [])),
                  ("finalizers", options.get("finalizers", []))]
    for phase, selected in selections:
        for group in _groups(selected):
            if len(group) > 1 and any("stage" in call for call in group):
                raise ValueError("managed publication/review/CI stages cannot be in a parallel group")
            stage = group[0].get("stage")
            if mode == "review" and stage in {"publication", "responses", "ci"}:
                # Verified findings publish after the cycles (main.yml findings job); feedback
                # replies and CI approval (#35) are not incoming-review stages.
                raise ValueError("incoming review supports task and reviewer stages only")
            if stage in {"publication", "ci"}:
                stages.append({"kind": stage, "phase": phase})
                continue
            if stage == "responses":
                if not responder:
                    responder.append(task_call({"task": RESPONDER}, "responses", "responses", "reply"))
                stages.append({"kind": "responses", "phase": phase, "task": responder[0]})
                continue
            if stage == "reviews":
                reviewers = group[0].get("reviewers", options.get("reviewers", []))
                if not reviewers:
                    raise ValueError("selected reviewer stage requires explicit reviewers")
                groups = []
                for reviewer_group in _groups(reviewers):
                    keys = [task_call(call, phase, "reviews", "review") for call in reviewer_group]
                    if any(next(t for t in tasks if t["id"] == key)["kind"] != "review" for key in keys):
                        raise ValueError("reviewer selection must use read-only review adapters")
                    cap = limits["max_parallel_reviewers"] or len(keys)
                    groups.append({"id": "group_" + str(len(groups) + 1),
                                   "tasks": [{"id": key} for key in keys], "concurrency": min(len(keys), cap)})
                stages.append({"kind": "reviews", "groups": groups, "review": True, "fix": mode == "fix", "phase": phase})
                continue
            keys = [task_call(call, phase, "tasks") for call in group]
            if len(keys) > 1 and any(next(t for t in tasks if t["id"] == key)["writes"] for key in keys):
                raise ValueError("parallel writing tasks share a Git index and are unsupported")
            kinds = {next(t for t in tasks if t["id"] == key)["kind"] for key in keys}
            if "decisions" in kinds and kinds & set(DEPENDENT):
                raise ValueError("a fix or description occurrence needs the reconciled decisions; "
                                 "do not run it in parallel with reconcile-decisions")
            stage = {"kind": "tasks", "phase": phase,
                     "groups": [{"id": "group_1", "tasks": [{"id": key} for key in keys], "concurrency": len(keys)}],
                     "review": any(next(t for t in tasks if t["id"] == key)["kind"] == "review" for key in keys),
                     "fix": mode == "fix"}
            analyzed = [key for key in keys if next(t for t in tasks if t["id"] == key)["kind"] == "alternatives"]
            if analyzed:
                if len(keys) > 1:
                    raise ValueError("an alternatives occurrence runs its staged procedure alone in its stage")
                # alternatives.yml: one native session per stage, checked and recorded by the helpers.
                stage["kind"] = "alternatives"
                stage["alternatives"] = analyzed[0]
            reconciled = [key for key in keys if next(t for t in tasks if t["id"] == key)["kind"] == "decisions"]
            if reconciled:
                # reconciliation.yml: clarify unresolved decisions before dependent work.
                stage["decisions"] = reconciled[0]
            stages.append(stage)

    if controlled and assignment_contract == "legacy" and issue_subject is None and drafting_subject is None and repository_issue_subject is None:
        state_directory(root, create=True)
        ledger = Ledger(root, logical_run, pr["url"])
        ledger.close()
    if sum(task["kind"] == "decisions" for task in tasks) > 1:
        raise ValueError("a plan reconciles decisions in exactly one occurrence")
    from . import alternatives
    analyzed = [task for task in tasks if alternatives.role(task)]
    if len(analyzed) > 1:
        raise ValueError("a plan runs the alternatives procedure in exactly one occurrence")
    raw_alternatives = controls.get("settings", {}).get("alternatives")
    if analyzed:
        try:
            analyzed[0]["alternatives"] = alternatives.settings(raw_alternatives, entry=entry if entry in
                                                                ALTERNATIVES_ENTRIES else "", mode=mode,
                                                                adapter=analyzed[0]["skill"], request=request)
        except alternatives.StageError as error:
            raise ValueError(str(error)) from None
    elif raw_alternatives is not None or entry in ALTERNATIVES_ENTRIES:
        raise ValueError("settings.alternatives and the alternatives entries need one alternatives occurrence")
    reconciling = [task for task in tasks if task["kind"] == "decisions"]
    if analyzed and reconciling:
        # The composed inventory consumes the reconciled decisions (alternatives._handoff), so the
        # reconciliation runs first and never takes back, as a source or in its binding, the choices
        # of the record this occurrence writes: they were made against it (decisions.binding).
        def staged(task_id):
            return next(index for index, stage in enumerate(stages) if task_id in (
                stage.get("alternatives"), stage.get("decisions")))
        if staged(analyzed[0]["id"]) < staged(reconciling[0]["id"]):
            raise ValueError("the alternatives inventory consumes the reconciled decisions; "
                             "stage reconcile-decisions before the alternatives occurrence")
        reconciling[0]["alternatives_consumer"] = analyzed[0]["alternatives"]["scope"]
    if entry in ALTERNATIVES_ENTRIES and ([(stage["kind"], stage["phase"]) for stage in stages]
                                         != [("alternatives", "tasks")]
                                         or len(tasks) != 1 or any(permissions.values())):
        raise ValueError("cf-workflows:" + entry + " runs exactly one alternatives occurrence with no other task, "
                         "finalizer or permission")
    if mode == "review" and entry not in ALTERNATIVES_ENTRIES and not any(stage["kind"] == "reviews" for stage in stages):
        raise ValueError("incoming review requires a selected reviewer stage")
    if entry in REVIEW_ENTRIES:
        reviewed = [task for task in tasks if task["kind"] == "review"]
        if ([(stage["kind"], stage["phase"]) for stage in stages] != [("reviews", "tasks")]
                or len(reviewed) != len(tasks) or any(permissions.values())):
            raise ValueError("cf-workflows:" + entry + " runs exactly one reviewer stage with no other task, "
                             "finalizer or permission")
        from .app import SIMPLIFIERS
        if entry == "dk-code-simplify" and (len(reviewed) != 1 or reviewed[0]["skill"] not in SIMPLIFIERS):
            raise ValueError("cf-workflows:dk-code-simplify runs exactly one bundled simplification reviewer")
    if entry == OBSERVE_ENTRY and ([(stage["kind"], stage["phase"]) for stage in stages] != [("ci", "tasks")]
                                   or tasks or limits["ci_repairs_per_cycle"] != 0 or any(permissions.values())):
        raise ValueError("cf-workflows:dk-ci runs exactly one CI stage with no task, finalizer, repair allowance "
                         "or permission")
    if preset:
        _, kinds, leading = ENTRY_PRESETS[preset]
        first = [item["id"] for group in stages[0].get("groups", []) for item in group["tasks"]] if stages else []
        if ([stage["kind"] for stage in stages] != kinds or any(stage["phase"] != "tasks" for stage in stages)
                or [task["skill"] for task in tasks if task["id"] in first] != leading
                or any(task["writes"] for task in tasks)):
            raise ValueError("cf-workflows:" + entry + " runs exactly its " + preset + " preset")
    from . import drafting
    drafted = [task for task in tasks if drafting.role(task)]
    for task in drafted:
        if drafting.role(task) == "dk-commit-message" and entry != "dk-commit-message":
            raise ValueError("draft-commit-message describes uncommitted changes and runs only through "
                             "cf-workflows:dk-commit-message")
        if task["writes"]:
            raise ValueError(task["skill"] + " drafts only; it cannot write")
        try:
            drafting.settings({"settings": controls.get("settings", {})}, drafting.role(task))
        except drafting.Blocked as error:
            raise ValueError(str(error)) from None
    if drafting_entry:
        adapter, kinds, _ = drafting_entry
        if ([stage["kind"] for stage in stages] != kinds or any(stage["phase"] != "tasks" for stage in stages)
                or [task["skill"] for task in tasks] != [adapter]):
            raise ValueError("cf-workflows:" + entry + " runs exactly its preset")
    if splitting_entry:
        adapter = splitting_entry[0]
        if ([stage["kind"] for stage in stages] != ["tasks", "publication"]
                or any(stage["phase"] != "tasks" for stage in stages)
                or [task["skill"] for task in tasks] != [adapter] or tasks[0]["writes"]):
            raise ValueError("cf-workflows:" + entry + " runs exactly its preset")
        # The occurrence runs the splitting procedure, and the publication stage first
        # builds, validates and applies its local operation (splitting.py).
        tasks[0]["splitting"] = entry
        stages[1]["splitting"] = entry
        from . import splitting
        try:
            splitting.settings({"settings": controls.get("settings", {})}, entry)
        except splitting.Blocked as error:
            raise ValueError(str(error)) from None
    if any(task["kind"] == "review" for task in tasks):
        # Incoming review verifies findings independently and never fixes them.
        for key, kind, role, assignment in [
            ("finding_verification", "verification", "verifier", "Independently verify every retained original finding. Preserve exact finding_id and report source; return dispositions confirmed/rejected with concrete source evidence and reason. Do not edit or publish."),
            *([] if mode == "review" else [("finding_fix", "fix", "fixer", "Address independently confirmed findings. Return every finding_id disposition fixed/accepted/deferred/rejected, current evidence IDs and exact changed-file hashes/commit_message. Preserve original report/source references in deliverables. Accepted/deferred dispositions require retained exact user authority. Do not publish or commit.")])]:
            tasks.append(customize({"id": key, "skill": key, "kind": kind, "definition": role,
                "definition_digest": hashlib.sha256(definitions[role]).hexdigest(), "assignment": assignment,
                "required": True, "writes": kind == "fix", "checklist": CHECKLIST,
                "options": {}, "resources": [], "history": False, "head_sensitive": False, "cacheable": True},
                None, None, prompts, policy))
    if any(stage["kind"] == "ci" for stage in stages) and limits["ci_repairs_per_cycle"] > 0:
        # Without a repair allowance (cf-workflows:dk-ci observes only) no repair session exists.
        tasks.append(customize({"id": "ci_repair", "skill": "ci_repair", "kind": "fix", "definition": "fixer",
            "definition_digest": hashlib.sha256(definitions["fixer"]).hexdigest(),
            "assignment": "Repair only the exact evidenced failed CI head/run/job/attempt in this assignment. Inspect original logs and relevant tests. Return source evidence, complete changed-file manifest and native commit message. Do not publish or commit; do not reinterpret unknown failures as flakes.",
            "required": False, "writes": True, "checklist": CHECKLIST, "options": {}, "resources": [],
            "history": False, "head_sensitive": True, "cacheable": False}, None, None, prompts, policy))
    recovery = (mode == "fix" and any(stage["kind"] == "ci" for stage in stages) and "rerun_ci" in authorizations
                and permissions.get("rerun_ci") is True)
    if recovery:
        # Automatic recovery of unrelated retryable failures (ci_retry.py): a read-only diagnosis
        # session on the leaf role; the helper prepares reruns only from its accepted verdicts.
        from .ci_retry import occurrence
        tasks.append(customize({**occurrence(hashlib.sha256(definitions["leaf"]).hexdigest()),
                                "checklist": CHECKLIST}, None, None, prompts, policy))
        for stage in stages:
            if stage["kind"] == "ci":
                stage["recovery"] = True
    if analyzed and analyzed[0]["alternatives"]["through"] == "alignment":
        # A composed dk-pr-fix run hands its fix occurrences the settled choices and alignment.
        for task in tasks:
            if task["kind"] == "fix" and task["id"] != "ci_repair":
                task["alternatives_handoff"] = analyzed[0]["id"]
    supplied = controls.get("supplied_bindings", {})
    if not isinstance(supplied, dict) or set(supplied) - {task["id"] for task in tasks}:
        raise ValueError("supplied skills must bind exact selected task occurrences")
    for task in tasks:
        if task["id"] not in supplied:
            continue
        binding = supplied[task["id"]]
        if (not isinstance(binding, dict) or set(binding) != {"binding", "sha256", "name", "definition_digest"}
                or any(not isinstance(binding[key], str) or not re.fullmatch(r"[a-f0-9]{64}", binding[key])
                       for key in ("binding", "sha256", "definition_digest"))
                or not isinstance(binding["name"], str) or not binding["name"]):
            raise ValueError("malformed admitted supplied-skill binding")
        task["supplied_skill"] = binding
        task["definition_digest"] = binding["definition_digest"]
    options_of({"settings": controls.get("settings", {})})
    plan = {"format": FORMAT, "mode": mode, "logical_run": logical_run, "pr": pr, "instructions": instructions,
            "options": options, "settings": controls.get("settings", {}),
            # Only an address session receives them (app.prepare_claim); absent when none are configured.
            **({"validation_commands": validation} if validation else {}),
            "runtime": {"execution_fingerprint": execution_fingerprint}, "execution_fingerprint": execution_fingerprint, "turns": turns,
            "authorizations": authorizations, "limits": limits, "tasks": tasks, "stages": stages,
            "resources": {}, "definitions": {key: hashlib.sha256(value).hexdigest() for key, value in definitions.items()},
            # Ordered by stable occurrence, so reordering reviewers keeps the round.
            "review_contract": digest(sorted((task for task in tasks if task["kind"] in {"review", "verification"}),
                                             key=lambda task: task["id"]))}
    if issue_subject is not None:
        plan.update(kind=issue.KIND, repository=issue_subject["repository"], issue_request=request,
                    issue_subject=issue_subject)
    if drafting_subject is not None:
        plan["target"] = drafting_subject["target"]
    if repository_issue_subject is not None:
        plan['target'] = repository_issue_subject['target']
        host, owner, name = plan['target']['repository'].split('/')
        plan['repository'] = dict(host=host, owner=owner, name=name)
    if "assignment_contract" in controls:
        plan["assignment_contract"] = assignment_contract
    if assignment_contract == CONTRACT:
        if entry:
            raise ValueError("strict assignment contract is declared only by dk-pr-fix")
        for task in tasks:
            task["assignment_contract"] = CONTRACT
    validate_plan(plan)
    if assignment_contract == CONTRACT:
        state_directory(root, create=True)
        with Ledger(root, logical_run, pr["url"]):
            pass
    source = Path(__file__).resolve().parent.parent
    plan["helper_manifest"] = _helper_manifest(source)
    for task in tasks:
        task["implementation"] = digest(plan["helper_manifest"])
        task["runtime_fingerprint"] = execution_fingerprint
    if options.get("before_cycle") or options.get("after_cycle"):
        raise ValueError("portable cycle hooks require explicit task placement; legacy hook stores are not imported")
    from .capture import resource_digests
    plan["resources"] = resource_digests(root, controls.get("resources", []))
    if any(name not in plan["resources"] for task in tasks for name in task["resources"]):
        raise ValueError("adapter resource is undeclared")
    for number, stage in enumerate(stages, 1):
        stage["id"] = "stage_" + str(number)
    # Bound selected plan size separately from the runtime worker budget.
    # Conditional CI repairs and publication audiences do not reserve workers here.
    selection_weight_per_cycle = sum(sum(len(group["tasks"]) for group in stage["groups"]) + (2 if stage["review"] else 0)
                           if stage["kind"] in {"tasks", "reviews", "alternatives"} else
                           1 if stage["kind"] == "ci" else 0 for stage in stages) + len(responder)
    selection_weight = selection_weight_per_cycle * limits["review_cycles"] + (1 if "merge" in authorizations else 0)
    if len(tasks) > 40 or selection_weight > 64:
        raise ValueError("portable plan exceeds bounded selection size")
    if any(task["writes"] for task in tasks):
        _validate_commit_identity(root)
    from .capture import GitHub, capture
    if repository_issue_subject is not None:
        plan['snapshot'] = remote_issue.capture(root, provider, {**plan, '_resources': controls.get('resources', [])})
    elif drafting_subject is not None:
        plan["snapshot"] = local.capture(root, {**plan, "_resources": controls.get("resources", [])})
    elif issue_subject is None:
        provider = provider or GitHub(root)
        # dk-commit-message drafts the checkout's uncommitted changes; every other plan starts clean.
        plan["snapshot"] = capture(root, provider, plan, clean=entry != "dk-commit-message")
    else:
        plan["snapshot"] = issue.capture(root, controls)
    if "continuations" in request:
        with Ledger(root, logical_run, pr["url"]) as ledger:
            ledger.extend_many(grants)
    plan["fingerprint"] = digest(plan)
    if issue_subject is not None:
        issue.validate_plan(root, plan, execution_fingerprint)
    if drafting_subject is not None:
        local.validate_plan(root, plan, execution_fingerprint)
    if repository_issue_subject is not None:
        remote_issue.validate_plan(root, provider, plan, execution_fingerprint)
        state_directory(root, create=True)
    plan_reference = artifact(root, plan)
    if issue_subject is not None or drafting_subject is not None or repository_issue_subject is not None:
        from .core import ledger_path
        directory = state_directory(root, create=True)
        existed = os.path.lexists(ledger_path(directory, logical_run))
        with Ledger(root, logical_run, None, journal_mode="DELETE" if drafting_subject is not None or repository_issue_subject is not None else "WAL") as ledger:
            if repository_issue_subject is not None:
                remote_issue.bind(ledger, plan, plan_reference, existed=existed)
            elif drafting_subject is not None:
                local.bind(ledger, plan, plan_reference, existed=existed)
            else:
                issue.bind(ledger, plan, plan_reference, existed=existed)
    return {"logical_run": logical_run, "plan": plan_reference, "stages": stages,
            "limits": limits, "turns": turns, "merge_authorized": "merge" in authorizations,
            # Incoming review's verified findings; publication still rechecks both at dispatch.
            "findings_authorized": mode == "review" and "post_findings" in authorizations
                                   and permissions.get("post_findings") is True,
            # A separately authorized approval of a current clean review; approval_proposal rechecks it.
            "approval_authorized": mode == "review" and "approve_pr" in authorizations
                                   and permissions.get("approve_pr") is True,
            # A separately authorized fork workflow approval (#35); never implied by the two above or merge.
            "fork_ci_authorized": mode == "review" and "approve_fork_ci" in authorizations
                                  and permissions.get("approve_fork_ci") is True,
            # Automatic reruns of diagnosed unrelated retryable failures (#35, ci-pass.yml).
            "recovery_authorized": recovery}
