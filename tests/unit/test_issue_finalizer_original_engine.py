"""Genuine original graph/native5/finalizer2 component; requires exact supplied artifacts."""
import os
import unittest
from tests import issue_finalizer_original_runtime as original



def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
