"""Tests that require the real agent-workflow engine."""
from test_recovery import *
from collections import Counter
from contextlib import contextmanager, ExitStack
import copy
import hashlib
import http.client
import json
import os
from pathlib import Path
import pickle
import shutil
import signal
import socket
import struct
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import dk_pr_fix as _helpers
import git_fixture
from prfix import app, core, feedback, registry
from prfix import decisions as installed_decisions
from prfix import splitting as installed_splitting
from prfix.publication import Publication, UncertainEffect
from cf_workflows import (acceptance, admission, alignment, decisions, dk_pr_fix, drafting, prose,  # noqa: E402
                          recovery, splitting, writes, installed_recovery, package)
import test_alignment as alignment_tests
import test_configuration_skills as configuration_tests
import test_decisions as decision_tests
import test_dk_pr_fix_continuation as continuation
import test_dk_pr_fix_decisions as installed_decision_tests
import test_dk_pr_fix_publication as publication_tests
import test_drafting as drafting_tests
import test_prose as prose_tests
import test_splitting as splitting_tests
from test_publication import BASE, GRANTS, HEAD
from test_dk_pr_fix_runtime import PreflightFixture as InstalledPreflightFixture
import test_recovery as _offline










def namespace(home):
    """A repository namespace under the suite state home, claimed with the suite's marker."""
    path = Path(home) / recovery.SUITE_DIR / NAMESPACE
    path.mkdir(parents=True, exist_ok=True)
    marker = path / dk_pr_fix.STATE_MARKER
    if not marker.exists():
        marker.write_bytes(admission.canonical({'format': dk_pr_fix.STATE_FORMAT}))
    return path


def helper_files(directory):
    return {path.relative_to(directory).as_posix(): path.read_bytes()
            for path in sorted(Path(directory).rglob('*')) if path.is_file()}


def recover(test, home, engine, *, configuration=None, wipe_configuration=False, install=dk_pr_fix.INSTALL):
    """Back up, lose all state, restore into the same location; returns the restore report."""
    destination = Path(tempfile.mkdtemp(prefix='cfw backup ')) / 'backup'
    test.addCleanup(shutil.rmtree, destination.parent, True)
    recovery.backup(home, destination, engine=engine, configuration=configuration, install=install)
    mounted = list(recovery.mounted_namespaces(home).values())
    shutil.rmtree(Path(home) / recovery.SUITE_DIR)
    for resource in mounted:
        shutil.rmtree(resource)
    engine.lose()
    if wipe_configuration:
        Path(configuration).unlink()
    return recovery.restore(destination, home, engine=engine, configuration=configuration, install=install)


def materialized(name):
    """The engine's materialized mode of a retained file: 0555 when executable (here: a .sh), else 0444."""
    return 0o555 if name.endswith('.sh') else 0o444


def asset_tree(files, versioned):
    """bundle.json of a retained asset tree in the engine's helper-bundle or versioned asset-bundle format.

    A historical helper bundle records the materialized mode; a versioned one the
    original source mode (0755 or 0644 here), which the engine materializes.
    """
    entries = [{'path': path, 'mode': materialized(path), 'size': len(data),
                'sha256': hashlib.sha256(data).hexdigest()} for path, data in sorted(files.items())]
    ident = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    if versioned:
        entries = [{**entry, 'kind': 'file', 'mode': entry['mode'] | 0o200} for entry in entries]
        return ident, {'version': 1, 'origin_run_id': ORIGIN, 'id': ident, 'entries': entries}
    return ident, {'origin_run_id': ORIGIN, 'id': ident, 'files': entries}


