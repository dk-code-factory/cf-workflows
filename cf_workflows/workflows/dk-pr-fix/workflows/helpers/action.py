"""Container action-v1 entrypoint. Exactly one bounded operation per process.

Adapted from Agent Workflow's portable PR-fix example (MIT; see LICENSE).
"""

import json
import re
import sys
from pathlib import Path

from prfix import app
from prfix.core import (MAX_JSON, FORMAT, Ledger, artifact, bounded_json,
                        canonical, digest, read_artifact, text)
from prfix.capture import GitHub


# Operations that only read: an interrupted or failed one has no effect to reconcile.
READ_ONLY = frozenset({"completion", "alignment_gate", "check_prepare", "task_status", "responses_status"})


def read_only(operation, plan):
    return operation in READ_ONLY or (operation == "publication_list" and
        plan.get("target", {}).get("entry") == "dk-issue")


def verify_closure(root, plan, execution_fingerprint):
    # Recovery runs retained helpers and agent definitions from engine snapshots.
    # Workspace copies may have evolved since admission; do not reload them.
    if plan.get("execution_fingerprint") != execution_fingerprint:
        raise ValueError("prepared evidence belongs to a different admitted execution/configuration")
    from prfix.prepare import _helper_manifest
    if _helper_manifest(Path(__file__).resolve().parent) != plan["helper_manifest"]:
        raise ValueError("prepared helper closure differs before dispatch")


def _ordinary_module():
    # Fixed sibling code from the already closure-verified app package.
    return __import__(app.__package__+'.ordinary_action',fromlist=['ordinary_action'])


def _ordinary_binding(port):
    return port is not None and type(port) is _ordinary_module().ActionBinding


def _selected_module():
    return __import__(app.__package__+'.selected_current_action',fromlist=['selected_current_action'])


def _selected_binding(port):
    return port is not None and type(port) is _selected_module().ActionBinding


