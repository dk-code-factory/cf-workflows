"""Completed strict initial results, with independently validated capture routing.

This resolver grants no execution, continuation, publication or global currency.
The original claim and every accepted artifact remain the only retained result.
"""
from . import initial_candidate, initial_runtime, runtime_controls as runtime
from .core import canonical, digest, read_artifact, state_directory


def _snapshot(root, provider, snapshot, port):
    """Recover only an already retained canonical capture in a trusted checkpoint."""
    if (type(port) is runtime.RuntimeComponentPort and port._phase == 'validate_checkpoint'
            and getattr(provider, 'read_only', False) and getattr(provider, 'last_capture', None) is not None):
        body = provider.last_capture
        reference = 'artifacts/' + digest(body) + '.json'
        state = state_directory(root, missing_ok=True)
        if state is None or canonical(read_artifact(root, reference)) != canonical(body):
            raise ValueError('checkpoint capture artifact differs from current capture')
        path = state / reference
        with path.open('rb') as stream:
            retained = stream.read((16 << 20) + 1)
        if retained != canonical(body):
            raise ValueError('checkpoint capture artifact is not canonical')
        return {**snapshot, 'evidence_reference': reference}
    return snapshot


def _candidate(root, provider, ledger, plan, task, snapshot):
    from . import app
    assignment = app._initial_assignment(root, provider, ledger, plan, task, snapshot, {}, '', 0)
    return initial_candidate.render(assignment, turns=plan['turns'])


def _projection(evidence):
    """V1 semantic allowlist after the strict full evidence validator.

    Each capture owns its current_run and exact native query digest. Neither is
    compared across captures; every admitted component/control field is kept.
    Unknown fields are rejected by initial_runtime's parser before projection.
    """
    return {'version': 1, **{key: evidence[key] for key in (
        'kind', 'execution_authority', 'task_payload', 'coordinate',
        'component_file_sha256', 'controls')}}


def resolve(root, provider, ledger, plan, task, snapshot, inputs, *, runtime_port=None,
            candidate=None, verified=None, allow_scoped=True):
    from . import app
    current = app._current(ledger, snapshot, task) if task.get('cacheable', True) else None
    strict = plan.get('assignment_contract') == initial_candidate.CONTRACT
    if not strict or current and candidate is None:
        # Existing status/coverage consumers keep their same-global behavior.
        # Claim callers supply their complete prospective candidate below.
        return current
    # A read-only checkpoint never creates or repairs a capture artifact. A
    # missing reference cannot be replaced with the old assignment's reference.
    try:
        snapshot = _snapshot(root, provider, snapshot, runtime_port)
        if candidate is None:
            candidate = _candidate(root, provider, ledger, plan, task, snapshot)
    except (ValueError, OSError, KeyError, TypeError):
        return None
    if current and candidate is not None and app._candidate_matches(
            root, ledger, task, current, candidate, plan=plan):
        return current
    # All other conservative users continue to call app._current directly.
    if (not allow_scoped or candidate is None or type(runtime_port) is not runtime.RuntimeComponentPort
            or type(inputs.get('payload', {})) is not dict or inputs.get('payload', {}) != {}
            or candidate['task_input']['payload'] != {} or inputs.get('publication')
            or set(inputs) - {'plan', 'task', 'claim', 'turns', '_operation', 'payload', 'cycle', 'publication'}
            or initial_candidate.validate_plan(plan) != initial_candidate.CONTRACT
            or not initial_candidate.eligible(plan, task)):
        return None
    if ledger.db.execute("SELECT 1 FROM claims WHERE task=? AND state IN ('claimed','incomplete') LIMIT 1",
                         (task['id'],)).fetchone():
        return None
    rows = ledger.db.execute("SELECT * FROM claims WHERE task=? AND state='complete' ORDER BY rowid DESC",
                             (task['id'],)).fetchall()
    if not rows:
        return None
    # The current immutable plan is already verified by action dispatch. Direct
    # callers cannot supply copied evidence or promote an ordinary input port.
    reference = inputs.get('plan')
    if not reference:
        reference = 'artifacts/' + digest(plan) + '.json'
    try:
        if canonical(app.load_plan(root, reference)) != canonical(plan):
            return None
        fingerprint = app._fingerprint(snapshot, task, ledger)
        _, _, claim = app._claim_route(ledger, plan, task, fingerprint)
        if verified is None:
            verified = initial_runtime.inspect(runtime_port, reference, claim, candidate,
                                               plan, task, snapshot, {'turns': plan['turns']})
        if (type(verified) is not runtime.VerifiedInitialRuntime
                or not initial_runtime.matches_delivery(verified, reference, claim, candidate)):
            return None
        fresh = initial_runtime._validate_evidence(verified.evidence_json,
            initial_runtime.call(reference, claim, candidate), plan, task, snapshot, phase=runtime_port._phase)
        runtime._current(fresh['current_run'], runtime_port._context, runtime_port._owner, runtime_port._phase)
    except (ValueError, OSError, KeyError, TypeError, RecursionError, OverflowError):
        return None
    for row in rows:
        original = dict(row)
        try:
            assignment = app._assignment_contract(root, plan, task, original)
        except (ValueError, OSError, KeyError, TypeError):
            continue  # Invalid old metadata cannot authorize scoped reuse.
        if initial_runtime.FIELD not in assignment:
            continue
        if not app._candidate_matches(root, ledger, task, original, candidate, plan=plan):
            continue
        old = initial_runtime.validate(root, assignment, candidate, plan)
        if canonical(_projection(old)) != canonical(_projection(fresh)):
            continue
        wrapper = read_artifact(root, original['report'])
        if not app.verify_report(root, task, wrapper['report']):
            raise ValueError('accepted initial report no longer verifies')
        # Source recapture includes every model-visible candidate field. A
        # concurrent drift cannot turn an inspected prospective call into a hit.
        try:
            final = _snapshot(root, provider, app._snapshot(root, provider, plan), runtime_port)
            if canonical(_candidate(root, provider, ledger, plan, task, final)) != canonical(candidate):
                return None
        except (ValueError, OSError, KeyError, TypeError):
            return None
        return original
    return None