def engine_bundle(path, trees=(), versioned=False, extra=(), tamper=None, mode=None, owner=True):
    """A synthetic recovery bundle in the layout `agent-workflow bundle` writes (pkg/workflows/bundle.go at 8758775).

    It is built here, not exported by the engine. trees are {path: bytes}
    retained asset trees, with every directory entry and the materialized modes
    the engine exports (0700 above files/, 0555 directories and 0444/0555 files
    in it); extra are (name, bytes or None for a directory, or ('link', target))
    entries added as they are; tamper rewrites one retained file's bytes, and
    mode its mode, after its manifest is written; owner=False leaves out owner.json.
    """
    import io
    import tarfile
    added = set()

    def add(archive, name, data=None, link=None, mode=None):
        if name in added and data is None and link is None:
            return
        added.add(name)
        info = tarfile.TarInfo(name)
        if link is not None:
            info.type, info.linkname = tarfile.SYMTYPE, link
            archive.addfile(info)
        elif data is None:
            info.type, info.mode = tarfile.DIRTYPE, 0o755 if mode is None else mode
            archive.addfile(info)
        else:
            info.size, info.mode = len(data), 0o444 if mode is None else mode
            archive.addfile(info, io.BytesIO(data))
    with tarfile.open(path, 'w:gz') as archive:
        add(archive, 'manifest.json', json.dumps({'format': 1, 'scope': 'engine-owned recovery state'}).encode())
        add(archive, 'state.db', b'fixture engine database')
        add(archive, 'invocations')
        add(archive, 'invocations/' + 'b' * 32 + '/complete.json', b'{}')
        for files in trees:
            ident, manifest = asset_tree(files, versioned)
            base = f'assets/{ORIGIN}/{ident}/'
            for directory in ('assets', f'assets/{ORIGIN}', base[:-1]):
                add(archive, directory, mode=0o700)
            add(archive, base + 'bundle.json', json.dumps(manifest).encode(), mode=0o444)
            add(archive, base + 'files', mode=0o555)
            for name, data in sorted(files.items()):
                parts = name.split('/')
                for depth in range(1, len(parts)):
                    add(archive, base + 'files/' + '/'.join(parts[:depth]), mode=0o555)
                first = name == sorted(files)[0]
                add(archive, base + 'files/' + name, tamper if tamper is not None and first else data,
                    mode=mode if mode is not None and first else materialized(name))
            if owner:
                add(archive, base + 'owner.json', json.dumps({'origin_run_id': ORIGIN, 'stage_id': 'c' * 32}).encode(),
                    mode=0o600)
        for name, data in extra:
            if isinstance(data, tuple):
                add(archive, name, link=data[1])
            else:
                add(archive, name, data)
    return path


def remove_tree(path):
    """Remove a restored engine state, whose retained asset trees are read-only as the engine keeps them."""
    # Opens every directory first instead of rmtree(onexc=...), which needs Python 3.12; the host minimum is 3.11.
    for root, directories, _ in os.walk(path):
        os.chmod(root, 0o700)
        for name in directories:
            if not os.path.islink(os.path.join(root, name)):
                os.chmod(os.path.join(root, name), 0o700)
    shutil.rmtree(path)


def tree_modes(root):
    """{relative path: permission bits} of every entry under root."""
    return {path.relative_to(root).as_posix(): stat.S_IMODE(path.lstat().st_mode) for path in root.rglob('*')}


