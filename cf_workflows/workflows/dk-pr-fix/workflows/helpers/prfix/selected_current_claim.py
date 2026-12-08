"""Fixed current capsule to original claim SQL; no public execution route."""
from dataclasses import dataclass
from pathlib import Path
from . import selected_claim as original, selected_current_mounted_inputs as source
from . import runtime_controls as rc

_SEAL = object()


@dataclass(frozen=True, init=False)
class CurrentSelectedClaim:
    record_json: bytes
    reentry: bool

    def __init__(self, record, reentry, *, _seal=None):
        rc._require(_seal is _SEAL)
        object.__setattr__(self, 'record_json', rc.go_json(record))
        object.__setattr__(self, 'reentry', reentry)


def claim(port, root, raw_request, ledger, plan, inputs, *, provider, _actions_root=Path('/actions')):
    try:
        plan, inputs = original._preclaim(root, port, ledger, plan, inputs, provider)
        connection = ledger.db
        context = source.read(port, raw_request, _actions_root=_actions_root)
        rc._require(ledger.db is connection)
        return original._claim_context(context, port, root, ledger, plan, inputs, provider=provider)
    except (original.sqlite3.Error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('current selected original claim delivery unavailable') from None


def checkpoint(port, root, raw_request, inputs, *, _actions_root=Path('/actions')):
    try:
        inputs = rc.strict_json(rc.go_json(inputs)); plan = original.core.read_artifact(root, inputs['plan'])
        original._inputs(root, port, plan, inputs)
        context = source.read(port, raw_request, _actions_root=_actions_root)
        return original._checkpoint_context(context, port, root, plan, inputs)
    except (original.sqlite3.Error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('current selected original claim checkpoint unavailable') from None
