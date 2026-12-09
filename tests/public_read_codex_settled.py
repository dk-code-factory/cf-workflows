"""Closed current-source consumer of the original Codex public Read procedure.

No runtime work occurs at import. The original handler, input, MODEL transport,
eight helpers and one native task remain the acceptance oracle.
"""
from contextlib import closing
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from types import SimpleNamespace

from cf_workflows import admission, dk_pr_fix, package, runtime_package
from scripts import public_reply_image as reply_image
from scripts import container_component_artifacts as artifacts
from tests import installed_feedback_fixture as read_fixture
from tests import public_entry_read_fixture as original_read
from tests.ci_grant_witness import WitnessBoundary, identity
from tests.current_ci_image_component import RetainedCurrentCIDirectory, CurrentCIRuntimeBoundary, clock_pair
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_read_component import ReadCodexTerminal
from tests.test_installed_dispatch_engine_runtime import snapshot

ROOT = Path(__file__).parent / 'fixtures/public_read_codex_settled'
MANIFEST = ROOT / 'manifest.json'
MANIFEST_SHA256 = '6c2db8cb6d2fdc16230a85308a72419f2cea97bb597f2d127767bdf5556b0a0c'
INGRESS = Path(__file__).parent / 'fixtures/current_ci_image/caller_deadline_ingress.py'
COUNTS = {'workflows/helper.yml': 1, 'workflows/native.yml': 1, 'workflows/publication.yml': 2}
BOUNDS = {'work_seconds':45, 'foreground_seconds':30, 'cleanup_seconds':15, 'piece_seconds':60}


def require(value, message):
    if not value:
        raise ValueError(message)


def source_binding():
    raw = MANIFEST.read_bytes()
    require(reply_image.sha(raw) == MANIFEST_SHA256, 'closed Codex Read manifest differs')
    value = admission.load_json(raw)
    require(value['version'] == 1 and value['case'] == 'read-codex-original-terminal-warm-cold'
        and value['runtime_qualified'] is False and value['bounds'] == BOUNDS
        and value['operations'] == original_read.OPERATIONS and value['native_tasks'] == 1,
        'original Read case or bounds differ')
    require(value['request_sha256'] == admission.digest(read_fixture.public_request())
        and value['image']['image_id'] == read_fixture.IMAGE_ID
        and value['image']['reference'] == read_fixture.IMAGE, 'original Read request or image differs')
    require(all(reply_image.sha((Path(__file__).parents[1] / name).read_bytes()) == digest
        for name,digest in value['source_files'].items()), 'current Read consumed source differs')
    original_read.check_contract()
    return value


def engine_binding():
    return source_binding()['engine_tuple']


def current_engine():
    value = source_binding()
    frozen = value['engine_tuple']
    require(artifacts._load(Path(os.environ['CF_F03F_BUNDLE']).resolve(strict=True)) == frozen['bundle'],
        'Read current engine bundle differs')
    cli = Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True)
    require(cli.name == 'agent-workflow' and artifacts._load(cli.parent, frozen['bundle']['build'],
        check_key=False) == frozen['bundle'], 'Read current CLI or guardians differ')
    for name,digest in value['immutable_inputs'].items():
        info=Path(name).lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
            and reply_image.sha(Path(name).read_bytes()) == digest, 'Read immutable input differs')
    return frozen


def qualified_inputs():
    value=source_binding(); current_engine()
    path=Path(os.environ['CF_F03F_IMAGE_RECEIPT']).resolve(strict=True); before=path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_uid == os.getuid() and before.st_nlink == 1
        and before.st_size <= 262144, 'bounded owned original Read image receipt required')
    raw=path.read_bytes()
    require(reply_image.stable(path.lstat()) == reply_image.stable(before) and len(raw)==before.st_size
        and reply_image.sha(raw)==value['image']['receipt_sha256'], 'original Read image receipt differs')
    receipt=admission.load_json(raw)
    require(receipt['passed'] is True and receipt['leftover_containers']==[]
        and receipt['image_id']==read_fixture.IMAGE_ID
        and read_fixture.IMAGE in receipt['image']['RepoDigests'], 'original Read image proof differs')
    return value,receipt


def derived_workflow(name, raw):
    text = raw.decode()
    count = COUNTS[name]
    require(text.count('      protocol: action-v1\n') == count
        and text.count('/actions/helpers/action.py') == count and 'caller-deadline:' not in text,
        'original finite terminal helper callsites differ')
    return text.replace('      protocol: action-v1\n',
        '      protocol: action-v1\n      caller-deadline: original-context-v1\n').replace(
        '/actions/helpers/action.py', '/actions/helpers/current_ci_ingress.py').encode()


