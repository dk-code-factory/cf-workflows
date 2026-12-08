"""Explicit single UPDATE component, separate from the original E2E entry."""
import os
import unittest
from tests import preferences_update_stock_component as component




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
