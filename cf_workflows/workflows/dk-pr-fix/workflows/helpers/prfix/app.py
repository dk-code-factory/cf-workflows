"""One operation per helper invocation; YAML owns all stage and retry order."""

import json
import os
from pathlib import Path
import re
import subprocess

from .core import (FORMAT, GENERATED, Ledger, artifact, auth, bounded_json,
                   canonical, digest, read_artifact, text, writer_lease)


def git(root, *args, check=True):
    from . import issue_deadline
    if issue_deadline.end() is not None:
        from .capture import run
        return run(root, ["git", "-C", str(root), *args], timeout=issue_deadline.remaining(60),
                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    from . import capture
    if capture._READ_END.get() is not None:
        try:
            return capture.run(root, ["git", "-C", str(root), *args], timeout=60,
                               limit=16 << 20,
                               env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        except capture.CommandFailed as error:
            if check:
                # The scoped transport retains bounded stdout but deliberately
                # drops possibly credential-bearing stderr, as capture.run does.
                raise ValueError("Git command failed: " + str(error)) from None
            return error.stdout
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                            timeout=60, check=False,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if len(result.stdout) > 16 << 20 or len(result.stderr) > 1 << 20:
        raise ValueError("Git output exceeds byte limit")
    if check and result.returncode:
        raise ValueError("Git command failed: " + result.stderr.decode(errors="replace")[:4096])
    return result.stdout


def _repository_target(value):
    """Select one of the two closed repository target contracts."""
    target = value.get("target")
    if not isinstance(target, dict):
        raise ValueError("repository target must be an object")
    if target.get("kind") == "repository_drafting":
        from . import repository_drafting as module
    elif target.get("kind") == "repository_issue":
        from . import repository_issue as module
    else:
        raise ValueError("unsupported repository target kind")
    module.validate_target(target)
    return module


def load_plan(root, reference):
    plan = read_artifact(root, reference)
    if plan.get("format") != FORMAT:
        raise ValueError("unsupported application plan")
    if plan.get("fingerprint") != digest({k: v for k, v in plan.items() if k != "fingerprint"}):
        raise ValueError("plan fingerprint differs")
    if "target" in plan:
        _repository_target(plan)._validate_immutable(root, plan, plan.get("execution_fingerprint"))
    from .initial_candidate import validate_plan
    validate_plan(plan)
    return plan


def source_file(root, name):
    relative = Path(text(name, "source path"))
    if (relative.is_absolute() or ".." in relative.parts or not relative.parts
            or relative.parts[0] in {".git", ".agent-workflow"}
            or relative.is_relative_to(Path(GENERATED))):
        raise ValueError("source path outside the reviewed workspace")
    path = Path(root) / relative
    for parent in [path, *path.parents]:
        if parent == Path(root):
            break
        if parent.is_symlink():
            raise ValueError("source evidence must not traverse symlinks")
    if not path.is_file() or path.stat().st_size > 4 << 20:
        raise ValueError("source evidence must name a regular file of at most 4 MiB")
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def decode_native_report(report):
    """Decode open-ended fields from the strict native wire schema.

    Codex requires closed objects whose properties are all required. Task-specific
    deliverables and publication payloads have open-ended keys, so only those
    fields use JSON strings on the wire. Existing retained object reports keep
    their original representation and are accepted unchanged.
    """
    def object_field(value, name):
        try:
            value = bounded_json(value) if isinstance(value, str) else value
            # Parsing can produce nonfinite floats or unpaired surrogates.
            # Check serialization while the original wire report is retained.
            canonical(value)
        except (ValueError, RecursionError) as error:
            raise ReportContractError("native " + name + " must encode a bounded JSON object: " + str(error)) from error
        if not isinstance(value, dict):
            raise ReportContractError("native " + name + " must encode an object")
        return value

    decoded = dict(report)
    for key in ("commit_message", "audience", "deliverables"):
        if decoded.get(key) is None:
            decoded.pop(key, None)
    operations = decoded.get("operations", [])
    if "operations" in decoded and isinstance(operations, list):
        decoded["operations"] = []
        for value in operations:
            decoded["operations"].append(object_field(value, "publication operation"))
    deliverables = decoded.get("deliverables")
    if isinstance(deliverables, str):
        decoded["deliverables"] = object_field(deliverables, "deliverables")
    return decoded


def verify_evidence(root, report):
    evidence = report.get("evidence")
    if not isinstance(evidence, list) or not evidence or len(evidence) > 128:
        raise ValueError("a report needs bounded source evidence")
    identities = set()
    for item in evidence:
        if not isinstance(item, dict) or set(item) != {"id", "path", "sha256"}:
            raise ValueError("evidence needs id, path and sha256")
        key = text(item["id"], "evidence ID")
        if key in identities or item["sha256"] != source_file(root, item["path"]):
            raise ValueError("duplicate or changed source evidence")
        identities.add(key)
    return identities


class ReportContractError(ValueError):
    """An invalid report grants no coverage and needs a bounded correction."""


class ChecklistContractError(ReportContractError):
    """A bounded same-session correction can repair the checklist envelope."""


def verify_findings(report, identities):
    findings = report.get("findings", [])
    if not isinstance(findings, list) or len(findings) > 128:
        raise ValueError("invalid findings")
    seen = set()
    for finding in findings:
        key = text(finding.get("id"), "finding ID")
        text(finding.get("text"), "finding text")
        if key in seen or not finding.get("sources") or any(ref not in identities for ref in finding["sources"]):
            raise ValueError("finding sources do not name verified evidence")
        seen.add(key)


def verify_report(root, task, report):
    if not isinstance(report, dict) or type(report.get("complete")) is not bool:
        raise ValueError("report must declare boolean complete")
    if len(canonical(report)) > 512 << 10:
        raise ValueError("report exceeds application byte limit")
    identities = verify_evidence(root, report)
    verify_findings(report, identities)
    blockers = report.get("blockers", [])
    if not isinstance(blockers, list) or any(not isinstance(item, str) for item in blockers):
        raise ValueError("invalid blocker list")
    checks = report.get("checklist")
    if not isinstance(checks, list):
        raise ChecklistContractError("report checklist missing")
    expected = {item["id"] for item in task["checklist"]}
    observed = set()
    all_complete = True
    for check in checks:
        if not isinstance(check, dict) or check.get("id") not in expected or check["id"] in observed:
            raise ChecklistContractError("unknown or duplicate checklist item; return only assigned IDs")
        observed.add(check["id"])
        if check.get("status") not in {"completed", "incomplete"}:
            raise ChecklistContractError("invalid checklist disposition")
        references = check.get("evidence", [])
        if (not isinstance(references, list) or any(ref not in identities for ref in references)
                or check["status"] == "completed" and not references):
            raise ChecklistContractError("checklist evidence does not name verified source evidence")
        all_complete = all_complete and check["status"] == "completed"
    if observed != expected:
        raise ChecklistContractError("report does not account for its exact assigned checklist")
    return report["complete"] and all_complete and not blockers


def _task(plan, key):
    matches = [task for task in plan["tasks"] if task["id"] == key]
    if len(matches) != 1:
        raise ValueError("task is outside admitted plan")
    return matches[0]


def _snapshot(root, provider, plan):
    if "target" in plan:
        repository = _repository_target(plan)
        repository._validate_immutable(root, plan, plan.get("execution_fingerprint"))
        active = {**plan, "_resources": list(plan.get("resources", {}))}
        snapshot = (repository.capture(root, provider, active) if plan["target"]["kind"] == "repository_issue"
                    else repository.capture(root, active))
        if snapshot["resource_digests"] != plan["resources"] or snapshot["definitions"] != plan["definitions"]:
            raise ValueError("repository drafting resource or definition binding changed")
        return snapshot
    from .capture import capture
    current = git(root, "rev-parse", "HEAD").decode().strip()
    chain = [current]
    with Ledger(root, plan["logical_run"], plan["pr"]["url"], read_only=True) as ledger:
        # The controlled commits below the local head and the PR revision they
        # were built on. A PR head merely older than that revision is not on it.
        while len(chain) <= 256:
            known = ledger.db.execute("SELECT parent FROM local_commits WHERE head=? AND state='completed'",
                                      (chain[-1],)).fetchone()
            if not known:
                break
            chain.append(known["parent"])
    active = dict(plan)
    if len(chain) > 1:
        active["allow_local_head"] = current
        active["local_chain"] = chain
    from . import splitting
    if splitting.occurrence(plan) is not None:
        # The revisions an applied splitting operation of this run moved the checkout from (splitting.py).
        moved = splitting.origins(root, plan, current)
        if moved:
            active["allow_split_head"] = current
            active["split_origins"] = moved
    snapshot = capture(root, provider, active)
    if getattr(provider, "last_capture", None) is not None and not getattr(provider, "read_only", False):
        snapshot["evidence_reference"] = artifact(root, provider.last_capture)
    from . import decisions
    if decisions.occurrence(plan) is not None:
        snapshot['decision_issues'] = decisions.capture_issues(provider, plan['pr'], snapshot['identities']['metadata_head'])
    return snapshot


# Waits for PR metadata to reach one pinned Git revision. The allowance is
# retained per pinned revision in the logical run's ledger; only an explicit
# continuation for ``identity-reconciliation:<pin>`` adds capacity.
RECONCILIATION_ATTEMPTS = 5


class ProvisionalIdentity(ValueError):
    """An external effect needs PR metadata that agrees with the analyzed revision."""


def require_current(snapshot, action):
    identities = snapshot["identities"]
    if not identities["current"]:
        raise ProvisionalIdentity(action + " is withheld while analysis is provisional: PR metadata reports "
                                  + identities["metadata_head"] + " but the pinned Git revision is " + identities["pin"])


def reconciliation(ledger, identities):
    """Retained wait allowance for one pinned revision: consumed, ceiling, exhausted."""
    name = "identity-reconciliation:" + identities["pin"]
    used = ledger.db.execute("SELECT COALESCE(SUM(amount),0) FROM reservations WHERE name=?", (name,)).fetchone()[0]
    original = ledger.db.execute("SELECT limit_value FROM reservations WHERE name=? ORDER BY rowid LIMIT 1",
                                 (name,)).fetchone()
    limit = (min(original[0], RECONCILIATION_ATTEMPTS) if original else RECONCILIATION_ATTEMPTS) + ledger.granted(name)
    return {"allowance": name, "attempts": used, "limit": limit, "exhausted": used >= limit}


def provisional(snapshot):
    """The report's provisional record: the pinned revision and mismatched identities."""
    identities = snapshot["identities"]
    if identities["current"]:
        return {"provisional": False}
    return {"provisional": True, "reason": identities["reason"], "pin": identities["pin"],
            "mismatched": {"head": {"metadata": identities["metadata_head"], "git": identities["git_head"]}}}


def alignment(root, provider, ledger, plan, inputs):
    """Observe whether PR metadata reached the pinned revision; optionally wait once.

    A wait reserves one unit of the pinned revision's retained allowance under
    this engine operation's identity, so replay after response loss, a new
    run or a new session never consumes twice or resets the count. An
    exhausted allowance stops waiting; provisional analysis stays retained and
    external effects stay withheld.
    """
    snapshot = _snapshot(root, provider, plan)
    identities = snapshot["identities"]
    result = {"current": identities["current"], "identities": identities, "provisional": provisional(snapshot),
              "waiting": False, "exhausted": False}
    if identities["current"]:
        return result
    state = reconciliation(ledger, identities)
    if inputs.get("wait") is True and not state["exhausted"]:
        ledger.reserve(state["allowance"], text(inputs.get("_operation"), "engine operation"), RECONCILIATION_ATTEMPTS)
        state = reconciliation(ledger, identities)
        result["waiting"] = True
    result.update(reconciliation=state, exhausted=state["exhausted"] and not result["waiting"])
    return result


def alignment_gate(root, plan, snapshot):
    """The current-alignment gate over this PR's retained alternatives analysis (#23).

    The alternatives entries keep one branch record per PR in the state namespace
    (prfix/alignment.py). Without one, no analysis was settled for this PR and
    review is not gated. With one, the gate reads it, read-only, at the analyzed
    revision: it never starts, repeats or authorizes an architectural stage, and
    a later head only needs a refreshed alignment, never an old rejection
    receipt. The installed workflow holds no alignment evidence of its own, so
    the retained alignment's inputs stand. Review stays gated (``gated``) while
    the plan selects review and the gate does not release it; no outcome is a
    clean review or readiness.
    """
    if "target" in plan:
        return _repository_target(plan).alignment(plan, snapshot)
    from . import alignment as records
    from .core import state_directory
    run = records.pr_run(plan["pr"]["url"])
    path = records.ledger_path(state_directory(root), run)
    reviewing = any(task["kind"] == "review" for task in plan["tasks"])
    base = {"retained": False, "outcome": "no_analysis", "release": None, "gated": False,
            "clean_review": False, "ready": False}
    if not os.path.lexists(path):
        return base
    try:
        with records.Records.open(path, logical_run=run, pr_url=plan["pr"]["url"]) as ledger:
            result = records.gate(ledger, head=snapshot["head"], inputs=None, identities=snapshot["identities"],
                                  account="run-" + digest(plan["logical_run"])[:24])
    except records.AlignmentError as error:
        raise ValueError("retained alternatives analysis is unreadable: " + str(error)) from error
    return {**result, "retained": True, "gated": reviewing and not result["release"]}


def _fingerprint(snapshot, task, ledger=None):
    if snapshot.get("kind") in {"repository_drafting_snapshot", "repository_issue_snapshot"}:
        repository = _repository_target(snapshot)
        if snapshot["kind"] != snapshot["target"]["kind"] + "_snapshot":
            raise ValueError("repository snapshot and target kinds differ")
        return (repository.fingerprint(snapshot, task) if snapshot["kind"] == "repository_issue_snapshot"
                else digest([snapshot, task]))
    from .initial_candidate import CONTRACT, version
    contract = version(task.get("assignment_contract", "legacy"))
    from .capture import fingerprint
    from . import decisions
    if decisions.role(task):
        # Discussion, request, guidance, settings and answers; never the diff (decisions.py).
        return decisions.binding(snapshot, task, ledger)
    from . import alternatives
    if alternatives.role(task):
        # The record's settled stages at the analyzed head (alternatives.py); never a session report.
        return alternatives.binding(ledger, snapshot, task)
    from . import splitting
    split = splitting.binding(ledger, task, snapshot)
    if split is not None:
        # dk-pr-split's own applied split keeps the assessment it records current (splitting.py).
        return split
    result = fingerprint(snapshot, task)
    if ledger is not None and task["kind"] in {"verification", "fix"} and task["id"] != "ci_repair":
        originals = candidates(ledger.root, ledger, None)
        # An empty verification adds no finding verdict and must not invalidate
        # earlier fixes while the reviewed source and original findings agree.
        verification = [dict(row) for row in ledger.db.execute(
            "SELECT reference,report FROM accepted_reports WHERE kind='verification' ORDER BY rowid")] if task["kind"] == "fix" and originals else []
        result = digest([result, originals, verification])
    from . import ci_retry
    if ledger is not None and ci_retry.role(task):
        # A diagnosis covers the exact failed observation it was handed; a newer one needs a fresh one.
        result = digest([result, {"ci": ci_retry.binding(ledger)}])
    if ledger is not None and task["kind"] in decisions.DEPENDENT:
        # A dependent occurrence covers the reconciliation it was handed; a refreshed one runs it again.
        handed = decisions.reference(ledger)
        if handed is not None:
            result = digest([result, {"decisions": handed}])
    if ledger is not None and task.get("alternatives_handoff"):
        # A composed fix occurrence covers the alternatives handoff it was handed (alternatives.py).
        result = digest([result, {"alternatives": alternatives.reference(ledger, task, snapshot)}])
    return digest([CONTRACT, result]) if contract == CONTRACT else result


def _claims(ledger, task=None):
    query = "SELECT * FROM claims"
    params = ()
    if task:
        query += " WHERE task=?"
        params = (task,)
    return [dict(row) for row in ledger.db.execute(query + " ORDER BY rowid", params)]


def _current(ledger, snapshot, task):
    if snapshot.get("kind") in {"repository_drafting_snapshot", "repository_issue_snapshot"}:
        repository = _repository_target(snapshot)
        if snapshot["kind"] != snapshot["target"]["kind"] + "_snapshot":
            raise ValueError("repository snapshot and target kinds differ")
        return repository.current(ledger, snapshot, task)
    wanted = _fingerprint(snapshot, task, ledger)
    from . import decisions
    if decisions.role(task):
        latest, _ = decisions._latest_accepted(ledger.root, ledger,
            {'logical_run': ledger.logical_run, 'pr': snapshot['pr']})
        return latest if latest and latest['task'] == task['id'] and latest['coverage'] == wanted else None
    rows = ledger.db.execute("SELECT * FROM claims WHERE task=? AND state='complete' AND coverage=? ORDER BY rowid DESC",
                             (task["id"], wanted)).fetchall()
    return dict(rows[0]) if rows else None


def candidates(root, ledger, plan):
    result = []
    for row in ledger.db.execute("SELECT s.claim_id,s.round,s.agent,s.report,c.task,c.assignment FROM submissions s JOIN claims c ON c.id=s.claim_id ORDER BY s.rowid"):
        task = read_artifact(root, row["assignment"])["task"]
        if task["kind"] not in {"review", "inspection"}:
            continue
        report = bounded_json(row["report"])
        value = {"claim": row["claim_id"], "agent": row["agent"], "round": row["round"], "report": report}
        reference = "artifacts/" + digest(value) + ".json"
        read_artifact(root, reference)
        for finding in report.get("findings", []):
            key = "finding_" + digest([row["claim_id"], finding["id"]])
            existing = next((f for f in result if f["id"] == key), None)
            if existing:
                if existing["text"] != finding["text"] or existing["sources"] != finding["sources"]:
                    raise ValueError("checklist continuation rewrote an original finding")
                continue
            result.append({**finding, "id": key,
                           "original_id": finding["id"], "report": reference,
                           "task": row["task"], "agent": row["agent"]})
    return result


def supersede(ledger, task, claim_id):
    """Let an explicit continuation replace one unfinished read-only claim.

    Without a retained grant for ``occurrence:<task>`` the original execution
    must resume. A grant extends history: the original claim, its rounds and
    failures stay retained as ``superseded`` and can no longer be accepted.
    Writers never qualify, because their unfinished edits share the Git index.
    """
    message = "unfinished logical claim for original task: resume its originating engine execution"
    if task["writes"]:
        raise ValueError(message)
    try:
        # A zero ceiling admits only granted capacity. The superseded claim is
        # the operation identity, so a lost response never consumes twice.
        ledger.reserve("occurrence:" + task["id"], claim_id, 0)
    except ValueError as error:
        if "exhausted" not in str(error):
            raise
        raise ValueError(message + " or grant an explicit continuation for occurrence:" + task["id"]) from None
    with ledger.transaction():
        ledger.db.execute("UPDATE claims SET state='superseded' WHERE id=? AND state IN ('claimed','incomplete')",
                          (claim_id,))


def _active(claim):
    if claim["state"] == "superseded":
        raise ValueError("claim was superseded by an explicit continuation; its original results remain retained")
    return claim


def _initial_assignment(root, provider, ledger, plan, task, snapshot, payload, key, invocation, record=None):
    from . import prose
    # Fresh reviewers receive frozen source/specification/discussion, never
    # hypotheses from earlier or sibling reviewers. Verification and fixing
    # retain the original findings and their identities below.
    findings = [] if task["kind"] == "review" else candidates(root, ledger, plan)
    if task["id"] == "finding_fix":
        verdicts = {}
        for row in ledger.db.execute("SELECT report FROM accepted_reports WHERE kind='verification' ORDER BY rowid"):
            for disposition in bounded_json(row["report"]).get("dispositions", []):
                verdicts[disposition["finding_id"]] = disposition["status"]
        findings = [finding for finding in findings if verdicts.get(finding["id"]) == "confirmed"]
    existing_fixes = {finding["id"]: retained for finding in findings
                      if task["kind"] == "fix"
                      and (retained := _retained_fix(root, ledger, finding["id"]))}
    assignment = {"format": FORMAT, "claim": key, "task": task,
                  "snapshot": snapshot, "instructions": plan["instructions"],
                  "settings": plan.get("settings", {}), "findings": findings,
                  "verified_existing_fixes": existing_fixes,
                  "payload": payload,
                  "invocation": invocation,
                  "authorization": plan.get("authorizations", {}),
                  "report_contract": "Source evidence is {id,path,sha256}; path must name a current regular repository "
                  "source file, relative to the workspace (for example AGENTS.md or the reviewed code). "
                  "Never put .agent-workflow, .git, generated workflow files or "
                  "absolute paths in evidence. Retained snapshot/artifact references are context, "
                  "not source evidence; cite them in deliverables instead. Checklist evidence names "
                  "only verified source evidence IDs. Return exactly the assigned checklist IDs, "
                  "without extra items; put required test results and supplemental checks in deliverables. "
                  "Do not publish, commit, coordinate stages or start provider processes. "
                  "Keep original finding IDs in dispositions. Disposition sources must name only evidence "
                  "IDs from this report; preserve original report/artifact references in deliverables. "
                  "A fixed disposition without new changes requires verified_existing_fixes for that "
                  "original finding: the earlier controlled fix commit must remain an ancestor and "
                  "all its changed source bytes must remain intact. Do not make redundant edits."}
    if record is not None:
        # The bounded prose procedure (prose.py): candidate units, write scope and report contract.
        assignment["prose"] = record
        assignment["prose_contract"] = prose.report_contract(prose.entry(task))
    if task["kind"] == "review":
        # findings.py publishes only at the location a finding actually names.
        assignment["location_contract"] = (
            "Give each finding its actual location: {kind:diff,path,line,side} for a line of the PR diff "
            "(side RIGHT for the new file, LEFT for the old), {kind:file,path,line} for another line of the "
            "head revision, {kind:commit_message,commit} for a PR commit's message, or {kind:pr_title} / "
            "{kind:pr_description}. Use null for fields a kind does not use. Never name a nearby changed line "
            "instead of the real location, and keep local paths and workflow diagnostics out of finding text.")
    from .preferences import handoff
    handed_preferences = handoff(task, lambda: snapshot["paths"])
    if handed_preferences is not None:
        # Accepted scoped preferences narrowed to this occurrence's mode and captured paths (preferences.py).
        assignment["preferences"] = handed_preferences
    return assignment


def _candidate_matches(root, ledger, task, current, candidate, *, plan=None):
    from . import initial_candidate
    assignment = read_artifact(root, current["assignment"])
    retained = assignment.pop("initial_candidate", None)
    if not isinstance(retained, dict) or set(retained) != {"version", "digest", "turns"} or retained["version"] != initial_candidate.CONTRACT:
        return False
    previous = initial_candidate.render(assignment, turns=retained["turns"])
    if previous is not None:
        from . import initial_runtime
        initial_runtime.validate(root, assignment, previous, plan)
    if previous is None or retained["digest"] != digest(previous) or canonical(previous) != canonical(candidate):
        return False
    wrapper = read_artifact(root, current["report"])
    accepted = ledger.db.execute("SELECT * FROM accepted_reports WHERE reference=?", (current["report"],)).fetchone()
    submission = ledger.db.execute("SELECT agent,report FROM submissions WHERE claim_id=? AND round=?",
                                   (current["id"], wrapper.get("round"))).fetchone()
    if (assignment["claim"] != current["id"] or not accepted or wrapper.get("claim") != current["id"]
            or wrapper.get("agent") != current["agent"] or wrapper.get("report") != bounded_json(accepted["report"])
            or accepted["task"] != task["id"] or accepted["kind"] != task["kind"]
            or accepted["agent"] != current["agent"] or accepted["fingerprint"] != current["coverage"]
            or not submission or submission["agent"] != current["agent"] or submission["report"] != accepted["report"]):
        raise ValueError("accepted initial candidate lost its original native evidence")
    return True


def _claim_route(ledger, plan, task, fingerprint):
    invocation = ledger.db.execute("SELECT count(*) FROM claims WHERE task=?", (task["id"],)).fetchone()[0]
    fingerprint = digest([fingerprint, invocation])
    key = "claim_" + digest([plan["logical_run"], task["id"], fingerprint, invocation])
    return invocation, fingerprint, key


def prepare_claim(root, provider, ledger, plan, inputs, *, runtime_port=None, _ordinary_claim=None, _ordinary_source=None, _audience_snapshot=None):
    from . import initial_candidate
    contract = initial_candidate.validate_plan(plan)
    task = _task(plan, inputs["task"])
    from . import native_controls
    ordinary = baseline = None
    if _ordinary_source is not None:
        from . import ordinary_baseline
        if _ordinary_claim is not None:
            raise ValueError('ordinary claim permits cannot be combined')
        baseline = ordinary_baseline._validate(_ordinary_source, root, ledger, plan, task, inputs)
    if _ordinary_claim is not None:
        from . import ordinary_claim, selected_claim
        if type(_ordinary_claim) is selected_claim._Intent:
            ordinary = selected_claim._validate(_ordinary_claim, root, ledger, plan, task, inputs)
        else:
            ordinary = ordinary_claim._validate(_ordinary_claim, root, ledger, plan, task, inputs)
    elif baseline is None:
        mounted_controls = native_controls.inspection_only()
        if mounted_controls or 'agent' in task or 'native_control' in task:
            if 'agent' in task or 'native_control' in task:
                native_controls.validate_task(task)
            raise ValueError('controlled execution remains HOLD pending native applied-evidence proof')
    from . import alternatives
    if alternatives.role(task):
        raise ValueError("an alternatives occurrence runs only through its staged procedure (alternatives.yml)")
    supported = initial_candidate.supports(plan, task, inputs)
    if contract == initial_candidate.CONTRACT and not supported:
        raise ValueError("unsupported strict initial assignment context")
    if supported and 'turns' in inputs and (type(inputs['turns']) is not int or inputs['turns'] != plan['turns']):
        raise ValueError('task native turns differ from strict plan/candidate')
    if _audience_snapshot is not None and (task["kind"] != "publication_audience" or task["writes"]):
        raise ValueError("shared audience observation requires its exact read-only publication task")
    snapshot = (ordinary.snapshot() if ordinary is not None else
                _audience_snapshot if _audience_snapshot is not None else _snapshot(root, provider, plan))
    if baseline is not None:
        baseline.check_snapshot(snapshot)
    payload = inputs.get("payload", {})
    candidate_assignment = candidate = None
    if supported:
        candidate_assignment = _initial_assignment(root, provider, ledger, plan, task, snapshot, payload, "", 0)
        candidate = initial_candidate.render(candidate_assignment, turns=plan["turns"])
        if candidate is None:
            raise ValueError("unsupported strict initial assignment context")
    fingerprint = digest([_fingerprint(snapshot, task, ledger), payload]) if payload else _fingerprint(snapshot, task, ledger)
    unfinished = ledger.db.execute("SELECT id FROM claims WHERE task=? AND state IN ('claimed','incomplete') LIMIT 1", (task["id"],)).fetchone()
    if unfinished:
        supersede(ledger, task, unfinished["id"])
    # Inspect a prospective miss without minting a claim/reservation. Legacy
    # and unavailable private routes keep the original lookup/delivery behavior.
    prospective = ordinary is None and candidate is not None and runtime_port is not None and 'turns' in inputs
    verified = None
    if prospective:
        invocation, fingerprint, key = _claim_route(ledger, plan, task, fingerprint)
        from . import initial_runtime
        verified = initial_runtime.inspect(runtime_port, inputs.get('plan'), key, candidate, plan, task, snapshot, inputs)
    from .initial_reuse import resolve
    current = None
    if ordinary is None and task.get("cacheable", True):
        current = resolve(root, provider, ledger, plan, task, snapshot, inputs,
                          runtime_port=runtime_port, candidate=candidate, verified=verified, allow_scoped=not unfinished)
    if current and "target" in plan:
        original = read_artifact(root, current["assignment"])
        if original["payload"] != payload:
            current = None
    if current:
        result = {"claim": current["id"], "invoke": False, "complete": True,
                  "definition": task["definition"], "prompt": "", "task_input": {}, "report": current["report"]}
        if baseline is not None:
            baseline.cached(current, result)
        return result
    if not prospective:
        invocation, fingerprint, key = _claim_route(ledger, plan, task, fingerprint)
    elif ledger.db.execute("SELECT count(*) FROM claims WHERE task=?", (task["id"],)).fetchone()[0] != invocation:
        raise ValueError('prospective native claim routing changed during inspection')
    from . import prose
    record = prose.plan(root, ledger, plan, task, snapshot) if prose.entry(task) else None
    if record is not None and not record["writes"]:
        # No changed prose since the last accepted output: the occurrence completes without a session.
        return _prose_settled(root, ledger, plan, task, snapshot, key, fingerprint, record)
    writer_lease(root, plan["logical_run"], key)
    assignment = candidate_assignment if candidate is not None else _initial_assignment(
        root, provider, ledger, plan, task, snapshot, payload, key, invocation, record)
    assignment["claim"], assignment["invocation"] = key, invocation
    from . import decisions
    if decisions.role(task):
        # Sources, retained and affected decisions, prompts and the result contract (decisions.py).
        assignment["decisions"] = decisions.context(root, provider, ledger, plan, task, snapshot=snapshot)
    elif task["kind"] in decisions.DEPENDENT and decisions.occurrence(plan) is not None:
        handed = decisions.handoff(root, ledger, plan)
        if handed is not None and handed["dependent_work"] == "blocked" and task["writes"]:
            raise ValueError("dependent implementation is blocked by unresolved decisions; answer the open "
                             "decision gate first")
        assignment["decisions"] = handed
    if task.get("alternatives_handoff"):
        # The settled choices, current alignment and required changes of the composed analysis.
        handed = alternatives.handed(root, ledger, plan, snapshot)
        if handed is None and task["writes"]:
            raise ValueError("dependent implementation needs the settled alternatives analysis first")
        assignment["alternatives"] = handed
    from . import drafting
    if drafting.role(task):
        # Read-only evidence, the governing template or fallback sections and the draft contract (drafting.py).
        try:
            assignment["drafting"] = drafting.context(root, provider, plan, task, snapshot)
        except drafting.Blocked as error:
            raise ValueError("drafting evidence unavailable: " + str(error)) from None
    from . import ci_retry
    if ci_retry.role(task):
        # Every failed run attempt of the current head's failed observation, its failed jobs
        # and their bounded failed-step logs (ci_retry.py).
        require_current(snapshot, "CI diagnosis")
        try:
            assignment["ci_diagnosis"] = ci_retry.context(root, provider, ledger, plan, snapshot)
        except ci_retry.Undiagnosable as error:
            # Nothing diagnosable (only non-Actions checks, moved attempts, oversized inventories
            # or evidence): the optional occurrence settles as failed without a session, so
            # ci-pass.yml skips recovery and the failure reaches ci_repair as without the grant.
            return _ci_diagnosis_blocked(root, ledger, plan, task, snapshot, key, fingerprint, str(error))
        except ci_retry.Blocked as error:
            raise ValueError(str(error)) from None
    from . import splitting
    if splitting.role(task):
        # Read-only commit and scope evidence and the result contract (splitting.py).
        try:
            assignment["splitting"] = splitting.context(root, provider, plan, task, snapshot)
        except splitting.Blocked as error:
            raise ValueError("splitting evidence unavailable: " + str(error)) from None
    from .responses import context as feedback_context, role as feedback_role
    if feedback_role(task):
        # Feedback occurrences receive the retained assessments, so standalone and composed
        # runs keep request IDs and settled decisions and never implement or answer twice.
        # An address occurrence also gets the earlier controlled fixes still intact; only their
        # paths may back a fixed decision, and a fixed decision without one is implemented again.
        assignment["feedback"] = feedback_context(
            root, provider, plan, feedback_fixes(root, ledger) if feedback_role(task) == "address" else None)
        if feedback_role(task) == "address" and plan.get("validation_commands"):
            assignment["validation_commands"] = {"commands": plan["validation_commands"], "contract": VALIDATION_CONTRACT}
    if candidate is not None:
        assignment["initial_candidate"] = {"version": initial_candidate.CONTRACT, "digest": digest(candidate),
                                           "turns": candidate["turns"]}
    if verified is not None:
        # Re-render after assembly before any receipt/reservation is retained.
        # Only declared internal metadata is removed by the strict renderer.
        delivered = initial_candidate.render({name: value for name, value in assignment.items()
                                              if name != 'initial_candidate'}, turns=plan['turns'])
        if delivered is None or canonical(delivered) != canonical(candidate):
            raise ValueError('native candidate changed after runtime inspection')
        candidate = delivered
        if not initial_runtime.matches_delivery(verified, inputs['plan'], key, candidate):
            raise ValueError('native delivery differs from runtime inspection')
        assignment[initial_runtime.FIELD] = initial_runtime.retain(root, verified, candidate)
    reference = artifact(root, assignment)
    # Reviewers share each input-sensitive round. A fresh invocation of a
    # noncacheable reviewer consumes another round even when inputs are unchanged.
    # A new process, execution or generated plan never replenishes this ledger.
    # The round counts only this reviewer's live claims under the same inputs,
    # so reviewers whose claim histories differ (one refreshed alone, or one
    # continued after a superseded claim) still share one cycle per round.
    basis = None
    if task["kind"] == "review":
        basis = digest([plan["review_contract"],
                        [_fingerprint(snapshot, review) for review in sorted(plan["tasks"], key=lambda t: t["id"])
                         if review["kind"] == "review"]])
        round_number = ledger.db.execute(
            "SELECT count(*) FROM review_rounds r JOIN claims c ON c.id=r.claim_id "
            "WHERE r.task=? AND r.basis=? AND c.state!='superseded'", (task["id"], basis)).fetchone()[0]
        if ordinary is not None:
            ordinary.before_reserve(assignment, key, invocation)
        if baseline is not None:
            baseline.before_reserve(assignment, key, invocation)
        ledger.reserve("review_cycles", digest([basis, round_number]), plan["limits"]["review_cycles"])
    if task["id"] == "ci_repair":
        require_current(snapshot, "CI repair")
        latest =ledger.db.execute("SELECT * FROM ci_observations ORDER BY rowid DESC LIMIT 1").fetchone()
        if not latest or latest["head"] != snapshot["head"] or latest["status"] != "failed":
            raise ValueError("CI repair requires the current exact-head failed observation")
        cycle = inputs.get("cycle", 0)
        if type(cycle) is not int or cycle < 1:
            raise ValueError("CI repair needs its retained logical cycle")
        ledger.reserve("ci-repair:" + str(cycle), key, plan["limits"]["ci_repairs_per_cycle"])
        assignment["ci"] = bounded_json(latest["result"])
        reference = artifact(root, assignment)
    prompt = candidate["prompt"] if candidate is not None else initial_candidate.original_prompt(task)
    task_input = candidate["task_input"] if candidate is not None else assignment
    if len(prompt.encode()) + len(canonical(task_input)) > 900 << 10:
        raise ValueError("assignment exceeds native prompt allowance")
    if task["writes"]:
        writer_lease(root, plan["logical_run"], key, acquire=True)
    with ledger.transaction():
        if ordinary is not None:
            ordinary.before_insert(assignment, key, invocation)
        if baseline is not None:
            baseline.before_insert(assignment, key, invocation)
        unfinished = ledger.db.execute("SELECT id FROM claims WHERE task=? AND state IN ('claimed','incomplete') LIMIT 1", (task["id"],)).fetchone()
        if unfinished:
            raise ValueError("unfinished logical claim for original task: resume its originating engine execution")
        if prospective and ledger.db.execute("SELECT count(*) FROM claims WHERE task=?", (task["id"],)).fetchone()[0] != invocation:
            raise ValueError('prospective native claim routing changed before insertion')
        old = ledger.db.execute("SELECT * FROM claims WHERE id=?", (key,)).fetchone()
        if old:
            # The original admitted agent step must resume the same session. A
            # replacement execution cannot re-dispatch an abandoned claim.
            raise ValueError("unfinished logical claim: resume its originating engine execution")
        ledger.db.execute("INSERT INTO claims(id,task,fingerprint,state,assignment) VALUES(?,?,?,?,?)",
                          (key, task["id"], fingerprint, "claimed", reference))
        if basis is not None:
            ledger.db.execute("INSERT INTO review_rounds VALUES(?,?,?)", (key, task["id"], basis))
        if ordinary is not None:
            ordinary.after_insert(assignment, key, invocation)
        if baseline is not None:
            baseline.after_insert(assignment, key, invocation)
    return {"claim": key, "invoke": True, "complete": False,
            "definition": ordinary.selector if ordinary is not None else candidate["definition"] if candidate is not None else task["definition"],
            "prompt": prompt, "task_input": task_input, "report": ""}


def _prose_settled(root, ledger, plan, task, snapshot, key, fingerprint, record):
    """Complete a prose occurrence that has no changed prose, with a helper record and no session."""
    assignment = artifact(root, {"format": FORMAT, "claim": key, "task": task, "snapshot": snapshot,
                                 "instructions": plan["instructions"], "prose": record})
    reference = artifact(root, {"claim": key, "agent": "", "round": 0, "report": None,
                                "prose": {"status": "reused", "units": {path: unit["mode"] for path, unit
                                                                        in sorted(record["units"].items())},
                                          "skipped": record["skipped"],
                                          "reference_verification_limits": record["reference_limits"]}})
    coverage = _fingerprint(snapshot, task, ledger)
    with ledger.transaction():
        if ledger.db.execute("SELECT 1 FROM claims WHERE id=?", (key,)).fetchone():
            raise ValueError("unfinished logical claim: resume its originating engine execution")
        ledger.db.execute("INSERT INTO claims(id,task,fingerprint,state,assignment,report,coverage) "
                          "VALUES(?,?,?,?,?,?,?)", (key, task["id"], fingerprint, "complete", assignment,
                                                    reference, coverage))
    return {"claim": key, "invoke": False, "complete": True,
            "definition": task["definition"], "prompt": "", "task_input": {}, "report": reference}


def _ci_diagnosis_blocked(root, ledger, plan, task, snapshot, key, fingerprint, reason):
    """Settle an undiagnosable CI failure as a failed optional occurrence, with its reason and no session."""
    assignment = artifact(root, {"format": FORMAT, "claim": key, "task": task, "snapshot": snapshot,
                                 "instructions": plan["instructions"], "ci_diagnosis_blocked": reason[:2000]})
    with ledger.transaction():
        if ledger.db.execute("SELECT 1 FROM claims WHERE id=?", (key,)).fetchone():
            raise ValueError("unfinished logical claim: resume its originating engine execution")
        ledger.db.execute("INSERT INTO claims(id,task,fingerprint,state,assignment) VALUES(?,?,?,?,?)",
                          (key, task["id"], fingerprint, "optional_failed", assignment))
    return {"claim": key, "invoke": False, "complete": False,
            "definition": task["definition"], "prompt": "", "task_input": {}, "report": ""}


def _claim(ledger, key):
    row = ledger.db.execute("SELECT * FROM claims WHERE id=?", (text(key, "claim"),)).fetchone()
    if not row:
        raise ValueError("claim is outside retained logical run")
    return dict(row)


def continuation_current(root, provider, ledger, plan, claim, assignment):
    task = assignment["task"]
    current = _snapshot(root, provider, plan)
    if task["writes"]:
        from .core import verify_writer_lease
        verify_writer_lease(root, plan["logical_run"], claim["id"])
        if any(current[key] != assignment["snapshot"][key] for key in ("head", "local_head")):
            return False
        # The original fenced writer keeps its unfinished edits. Governing
        # instructions, remote evidence and task resources still remain bound.
        current = {**current, **{key: assignment["snapshot"][key] for key in ("local_tree", "diff", "history")}}
    return _fingerprint(current, task, ledger) == _fingerprint(assignment["snapshot"], task, ledger)


def _retained_fix(root, ledger, finding_id):
    """Prove a prior accepted controlled fix is still present, without new edits."""
    head = git(root, "rev-parse", "HEAD").decode().strip()
    for row in ledger.db.execute("SELECT reference,report FROM accepted_reports WHERE kind='fix' ORDER BY rowid DESC"):
        report = bounded_json(row["report"])
        if not any(item.get("finding_id") == finding_id and item.get("status") == "fixed"
                   for item in report.get("dispositions", [])) or not report.get("changes"):
            continue
        wrapper = read_artifact(root, row["reference"])
        if wrapper.get("report") != report:
            raise ValueError("retained fix lost its accepted native report")
        commit = ledger.db.execute("SELECT head FROM local_commits WHERE id=? AND state='completed'",
                                   (wrapper["claim"],)).fetchone()
        if not commit or git(root, "merge-base", commit["head"], head, check=False).decode().strip() != commit["head"]:
            continue
        intact = True
        for change in report["changes"]:
            path = Path(root) / change["path"]
            if change["after"] is None:
                intact = intact and not (path.exists() or path.is_symlink())
            else:
                intact = intact and path.is_file() and source_file(root, change["path"]) == change["after"]
        if intact:
            return {"claim": wrapper["claim"], "report": row["reference"],
                    "head": commit["head"], "changes": report["changes"]}
    return None


VALIDATION_CONTRACT = (
    "After your changes and the relevant checks, run each configured validation command exactly as its argument "
    "array, without a shell, in the workspace. Report deliverables.validation_commands: one {argv, exit_code} per "
    "command, in the configured order. A complete report that changes files needs every command to exit 0. Never "
    "use these commands to launch Codex or Claude Code.")


def check_validation(plan, report):
    """A complete address report that changes files ran every configured validation command, all passing.

    The commands are the plan's exact argument arrays (dk-pr-feedback-address's
    additional_validation_commands); a report without changes implements nothing to validate.
    """
    commands = plan.get("validation_commands") or []
    if not commands or not report.get("changes"):
        return
    deliverables = report.get("deliverables")
    results = deliverables.get("validation_commands") if isinstance(deliverables, dict) else None
    if (not isinstance(results, list) or len(results) != len(commands)
            or any(not isinstance(result, dict) or set(result) != {"argv", "exit_code"} for result in results)):
        raise ReportContractError("deliverables.validation_commands must report {argv, exit_code} for each of the "
                                  f"{len(commands)} configured validation commands, in order")
    for number, (command, result) in enumerate(zip(commands, results), 1):
        if result["argv"] != command:
            raise ReportContractError(f"validation command {number} must run exactly its configured argument array")
        if type(result["exit_code"]) is not int:
            raise ReportContractError(f"validation command {number} needs an integer exit_code")
        if result["exit_code"] != 0:
            raise ReportContractError(f"validation command {number} failed with exit code {result['exit_code']}; "
                                      "fix the change or report the task incomplete")


def feedback_fixes(root, ledger):
    """{(source, request): paths} of accepted controlled feedback fixes still present.

    A fixed decision of an accepted fix report counts while its controlled commit remains
    an ancestor of the local head and no cited path that the report changed is back at its
    pre-fix bytes. A reset or force-push that drops the commit, or a revert of a path, drops
    the fix; a later commit that edits the fixed file further keeps it.
    """
    head = git(root, "rev-parse", "HEAD").decode().strip()
    result = {}
    for row in ledger.db.execute("SELECT reference,report FROM accepted_reports WHERE kind='fix' ORDER BY rowid"):
        report = bounded_json(row["report"])
        deliverables = report.get("deliverables")
        value = deliverables.get("feedback") if isinstance(deliverables, dict) else None
        if not report.get("changes") or not isinstance(value, dict):
            continue
        wrapper = read_artifact(root, row["reference"])
        commit = ledger.db.execute("SELECT head FROM local_commits WHERE id=? AND state='completed'",
                                   (wrapper.get("claim"),)).fetchone()
        if not commit or git(root, "merge-base", commit["head"], head, check=False).decode().strip() != commit["head"]:
            continue
        intact = set()
        for change in report["changes"]:
            path = Path(root) / change["path"]
            current = source_file(root, change["path"]) if path.is_file() and not path.is_symlink() else None
            if current != change["before"]:
                intact.add(change["path"])
        for assessment in value.get("assessments", []):
            for request in assessment.get("requests", []):
                paths = set(request.get("paths", []))
                if request.get("implementation") == "fixed" and paths and paths <= intact:
                    result[(assessment["source"], request["id"])] = paths
    return result


def _dispositions(root, ledger, plan, task, report, agent, assignment):
    original = assignment["findings"]
    if task["kind"] == "verification" and any(candidate["agent"] == agent for candidate in original):
        raise ValueError("finding verification must use an independent native agent")
    evidence_ids = {item["id"] for item in report["evidence"]}
    dispositions = report.get("dispositions", [])
    if not isinstance(dispositions, list) or any(not isinstance(item, dict) for item in dispositions):
        raise ReportContractError("dispositions must be an array of objects")
    for disposition in dispositions:
        sources = disposition.get("sources")
        if (not isinstance(sources, list) or not sources or
                any(not isinstance(source, str) or source not in evidence_ids for source in sources)):
            raise ReportContractError("disposition sources must name only evidence IDs in this report; "
                                      "retain original report/source references in deliverables")
    if task["kind"] == "verification":
        wanted = {finding["id"] for finding in original}
        observed = {}
        for disposition in report.get("dispositions", []):
            key = disposition.get("finding_id")
            if (key not in wanted or key in observed
                    or disposition.get("status") not in {"confirmed", "rejected"}
                    or not disposition.get("sources") or not disposition.get("reason")):
                raise ReportContractError("independent verification does not account for original finding")
            observed[key] = disposition
        if set(observed) != wanted:
            raise ReportContractError("independent verification omitted original findings")
    elif task["kind"] == "fix":
        wanted = {finding["id"] for finding in original}
        seen = set()
        for disposition in report.get("dispositions", []):
            key = disposition.get("finding_id")
            if key not in wanted or key in seen or not disposition.get("reason") or not disposition.get("sources"):
                raise ReportContractError("fix disposition does not name original finding and evidence")
            seen.add(key)
            status = disposition.get("status")
            if status in {"accepted", "deferred"}:
                authority = auth(disposition.get("authorization"))
                if authority != plan["authorizations"].get("finding:" + key):
                    raise ValueError("accepted/deferred finding needs exact retained user authority")
            elif status == "fixed":
                if not report.get("changes") and not _retained_fix(root, ledger, key):
                    raise ReportContractError("a fixed disposition needs verified code changes")
            elif status != "rejected":
                raise ReportContractError("unsupported finding disposition")
        if seen != wanted:
            raise ReportContractError("fix report omitted independently confirmed original findings")


def _preserve_rejected_findings(ledger, claim, report):
    current = {item["id"]: item for item in report.get("findings", [])}
    # A finding ID an accepted earlier round already submitted is held to that round instead
    # (_preserve_submitted_findings), so a rejected rewording of it never binds the correction.
    submitted = {finding["id"] for row in ledger.db.execute("SELECT report FROM submissions WHERE claim_id=?",
                                                            (claim["id"],))
                 for finding in bounded_json(row["report"]).get("findings", [])}
    for row in ledger.db.execute("SELECT report FROM report_rejections WHERE claim_id=?", (claim["id"],)):
        for original in bounded_json(row["report"]).get("findings", []):
            if original["id"] not in submitted and current.get(original["id"]) != original:
                raise ValueError("report correction lost or rewrote an original finding")


def _preserve_submitted_findings(ledger, claim, report, round_number):
    """A continuation of an accepted incomplete round keeps each earlier finding ID's text and sources.

    candidates() merges every submitted round by claim and finding ID, and submissions are
    immutable, so a rewording must be a correctable rejection here rather than a later failure.
    """
    current = {item["id"]: item for item in report.get("findings", [])}
    for row in ledger.db.execute("SELECT report FROM submissions WHERE claim_id=? AND round<?",
                                 (claim["id"], round_number)):
        for original in bounded_json(row["report"]).get("findings", []):
            kept = current.get(original["id"])
            if kept is not None and (kept["text"], kept["sources"]) != (original["text"], original["sources"]):
                raise ReportContractError("checklist continuation rewrote original finding " + original["id"])


def _reject_report(root, provider, ledger, plan, claim, assignment, report, agent, round_number, error, *, _ordinary_applied=None):
    if claim["state"] not in {"claimed", "incomplete"}:
        raise ValueError("a rejected report cannot replace completed task coverage")
    if not continuation_current(root, provider, ledger, plan, claim, assignment):
        raise ValueError("governing inputs changed before report correction")
    _preserve_rejected_findings(ledger, claim, report)
    reason = str(error)
    reference = artifact(root, {"claim": claim["id"], "agent": agent, "round": round_number,
                                "report": report, "contract_error": reason})
    encoded = canonical(report).decode()
    result = {"claim": claim["id"], "complete": False, "agent": agent, "settled": False,
            "feedback": {"checklist": assignment["task"]["checklist"], "prior_report": reference,
                         "original_findings": assignment["findings"], "contract_error": reason},
            "report": reference}
    with ledger.transaction():
        if _ordinary_applied is not None:
            _ordinary_applied.before_update()
        if ledger.db.execute("SELECT 1 FROM submissions WHERE claim_id=? AND round=?",
                             (claim["id"], round_number)).fetchone():
            raise ValueError("a rejected report conflicts with an accepted original round")
        old = ledger.db.execute("SELECT agent,report,reason FROM report_rejections WHERE claim_id=? AND round=?",
                                (claim["id"], round_number)).fetchone()
        if old and tuple(old) != (agent, encoded, reason):
            raise ValueError("rejected native submission identity conflicts with original report")
        ledger.db.execute("INSERT OR IGNORE INTO report_rejections VALUES(?,?,?,?,?)",
                          (claim["id"], round_number, agent, encoded, reason))
        ledger.db.execute("UPDATE claims SET state='incomplete',agent=?,report=?,coverage='' WHERE id=?",
                          (agent, reference, claim["id"]))
        if _ordinary_applied is not None:
            _ordinary_applied.commit(result, reference)
    if round_number == 3:
        raise ValueError("report contract remains invalid after bounded same-session corrections")
    return result


def _assignment_contract(root, plan, task, claim):
    """Bind acceptance/status to the original immutable delivery protocol."""
    from .initial_candidate import CONTRACT, render, version
    assignment = read_artifact(root, claim["assignment"])
    if not isinstance(assignment, dict) or not isinstance(assignment.get("task"), dict):
        raise ValueError("malformed original assignment contract")
    original = version(assignment["task"].get("assignment_contract", "legacy"))
    supplied = version(plan.get("assignment_contract", "legacy"))
    selected = version(task.get("assignment_contract", "legacy"))
    if CONTRACT in (original, supplied, selected) or "initial_candidate" in assignment:
        retained = assignment.get("initial_candidate")
        if original != supplied or original != selected:
            raise ValueError("original assignment contract differs from supplied plan/task")
        if (original != CONTRACT or not isinstance(retained, dict)
                or set(retained) != {"version", "digest", "turns"} or retained["version"] != CONTRACT
                or type(retained["turns"]) is not int or retained["turns"] < 5):
            raise ValueError("malformed original strict assignment contract")
        candidate = render({key: value for key, value in assignment.items() if key != "initial_candidate"},
                           turns=retained["turns"])
        if candidate is None or retained["digest"] != digest(candidate):
            raise ValueError("original strict assignment contract differs from retained candidate")
        from . import initial_runtime
        initial_runtime.validate(root, assignment, candidate, plan)
    if "target" in plan:
        with Ledger(root, plan["logical_run"], None, read_only=True) as original_ledger:
            _repository_target(plan).assignment(original_ledger, plan, task, claim, assignment)
    return assignment


def accept(root, provider, ledger, plan, inputs, *, _ordinary_applied=None, _ordinary_source=None,
           _ordinary_checklist=None, _audience_snapshot=None):
    from . import ci_retry, decisions, drafting, splitting
    from .feedback import FeedbackError
    from .responses import check_feedback, retain_feedback, role as feedback_role
    validated = decided = None
    claim = _active(_claim(ledger, inputs["claim"]))
    task = _task(plan, claim["task"])
    ordinary = None
    if _ordinary_checklist is not None:
        if _ordinary_applied is not None or _ordinary_source is not None:
            raise ValueError('ordinary acceptance permits cannot be combined')
        from . import ordinary_checklist_applied
        ordinary = ordinary_checklist_applied._validate(_ordinary_checklist, root, ledger, plan, inputs, claim)
    if _ordinary_source is not None:
        from . import ordinary_baseline_applied
        if _ordinary_applied is not None:
            raise ValueError('ordinary acceptance permits cannot be combined')
        ordinary = ordinary_baseline_applied._validate(_ordinary_source, root, ledger, plan, inputs, claim)
    if 'native_control' in task or 'agent' in task:
        if _ordinary_checklist is None:
            if _ordinary_applied is None:
                raise ValueError('controlled acceptance remains HOLD pending native applied-evidence proof')
            from . import ordinary_applied
            ordinary = ordinary_applied._validate(_ordinary_applied, root, ledger, plan, inputs, claim)
    elif _ordinary_applied is not None:
        from . import selected_applied
        if type(_ordinary_applied) is selected_applied._Intent:
            ordinary = selected_applied._validate(_ordinary_applied, root, ledger, plan, inputs, claim)
        else:
            raise ValueError('ordinary applied proof requires its original controlled task')
    elif ordinary is None:
        from . import native_controls
        if native_controls.inspection_only():
            raise ValueError('baseline acceptance remains HOLD pending native applied-evidence proof')
    assignment = _assignment_contract(root, plan, task, claim)
    agent = text(inputs.get("agent"), "opaque native agent reference")
    if not re.fullmatch(r"agent_[a-f0-9]{32}", agent):
        raise ValueError("invalid native agent reference")
    report = inputs["report"]
    round_number = inputs.get("round", 0)
    if type(round_number) is not int or not 0 <= round_number <= 3:
        raise ValueError("checklist allowance exceeded")
    if claim["agent"] and claim["agent"] != agent:
        raise ValueError("checklist continuation changed the original native session")
    if plan.get("mode") == "review" and task["kind"] in {"review", "verification"}:
        # Each reviewer pass and the verifier are separate engine sessions. A
        # session that already reported for another occurrence cannot also cover
        # this one, however its report describes the work (dk-workflows#254).
        other = ledger.db.execute("SELECT task FROM claims WHERE agent=? AND task!=? LIMIT 1",
                                  (agent, task["id"])).fetchone()
        if other:
            raise ValueError("one native session cannot cover more than one review occurrence")
    supplied = task.get("supplied_skill")
    if supplied and round_number == 0 and not inputs.get("retried") and inputs.get("skill_binding") != supplied["binding"]:
        raise ValueError("supplied-skill coverage needs its engine-selected initial branch")
    try:
        # Invalid evidence or findings cannot become immutable correction input.
        # Apply the report byte limit after removing wire-string escaping.
        if not isinstance(report, dict):
            raise ValueError("report must declare boolean complete")
        identities = verify_evidence(root, report)
        verify_findings(report, identities)
        report = decode_native_report(report)
        complete = verify_report(root, task, report)
        if task["kind"] in {"review", "inspection"}:
            _preserve_submitted_findings(ledger, claim, report, round_number)
        _dispositions(root, ledger, plan, task, report, agent, assignment)
        if complete and "prose" in assignment:
            # Edits stay within changed prose and the prose report matches them, before any commit.
            from .prose import Blocked, check as check_prose
            try:
                check_prose(root, assignment["prose"], report)
            except Blocked as error:
                raise ReportContractError("prose cleanup: " + str(error)) from error
        if task["kind"] == "reply" and complete:
            # The responder must account for every current source and draft every owed reply;
            # its assessments are retained only once the report's effects are committed below.
            from .responses import accept as check_responses
            try:
                validated = check_responses(root, provider, plan, report)
            except FeedbackError as error:
                raise ReportContractError("feedback responses: " + str(error)) from error
        elif drafting.role(task) and complete:
            # A cited, template-following draft that proposes no operations (drafting.py).
            try:
                drafting.check(root, plan, report, assignment)
            except drafting.Blocked as error:
                raise ReportContractError("drafting: " + str(error)) from error
        elif splitting.role(task) and complete:
            # A verified series or split that proposes no operations; the publication stage builds it.
            try:
                splitting.check(root, plan, report, assignment)
            except splitting.Blocked as error:
                raise ReportContractError("splitting: " + str(error)) from error
        elif ci_retry.role(task) and complete:
            # Exactly the handed-off runs and jobs, with retryable verdicts backed by their own logs.
            try:
                ci_retry.check(report, assignment)
            except ci_retry.Blocked as error:
                raise ReportContractError("CI diagnosis: " + str(error)) from error
        elif decisions.role(task) and complete:
            # Sourced decisions, user-only resolution and refresh through changed sources only.
            try:
                decided = decisions.check(root, ledger, plan, report, assignment)
            except decisions.DecisionError as error:
                raise ReportContractError("decisions: " + str(error)) from error
        elif feedback_role(task) and complete:
            # Reading or addressing feedback must leave every current source assessed; its
            # assessments are retained only once the report's effects are committed below.
            if feedback_role(task) == "address":
                check_validation(plan, report)
            try:
                fixes = feedback_fixes(root, ledger) if feedback_role(task) == "address" else {}
                validated = check_feedback(root, provider, plan, task, report, fixes)
            except FeedbackError as error:
                raise ReportContractError("feedback assessments: " + str(error)) from error
    except ReportContractError as error:
        return _reject_report(root, provider, ledger, plan, claim, assignment,
                              report, agent, round_number, error, _ordinary_applied=ordinary)
    if ledger.db.execute("SELECT 1 FROM report_rejections WHERE claim_id=? AND round=?",
                         (claim["id"], round_number)).fetchone():
        raise ValueError("a rejected original round requires a later same-session correction")
    _preserve_rejected_findings(ledger, claim, report)
    reference = artifact(root, {"claim": claim["id"], "agent": agent, "round": round_number, "report": report})
    if _audience_snapshot is not None and (task["kind"] != "publication_audience" or task["writes"]):
        raise ValueError("shared audience observation requires its exact read-only publication task")
    snapshot = _audience_snapshot if _audience_snapshot is not None else _snapshot(root, provider, plan)
    governing = dict(snapshot)
    if task["writes"]:
        # Source edits belong to this writer; governing instructions and remote
        # evidence still have to match the assignment it actually received.
        for key in ("local_tree", "diff", "local_head", "history"):
            if key in assignment["snapshot"]:
                governing[key] = assignment["snapshot"][key]
    if _fingerprint(governing, task, ledger) != _fingerprint(assignment["snapshot"], task, ledger):
        raise ValueError("governing inputs changed during the native turn")
    # A writing report must account for every actual path and commit through the
    # controlled Git helper before obtaining coverage on its resulting tree.
    if task["writes"] and report.get("changes") and complete:
        _commit(root, ledger, claim["id"], task, report, assignment["snapshot"])
        snapshot = _snapshot(root, provider, plan)
    elif task["writes"] and complete and (snapshot.get("local_tree") != assignment["snapshot"].get("local_tree")
            or snapshot.get("local_head") != assignment["snapshot"].get("local_head")):
        raise ValueError("writer changed the workspace without a complete changed-file manifest")
    elif not task["writes"] and snapshot.get("local_tree") != assignment["snapshot"].get("local_tree"):
        raise ValueError("read-only task changed the workspace")
    settled_optional = not complete and not task["required"] and round_number == 3
    if settled_optional and task["writes"] and (snapshot.get("local_tree") != assignment["snapshot"].get("local_tree")
            or snapshot.get("local_head") != assignment["snapshot"].get("local_head")):
        raise ValueError("incomplete optional writer has unresolved source effects")
    if validated is not None:
        # Exactly the assessments validated before the commit, against that observation and
        # before the claim completes: a source that appeared since waits for the next read,
        # and a lost response replays this acceptance (the commit is idempotent).
        retain_feedback(root, plan, *validated)
    if decided is not None:
        # Recorded under the claim before it completes; a lost response replays the same row.
        decisions.retain(root, plan, claim["id"], assignment, decided, reference)
    result = {"claim": claim["id"], "complete": complete, "agent": agent,
            "settled": complete or not task["required"] and round_number == 3,
            "feedback": {"checklist": task["checklist"], "prior_report": reference,
                         "original_findings": assignment["findings"]}, "report": reference}
    coverage = _fingerprint(snapshot, task, ledger)
    with ledger.transaction():
        if ordinary is not None:
            ordinary.before_update()
        old = ledger.db.execute("SELECT agent,report FROM submissions WHERE claim_id=? AND round=?",
                                (claim["id"], round_number)).fetchone()
        encoded = canonical(report).decode()
        if old and (old["agent"] != agent or old["report"] != encoded):
            raise ValueError("native submission identity conflicts with original report")
        ledger.db.execute("INSERT OR IGNORE INTO submissions VALUES(?,?,?,?)",
                          (claim["id"], round_number, agent, encoded))
        ledger.db.execute("UPDATE claims SET state=?,agent=?,report=?,coverage=? WHERE id=?",
                          ("complete" if complete else "optional_failed" if settled_optional else "incomplete", agent, reference, coverage, claim["id"]))
        if complete:
            ledger.db.execute("INSERT OR IGNORE INTO accepted_reports VALUES(?,?,?,?,?,?)",
                              (reference, task["id"], task["kind"], coverage, agent, encoded))
        if ordinary is not None:
            ordinary.commit(result, reference)
    if (complete or settled_optional) and task["writes"]:
        writer_lease(root, plan["logical_run"], claim["id"], release=True)
    return result


def turn_result(root, provider, ledger, plan, inputs, *, _audience_snapshot=None):
    status = inputs.get("status")
    if status == "succeeded":
        accepted = accept(root, provider, ledger, plan, {**inputs, "round": 0},
                          _audience_snapshot=_audience_snapshot)
        return {**accepted, "checklist": not accepted["complete"],
                "retry": False, "prompt": "", "task_input": {}}
    claim = _active(_claim(ledger, inputs["claim"]))
    task = _task(plan, claim["task"])
    agent = text(inputs.get("agent"), "original failed native agent")
    if not re.fullmatch(r"agent_[a-f0-9]{32}", agent):
        raise ValueError("failed native turn has no retained original session")
    classification = text(inputs.get("failure_class"), "engine failure classification")
    unsafe = inputs.get("unsafe_failure_class", "")
    diagnostic = inputs.get("error", "")
    if not isinstance(unsafe, str) or not isinstance(diagnostic, str):
        raise ValueError("invalid original failure evidence")
    retried = inputs.get("retried", False)
    if claim["agent"] and claim["agent"] != agent:
        raise ValueError("native retry changed original session identity")
    with ledger.transaction():
        old = ledger.db.execute("SELECT * FROM native_failures WHERE claim_id=? AND round=?", (claim["id"], int(bool(retried)))).fetchone()
        values = (claim["id"], int(bool(retried)), agent, classification, unsafe, diagnostic)
        if old and tuple(old) != values:
            raise ValueError("original native failure observation identity conflict")
        ledger.db.execute("INSERT OR IGNORE INTO native_failures VALUES(?,?,?,?,?,?)", values)
        ledger.db.execute("UPDATE claims SET agent=? WHERE id=?", (agent, claim["id"]))
    # These fields come from authoritative engine step metadata. Arbitrary JSON
    # and error text cannot turn cleanup, integrity or permission failures into
    # a retry; the engine's observed-failure gate still governs continuation.
    eligible = not unsafe and (classification == "usage_exhausted" or
        classification == "provider_failure" and any(token in diagnostic.lower()
            for token in ("session limit", "session_limit")))
    if eligible and not retried and plan["limits"]["retries_per_task"]:
        assignment = read_artifact(root, claim["assignment"])
        if not continuation_current(root, provider, ledger, plan, claim, assignment):
            raise ValueError("governing inputs changed before native retry dispatch")
        ledger.reserve("native-retry:" + claim["id"], "original-session-retry", plan["limits"]["retries_per_task"])
        return {"claim": claim["id"], "complete": False, "retry": True,
                "checklist": False,
                "prompt": "Continue the original bounded assignment in this same session after the retained eligible provider failure. Preserve original analysis and finding identities. The exact assignment is earlier in this session; task_input may name only its immutable state reference, which is held outside the workspace.",
                "task_input": {"assignment": assignment, "original_failure": {"classification": classification, "diagnostic": diagnostic}}}
    if task["required"] or unsafe:
        raise ValueError("native task failed without eligible retained retry: " + classification)
    if task["writes"]:
        assignment = read_artifact(root, claim["assignment"])
        snapshot = _snapshot(root, provider, plan)
        if snapshot["local_tree"] != assignment["snapshot"]["local_tree"] or snapshot["local_head"] != assignment["snapshot"]["local_head"]:
            raise ValueError("failed optional writer has unresolved source effects")
    with ledger.transaction():
        ledger.db.execute("UPDATE claims SET state='optional_failed' WHERE id=?", (claim["id"],))
    if task["writes"]:
        writer_lease(root, plan["logical_run"], claim["id"], release=True)
    return {"claim": claim["id"], "complete": False, "retry": False, "checklist": False, "prompt": "", "task_input": {}}


def _commit(root, ledger, claim_id, task, report, snapshot):
    retained = ledger.db.execute("SELECT * FROM local_commits WHERE id=?", (claim_id,)).fetchone()
    if retained:
        if retained["message"] != report.get("commit_message"):
            raise ValueError("controlled commit request identity changed")
        observed = git(root, "rev-parse", "HEAD").decode().strip()
        if observed != retained["head"]:
            raise ValueError("controlled commit is unresolved; inspect its original parent/head")
        with ledger.transaction():
            ledger.db.execute("UPDATE local_commits SET state='completed' WHERE id=?", (claim_id,))
        return
    if git(root, "diff", "--cached", "--name-only", "-z"):
        raise ValueError("refusing a preexisting Git index")
    manifest = report["changes"]
    if not isinstance(manifest, list) or not manifest or len(manifest) > 256:
        raise ValueError("invalid changed-file manifest")
    actual = set(git(root, "diff", "--name-only", "-z").decode().split("\0")) - {""}
    actual.update(set(git(root, "ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")) - {""})
    actual = {name for name in actual if not Path(name).is_relative_to(Path(GENERATED))}
    names = []
    import hashlib
    for change in manifest:
        name = text(change.get("path"), "changed path")
        source_file(root, name) if change.get("after") is not None else None
        if Path(name).is_absolute() or ".." in Path(name).parts or name in names:
            raise ValueError("invalid changed-file manifest path")
        before = git(root, "show", "HEAD:" + name, check=False)
        before_exists = subprocess.run(["git", "-C", str(root), "cat-file", "-e", "HEAD:" + name],
                                       capture_output=True, timeout=60).returncode == 0
        expected_before = hashlib.sha256(before).hexdigest() if before_exists else None
        path = Path(root) / name
        expected_after = source_file(root, name) if path.exists() else None
        if change.get("before") != expected_before or change.get("after") != expected_after:
            raise ValueError("changed-file manifest does not match source bytes")
        names.append(name)
    if actual != set(names):
        raise ValueError("writer did not account for every workspace change")
    message = text(report.get("commit_message"), "native commit message")
    if len(message.encode()) > 16384:
        raise ValueError("commit message too large")
    parent = git(root, "rev-parse", "HEAD").decode().strip()
    if parent != snapshot["local_head"]:
        raise ValueError("agent changed Git history outside controlled commit")
    try:
        committed = _stage_commit(root, ledger, claim_id, manifest, names, message, parent)
    except BaseException:
        # The index was empty before staging; leave it so, or every retry is refused above.
        git(root, "reset", "-q", "--mixed", check=False)
        raise
    git(root, "update-ref", "HEAD", committed, parent)
    git(root, "reset", "--mixed", committed)
    with ledger.transaction():
        ledger.db.execute("UPDATE local_commits SET state='completed' WHERE id=?", (claim_id,))


def _stage_commit(root, ledger, claim_id, manifest, names, message, parent):
    """Stage exactly the manifest, verify the staged tree, create the commit and retain its intent."""
    import hashlib
    git(root, "--literal-pathspecs", "add", "--", *names)
    staged = set(git(root, "diff", "--cached", "--name-only", "--no-renames", "-z").decode().split("\0")) - {""}
    if staged != set(names):
        raise ValueError("staged files differ from native accepted manifest")
    tree = git(root, "write-tree").decode().strip()
    tree_paths = set(git(root, "diff-tree", "--no-commit-id", "--name-only", "--no-renames", "-r", "-z", parent, tree).decode().split("\0")) - {""}
    if tree_paths != set(names):
        raise ValueError("proposed commit tree differs from native accepted manifest")
    for change in manifest:
        blob = git(root, "show", tree + ":" + change["path"], check=False)
        exists = subprocess.run(["git", "-C", str(root), "cat-file", "-e", tree + ":" + change["path"]],
                                capture_output=True, timeout=60).returncode == 0
        if (hashlib.sha256(blob).hexdigest() if exists else None) != change["after"]:
            raise ValueError("staged blob bytes differ from native accepted manifest")
    result = subprocess.run(["git", "-C", str(root), "commit-tree", tree, "-p", parent],
                            input=message.encode(), capture_output=True, timeout=60)
    if result.returncode:
        raise ValueError("controlled commit failed: " + result.stderr.decode(errors="replace")[:4096])
    committed = result.stdout.decode().strip()
    if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", committed):
        raise ValueError("controlled commit returned an invalid object identity")
    with ledger.transaction():
        ledger.db.execute("INSERT INTO local_commits VALUES(?,?,?,?,?,?)",
                          (claim_id, parent, committed, tree, message, "intent"))
    return committed


def task_status(root, provider, ledger, plan, inputs, *, runtime_port=None):
    claim = _claim(ledger, inputs["claim"])
    task = _task(plan, claim["task"])
    _assignment_contract(root, plan, task, claim)
    if plan.get("assignment_contract") == "cf-initial-assignment-v1" and claim["state"] == "complete":
        from .initial_reuse import resolve
        snapshot = _snapshot(root, provider, plan)
        current = resolve(root, provider, ledger, plan, task, snapshot, inputs,
                          runtime_port=runtime_port, requested_claim=claim["id"])
        if not current or current["id"] != claim["id"]:
            raise ValueError("accepted initial task no longer covers the current candidate")
    if "target" in plan and claim["state"] == "complete":
        if _repository_target(plan).current(ledger, _snapshot(root, provider, plan), task, claim_id=claim["id"]) is None:
            raise ValueError("repository drafting accepted task no longer covers current inputs")
    if claim["state"] != "complete" and task["required"]:
        raise ValueError("required task checklist remains incomplete")
    return {"complete": claim["state"] == "complete", "claim": claim["id"], "report": claim["report"]}


# The bundled simplification reviewers (cf_workflows.admission.SIMPLIFIERS).
SIMPLIFIERS = ("simplify", "simplify-code-first", "simplify-related-code", "simplify-code-first-related-code")


def review_outcome(ledger, plan, snapshot, originals, verification, missing, gate=None):
    """Incoming review's record: distinct required and optional outcomes and finding dispositions.

    A clean review needs every required reviewer and the independent verifier
    current, at least one current ordinary (not simplification) reviewer, and no
    confirmed or unverified finding. Aggregate success, a report describing
    other passes and empty findings never stand in for a missing occurrence.
    Retained alternatives analysis that does not release review (``gate``) keeps
    the review partial: it is never clean, and findings only comment. It never
    withholds a finding. Nothing here is an approval, readiness or a publication.
    """
    occurrences = []
    for task in plan["tasks"]:
        if task["kind"] not in {"review", "verification"}:
            continue
        current = _current(ledger, snapshot, task)
        if current:
            status = "covered"
        else:
            latest = ledger.db.execute("SELECT state FROM claims WHERE task=? ORDER BY rowid DESC LIMIT 1",
                                       (task["id"],)).fetchone()
            status = "failed" if latest and latest["state"] == "optional_failed" else "missing"
        occurrences.append({"id": task["id"], "adapter": task["skill"], "required": task["required"],
                            "role": "verification" if task["kind"] == "verification" else
                            "simplification" if task["skill"] in SIMPLIFIERS else "ordinary",
                            "status": status, "agent": current["agent"] if current else None})
    required = [item["id"] for item in occurrences if item["required"] and item["status"] != "covered"]
    optional = [{"id": item["id"], "status": item["status"]} for item in occurrences
                if not item["required"] and item["status"] != "covered"]
    findings = {"confirmed": [], "rejected": [], "unverified": []}
    for candidate in originals:
        status = verification.get(candidate["id"])
        findings[status if status in {"confirmed", "rejected"} else "unverified"].append(candidate["id"])
    ordinary = any(item["role"] == "ordinary" and item["status"] == "covered" for item in occurrences)
    verified = any(item["role"] == "verification" and item["status"] == "covered" for item in occurrences)
    complete = not missing and not required and verified and not findings["unverified"]
    released = not (gate or {}).get("gated")
    clean = complete and ordinary and released and not findings["confirmed"]
    return {"outcome": "clean" if clean else "findings" if complete and ordinary and findings["confirmed"]
            else "incomplete",
            "clean_review": clean, "complete": complete, "partial": not complete or not ordinary or not released,
            "alignment": gate["outcome"] if gate else None,
            "required_missing": required, "optional_omitted": optional, "ordinary_covered": ordinary,
            "occurrences": occurrences, "findings": findings,
            # Approval, fork-CI approval and merge each need their own authority and current readiness.
            "approve": False, "ready": False}


def coverage(root, provider, ledger, plan, inputs, *, runtime_port=None):
    if "target" in plan:
        repository = _repository_target(plan)
        return (repository.covered(root, provider, ledger, plan) if plan["target"]["kind"] == "repository_issue"
                else repository.covered(root, ledger, plan))
    snapshot = _snapshot(root, provider, plan)
    missing = []
    for task in plan["tasks"]:
        if task["required"]:
            from .initial_reuse import resolve
            current = resolve(root, provider, ledger, plan, task, snapshot, inputs, runtime_port=runtime_port)
            if not current:
                missing.append(task["id"])
                continue
            wrapper = read_artifact(root, current["report"])
            if not current["agent"] and wrapper.get("prose") and wrapper.get("report") is None:
                # A prose occurrence settled without a session holds only while no prose changed since.
                from .prose import entry, unchanged
                record = read_artifact(root, current["assignment"]).get("prose")
                if not entry(task) or not record or not unchanged(root, ledger, plan, task, snapshot, record):
                    raise ValueError("session-free prose coverage no longer describes the current source")
                continue
            if not current["agent"] and "alternatives" in wrapper and wrapper.get("report") is None:
                # The settled procedure's helper record; its coverage binds the record's stages (alternatives.py).
                from .alternatives import role as alternatives_role
                if not alternatives_role(task):
                    raise ValueError("session-free alternatives coverage belongs to another occurrence")
                continue
            accepted = ledger.db.execute("SELECT * FROM accepted_reports WHERE reference=?", (current["report"],)).fetchone()
            if (not accepted or wrapper.get("claim") != current["id"]
                    or wrapper.get("agent") != current["agent"]
                    or wrapper.get("report") != bounded_json(accepted["report"])
                    or accepted["task"] != task["id"] or accepted["kind"] != task["kind"]
                    or accepted["fingerprint"] != current["coverage"]
                    or not verify_report(root, task, wrapper["report"])):
                raise ValueError("accepted task coverage lost its original native evidence")
    unresolved = []
    originals = candidates(root, ledger, plan)
    verification, fixes = {}, {}
    for row in ledger.db.execute("SELECT kind,report FROM accepted_reports ORDER BY rowid"):
        report = bounded_json(row["report"])
        for item in report.get("dispositions", []):
            key = item.get("finding_id")
            if row["kind"] == "verification":
                verification[key] = item.get("status")
            if row["kind"] == "fix":
                fixes[key] = item.get("status")
    review = plan.get("mode") == "review"
    for candidate in originals:
        key = candidate["id"]
        if review:
            # Incoming review never fixes: a confirmed finding stays unresolved
            # for the PR, while only an unverified one leaves analysis open.
            if verification.get(key) != "rejected":
                unresolved.append(key)
        elif verification.get(key) != "rejected" and (verification.get(key) != "confirmed"
                or fixes.get(key) not in {"fixed", "accepted", "deferred"}):
            unresolved.append(key)
    unverified = [key for key in unresolved if verification.get(key) not in {"confirmed", "rejected"}]
    identities = snapshot["identities"]
    withheld = []
    if any(stage["kind"] == "ci" for stage in plan["stages"]):
        observed = ledger.db.execute("SELECT * FROM ci_observations ORDER BY rowid DESC LIMIT 1").fetchone()
        if not identities["current"]:
            # CI belongs to a reconciled head; it is withheld, not missing work.
            withheld.append("current_head_ci")
        elif (not observed or observed["head"] != snapshot["head"] or observed["status"] != "success"
                or snapshot["local_head"] != snapshot["head"]):
            missing.append("current_head_ci")
    # A selected response stage completes only with every owed reply verified. An
    # unselected one is reported as such, never as settled.
    # Uncertain or refused replies and thread resolutions keep it unsettled.
    from .responses import role as feedback_role, status as response_status, summary as feedback_summary
    responses = response_status(root, provider, ledger, plan)
    if responses["selected"] and not responses["settled"]:
        missing.append("feedback_responses")
    # Selected-plan coverage, current identity agreement and readiness stay
    # separate. Provisional coverage is private analysis of the pinned revision.
    # Once waits are exhausted, nothing more a cycle can do: the run settles.
    analyzed = not missing and not (unverified if review else unresolved)
    waits = None if identities["current"] else reconciliation(ledger, identities)
    # Retained alternatives analysis that does not release review at this head
    # needs the alternatives entries, not another cycle: withheld, never missing.
    gate = alignment_gate(root, plan, snapshot)
    if gate["gated"]:
        withheld.append("current_alignment")
    outcome = review_outcome(ledger, plan, snapshot, originals, verification, missing, gate) if review else None
    return {"complete": analyzed and not withheld, "ready": False, "current": identities["current"],
            "review": outcome, "alignment": gate,
            "provisional": provisional(snapshot), "reconciliation": waits,
            "waiting": waits is not None and not waits["exhausted"],
            "settled": analyzed and (waits is None or waits["exhausted"]),
            "missing": missing, "withheld": withheld, "unresolved": unresolved, "responses": responses,
            # Remaining response obligations of a plan that reads or addresses feedback.
            "feedback": feedback_summary(root, provider, plan, feedback_fixes(root, ledger) if any(
                feedback_role(task) in ("read", "address") for task in plan["tasks"]) else None),
            "head": snapshot["head"], "local_head": snapshot["local_head"],
            "target": snapshot["target"], "snapshot": snapshot}
