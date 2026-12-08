"""One genuine original-engine uncertainty/absence case; artifacts SOURCE HOLD."""
import os
import unittest
from tests import issue_uncertain_absent_runtime as fixed



def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
