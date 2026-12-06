"""One private original caller end for issue helpers; historical absence is inert."""
from contextlib import contextmanager
from contextvars import ContextVar
import time

from . import runtime_controls

_END = ContextVar('issue_original_caller_end', default=None)


def end():
    return _END.get()


def remaining(limit):
    original = end()
    if original is None:
        return limit
    value = min(limit, original - time.monotonic())
    if value <= 0:
        raise TimeoutError('original issue caller deadline expired')
    return value


@contextmanager
def scope(envelope):
    if 'caller_deadline' not in envelope:
        yield
        return
    # Finite existing helper operation bound, intersected with the exact carrier.
    original = runtime_controls.caller_deadline(envelope, timeout=5.0)
    token = _END.set(original)
    try:
        yield
        remaining(5)
    finally:
        _END.reset(token)