def dispatch(operation, root, provider, ledger, plan, inputs, *, runtime_port=None, _native_delivery=False):
    if "target" in plan:
        repository = app._repository_target(plan)
        repository.guard(plan, operation, inputs, native_delivery=_native_delivery)
        if operation == "publication_list":
            return (repository.publications(root, provider, ledger, plan, inputs)
                    if plan["target"]["kind"] == "repository_issue" else repository.publications(root, plan))
        if operation == "publication_prepare" and plan["target"]["kind"] == "repository_issue":
            return repository.publication_prepare(root, provider, ledger, plan, inputs)
    if plan.get("kind") == "issue-alternatives":
        raise ValueError("issue alternatives plan is compiler-only; execution/status/disposal are not enabled")
    if _ordinary_binding(runtime_port):
        ordinary=_ordinary_module();actions_root=Path(__file__).parent.parent
        if operation=='claim':
            return ordinary.claim(runtime_port,root,provider,ledger,plan,
                {k:v for k,v in inputs.items() if k!='_operation'},actions_root=actions_root)
        if operation=='native_accept':
            wire={k:v for k,v in inputs.items() if k!='_operation'}
            selected,turn_inputs=native_acceptance(wire)
            return ordinary.accept(runtime_port,root,provider,ledger,plan,wire,selected,turn_inputs,actions_root=actions_root)
    if _selected_binding(runtime_port):
        selected=_selected_module();actions_root=Path(__file__).parent.parent
        wire={k:v for k,v in inputs.items() if k!='_operation'}
        if operation=='claim':
            return selected.claim(runtime_port,root,provider,ledger,plan,wire,actions_root=actions_root)
        if operation=='native_accept':
            chosen,turn_inputs=native_acceptance(wire)
            return selected.accept(runtime_port,root,provider,ledger,plan,wire,chosen,turn_inputs,actions_root=actions_root)
    audience = inputs.get("publication", "")
    audience_snapshot = None
    if audience and operation in {"claim", "accept", "turn_result", "check_prepare", "task_status"}:
        from prfix.publishing import audience_scope
        from prfix import decisions, splitting
        share_snapshot = (("target" not in plan or plan["target"].get("kind") == "repository_issue")
                          and decisions.occurrence(plan) is None
                          and splitting.occurrence(plan) is None)
        if share_snapshot and (operation in {"claim", "accept"}
                               or operation == "turn_result" and inputs.get("status") == "succeeded"):
            audience_snapshot = app._snapshot(root, provider, plan)
        plan, inputs = audience_scope(root, provider, ledger, plan, operation, inputs, snapshot=audience_snapshot)
    if operation == "native_accept":
        selected, turn_inputs = native_acceptance(inputs)
        result = dispatch(selected["accept_operation"], root, provider, ledger, plan, turn_inputs,
                          _native_delivery="target" in plan)
        # Workflow outputs need the native report, not a second copy of findings
        # from acceptance feedback. Large retries keep their original assignment
        # available by immutable reference in the same session.
        result.pop("feedback", None)
        if result.get("retry"):
            claim = app._claim(ledger, inputs["claim"])
            result["task_input"] = {"assignment_reference": claim["assignment"],
                                    "original_failure": result["task_input"]["original_failure"]}
        return {**result, "agent": selected["agent"], "native_report": selected.get("report")}
    if operation == "claim":
        return app.prepare_claim(root, provider, ledger, plan, inputs, runtime_port=runtime_port,
                                 _audience_snapshot=audience_snapshot)
    if operation == "accept":
        return app.accept(root, provider, ledger, plan, inputs, _audience_snapshot=audience_snapshot)
    if operation == "turn_result":
        return app.turn_result(root, provider, ledger, plan, inputs, _audience_snapshot=audience_snapshot)
    if operation == "extend":
        return ledger.extend(inputs["authorization"]["request_id"], inputs["name"], inputs["amount"], inputs["authorization"])
    if operation == "task_status":
        result = app.task_status(root, provider, ledger, plan, inputs, runtime_port=runtime_port)
        if audience:
            retained = read_artifact(root, result["report"])
            result.update(agent=retained["agent"], structured=retained["report"])
        return result
    if operation == "check_prepare":
        # One fixed original producer, shared by legacy and sealed routes.
        module=__import__(app.__package__+'.checklist',fromlist=['checklist'])
        return module.prepare(root,provider,ledger,plan,inputs)
    if operation == "coverage":
        return app.coverage(root, provider, ledger, plan, inputs, runtime_port=runtime_port)
    if operation == "alignment":
        return app.alignment(root, provider, ledger, plan, inputs)
    if operation == "alignment_gate":
        # Read-only: the current-alignment gate over retained alternatives analysis (#23).
        return app.alignment_gate(root, plan, app._snapshot(root, provider, plan))
    if operation == "completion":
        if "target" in plan:
            repository = app._repository_target(plan)
            coordinates = {"plan_reference": inputs["plan"], "operation": inputs["_operation"]}
            result = (repository.completion(root, provider, ledger, plan, **coordinates)
                      if plan["target"]["kind"] == "repository_issue"
                      else repository.completion(root, ledger, plan, **coordinates))
            if not _completion_settled(result):
                raise ValueError("selected task/finalizer plan remains incomplete")
            return result
        from prfix.publishing import readiness
        result = readiness(root, provider, ledger, plan, runtime_port=runtime_port)
        if not _completion_settled(result):
            raise ValueError("selected task/finalizer plan remains incomplete")
        return result
    if operation == "ci":
        from prfix.ci import observe
        observed = observe(provider, plan, ledger, inputs["_operation"])
        with ledger.transaction():
            ledger.db.execute("INSERT INTO ci_observations VALUES(?,?,?,?)",
                              (inputs["_operation"], observed["head"], observed["status"], canonical(observed).decode()))
        return observed
    if operation in {"decisions_gate", "decisions_answer", "decisions_status"}:
        from prfix import decisions
        handler = {"decisions_gate": decisions.gate, "decisions_answer": decisions.answer,
                   "decisions_status": decisions.status}[operation]
        return handler(root, provider, ledger, plan, inputs)
    if operation in {"alternatives_next", "alternatives_accept", "alternatives_answer", "alternatives_status"}:
        # The staged alternatives procedure, one native stage or gate at a time (workflows/alternatives.yml).
        from prfix import alternatives
        handler = {"alternatives_next": alternatives.next_step, "alternatives_accept": alternatives.accept,
                   "alternatives_answer": alternatives.answer, "alternatives_status": alternatives.status}[operation]
        return handler(root, provider, ledger, plan, inputs)
    if operation in {"split_build", "split_validate", "split_apply"}:
        # The splitting entries' local operation, gated by per-commit validation (workflows/splitting.yml).
        from prfix import splitting
        handler = {"split_build": splitting.build, "split_validate": splitting.validate,
                   "split_apply": splitting.apply}[operation]
        return handler(root, provider, ledger, plan, inputs)
    if operation in {"responses_settle", "responses_status"}:
        from prfix import responses
        handler = responses.settle if operation == "responses_settle" else responses.status
        return handler(root, provider, ledger, plan, inputs)
    if operation.startswith("publication_") or operation in ("merge_proposal", "approval_proposal"):
        from prfix.publishing import dispatch as publish
        return publish(operation, root, provider, ledger, plan, inputs)
    raise ValueError("unknown portable application operation")


