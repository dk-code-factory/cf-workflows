"""Original public prose editors with actual native acceptance and local commits.

The source-bound controller runs real helpers and native lifecycle. Provider,
GitHub and the local helper/container boundary are scripted, with no release,
container/image, live-provider or language-compliance qualification.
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

from cf_workflows import admission, dk_pr_fix, prose, recovery
from tests import test_installed_decisions_engine_runtime as decisions
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import snapshot

BEFORE = '# Setup\n\nIn order to use the tool, run `make setup` before builds.\n'
AFTER = '# Setup\n\nTo use the tool, run `make setup` before builds.\n'
REPORT = '''
base_report = report
def report(assignment, workspace):
    assert assignment['task']['kind'] == 'cleanup' and assignment['task']['writes'] is True
    assert assignment['prose']['writes'] == ['guide.md']
    assert assignment['prose']['commit'] is False and assignment['prose']['publication'] is False
    target = workspace / 'guide.md'
    before = target.read_bytes()
    assert before == BEFORE.encode()
    target.write_text(AFTER)
    output = base_report(assignment, workspace)
    body = {'changed_locations':[{'path':'guide.md','start':3,'end':3,'reason':'Use direct wording.'}],
        'validation':['The requirement and the exact make setup command are preserved.'],
        'unresolved_ambiguities':[], 'reference_verification_limits':[]}
    if assignment['task']['skill'] == 'asd-ste100':
        assert assignment['prose']['compliance'] == 'not_claimed'
        body['compliance'] = 'not_claimed'
        body['reference_verification_limits'] = ['No ASD-STE100 reference was supplied.']
    output['deliverables'] = json.dumps({'prose':body})
    output['changes'] = [{'path':'guide.md','before':hashlib.sha256(before).hexdigest(),
                         'after':hashlib.sha256(target.read_bytes()).hexdigest()}]
    output['commit_message'] = 'Clarify the setup guide'
    return output
'''




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