def installed_helpers(install=dk_pr_fix.INSTALL):
    """The installation's helpers and agents as a container job's retained files place them."""
    workflows = Path(install) / 'workflows'
    return {Path(prefix, name).as_posix(): data for prefix in ('helpers', 'agents')
            for name, data in helper_files(workflows / prefix).items()
            if '__pycache__' not in name and not name.endswith('.pyc')}


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'select a verified prebuilt component CLI')
class RecoveryComponent(unittest.TestCase):
    """Real backup/loss/restore and public API resume; no CLI autostart qualification."""
    def setUp(self):
        self.cli = Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True)
        self.base = Path(tempfile.mkdtemp(prefix='cfw-recovery-')).resolve()
        self.workspace = self.base / 'workspace'
        self.environment = {'PATH': os.defpath, 'HOME': str(self.base / 'home'),
            'XDG_CACHE_HOME': str(self.base / 'cache'), 'TMPDIR': str(self.base), 'LANG': 'C.UTF-8'}
        self.harness = RecoveryHarness(self, self.cli, self.workspace, self.environment,
                                       lambda: remove_tree(self.base))
        self.engine = self.harness.engine
        (self.workspace / 'workflows').mkdir(parents=True)
        (self.workspace / 'workflows' / 'main.yml').write_text(FIXTURE_WORKFLOW)
        (self.workspace / 'agents.yml').write_text(
            'agents:\n  unused:\n    provider: codex-cli\n    execution: {mode: local}\n')
        self.harness.verify_cli()
        self.dispatches = self.base / 'dispatches.log'
        self.home = self.base / 'xdg state'
        self.environment['XDG_STATE_HOME'] = str(self.home)
        namespace(self.home)
        self.mounted = dk_pr_fix.state_namespace(self.home, self.workspace)
        self.mounted.mkdir(parents=True)
        (self.mounted / dk_pr_fix.STATE_MARKER).write_bytes(
            admission.canonical({'format': dk_pr_fix.STATE_FORMAT}))
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.mounted)}):
            with core.Ledger(self.workspace, 'engine-fixture', PUBLISHED_PR) as ledger:
                ledger.reserve('review_cycles', 'original', 1)
                ledger.deadline('ci:engine-fixture', 120, start=100)
            core.writer_lease(self.workspace, 'engine-fixture', 'original-writer', acquire=True)

    def until(self, run, status):
        while (current := self.engine.command('status', run))['status'] != status:
            time.sleep(self.harness.budget(.1))
        return current

    def test_restored_waiting_run_resumes_once_after_acknowledgement_without_duplicate_dispatch(self):
        started = self.harness.raw('run', '--foreground', '--workspace', self.workspace,
            '--input', f'log={self.dispatches}', 'workflows/main.yml', expected=2)
        run = started['id']
        self.assertEqual(started['status'], 'waiting')
        self.assertEqual(self.dispatches.read_text(), 'dispatched\n')
        destination = self.base / 'backup'
        manifest = recovery.backup(self.home, destination, engine=self.engine)
        self.assertEqual(manifest['engine']['version'], '0.2.15')
        self.harness.receipt['backup_manifest'] = manifest
        # Total loss of the suite state and of the engine's own state, then restore.
        shutil.rmtree(self.home / recovery.SUITE_DIR)
        shutil.rmtree(self.mounted)
        remove_tree(self.workspace / recovery.ENGINE_STATE)
        report = recovery.restore(destination, self.home, engine=self.engine)
        self.harness.receipt['restore_report'] = report
        self.assertEqual(report['runs']['mounted/' + self.mounted.parents[1].name + '/engine-fixture']['writer'],
                         'original-writer')
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.mounted)}):
            with core.Ledger(self.workspace, 'engine-fixture') as ledger:
                self.assertEqual(ledger.reserve('review_cycles', 'original', 1), 1)
                self.assertEqual(ledger.deadline('ci:engine-fixture', 86400, start=900), 220)
            core.verify_writer_lease(self.workspace, 'engine-fixture', 'original-writer')
        self.assertEqual(report['engine']['recovery'],
                         'restored runnable work requires explicit uncertain-retry acknowledgement')
        quarantined = self.engine.command('status', run)
        self.assertEqual((quarantined['status'], quarantined['failure_class']),
                         ('needs_attention', 'restore_uncertainty'))
        self.harness.start_controller(run)
        # The reserved controller refuses restored work without the acknowledgement.
        with self.assertRaisesRegex(recovery.RecoveryError, 'retry_uncertain acknowledgement'):
            self.engine.resume(run)
        self.engine.resume(run, retry_uncertain=True)
        self.assertEqual([entry['status'] for entry in self.harness.receipt['api']
                          if '/resume?' in entry['path']], [409, 202])
        self.until(run, 'waiting')
        [gate] = self.engine.command('inputs', run)
        answer = self.base / 'answer.json'
        answer.write_text('true')
        self.engine.command('answer', '--gate', gate['gate_id'], '--evidence-id', gate['evidence_id'],
                            '--answer-id', 'restored-delivery', '--answer-file', answer, run)
        finished = self.until(run, 'succeeded')
        self.assertEqual({job: value['status'] for job, value in finished['jobs'].items()},
                         {'dispatch': 'succeeded', 'decide': 'succeeded'})
        # The completed step was not dispatched again; the answered step ran once.
        self.assertEqual(self.dispatches.read_text(), 'dispatched\nanswered\n')
        self.engine.stop()
        self.assertEqual(self.engine.status()['controller'], 'stopped')
