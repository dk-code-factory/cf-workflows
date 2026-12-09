"""Tests that require the real agent-workflow engine."""
from test_installed_selected_projection import *
import copy
from pathlib import Path
import shutil
from unittest.mock import patch
from test_admission import Fixture
from test_selected_skill_target_runtime import GeneratedCase
from test_installed_selected_semantics_runtime import SelectedChecks
from cf_workflows import acceptance, admission, dk_pr_fix, semantic, skill_installation, skills
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport
from cf_workflows.validator_binding import BindingError
from test_installed_selected_projection import ProjectionChecks
import test_installed_selected_projection as _offline

class CodexProjection(ProjectionChecks, GeneratedCase):
    host = 'codex'


class ClaudeProjection(ProjectionChecks, GeneratedCase):
    host = 'claude'
