"""Two required public compatibility hosts; no artifact/runtime authorization."""
import os
import unittest

from tests import issue_f4_runtime as fixed




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
