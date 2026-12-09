"""The feedback response stage: settle replies after fixes publish, before review.

dk-workflows#255: independent review could block finalization after fixes were
published, leaving the original feedback unanswered. The response stage runs in
the selected plan after the fix publication and before the first review stage.
Its read-only responder occurrence assesses every feedback source and drafts
replies. This module turns that accepted report into exact reply intents, records
each reply once it is observed, and reports the stage status from the retained
feedback record (``feedback.py``).

Nothing here dispatches a write. Replies and thread resolutions are ordinary
proposals that ``publishing.py`` prepares and dispatches through the exact-intent
boundary, so an uncertain reply is reconciled read-only and never resent.
"""
from __future__ import annotations
from . import persistence

import json

from . import feedback
from .core import bounded_json, digest, state_directory, text

REPLY_KINDS = ("reply", "reply_inline")
DRAFT_FIELDS = {"assessments", "replies"}
# The feedback read and address adapters (cf-workflows:dk-pr-feedback-read and -address,
# docs/feedback-skills.md) with their legacy selectors and kinds. Their reports retain
# assessments in the same record the response stage settles.
FEEDBACK_TASKS = {"read-feedback": ("read", "inspection"), "dk-workflows:dk-pr-feedback-read": ("read", "inspection"),
                  "address-feedback": ("address", "fix"), "dk-workflows:dk-pr-feedback-address": ("address", "fix")}


def responder(plan):
    """The plan's one responder occurrence, or None when no response stage is selected."""
    tasks = [task for task in plan["tasks"] if task["kind"] == "reply"]
    stages = [stage for stage in plan.get("stages", []) if stage["kind"] == "responses"]
    if len(tasks) > 1 or bool(tasks) != bool(stages) or any(stage.get("task") != tasks[0]["id"] for stage in stages):
        raise ValueError("response stages require exactly one shared responder occurrence")
    return tasks[0] if tasks else None


def permissions(plan):
    """Effective admitted permissions in the feedback model: enabled input plus explicit authorization."""
    enabled = plan.get("options", {}).get("permissions", {})
    granted = plan.get("authorizations", {})
    return {"reply": {"effective": enabled.get("reply_to_feedback") is True and "reply" in granted},
            "resolve_thread": {"effective": enabled.get("resolve_threads") is True and "resolve_thread" in granted}}


def drafts(report):
    """The responder deliverable: assessments and one drafted reply body per source."""
    deliverables = report.get("deliverables") if isinstance(report, dict) else None
    value = deliverables.get("feedback") if isinstance(deliverables, dict) else None
    feedback.require(isinstance(value, dict) and set(value) == DRAFT_FIELDS,
                     "responder deliverables.feedback requires exactly assessments and replies")
    feedback.require(isinstance(value["assessments"], list) and isinstance(value["replies"], list),
                     "responder assessments and replies must be arrays")
    bodies = {}
    for reply in value["replies"]:
        feedback.require(isinstance(reply, dict) and set(reply) == {"source", "body"},
                         "a drafted reply requires exactly source and body")
        key = feedback._text(reply["source"], "drafted reply source")
        feedback.require(key not in bodies, "duplicate drafted reply for " + key)
        bodies[key] = feedback._text(reply["body"], "drafted reply body")
    return value["assessments"], bodies


def _record(root, plan, *, read_only):
    path = feedback.ledger_path(state_directory(root), plan["logical_run"])
    if read_only and not path.is_file():
        return feedback.Unrecorded()
    return feedback.Ledger(path, logical_run=plan["logical_run"], pr=plan["pr"], read_only=read_only)


def _observe(provider, plan):
    """One capture: the raw evidence (for exact publication sources) and its normalized view."""
    evidence = provider.capture(plan["pr"])
    return evidence, feedback.View(plan["pr"], evidence)


class _Pending:
    """A retained feedback record with validated, not yet retained, assessments on top.

    It answers the reads ``feedback.check`` and ``feedback.stage`` make exactly as the record
    would after ``Ledger.assess`` of each pending assessment, without writing anything.
    """

    def __init__(self, record):
        self.record, self.pending = record, []

    def add(self, value):
        if self.current(value["source"], value["fingerprint"]) != value:
            self.pending.append(value)

    def current(self, source, fingerprint):
        for value in reversed(self.pending):
            if value["source"] == source and value["fingerprint"] == fingerprint:
                return value
        return self.record.current(source, fingerprint)

    def history(self, source):
        return self.record.history(source) + [value for value in self.pending if value["source"] == source]

    def identity(self, source):
        return self.record.identity(source)

    def decided(self, source, request_id, implementation):
        return feedback.decided(self, source, request_id, implementation)

    def replies(self, source_key, fingerprint):
        return self.record.replies(source_key, fingerprint)