def native_result(inputs):
    mode = inputs.get("mode", "initial")
    modes = {"initial", "retry", "checklist"}
    results = inputs.get("results", {})
    extra = set(results) - modes
    if mode not in modes or not modes <= set(results) or any(
            not re.fullmatch(r"initial_[a-f0-9]{20}", key) for key in extra):
        raise ValueError("invalid declared native mode")
    active = [key for key, value in results.items() if value.get("status") == "succeeded"]
    if (len(active) != 1 or any(value.get("status") not in ("succeeded", "skipped")
                                for value in results.values())
            or (mode != "initial" and active[0] != mode)
            or (mode == "initial" and active[0] not in {"initial", *extra})):
        raise ValueError("native turn branches did not select exactly one result")
    return {**results[active[0]]["output"],
            "accept_operation": "accept" if mode == "checklist" else "turn_result"}


def native_acceptance(inputs):
    selected = native_result(inputs)
    turn_inputs = {key: inputs[key] for key in ("plan", "claim", "round", "publication") if key in inputs}
    turn_inputs.update({key: value for key, value in selected.items() if key != "accept_operation"})
    turn_inputs["retried"] = inputs.get("mode", "initial") == "retry"
    return selected, turn_inputs


def _retained_result(root, reference):
    """Restore the reference omitted from its own immutable artifact's hash."""
    value = read_artifact(root, reference)
    value["result"]["evidence"]["artifact"] = reference
    return value


def _execute(operation, root, provider, ledger, plan, inputs, ident, fingerprint, saved, *, runtime_port=None):
    if saved and saved["state"] == "complete":
        if _selected_binding(runtime_port):
            return {"result":_selected_module().replay_execute(runtime_port,root,ledger,plan,inputs,
                actions_root=Path(__file__).parent.parent)}
        if _ordinary_binding(runtime_port):
            return {"result":_ordinary_module().replay(runtime_port.port,root,ledger,plan,inputs,ident,fingerprint,
                _actions_root=Path(__file__).parent.parent)}
        result = _retained_result(root, saved["result"])["result"]
        return {"result": result}
    if saved and not read_only(operation, plan) and not _ordinary_binding(runtime_port) and not _selected_binding(runtime_port):
        # Recheck service proof at execution time. Reconciliation hooks
        # remain read-only, and unknown effects never authorize replay.
        observed = None
        if operation in {"publication_execute", "publication_record", "publication_recover"}:
            from prfix.publishing import reconcile_operation
            observed = reconcile_operation(root, provider, ledger, plan, inputs)
        if not observed or observed.get("outcome") != "no_effect":
            raise ValueError("interrupted helper effect remains unresolved; reconcile original operation")
    elif not saved:
        with ledger.transaction():
            ledger.db.execute("INSERT INTO operations(id,kind,input,state) VALUES(?,?,?,?)",
                              (ident, operation, fingerprint, "uncertain"))
    try:
        output = dispatch(operation, root, provider, ledger, plan, {**inputs, "_operation": ident},
                          runtime_port=runtime_port)
    except Exception:
        if read_only(operation, plan):
            # No effect to resolve: a failed read leaves its key free to retry.
            with ledger.transaction():
                ledger.db.execute("DELETE FROM operations WHERE id=? AND state='uncertain'", (ident,))
        raise
    if _ordinary_binding(runtime_port):
        return _ordinary_module().completed(runtime_port,output)
    if _selected_binding(runtime_port):
        return _selected_module().completed(runtime_port,output)
    result = {"output": output, "evidence": {"operation": ident, "input": fingerprint}}
    reference = artifact(root, {"operation": ident, "input": fingerprint, "result": result})
    result["evidence"]["artifact"] = reference
    # The artifact stores the evidence before its own reference to avoid
    # a self-referential hash. Validation reconstructs that one field.
    with ledger.transaction():
        ledger.db.execute("UPDATE operations SET state='complete',result=? WHERE id=?", (reference, ident))
    return {"result": result}


