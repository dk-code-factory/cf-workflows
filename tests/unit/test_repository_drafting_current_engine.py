"""New CURRENT selector; historical scenarios retain their original bodies/caps."""
import os
import unittest

from tests.fixtures.repository_current import binding
import tests.original_repository_git_fresh_engine as original




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