def accept(root, provider, plan, report):
    """Validate a responder report's assessments and drafts without retaining them.

    Raises FeedbackError, which acceptance turns into a bounded same-session
    correction, when an assessment is invalid or drops an obligation, a current
    source stays unassessed, or a source that still needs an answer has no draft.
    Returns the observation and the validated assessments; ``retain_feedback``
    records exactly those once the report is accepted, so a rejected report never
    binds its correction.
    """
    assessments, bodies = drafts(report)
    _, view = _observe(provider, plan)
    record = _record(root, plan, read_only=True)
    try:
        pending = _Pending(record)
        for assessment in assessments:
            pending.add(feedback.check(pending, view, assessment))
        result = feedback.stage(pending, view, permissions(plan))
    finally:
        record.close()
    feedback.require(not result["unassessed"], "responder left feedback sources unassessed: "
                     + ", ".join(result["unassessed"]))
    missing = [key for key in result["replies_needed"] if key not in bodies]
    feedback.require(not missing, "responder drafted no reply for: " + ", ".join(missing))
    unknown = sorted(set(bodies) - set(view.sources))
    feedback.require(not unknown, "drafted replies name no current feedback source: " + ", ".join(unknown))
    return view, assessments


def role(task):
    """``read``, ``address`` or ``reply`` for a feedback occurrence; None for any other task."""
    if task["kind"] == "reply":
        return "reply"
    entry = FEEDBACK_TASKS.get(task.get("skill"))
    return entry[0] if entry and entry[1] == task["kind"] else None


def context(root, provider, plan, fixes=None):
    """Retained feedback for a feedback occurrence's assignment.

    Every current source with its stable identity, thread and current assessment, so a
    later occurrence, standalone or composed, keeps the original request IDs and settled
    decisions instead of deciding or implementing them again. With ``fixes`` (an address
    occurrence), it also lists the earlier controlled fixes still intact and the ``fixed``
    decisions that lost theirs (``unbacked``), which must be implemented again.
    """
    _, view = _observe(provider, plan)
    record = _record(root, plan, read_only=True)
    try:
        sources = []
        for key, source in sorted(view.sources.items()):
            fingerprint = feedback.View.fingerprint(source)
            current = record.current(key, fingerprint)
            sources.append({"source": key, "identity": view.identity(source), "url": source["url"],
                            "thread": source.get("thread"), "fingerprint": fingerprint, "current": current,
                            "changed": current is None and bool(record.history(key))})
        result = {"sources": sources}
        if fixes is not None:
            result["fixes"] = [{"source": source, "request": request, "paths": sorted(paths)}
                               for (source, request), paths in sorted(fixes.items())]
            result["unbacked"] = unbacked(record, view, fixes)
    finally:
        record.close()
    return result


def _assessments(report):
    deliverables = report.get("deliverables") if isinstance(report, dict) else None
    value = deliverables.get("feedback") if isinstance(deliverables, dict) else None
    if value is None:
        return []
    feedback.require(isinstance(value, dict) and set(value) == {"assessments"}
                     and isinstance(value["assessments"], list),
                     "deliverables.feedback requires exactly an assessments array")
    return value["assessments"]


