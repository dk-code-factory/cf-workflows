"""Retained, replay-safe preparation operations. No agent or remote mutations.

Adapted from Agent Workflow's portable PR-fix example (MIT; see LICENSE). The
private request is read from the mounted state namespace, never the checkout.
"""
import hashlib
import os
import re

from .core import (STATE_ENV, STATE_MARKER, artifact, atomic_json, bounded_json, digest,
                   read_artifact, state_directory, text)

REQUEST = re.compile(r"requests/[a-f0-9]{64}\.json")


def validate_request(request):
    if not isinstance(request, dict) or set(request) - {"pr", "logical_run", "instructions", "authorizations", "maintain_other", "continuations"}:
        raise ValueError("request supports PR identity, instructions, logical_run, authorizations and continuations only; move orchestration to YAML inputs")
    from .core import identity, auth, continuations
    continuations(request.get("continuations", []))
    identity(request.get("pr"))
    text(request.get("instructions"), "exact original instruction")
    for value in request.get("authorizations", {}).values():
        auth(value)
    if "maintain_other" in request:
        auth(request["maintain_other"])
    return request


def _commit_message_request(request):
    """The fixed main entry chooses a validator; JSON never supplies a callable."""
    if isinstance(request, dict) and "repository" in request:
        from .repository_drafting import validate_request as drafting_request
        return drafting_request(request)
    return validate_request(request)


def _issue_request(request):
    if isinstance(request, dict) and 'repository' in request:
        from .repository_issue import validate_request as issue_request
        return issue_request(request)
    return validate_request(request)


