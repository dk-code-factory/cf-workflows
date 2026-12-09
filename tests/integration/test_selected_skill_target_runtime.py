"""Tests that require the real agent-workflow engine."""
from test_selected_skill_target import *
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from test_admission import Fixture, FakeTransport, skill_offering
from cf_workflows import (admission, derived_package, dk_pr_fix, installed_sessions,
                          package, runtime_package, skill_installation, skills)
from test_selected_skill_target import GeneratedCase, GeneratedChecks
import test_selected_skill_target as _offline


def local_preparation(case, **changes):
    invocation = {'skills': [case.skill(model='gpt-5.4')], 'options': {
        'tasks': [{'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint-skill'}, 'review']]}],
        'finalizers': []}}
    invocation.update(changes)
    return admission.prepare(request=case.request, configuration=None, invocation=invocation,
        deployment=case.skill_deployment(admission.CODEX_PROVIDER), roles=case.roles, roots=case.roots)


class CodexGenerated(GeneratedChecks, GeneratedCase):
    host = 'codex'


class ClaudeGenerated(GeneratedChecks, GeneratedCase):
    host = 'claude'