def _reconcile(operation, root, provider, ledger, plan, inputs, ident, fingerprint, saved):
    if saved and saved["state"] == "complete":
        result = _retained_result(root, saved["result"])["result"]
        return {"outcome": "completed", "proof": {"artifact": saved["result"], "input": fingerprint}, "result": result}
    if operation in {"publication_execute", "publication_record", "publication_recover"} and saved:
        from prfix.publishing import reconcile_operation
        observed = reconcile_operation(root, provider, ledger, plan, inputs)
        if observed.get("outcome") == "completed":
            result = {"output": {"id": inputs["id"], "receipt": observed["result"]},
                      "evidence": {"operation": ident, "input": fingerprint, "publication_proof": observed["proof"]}}
            return {"outcome": "completed", "proof": observed["proof"], "result": result}
        return observed
    if saved is None:
        return {"outcome": "no_effect", "proof": {"absent_application_operation": ident}}
    if read_only(operation, plan):
        return {"outcome": "no_effect", "proof": {"read_only_application_operation": ident}}
    return {"outcome": "unknown", "proof": {"unresolved_application_operation": ident}}


def _validate_checkpoint(operation, root, provider, ledger, plan, inputs, ident, fingerprint, checkpoint, *, runtime_port=None):
    evidence = checkpoint.get("evidence", {})
    valid = evidence.get("operation") == ident and evidence.get("input") == fingerprint
    publication_validated = False
    current_snapshot = None
    if valid and evidence.get("artifact"):
        value = _retained_result(root, evidence["artifact"])
        expected = value["result"]
        valid = expected == checkpoint and value["operation"] == ident and value["input"] == fingerprint
    elif valid and evidence.get("publication_proof") and operation in {"publication_execute", "publication_record", "publication_recover"}:
        from prfix.publishing import validate_operation
        valid = validate_operation(root, provider, ledger, plan, inputs, checkpoint.get("output", {}))
        publication_validated = True
    else:
        valid = False
    if valid and "target" in plan:
        repository = app._repository_target(plan)
        coordinates = {**inputs, "_operation": ident}
        current = (repository.checkpoint(operation, root, provider, ledger, plan, coordinates, checkpoint["output"])
                   if plan["target"]["kind"] == "repository_issue"
                   else repository.checkpoint(operation, root, ledger, plan, coordinates, checkpoint["output"]))
        return {"valid": bool(current)}
    if valid and operation == "native_accept":
        selected, inputs = native_acceptance(inputs)
        operation = selected["accept_operation"]
    if valid and not publication_validated and operation in {"publication_execute", "publication_record", "publication_recover"}:
        from prfix.publishing import validate_operation
        valid = validate_operation(root, provider, ledger, plan, inputs, checkpoint["output"])
    if valid and operation == "claim" and checkpoint["output"].get("invoke"):
        retained = app._claim(ledger, checkpoint["output"]["claim"])
        assignment = read_artifact(root, retained["assignment"])
        # An explicit continuation retired this claim; its execution cannot resume.
        valid = retained["state"] != "superseded"
        if valid and retained["state"] not in {"complete", "optional_failed"}:
            current = app._snapshot(root, provider, plan)
            current_snapshot = current
            if assignment["task"]["writes"]:
                from prfix.core import verify_writer_lease
                verify_writer_lease(root, plan["logical_run"], retained["id"])
                valid = current["local_head"] == assignment["snapshot"]["local_head"] and current["head"] == assignment["snapshot"]["head"]
                # The original writer may have unfinished edits. Its final
                # report must still account for all bytes before acceptance.
                current = {**current, **{key: assignment["snapshot"][key] for key in ("local_tree", "diff")}}
            current_fingerprint = app._fingerprint(current, assignment["task"], ledger)
            payload = assignment.get("payload", {})
            if payload:
                current_fingerprint = digest([current_fingerprint, payload])
            current_fingerprint = digest([current_fingerprint, assignment["invocation"]])
            valid = valid and current_fingerprint == retained["fingerprint"]
    if valid and (operation == "check_prepare" or operation == "turn_result" and
                  (checkpoint["output"].get("retry") or checkpoint["output"].get("checklist")) or
                  operation == "accept" and not checkpoint["output"].get("complete")):
        retained = app._claim(ledger, inputs["claim"])
        if retained["state"] == "superseded":
            valid = False
        elif retained["state"] not in {"complete", "optional_failed"}:
            assignment = read_artifact(root, retained["assignment"])
            valid = app.continuation_current(root, provider, ledger, plan, retained, assignment)
    if valid and inputs.get("publication") and operation in {"claim", "check_prepare", "turn_result"}:
        retained = app._claim(ledger, checkpoint["output"]["claim"] if operation == "claim" else inputs["claim"])
        if retained["state"] not in {"complete", "optional_failed"}:
            from prfix.publishing import audience_scope
            from prfix.publication import PublicationError
            try:
                audience_scope(root, provider, ledger, plan, operation, inputs, snapshot=current_snapshot)
            except (ValueError, KeyError, TypeError, PublicationError):
                valid = False
    if valid and operation == "completion":
        from prfix.publishing import readiness, completed_merge
        current = readiness(root, provider, ledger, plan, runtime_port=runtime_port)
        old = checkpoint["output"]
        valid = _completion_settled(current) and (not old["ready"] or current["ready"] and current["head"] == old["head"] and current["target"] == old["target"])
        if not valid:
            valid = completed_merge(root, provider, ledger, plan, old)
    return {"valid": bool(valid)}