def check_feedback(root, provider, plan, task, report, fixes=None):
    """Validate a read or address report's assessments without retaining them.

    Afterwards every current source must have a current assessment; a report may omit a
    source that already has one. A read decides no implementation. An address ``fixed``
    decision cites the repository ``paths`` it changed: each must be a path this report
    changes, or a path of an earlier accepted controlled fix of the same request whose
    commit is still an ancestor of the local head with its bytes intact (``fixes``, from
    the run ledger). So a resumed or composed occurrence never implements it again, and a
    fix lost to a reset or force-push is never reported as fixed. Every ledger rule
    applies: obligations are never dropped and settled decisions never change.

    Returns the observation and the validated assessments; ``retain_feedback`` records
    exactly those, never a later observation.
    """
    kind = role(task)
    assessments = _assessments(report)
    changed = {change.get("path") for change in report.get("changes") or [] if isinstance(change, dict)}
    fixes = fixes or {}
    _, view = _observe(provider, plan)
    record = _record(root, plan, read_only=True)
    try:
        assessed = set()
        for assessment in assessments:
            value = feedback.check(record, view, assessment)
            feedback.require(value["source"] not in assessed, "duplicate assessment for " + value["source"])
            assessed.add(value["source"])
            current = record.current(value["source"], value["fingerprint"]) or {"requests": []}
            settled = {request["id"]: request["implementation"] for request in current["requests"]}
            for request in value["requests"]:
                decision = request["implementation"]
                if kind == "read":
                    feedback.require(decision in ("none", settled.get(request["id"])),
                                     f"{request['id']}: reading feedback decides no implementation")
                elif decision == "fixed":
                    paths = set(request.get("paths", []))
                    allowed = changed | fixes.get((value["source"], request["id"]), set())
                    feedback.require(bool(paths) and paths <= allowed,
                                     f"{request['id']}: a fixed decision must cite paths this report changes or "
                                     "paths of its earlier controlled fix that remain intact")
        missing = [key for key, source in sorted(view.sources.items()) if key not in assessed
                   and record.current(key, feedback.View.fingerprint(source)) is None]
        feedback.require(not missing, "feedback sources left unassessed: " + ", ".join(missing))
        if kind == "address":
            # A retained fixed decision whose controlled fix is gone (reset, force-push, rewrite)
            # is not implemented: its source must be assessed, and so implemented, again.
            lost = sorted({item["source"] for item in unbacked(record, view, fixes)} - assessed)
            feedback.require(not lost, "fixed decisions lost their controlled fix; assess and implement again: "
                             + ", ".join(lost))
    finally:
        record.close()
    return view, assessments


def retain_feedback(root, plan, view, assessments):
    """Retain exactly the assessments validated against ``view`` before the report's effects.

    Nothing is observed again: a source that appears after validation is left for the next read.
    """
    record = _record(root, plan, read_only=False)
    try:
        for assessment in assessments:
            record.assess(view, assessment)
    finally:
        record.close()


def unbacked(record, view, fixes):
    """Current retained ``fixed`` requests without an intact controlled fix in ``fixes``."""
    result = []
    for key, source in sorted(view.sources.items()):
        current = record.current(key, feedback.View.fingerprint(source))
        for request in (current or {}).get("requests", []):
            if request["implementation"] == "fixed" and (key, request["id"]) not in fixes:
                result.append({"source": key, "request": request["id"]})
    return result


def summary(root, provider, plan, fixes=None):
    """Read-only feedback obligations for a plan that reads or addresses feedback, or None.

    This is the private result of the read and address entries: every source with its
    current requests and settlement, the replies still owed, the no-reply decisions and
    the ``fixed`` decisions whose controlled fix is no longer intact (``unbacked``).
    """
    if not any(role(task) in ("read", "address") for task in plan["tasks"]):
        return None
    _, view = _observe(provider, plan)
    record = _record(root, plan, read_only=True)
    try:
        result = feedback.stage(record, view, permissions(plan))
        lost = unbacked(record, view, fixes or {})
    finally:
        record.close()
    return {"sources": result["sources"], "unassessed": result["unassessed"],
            "replies_needed": result["replies_needed"], "unanswered": result["unanswered"], "unbacked": lost}


def _intents(ledger, plan, states):
    marks = ",".join("?" for _ in states)
    for row in ledger.db.execute(f"SELECT id,value,state,receipt FROM publication_intents WHERE state IN ({marks}) "
                                 "ORDER BY rowid", tuple(states)):
        intent = persistence.loads(row[1])
        if intent.get("run") == plan["logical_run"] and intent.get("kind") in REPLY_KINDS + ("resolve_thread",):
            yield {"id": row[0], "intent": intent, "state": row[2],
                   "receipt": persistence.loads(row[3]) if row[3] else None}


