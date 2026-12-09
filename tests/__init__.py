"""Shared fixtures and the two independently runnable test suites.

Fixture imports retain their existing names while their tests live in unit/ or
integration/. Suite membership comes from the source directory, never an ID list.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
for directory in (ROOT, ROOT / 'unit', ROOT / 'integration'):
    __path__.append(str(directory))
    if str(directory) not in sys.path:
        sys.path.append(str(directory))