def _completion_settled(result):
    """Whether a readiness result ends the run: complete, or settled analysis with only head-bound work withheld.

    A provisional run ends with its analysis settled and only work that needs a
    reconciled head withheld; it is never complete or ready. Retained
    alternatives analysis that does not release review ends the same way.
    """
    analyzed = "missing" in result and not result["missing"] and not result["unresolved"]
    return bool(result["complete"] or analyzed and (result["provisional"].get("provisional")
                                                    or "current_alignment" in result.get("withheld", [])))


def handle(operation, request, root=None, provider=None):
    # Only this captured capsule opts in. The original body is retained once;
    # the fixed child calls it directly after installing the SAME absolute end.
    capsule = Path(__file__).parent / 'prfix/ordinary_input_capsule.json'
    current = Path(__file__).parent / 'prfix/selected_current_input_capsule.json'
    if current.exists():
        if capsule.exists():
            raise ValueError('conflicting captured input capsule families')
        selected=_selected_module()
        if selected.process_selected(operation,request):
            process=__import__(app.__package__+'.ordinary_process',fromlist=['ordinary_process'])
            return process.invoke(operation,request,root,provider)
    if capsule.exists():
        process = __import__(app.__package__+'.ordinary_process', fromlist=['ordinary_process'])
        if process._selected(operation, request):
            return process.invoke(operation, request, root, provider)
    from prfix import issue_deadline
    inputs = request.get('input')
    invoked = inputs.get('operation') if operation == 'invoke' and isinstance(inputs, dict) else operation
    issue = invoked in {'issue_alternatives_snapshot_request', 'prepare_issue', 'issue_alternatives_bind_owner',
                        'alternatives_next', 'alternatives_accept', 'alternatives_answer', 'alternatives_status',
                        'issue_alternatives_dispose', 'issue_alternatives_finalize', 'issue_alternatives_commit_finalization',
                        'issue_alternatives_dispose_finalized'}
    payload = inputs.get('payload') if operation == 'invoke' and isinstance(inputs, dict) else inputs
    if (not issue and 'caller_deadline' in request and isinstance(payload, dict)
            and isinstance(payload.get('plan'), str)):
        plan = app.load_plan(Path(root or Path.cwd()).resolve(strict=True), payload['plan'])
        issue = plan.get('target', {}).get('kind') == 'repository_issue'
    if issue and 'caller_deadline' in request:
        with issue_deadline.scope(request):
            return _handle(operation, request, root, provider)
    return _handle(operation, request, root, provider)