def handle(operation, request, root, provider, *, engine_envelope=None):
    phase = request["phase"]
    inputs = request.get("input")
    context = request.get("context", {})
    key = text(context.get("operation_key"), "engine operation identity")
    execution = text(context.get("execution_fingerprint"), "admitted execution fingerprint")
    if not isinstance(inputs, dict):
        raise ValueError("preparation input must be an object")
    ident = digest([operation, key])
    fingerprint = digest([operation, inputs, execution])
    response = {"protocol": "action-v1", "phase": phase}
    # Read-only phases must neither initialize state nor read a mutable request
    # again after its first snapshot. The engine pins inputs and helper bundles.
    saved = None
    base = None
    raw = os.environ.get(STATE_ENV, "")
    if raw and os.path.lexists(os.path.join(raw, STATE_MARKER)):
        base = state_directory(root)
        directory = base / "preparations"
        if directory.is_symlink():
            raise ValueError("preparation directory must not be a symlink")
        receipt = directory / (ident + ".json")
        if receipt.is_symlink():
            raise ValueError("preparation receipt must not be a symlink")
        if receipt.exists():
            saved = bounded_json(receipt.read_bytes())
            if saved.get("input") != fingerprint:
                raise ValueError("preparation identity conflict")
            value = read_artifact(root, saved["artifact"])
            if value.get("input") != fingerprint:
                raise ValueError("preparation evidence differs")
            saved = value["result"]
    if saved is not None and operation == "prepare_issue":
        from . import issue_alternatives as issue
        plan = issue.validate_plan(root, read_artifact(root, saved["output"]["plan"]), execution)
        issue.verify_binding(root, plan, saved["output"]["plan"])
    if saved is not None and operation == "drafting_prepare":
        from . import repository_drafting as local
        retained = read_artifact(root, saved["output"]["plan"])
        if retained.get('target', {}).get('kind') == 'repository_issue':
            from . import repository_issue as local
            with local.preparation_source(root, provider, engine_envelope, retained['target']['request']) as source:
                plan = local.validate_plan(root, source, retained, execution)
        else:
            plan = local.validate_plan(root, retained, execution)
        local.verify_binding(root, plan, saved["output"]["plan"])
    if saved is not None and operation == "prepare":
        retained = read_artifact(root, saved["output"]["plan"])
        if "target" in retained:
            from . import repository_drafting as local
            if (set(inputs) != {"snapshot", "controls"}
                    or not isinstance(inputs["controls"], dict)
                    or inputs["controls"].get("entry") not in (local.ENTRY, local.ISSUE_ENTRY)):
                raise ValueError("repository main preparation requires the exact drafting entry")
            if retained.get('target', {}).get('kind') == 'repository_issue':
                from . import repository_issue as local
            snapshot = local.validate_request(read_artifact(root, inputs["snapshot"]))
            selected_target = (local.target(snapshot) if retained.get('target', {}).get('kind') == 'repository_issue'
                               else local.target(snapshot, entry=inputs['controls']['entry']))
            if retained.get("target") != selected_target:
                raise ValueError("repository main preparation snapshot differs")
            if retained.get('target', {}).get('kind') == 'repository_issue':
                with local.preparation_source(root, provider, engine_envelope, retained['target']['request']) as source:
                    plan = local.validate_plan(root, source, retained, execution)
            else:
                plan = local.validate_plan(root, retained, execution)
            local.verify_binding(root, plan, saved["output"]["plan"])
    if phase == "bindings":
        return {**response, "capabilities": ["bindings", "execute", "validate_checkpoint", "reconcile"],
                "read_only_phases": ["bindings", "validate_checkpoint", "reconcile"],
                "bindings": {"input": fingerprint, "execution_fingerprint": execution}}
    if phase == "reconcile":
        if saved is not None:
            return {**response, "outcome": "completed", "proof": {"preparation": ident}, "result": saved}
        # Only immutable local artifacts/ledger initialization can precede the
        # atomic receipt. Repeating reads cannot dispatch or publish effects.
        return {**response, "outcome": "no_effect", "proof": {"no_dispatch_or_publication": ident}}
    if phase == "validate_checkpoint":
        return {**response, "valid": saved is not None and saved == request.get("checkpoint", {}).get("result")}
    if saved is not None:
        if operation == "prepare" and phase == "execute":
            from pathlib import Path
            capsule_receipt = saved.get("evidence", {}).get("ordinary_inputs")
            if capsule_receipt is not None or Path(__file__).with_name('ordinary_input_capsule.json').exists():
                from . import ordinary_inputs, runtime_controls
                port = runtime_controls.RuntimeComponentPort.from_engine_envelope(engine_envelope)
                snapshot = validate_request(read_artifact(root, inputs["snapshot"]))
                checked = ordinary_inputs.preparation_original_main(port, snapshot, inputs["controls"],
                    _actions_root=Path(__file__).parent.parent.parent)
                checked.finish()
                if checked.receipt() != capsule_receipt:
                    raise ValueError("original ordinary preparation capsule differs")
        return {**response, "result": saved}
    base = state_directory(root, create=True)
    ordinary_context = None
    if operation == "snapshot_request":
        if (set(inputs) not in ({"request"}, {"request", "entry"})
                or "entry" in inputs and not isinstance(inputs["entry"], str)):
            raise ValueError("snapshot requires request path and optional entry")
        validator = (_issue_request if inputs.get('entry') == 'dk-issue' else
                     _commit_message_request if inputs.get("entry") == "dk-commit-message" else validate_request)
        output = {"snapshot": _snapshot(root, base, inputs["request"], ident, fingerprint,
                                        validator=validator)}
    elif operation == "flakes_snapshot_request":
        if set(inputs) != {"request"}:
            raise ValueError("flake snapshot requires request path")
        from .flakes import validate_request as flakes_request
        output = {"snapshot": _snapshot(root, base, inputs["request"], ident, fingerprint,
                                       validator=flakes_request)}
    elif operation == "issue_alternatives_snapshot_request":
        if set(inputs) != {"request"}:
            raise ValueError("issue alternatives snapshot requires request path")
        from .alternatives import validate_issue_request
        output = {"snapshot": _snapshot(root, base, inputs["request"], ident, fingerprint,
                                        validator=validate_issue_request)}
    elif operation == "entry_preset":
        # A direct publication entry's routing (publish.yml): its declared preset for the
        # exact staged request, or a rejection before any session or effect.
        if set(inputs) != {"request", "entry"}:
            raise ValueError("entry preset requires request path and entry")
        from .prepare import ENTRY_PRESETS, entry_preset
        request = read_artifact(root, _snapshot(root, base, inputs["request"], ident, fingerprint))
        preset = entry_preset(text(inputs["entry"], "entry"), request.get("authorizations", {}))
        output = {"preset": preset, "mode": ENTRY_PRESETS[preset][0]}
    elif operation == "iter_identity":
        if set(inputs) != {"request"}:
            raise ValueError("identity capture accepts only the original staged request path")
        from .iteration import capture_identity
        original = validate_request(read_artifact(root, _snapshot(root, base, inputs["request"], ident, fingerprint)))
        output = capture_identity(root, provider, original, engine_envelope)
    elif operation == "iter_route":
        # cf-workflows:dk-pr-iter (iter.yml): the route preflight chose, confirmed against
        # current identities and the exact staged request before either entry runs.
        if set(inputs) != {"request", "route", "identity", "accounts", "permissions"}:
            raise ValueError("iter route requires request, route, identity, accounts and permissions")
        from .iteration import identity_provider, route_operation
        request = validate_request(read_artifact(root, _snapshot(root, base, inputs["request"], ident, fingerprint)))
        output = route_operation(identity_provider(root, provider), request, inputs)
    elif operation == "prepare":
        if set(inputs) != {"snapshot", "controls"}:
            raise ValueError("prepare requires immutable snapshot and YAML controls")
        from .prepare import prepare
        raw_snapshot = read_artifact(root, inputs["snapshot"])
        if isinstance(raw_snapshot, dict) and "repository" in raw_snapshot:
            from . import repository_issue
            from .repository_drafting import prepare_drafting, validate_request as drafting_request
            if repository_issue.applies(raw_snapshot, inputs['controls']):
                with repository_issue.preparation_source(root, provider, engine_envelope, raw_snapshot) as source:
                    output = repository_issue.prepare_issue(root, source, raw_snapshot, inputs['controls'], execution)
            else:
                snapshot = drafting_request(raw_snapshot)
                output = prepare_drafting(root, snapshot, inputs["controls"], execution,
                                         entry=inputs["controls"].get("entry") if isinstance(inputs["controls"], dict) else None)
        else:
            snapshot = validate_request(raw_snapshot)
            controlled_source = None
            ordinary_context = None
            from pathlib import Path
            controls = inputs["controls"]
            if Path(__file__).with_name('ordinary_input_capsule.json').exists():
                from . import ordinary_inputs, runtime_controls
                port = runtime_controls.RuntimeComponentPort.from_engine_envelope(engine_envelope)
                ordinary_context = ordinary_inputs.preparation_original_main(port, snapshot, controls,
                    _actions_root=Path(__file__).parent.parent.parent)
                snapshot, controls = ordinary_context.compiler_inputs()
                controlled_source = ordinary_context.source
            elif Path(__file__).with_name('native_control_contract.json').exists():
                from . import retained_source, runtime_controls
                port = runtime_controls.RuntimeComponentPort.from_engine_envelope(engine_envelope)
                controlled_source = retained_source.preparation(port, _actions_root=Path(__file__).parent.parent.parent)
            if ordinary_context is not None:
                from . import capture
                # The real preparation route carries the same original read end
                # through every compiler command, including parallel remote reads.
                with capture._read_deadline(ordinary_context.deadline):
                    output = prepare(root, snapshot, controls, execution, provider, controlled_source=controlled_source)
                    ordinary_context.finish()
            else:
                output = prepare(root, snapshot, controls, execution, provider, controlled_source=controlled_source)
    elif operation == "prepare_issue":
        if set(inputs) != {"snapshot", "controls"}:
            raise ValueError("prepare_issue requires immutable snapshot and fixed YAML controls")
        from .issue_alternatives import prepare_issue
        from .alternatives import validate_issue_request
        snapshot = validate_issue_request(read_artifact(root, inputs["snapshot"]))
        output = prepare_issue(root, snapshot, inputs["controls"], execution)
    elif operation == "drafting_prepare":
        if set(inputs) != {"snapshot", "controls"}:
            raise ValueError("drafting_prepare requires immutable snapshot and fixed YAML controls")
        from .repository_drafting import prepare_drafting, validate_request as drafting_request
        controls = inputs["controls"]
        raw_snapshot = read_artifact(root, inputs['snapshot'])
        from . import repository_issue
        if repository_issue.applies(raw_snapshot, controls):
            with repository_issue.preparation_source(root, provider, engine_envelope, raw_snapshot) as source:
                output = repository_issue.prepare_issue(root, source, raw_snapshot, controls, execution)
        else:
            snapshot = drafting_request(raw_snapshot)
            output = prepare_drafting(root, snapshot, controls, execution,
                                     entry=controls.get("entry") if isinstance(controls, dict) else None)
    elif operation == "approvers_collect":
        # cf-workflows:dk-pr-approvers (approvers.yml): read-only evidence, no request or approval.
        if set(inputs) != {"snapshot", "head", "override"}:
            raise ValueError("approver collection requires snapshot, head and override")
        from .approvers import collect_operation, evidence_provider
        request = validate_request(read_artifact(root, inputs["snapshot"]))
        output = collect_operation(root, evidence_provider(root, provider), request, inputs)
    elif operation == "approvers_check":
        if set(inputs) != {"collected", "session"}:
            raise ValueError("approver check requires collected evidence and the session result")
        from .approvers import check_operation, evidence_provider
        output = check_operation(root, evidence_provider(root, provider), inputs)
    elif operation == "flakes_collect":
        # cf-workflows:dk-ci-flakes (flakes.yml): read-only evidence; it waives, saves and writes nothing.
        if set(inputs) != {"snapshot", "options", "targets"}:
            raise ValueError("flake collection requires snapshot, options and targets")
        from .flakes import collect_operation, validate_request as flakes_request
        request = flakes_request(read_artifact(root, inputs["snapshot"]))
        output = collect_operation(root, provider, request, inputs)
    elif operation == "flakes_check":
        if set(inputs) != {"collected", "session"}:
            raise ValueError("flake check requires collected evidence and the session result")
        from .flakes import check_operation
        output = check_operation(root, inputs)
    else:
        raise ValueError("unknown preparation operation")
    result = {"output": output, "evidence": {"preparation": ident, "input": fingerprint}}
    if ordinary_context is not None:
        result["evidence"]["ordinary_inputs"] = ordinary_context.receipt()
    reference = artifact(root, {"input": fingerprint, "result": result})
    atomic_json(base / "preparations" / (ident + ".json"), {"input": fingerprint, "artifact": reference})
    return {**response, "result": result}


