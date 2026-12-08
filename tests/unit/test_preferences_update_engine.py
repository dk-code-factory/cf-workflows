"""One original exact-ID preference UPDATE, currently source-held."""
import os
import unittest
from tests import preferences_update_component as component






def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