def _handle(operation, request, root=None, provider=None):
    root = Path(root or Path.cwd()).resolve(strict=True)
    if request.get("protocol") != "action-v1" or request.get("phase") not in {"bindings", "execute", "validate_checkpoint", "reconcile"}:
        raise ValueError("unsupported helper protocol/phase")
    engine_envelope = request
    if operation == "invoke":
        envelope = request.get("input")
        if (not isinstance(envelope, dict) or set(envelope) != {"operation", "payload"}
                or not isinstance(envelope["payload"], dict)):
            raise ValueError("helper envelope requires an operation and one object payload")
        operation = text(envelope["operation"], "helper operation")
        request = {**request, "input": envelope["payload"]}
    phase = request["phase"]
    if operation in {"snapshot_request", "entry_preset", "iter_identity", "iter_route", "prepare", "approvers_collect",
                     "approvers_check", "flakes_snapshot_request", "flakes_collect", "flakes_check",
                     "issue_alternatives_snapshot_request", "prepare_issue", "drafting_prepare"}:
        from prfix.preparation import handle as preparation
        return preparation(operation, request, root, provider, engine_envelope=engine_envelope)
    inputs = request.get("input")
    if not isinstance(inputs, dict) or not isinstance(inputs.get("plan"), str):
        raise ValueError("helper input requires immutable plan reference")
    plan = app.load_plan(root, inputs["plan"])
    local = "target" in plan
    if local:
        repository = app._repository_target(plan)
        repository.guard(plan, operation, inputs)
        repository.verify_binding(root, plan, inputs["plan"])
    if plan.get("kind") == "issue-alternatives":
        from prfix.issue_alternatives import handle as issue_handle
        return issue_handle(root, plan, inputs, engine_envelope)
    verify_closure(root, plan, request.get("context", {}).get("execution_fingerprint"))
    if local and plan["target"]["kind"] == "repository_drafting":
        provider = None
    else:
        provider = provider or (GitHub(root, host=plan["repository"]["host"]) if local else GitHub(root))
        provider.read_only = phase != "execute"
    key = request.get("context", {}).get("operation_key")
    if not isinstance(key, str) or not key:
        raise ValueError("engine-owned logical operation identity required")
    ident = digest([plan["logical_run"], operation, key])
    fingerprint = digest([plan["fingerprint"], inputs])
    response = {"protocol": "action-v1", "phase": phase}
    if phase == "bindings":
        return {**response, "capabilities": ["bindings", "execute", "validate_checkpoint", "reconcile"],
                "read_only_phases": ["bindings", "validate_checkpoint", "reconcile"],
                "bindings": {"format": FORMAT, "plan": plan["fingerprint"], "logical_run": plan["logical_run"],
                             "execution_fingerprint": plan["execution_fingerprint"], "definitions": plan["definitions"]}}
    with Ledger(root, plan["logical_run"], None if local else plan["pr"]["url"], read_only=phase != "execute", journal_mode="DELETE" if local else "WAL") as ledger:
        if local:
            if repository._owner(ledger, plan, inputs["plan"])[1] is None:
                raise ValueError("repository drafting ownership missing")
        saved = ledger.db.execute("SELECT * FROM operations WHERE id=?", (ident,)).fetchone()
        if saved and (saved["kind"] != operation or saved["input"] != fingerprint):
            raise ValueError("helper operation identity conflict")
        runtime_port = None
        # Only the original envelope, after global closure and operation guards.
        # Completed execute replays return their immutable journal result.
        if (plan.get("assignment_contract") == "cf-initial-assignment-v1"
                and (phase == "execute" and operation in {"claim", "task_status", "coverage", "completion"}
                     and (not saved or saved["state"] == "uncertain" and operation in READ_ONLY)
                     or phase == "validate_checkpoint" and operation == "completion")):
            from prfix.runtime_controls import RuntimeComponentPort, RuntimeUnavailable
            try:
                runtime_port = RuntimeComponentPort.from_engine_envelope(engine_envelope)
            except RuntimeUnavailable:
                pass
        ordinary_source=Path(__file__).parent/'prfix/ordinary_input_capsule.json'
        current_source=Path(__file__).parent/'prfix/selected_current_input_capsule.json'
        if current_source.exists():
            if ordinary_source.exists():
                raise ValueError('conflicting captured input capsule families')
            selected=_selected_module()
            if operation=='check_prepare' and selected.owns(plan,ledger,inputs,'native_accept'):
                checkpoint=__import__(app.__package__+'.selected_checklist_checkpoint',fromlist=['selected_checklist_checkpoint'])
                source=__import__(app.__package__+'.ordinary_checklist_source',fromlist=['CheckPreparePort'])
                port=(source.CheckPreparePort.from_original_envelope(engine_envelope)if phase=='execute'else
                    source.CheckPreparePort.from_recovery_envelope(engine_envelope))
                outcome=(checkpoint.execute(port,root,provider,ledger,plan,_actions_root=Path(__file__).parent.parent)if phase=='execute'else
                    checkpoint.recover(port,root,provider,ledger,plan,checkpoint=request.get('checkpoint',{}).get('result',{}),
                    _actions_root=Path(__file__).parent.parent))
                return {**response,**outcome}
            if operation in ('claim','native_accept') and selected.owns(plan,ledger,inputs,operation,saved=saved):
                if phase=='execute':
                    runtime_port=selected.bind(engine_envelope,root,ledger,plan,inputs,ident,fingerprint,operation=operation)
                else:
                    outcome=selected.recover(engine_envelope,root,ledger,plan,inputs,ident,fingerprint,operation=operation,
                        checkpoint=request.get('checkpoint',{}).get('result',{}),actions_root=Path(__file__).parent.parent)
                    return {**response,**outcome}
        if ordinary_source.exists() and operation=='check_prepare':
            # Initial-only source qualification cannot issue an unqualified
            # same-session continuation before its later acceptance refuses.
            raise ValueError('ordinary checklist continuation remains HOLD pending original continuation proof')
        if ordinary_source.exists() and operation in ('claim','native_accept'):
            ordinary=_ordinary_module()
            if phase=='execute':
                runtime_port=ordinary.bind(engine_envelope,root,ledger,plan,inputs,ident,fingerprint,operation=operation)
            else:
                outcome=ordinary.recover(engine_envelope,root,ledger,plan,inputs,ident,fingerprint,operation=operation,
                    checkpoint=request.get('checkpoint',{}).get('result',{}),_actions_root=Path(__file__).parent.parent)
                return {**response,**outcome}
        if phase == "execute":
            outcome = _execute(operation, root, provider, ledger, plan, inputs, ident, fingerprint, saved,
                               runtime_port=runtime_port)
        elif phase == "reconcile":
            outcome = _reconcile(operation, root, provider, ledger, plan, inputs, ident, fingerprint, saved)
        else:
            outcome = _validate_checkpoint(operation, root, provider, ledger, plan, inputs, ident,
                                           fingerprint, request.get("checkpoint", {}).get("result", {}), runtime_port=runtime_port)
        return {**response, **outcome}


