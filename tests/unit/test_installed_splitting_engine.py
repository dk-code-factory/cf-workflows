"""Original splitting entry assessments through genuine helper/native lifecycle.

The reviewed source-bound controller runs actual installed helpers, native
claims and results. Provider, GitHub and local helper/container boundaries are
scripted. No rewriting or publication is authorized by these default cases.
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, recovery, splitting
from tests import test_installed_decisions_engine_runtime as decisions
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import snapshot


INSTRUCTION = 'Assess every original commit and changed path without rewriting or publication.'
REPORT = '''
base_report = report
def report(assignment, workspace):
    assert assignment['task']['writes'] is False
    ctx = assignment['splitting']
    assert ctx['writes'] is False and ctx['publication'] is False and ctx['skills'] == []
    assert len(ctx['context']['commits']) == 1 and ctx['context']['changes'] == ['value.py']
    assert all(item['owned'] for item in ctx['context']['commits'])
    if ctx['entry'] == 'dk-commit-split':
        assert assignment['task']['skill'] == 'inspect-commits'
        result = {'outcome':'no_change','assessments':[{'commit':item['sha'],
            'reason':'One original logical change; its final tree is preserved.'}
            for item in ctx['context']['commits']], 'series':[],
            'summary':'The original commit boundary holds.', 'questions':[]}
    else:
        assert ctx['entry'] == 'dk-pr-split' and assignment['task']['skill'] == 'assess-scope'
        result = {'outcome':'keep','assessments':[{'path':path,'scope':'core',
            'reason':'The changed path implements the one original PR change.'}
            for path in ctx['context']['changes']], 'splits':[], 'source_message':None,
            'summary':'The original PR scope holds.', 'questions':[]}
    output = base_report(assignment, workspace)
    output['deliverables'] = json.dumps({'split':result})
    return output
'''




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