def stage_terminal_project(destination):
    project = runtime_package.stage(destination)
    descriptor = project / 'plugin.yaml'
    text = descriptor.read_text()
    require(text.count('engine-version: 0.2.15\n') == 1, 'original staged engine version differs')
    text = text.replace('engine-version: 0.2.15\n', 'engine-version: ' + engine_binding()['engine_identity']['version'] + '\n')
    descriptor.write_text(text)
    record_path = project / runtime_package.MODULES / 'source-installation.json'
    record = admission.load_json(record_path.read_bytes()); record['descriptor'] = text
    record['files']['plugin.yaml'] = reply_image.sha(text.encode())
    for name in COUNTS:
        path = project / name
        path.write_bytes(derived_workflow(name, path.read_bytes()))
        record['files'][name] = reply_image.sha(path.read_bytes())
    name = 'workflows/helpers/current_ci_ingress.py'
    (project / name).write_bytes(INGRESS.read_bytes())
    record['files'][name] = reply_image.sha(INGRESS.read_bytes())
    record_path.write_text(json.dumps(record, sort_keys=True, indent=2) + '\n')
    dk_pr_fix.write_closure(project)
    return project


def verify_deadline_records(cli, snapshots, requests):
    require(bool(cli) and bool(snapshots) and bool(requests), 'actual deadline evidence required')
    original = cli[0]
    end = original['end_ns']
    require(type(end) is int and end > 0, 'original raw CLI end required')
    for ingress in cli:
        require(ingress['monotonic_before_ns'] <= ingress['monotonic_after_ns']
            and type(ingress['end_ns']) is int
            and ingress['end_ns'] == end
            and ingress['end_ns'] == int(Fraction.from_float(ingress['component_end_monotonic']) * 1_000_000_000)
            and type(ingress['foreground_end_ns']) is int
            and 0 < ingress['foreground_end_ns'] <= ingress['end_ns']
            and ingress['foreground_end_ns'] <= Fraction.from_float(ingress['started_monotonic'] +
                ingress['timeout_seconds']) * 1_000_000_000
            and 0 < ingress['timeout_seconds'] <= 30, 'CLI end exceeds original allocation')
    captured = snapshots[0]
    require(type(captured) is dict and set(captured) == {'version', 'clock', 'end_ns', 'boot_id'}
        and type(captured['version']) is int and captured['version'] == 1
        and captured['clock'] == 'linux-clock-monotonic-v1'
        and type(captured['end_ns']) is int and 0 < captured['end_ns'] <= end
        and captured['boot_id'] == original['boot_id']
        and all(value == captured for value in snapshots), 'admitted original end changed')
    for request, observation in requests:
        control = request.get('caller_deadline')
        require(type(control) is dict and set(control) == {'version', 'clock', 'end_ns', 'scope'}
            and type(control['version']) is int and control['version'] == 1
            and control['clock'] == 'linux-clock-monotonic-v1'
            and type(control['end_ns']) is int and 0 < control['end_ns'] <= captured['end_ns'],
            'actual helper raw end exceeds original admitted end')
        context = {key: value for key, value in request['context'].items()
                   if key not in ('execution_fingerprint', 'credential_refs')}
        require(control['scope'] == {'phase': request['phase'], 'context': context,
            'runtime_owner': request['runtime_owner']}, 'helper end has a foreign action scope')
        require(observation['monotonic_before_ns'] <= observation['monotonic_after_ns']
            and observation['caller_deadline'] == control, 'paired actual helper ingress differs')
    return {'cli_end_ns': end, 'admitted_end_ns': captured['end_ns'], 'helpers': len(requests),
        'max_helper_end_ns': max(request['caller_deadline']['end_ns'] for request, _ in requests),
        'provider_calls': 0, 'measured_provider_cost_usd': 0}


def facade():
    values={name:getattr(read_fixture,name) for name in dir(read_fixture) if not name.startswith('__')}
    values.update(__file__=read_fixture.__file__, stage=stage_terminal_project)
    return SimpleNamespace(**values)