def _reply(plan, snapshot, evidence, view, key, body, reference):
    source = view.sources[key]
    collection = feedback.COLLECTIONS[source["kind"]]
    raw = [item for item in evidence[collection] if item.get("id") == source["id"]]
    if source["kind"] == "inline":
        # GitHub replies only to a thread's root comment and reports that root as the
        # reply's in_reply_to_id, so a follow-up comment is answered at its thread root.
        kind, payload = "reply_inline", {"body": body, "comment_id": source["root"]}
    else:
        # A PR comment answers a comment or review body only when it links the exact source.
        url = text(source["url"], "feedback source URL")
        # The same whole-link rule as feedback.View.answers: a link to #issuecomment-401
        # does not link comment 40, so the exact URL is prepended.
        kind, payload = "reply", {"body": body if feedback.links(body, url) else url + "\n\n" + body}
    version = feedback.View.fingerprint(source)
    return {"id": "response_" + digest([plan["logical_run"], key, version, payload])[:48],
            "kind": kind, "head": snapshot["head"], "target": snapshot["target"], "payload": payload,
            "sources": [reference],
            # fingerprint pins the raw item for dispatch-time drift; version names the
            # source's body, which reactions or edited metadata never change.
            "source": {"kind": source["kind"], "id": source["id"], "fingerprint": digest(raw[0]),
                       "version": version}}


def _dispatched(ledger, plan, source):
    """This run's dispatched reply to the same source body, if any: pending or applied.

    Matches kind, ID and body version, not the raw item digest, so a reaction or a
    metadata change after dispatch still finds the original for reconciliation.
    """
    wanted = {key: source[key] for key in ("kind", "id", "version")}
    for saved in _intents(ledger, plan, ("pending", "applied")):
        intent = saved["intent"]
        retained = intent.get("source")
        if (intent["kind"] in REPLY_KINDS and isinstance(retained, dict)
                and {key: retained.get(key) for key in wanted} == wanted):
            return {"id": saved["id"], "state": saved["state"], **{key: intent.get(key) for key in
                                          ("kind", "head", "lease", "target", "payload", "sources", "source")}}
    return None


def proposals(root, provider, ledger, plan, snapshot):
    """Exact reply and resolution proposals for the current discussion; never a write.

    Only sources that still need an answer get a reply, so settled replies are
    never repeated. A source that already has a dispatched reply to its exact
    version (pending, or applied but not yet recorded) gets no new proposal: the
    retained original goes to ``reconcile``, which publication only reconciles
    read-only, even after the responder report that proposed it went stale.
    """
    from . import app
    task = responder(plan)
    result = {"items": [], "reconcile": [], "blockers": []}
    if task is None:
        return result
    if snapshot["local_head"] != snapshot["head"] or snapshot.get("dirty"):
        result["blockers"].append("publish the accepted fixes before replying to feedback")
        return result
    current = app._current(ledger, snapshot, task)
    if current is None:
        result["blockers"].append("the responder has no current accepted report")
        return result
    row = ledger.db.execute("SELECT report FROM accepted_reports WHERE reference=?", (current["report"],)).fetchone()
    _, bodies = drafts(bounded_json(row["report"]))
    evidence, view = _observe(provider, plan)
    allowed = permissions(plan)
    record = _record(root, plan, read_only=True)
    try:
        status = feedback.stage(record, view, allowed)
        result["blockers"].extend(status["blockers"])
        if status["status"] == "pending":
            for key in status["replies_needed"]:
                if key not in bodies:
                    result["blockers"].append("no drafted reply for " + key)
                    continue
                proposal = _reply(plan, snapshot, evidence, view, key, bodies[key], current["report"])
                original = _dispatched(ledger, plan, proposal["source"])
                if original is None:
                    result["items"].append(proposal)
                elif record.recorded(original["id"]):
                    # Its observed reply was later removed. Never answer again automatically.
                    result["blockers"].append(f"the recorded reply {original['id']} to {key} is no longer observable")
                elif original.pop("state") == "pending":
                    result["reconcile"].append(original)
                # An applied original already holds its receipt: responses_settle records
                # it from that receipt. Relisting it would re-observe our own reply, whose
                # reactions or updated_at may differ from the receipt, and fail.
        # Resolve a thread only after its own answer from this run is applied and
        # feedback.resolution() allows it: authority, fully answered, nobody awaited.
        answered = {}
        for saved in _intents(ledger, plan, ("applied",)):
            if saved["intent"]["kind"] == "reply_inline":
                answered.setdefault(saved["intent"]["payload"]["comment_id"], saved["id"])
        for ident, thread in sorted(view.threads.items()):
            if thread["root"] not in answered:
                continue
            if feedback.resolution(record, view, ident, allowed)["allowed"]:
                result["items"].append({
                    "id": "resolution_" + digest([plan["logical_run"], ident, answered[thread["root"]]])[:48],
                    "kind": "resolve_thread", "head": snapshot["head"], "target": snapshot["target"],
                    "payload": {"thread_id": ident, "reply_operation": answered[thread["root"]]},
                    "sources": [current["report"]]})
    finally:
        record.close()
    return result


