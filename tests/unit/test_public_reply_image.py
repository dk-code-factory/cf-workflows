"""Finite real offline producer qualification; no workflow/provider execution."""
import os
from pathlib import Path
import unittest
from scripts import public_reply_image as image




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