class TerminalCapture:
    """Reuse existing original-clock capture and private full-state retention."""
    propagate_caller_deadline = True
    retain_full_runtime = CurrentCIRuntimeBoundary.retain_full_runtime
    read = WitnessBoundary.read
    opened = WitnessBoundary.opened
    directory = WitnessBoundary.directory
    bounded = WitnessBoundary.bounded
    deny = WitnessBoundary.deny

    def _temporary_directory(self, prefix):
        return RetainedCurrentCIDirectory(prefix)

    def _dispose_base(self):
        self.receipt['base_disposal'] = 'retained-full-private-capture'

    def _dispose_base(self):
        # Full private evidence is deliberately retained; do not make the
        # relocated installation writable through Leaf's deletion preparation.
        self.receipt['base_disposal'] = 'retained-full-private-capture'

    def _dispatch_argv(self, args, started, timeout):
        bounded = super()._dispatch_argv(args, started, timeout)
        if args[:2] == ('plugin', 'dispatch'):
            self.receipt.setdefault('caller_deadline_cli_ingresses', []).append({
                **clock_pair(), 'end_ns': int(bounded[3]), 'started_monotonic': started,
                'timeout_seconds': timeout, 'component_end_monotonic': self.deadline,
                'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
        return bounded

    def public_fixture(self):
        return self.terminal_facade

    def engine_identity(self):
        return current_engine()['engine_identity']

    def capture_deadline_proof(self):
        requests = []
        for path in sorted((self.namespace / 'current-ci-deadline-ingress').glob('*.ingress.json')):
            raw, _, _ = self.read(path.with_name(path.name.replace('.ingress.json', '.request.json')), 262144)
            observation, _, _ = self.read(path, 262144); observation = admission.load_json(observation)
            require(observation['raw_bytes'] == len(raw) and observation['raw_sha256'] == reply_image.sha(raw),
                    'actual terminal helper ingress differs')
            requests.append((admission.load_json(raw), observation))
        db_path = self.workspace / '.agent-workflow/state.db'
        with closing(sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            inventory = [{'run_id': row[0], 'caller_deadline': admission.load_json(row[1]).get('caller_deadline')}
                         for row in db.execute('SELECT id,snapshot FROM runs')]
        self.receipt['retained_caller_deadline_inventory'] = inventory
        proof = verify_deadline_records(self.receipt.get('caller_deadline_cli_ingresses'),
                                        [row['caller_deadline'] for row in inventory], requests)
        captured = self.workspace / '.agent-workflow/assets'
        for name in COUNTS:
            paths = list(captured.glob('*/*/files/' + name))
            expected = reply_image.sha(derived_workflow(name, (package.ROOT / name).read_bytes()))
            require(bool(paths) and all(reply_image.sha(path.read_bytes()) == expected for path in paths),
                    'actual terminal captured helper callsite differs')
        self.receipt['actual_original_helper_deadline_proof'] = proof

    def finish(self):
        if self.cleanup_end is None:
            self.cleanup_end = min(self.started + 60, time.monotonic() + 15)
            if self.previous_alarm[0]:
                self.cleanup_end = min(self.cleanup_end, self.started + self.previous_alarm[0])
        try:
            return super().finish()
        finally:
            self.temp.allowed = False
            with self.bounded(self.cleanup_end):
                self.receipt['cleanup_clock_pair'] = clock_pair()
                self.receipt['measured_elapsed_seconds'] = time.monotonic() - self.started
                proof_error = None
                try:
                    self.capture_deadline_proof()
                except Exception as error:
                    self.receipt['deadline_proof_error'] = type(error).__name__
                    self.deny('terminal-deadline-proof-incomplete')
                    proof_error = error
                self.retain_full_runtime()
                FeedbackBoundary._write_receipt(self)
                if proof_error is not None and self.completed:
                    raise proof_error

    def dispose_verified_base(self, decision_end):
        # This component deliberately retains the entire owned original attempt.
        with self.bounded(min(decision_end, self.cleanup_end)):
            self.capture_deadline_proof()
            self.retain_full_runtime()


class CurrentReadCodexTerminal(TerminalCapture, ReadCodexTerminal):
    host_target = 'codex'
    # The foreground subprocess retains its 30-second cap; helpers carry the
    # already existing component work end, with no new allowance at lookup.
    def _dispatch_argv(self, args, started, timeout):
        if args[:2] != ('plugin', 'dispatch'):
            return args
        require(sys.platform == 'linux' and time.get_clock_info('monotonic').implementation ==
            'clock_gettime(CLOCK_MONOTONIC)', 'original Linux clock required')
        end_ns=int(Fraction.from_float(self.deadline)*1_000_000_000)
        require(end_ns > time.clock_gettime_ns(time.CLOCK_MONOTONIC), 'original Read caller end expired')
        self.receipt.setdefault('caller_deadline_cli_ingresses', []).append({**clock_pair(),
            'end_ns':end_ns, 'foreground_end_ns':int(Fraction.from_float(min(self.deadline,started+timeout))*1_000_000_000),
            'started_monotonic':started, 'timeout_seconds':timeout, 'component_end_monotonic':self.deadline,
            'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
        return (*args[:2], '--caller-end-monotonic-ns', str(end_ns), *args[2:])

    def __init__(self, case):
        self.terminal_facade = facade()
        self.cleanup_end = self.stopped_end = None
        self.preserve_reason = None; self.eligible = False; self.work_failed = False
        super().__init__(case)
        self.base_identity = identity(self.base.lstat())
        self.evidence_identity = identity(self.evidence.lstat())
        self.receipt.update(provider_calls=0, github_network_calls=0, measured_provider_cost_usd=0,
            provider_calls_scope='live provider calls only; scripted MODEL turns are retained separately',
            provider_scope='SCRIPTED Codex MODEL on actual Codex generated package; no Codex SDK conformance')

    def prepare(self):
        value, _ = qualified_inputs()
        self.receipt['read_codex_source_manifest_sha256'] = MANIFEST_SHA256
        self.receipt['read_codex_case'] = value['case']
        return FeedbackBoundary.prepare(self)

    def _evidence_closure(self, target, deadline):
        from tests.public_read_evidence import _OriginalReadClosure
        return _OriginalReadClosure(self.base, self.namespace, target, deadline)

    def observe_root(self, response, *, until=None):
        # Only owned-request entry frequency changes. Every return still comes
        # from a fresh original GET, spending the same original work end.
        end = self.deadline if until is None else min(self.deadline, until)
        prior = getattr(self, '_read_observation_started', None)
        while prior is not None:
            self.budget(0)
            now = time.monotonic()
            if now >= end:
                raise TimeoutError('original Read observation end elapsed')
            delay = prior + 1.0 - now
            if delay <= 0:
                break
            time.sleep(self.budget(min(delay, end - now)))
        self.budget(0)
        if time.monotonic() >= end:
            raise TimeoutError('original Read observation end elapsed')
        before = len(self.receipt.get('run_observations', []))
        value = super().observe_root(response, until=until)
        observations = self.receipt['run_observations']
        require(len(observations) == before + 1
            and observations[-1]['path'] == '/runs/' + response['run_id'],
            'original Read GET diagnostic association differs')
        started = observations[-1]['started_monotonic']
        require(type(started) in (int, float) and math.isfinite(started)
            and 0 <= started <= time.monotonic(), 'original Read owned-request entry differs')
        # This scalar schedules the next request; it contains no status or
        # authority. The inherited stamp precedes connect/SO_PEERCRED/send;
        # this bounds request entries, without claiming HTTP-send spacing.
        self._read_observation_started = started
        return value

    def capture_deadline_proof(self):
        path = self.workspace / '.agent-workflow/state.db'
        if path.exists():
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
                roots = db.execute('SELECT count(*) FROM runs').fetchone()[0]
            if roots == 0:
                require(not self.completed and not self.receipt.get('caller_deadline_cli_ingresses')
                    and not list((self.namespace / 'current-ci-deadline-ingress').glob('*')),
                    'Read admitted attempt cannot use the pre-admission inventory')
                self.receipt['actual_original_helper_deadline_proof'] = {'status':'not-admitted', 'roots':0}
                return
        return super().capture_deadline_proof()

    def execute(self):
        try:
            ReadCodexTerminal.execute(self)
            self.completed = False
            root = self.receipt['original_root']; saved = self.require_materials()
            result = self.receipt['result']; plan = saved['workflow']['expected_identity']
            before = self.terminal_evidence('before-cold-controller', root)
            self.stop_controller()
            self.start_controller()
            recovered = self.dispatch_public('cold-original-terminal-lookup')
            self.terminal_result(recovered, root, plan)
            self.case.assertEqual(recovered, result)
            self.case.assertEqual(self.require_materials(), saved)
            self.require_one_root(self.runtime_snapshot('cold-original-read-reentry'), root)
            self.case.assertEqual(self.terminal_evidence('cold-original-proof', root), before)
            self.case.assertEqual(snapshot(self.installed), self.original)
            self.case.assertFalse(self.forbidden.exists())
            self.receipt.update(result=recovered, cold_original_reentry=True,
                qualification='original Read terminal, warm and cold same-attempt lookup; SCRIPTED Codex MODEL on Codex package')
            self.completed = True
        except BaseException:
            self.completed = False; self.work_failed = True
            raise
