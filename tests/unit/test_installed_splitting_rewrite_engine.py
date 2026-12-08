"""Original local rewrite and reassessment through real installed native handles.

Provider, GitHub and local helper/container boundaries are scripted. Only the
explicit local rewrite grant permits Git changes; remote effects are refused.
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
import sys
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, recovery
from tests import test_installed_main_engine_runtime as main
from tests import test_installed_decisions_engine_runtime as decisions
from tests.test_installed_decisions_engine_runtime import InstalledDecisionsEngine
from tests.test_installed_splitting_engine_runtime import InstalledSplittingEngine
from tests.test_installed_dispatch_engine_runtime import snapshot

INSTRUCTION = 'Reorder my independent commits locally, preserving final tree and author identities. Do not push.'
GRANT = {'request_id': 'original-local-rewrite', 'instruction': INSTRUCTION, 'source': 'fixture-user:original'}
REPORT = '''
base_report = report
def report(assignment, workspace):
    ctx = assignment['splitting']
    assert ctx['entry'] == 'dk-commit-split' and ctx['writes'] is False and ctx['publication'] is False
    assert ctx['skills'] == [] and len(ctx['context']['commits']) == 2
    assert set(ctx['context']['changes']) == {'value.py','notes.md'}
    assert all(item['owned'] for item in ctx['context']['commits'])
    records = ctx['context']['commits']
    result = {'outcome':'no_change','assessments':[{'commit':item['sha'],
        'reason':'Independent file changes; all original commits assessed.'} for item in records],
        'series':[], 'summary':'Commit boundaries hold after the original local rewrite.', 'questions':[]}
    if ctx['context']['pass'] == 1:
        assert records[0]['paths'] == ['value.py'] and records[1]['paths'] == ['notes.md']
        result.update(outcome='reorganize', summary='Put the independent notes change first.',series=[
            {'message':item['message'], 'units':[{'commit':item['sha'],'paths':item['paths']}],
             'reason':'Preserve this independent logical change and its author.'} for item in reversed(records)])
    else:
        assert ctx['context']['pass'] == 2
        assert records[0]['paths'] == ['notes.md'] and records[1]['paths'] == ['value.py']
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
