"""Scoped fixture modules that leave ordinary Python imports intact."""
from contextlib import contextmanager
import sys


_MISSING = object()


@contextmanager
def module_overrides(values):
    """Restore only the named stubs, retaining modules imported by the fixture."""
    previous = {name: sys.modules.get(name, _MISSING) for name in values}
    sys.modules.update(values)
    try:
        yield
    finally:
        for name, value in previous.items():
            if value is _MISSING:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value
