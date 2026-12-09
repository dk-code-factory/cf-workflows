"""Genuine native scope assessment, original input gate and local approved split.

The human answer is sent through the supported engine CLI using the observed
original gate/evidence identity. Provider and GitHub remain closed fixtures.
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

from cf_workflows import recovery
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import snapshot
from tests.test_installed_splitting_rewrite_engine_runtime import InstalledSplittingRewriteEngine

INSTRUCTION = 'Assess scope and ask before moving unrelated notes into a local split. Do not publish or push.'
REPORT = '''
base_report = report
def report(assignment, workspace):
    ctx=assignment['splitting']
    assert ctx['entry']=='dk-pr-split' and ctx['writes'] is False and ctx['publication'] is False
    assert ctx['skills']==[] and set(ctx['context']['changes'])=={'value.py','notes.md'}
    assert all(item['owned'] for item in ctx['context']['commits'])
    result={'outcome':'split','assessments':[{'path':path,
        'scope':'unrelated' if path=='notes.md' else 'core',
        'reason':'Independent notes are unrelated to the value correction.'} for path in ctx['context']['changes']],
        'splits':[{'id':'notes','kind':'unrelated','paths':['notes.md'],'branch':'split/notes',
            'title':'Add independent notes','body':'Moved from https://github.com/fixture/repository/pull/7.\\n',
            'message':'Add independent notes\\n','reason':'The notes are independent of the core change.'}],
        'source_message':'Move independent notes into their own split\\n',
        'summary':'Keep the value change and move independent notes only after approval.','questions':[]}
    output=base_report(assignment,workspace)
    output['deliverables']=json.dumps({'split':result})
    return output
'''



def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