def main():
    if len(sys.argv) not in {2, 3}:
        raise ValueError("usage: action.py OPERATION [CONTINUATION.json]")
    operation = sys.argv[1]
    if operation == "continue":
        source = Path(sys.argv[2]).read_bytes() if len(sys.argv) == 3 else sys.stdin.buffer.read(MAX_JSON + 1)
        request = bounded_json(source)
        if not isinstance(request, dict) or set(request) != {"plan", "name", "amount", "authorization"}:
            raise ValueError("continuation requires plan, name, amount and exact authorization")
        root = Path.cwd()
        plan = app.load_plan(root, request["plan"])
        if "target" in plan:
            raise ValueError("repository drafting plan is compiler-only; continuations are not enabled")
        if plan.get("kind") == "issue-alternatives":
            raise ValueError("issue alternatives plan is compiler-only; continuations are not enabled")
        with Ledger(root, plan["logical_run"], plan["pr"]["url"]) as ledger:
            result = ledger.extend(request["authorization"]["request_id"], request["name"], request["amount"], request["authorization"])
    else:
        result = handle(operation, bounded_json(sys.stdin.buffer.read(MAX_JSON + 1)))
    encoded = canonical(result)
    if len(encoded) > MAX_JSON:
        raise ValueError("helper response exceeds 1 MiB")
    sys.stdout.buffer.write(encoded + b"\n")


if __name__ == "__main__":
    main()