def _snapshot(root, base, relative, ident, fingerprint, *, validator=validate_request):
    """The retained snapshot reference of a staged request; the first complete read wins."""
    relative = text(relative, "request path")
    if not REQUEST.fullmatch(relative):
        raise ValueError("request must be a staged requests/<sha256>.json in the state namespace")
    path = base / relative
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("request must not traverse symlinks")
    # Retain the first complete read before subsequent result bookkeeping.
    # A lost receipt cannot silently replace the exact original request.
    staged = base / "preparations" / (ident + ".request.json")
    if staged.is_symlink():
        raise ValueError("request snapshot receipt must not be a symlink")
    if staged.exists():
        retained = bounded_json(staged.read_bytes())
        if retained.get("input") != fingerprint:
            raise ValueError("request snapshot identity conflict")
        reference = retained["snapshot"]
        validator(read_artifact(root, reference))
    else:
        if not path.is_file() or path.stat().st_size > 1 << 20:
            raise ValueError("request must be a bounded regular JSON file")
        data = path.read_bytes()
        if path.name != hashlib.sha256(data).hexdigest() + ".json":
            raise ValueError("staged request differs from its content name")
        snapshot = validator(bounded_json(data))
        reference = artifact(root, snapshot)
        atomic_json(staged, {"input": fingerprint, "snapshot": reference})
    return reference