def settle(root, provider, ledger, plan, inputs):
    """Record every applied reply of this run once it is observed; then report the stage."""
    if responder(plan) is None:
        return status(root, provider, ledger, plan)
    _, view = _observe(provider, plan)
    record = _record(root, plan, read_only=False)
    try:
        for saved in _intents(ledger, plan, ("applied",)):
            intent, observed = saved["intent"], (saved["receipt"] or {}).get("result") or {}
            source = intent.get("source")
            if intent["kind"] not in REPLY_KINDS or not isinstance(source, dict):
                continue
            key = f"{source['kind']}:{source['id']}"
            reply = {"kind": "inline" if intent["kind"] == "reply_inline" else "comment", "id": observed.get("id")}
            if key not in view.sources:
                continue
            if source.get("version") != feedback.View.fingerprint(view.sources[key]):
                # A reply to an earlier body never answers the edited source.
                continue
            try:
                record.record_reply(view, key, reply, saved["id"])
            except feedback.FeedbackError:
                # An edited source owes a new answer; an unobservable reply never counts.
                continue
    finally:
        record.close()
    return status(root, provider, ledger, plan)


def status(root, provider, ledger, plan, inputs=None):
    """Response-stage status. Read-only; an unselected stage never reports complete."""
    if responder(plan) is None:
        return {"selected": False, "status": "not_selected", "settled": False, "replies_needed": [],
                "unassessed": [], "unanswered": [], "uncertain": [], "refused": [],
                "blockers": ["no response stage is selected; feedback replies are not settled by this plan"]}
    _, view = _observe(provider, plan)
    record = _record(root, plan, read_only=True)
    try:
        result = feedback.stage(record, view, permissions(plan))
    finally:
        record.close()
    uncertain = [saved["id"] for saved in _intents(ledger, plan, ("pending",))]
    blockers = list(result["blockers"]) + ["reply outcome is uncertain; reconcile " + ident for ident in uncertain]
    # An applied reply that still cannot be recorded never counts and never goes silent.
    for saved in _intents(ledger, plan, ("applied",)):
        source = saved["intent"].get("source")
        if saved["intent"]["kind"] not in REPLY_KINDS or not isinstance(source, dict):
            continue
        key = f"{source.get('kind')}:{source.get('id')}"
        if (key in result["replies_needed"] and key in view.sources
                and source.get("version") == feedback.View.fingerprint(view.sources[key])):
            blockers.append(f"applied reply {saved['id']} does not answer {key} in its own location")
    # A refused or blocked latest attempt never counts: its reply is still owed, or its
    # thread stays unresolved, until a fresh attempt is observed.
    refused = []
    for saved in _latest(ledger, plan).values():
        intent, state = saved["intent"], saved["state"]
        if state not in ("not_applied", "blocked"):
            continue
        if intent["kind"] == "resolve_thread":
            thread = view.threads.get(intent["payload"].get("thread_id"))
            if thread is None or thread["resolved"]:
                continue
            what = "resolution of " + thread["id"]
        else:
            source = intent.get("source") or {}
            key = f"{source.get('kind')}:{source.get('id')}"
            if key not in result["replies_needed"]:
                continue
            what = "reply to " + key
        refused.append(saved["id"])
        blockers.append(f"{what} was {state} ({saved['id']}); it settles nothing until a fresh attempt is observed")
    # Selected-plan completion needs every owed reply verified and no uncertain or refused
    # reply or thread resolution of this run left behind.
    settled = result["status"] == "complete" and not uncertain and not refused
    return {"selected": True, "status": result["status"], "settled": settled,
            "replies_needed": result["replies_needed"], "unassessed": result["unassessed"],
            "unanswered": result["unanswered"], "uncertain": uncertain, "refused": refused,
            "blockers": blockers}


def _latest(ledger, plan):
    """The latest attempt of each reply or resolution proposal of this run (fresh attempts are ``<id>.rN``)."""
    latest = {}
    for saved in _intents(ledger, plan, ("prepared", "pending", "applied", "not_applied", "blocked")):
        latest[saved["id"].split(".r", 1)[0]] = saved
    return latest
