"""Two explicitly authorized cold invocations over one genuine owned state.

Seed/reuse never clone SQLite authority. B's ephemeral candidate/evidence are
not exposed by claim: their equality is a frozen production control-flow proof.
"""
import copy
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import time
from unittest.mock import patch

import yaml

from scripts import run_test_pieces as runner
from tests import installed_scoped_reuse_fixture as fixture
from tests.installed_minigraph_component import Minigraph, digest, snapshot, verify_report_association
from tests.test_installed_dispatch_engine_runtime import writable


def identity(path, directory=False):
    path = Path(path)
    info = path.lstat()
    if (path != path.resolve(strict=True) or info.st_uid != os.getuid()
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise ValueError('owned canonical path required')
    return [info.st_dev, info.st_ino, info.st_uid, stat.S_IMODE(info.st_mode)]


def read(path):
    identity(path)
    data = Path(path).read_bytes()
    if len(data) > 16 << 20:
        raise ValueError('bounded private state required')
    return json.loads(data)


def save(path, value):
    from tests.fixtures.f03c_minigraph.host import save as atomic
    atomic(path, value)
    path.chmod(0o600)


def artifact(namespace, reference):
    if not isinstance(reference, str) or not re.fullmatch('artifacts/[0-9a-f]{64}\\.json', reference):
        raise ValueError('immutable artifact reference required')
    value = read(namespace / reference)
    if digest(fixture.canonical(value)) + '.json' != Path(reference).name:
        raise ValueError('immutable artifact bytes differ')
    return value


class Owner:
    def __init__(self, path, phase, nonce, expected_seed=None):
        self.path = Path(path)
        if (phase not in ('seed', 'reuse') or not re.fullmatch('[0-9a-f]{64}', nonce)
                or not self.path.is_absolute() or self.path.parent != self.path.parent.resolve(strict=True)
                or identity(self.path.parent, True)[-1] != 0o700
                or self.path.is_relative_to(Path(__file__).resolve().parents[1])):
            raise ValueError('explicit private owned state/phase/nonce required')
        if phase == 'seed':
            self.path.mkdir(mode=0o700)  # Existing state can never become a seed.
            self.record = {'version': 1, 'nonce': nonce, 'root': str(self.path),
                           'identity': identity(self.path, True)}
            save(self.path / 'owner.json', self.record)
            save(self.path / 'status.json', {'status': 'ACTIVE_SEED'})
        else:
            self.record = read(self.path / 'owner.json')
            self.validate(nonce)
            if (read(self.path / 'status.json') != {'status': 'SEEDED'}
                    or not isinstance(expected_seed, str)
                    or digest((self.path / 'seed.json').read_bytes()) != expected_seed):
                raise ValueError('verified clean seed hash required; no restart or reconstruction')
            self.seed = read(self.path / 'seed.json')
            self.check_seed()
            if (self.path / 'workspace/.agent-workflow/controller.address').exists():
                raise ValueError('seed controller must be stopped')
            save(self.path / 'status.json', {'status': 'ACTIVE_REUSE'})

    def check_seed(self):
        for name, expected in self.seed['paths'].items():
            if identity(self.path / name, name.endswith('/')) != expected:
                raise ValueError('retained seed path identity changed')
        for name, expected in self.seed['artifacts'].items():
            path = self.path / name
            if not path.is_relative_to(self.path) or '..' in Path(name).parts:
                raise ValueError('seed artifact outside owned state')
            identity(path)
            if digest(path.read_bytes()) != expected:
                raise ValueError('retained seed artifact changed')

    def validate(self, nonce):
        if (self.record != {'version': 1, 'nonce': nonce, 'root': str(self.path),
                            'identity': identity(self.path, True)} or self.record['identity'][-1] != 0o700):
            raise ValueError('owned state identity changed')

    def failed(self):
        self.validate(self.record['nonce'])
        save(self.path / 'status.json', {'status': 'FAILED'})


def rows(path, excluded=()):
    """Read original exact SQLite rows without backup, restore or authority writes."""
    identity(path)
    with sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True, timeout=0) as db:
        db.row_factory = sqlite3.Row
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {name: [{k: {'blob_hex': v.hex()} if isinstance(v, bytes) else v for k, v in dict(row).items()}
                      for row in db.execute('SELECT * FROM "' + name.replace('"', '""') + '" ORDER BY rowid')]
                for name in names if name not in excluded}


def records(path, table):
    return [json.loads(bytes.fromhex(row['record']['blob_hex']) if isinstance(row['record'], dict)
                       else row['record']) for row in rows(path)[table]]


class ScopedPhase(Minigraph):
    fixture_source = fixture
    strict_delivery = True

    def __init__(self, case, phase):
        contract = fixture.check_contract()
        evidence = Path(os.environ['CF_SCOPED_REUSE_RECEIPTS']) / phase
        if identity(evidence.parent, True)[-1] != 0o700 or evidence.exists():
            raise ValueError('fresh explicit private receipt directory required')
        self.owner = Owner(os.environ['CF_SCOPED_REUSE_HOME'], phase,
            os.environ['CF_SCOPED_REUSE_NONCE'], os.environ.get('CF_SCOPED_SEED_SHA256'))
        self.case, self.host, self.phase = case, 'codex', phase
        self.started = time.monotonic(); self.deadline = self.started + 45
        self.base = self.owner.path; self.workspace = self.base / 'workspace'
        self.receipt = {'phase': phase, 'contract': contract, 'commands': []}
        self.controller = None; self.podman = None; self.runtime_ready = False
        self.completed = False; self.capture_only = False
        self.evidence = evidence
        self.evidence.mkdir(mode=0o700)
        case.addCleanup(self.finish)
        self.previous_handler = signal.getsignal(signal.SIGALRM)
        self.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        def expired(*_): raise TimeoutError('scoped phase 45-second work deadline')
        signal.signal(signal.SIGALRM, expired); signal.setitimer(signal.ITIMER_REAL, 45)
        self.tools = self.base / 'tools'; self.forbidden = self.base / 'forbidden-effect'
        if phase == 'seed':
            self.tools.mkdir(); self.workspace.mkdir()
            for name in ('probe', 'codex', 'claude', 'gh', 'docker', 'podman', 'curl', 'wget'):
                path = self.tools / name
                path.write_text('#!/bin/sh\nexit 91\n'); path.chmod(0o700)
        self.environment = {'PATH': str(self.tools), 'HOME': str(self.base / 'home'),
            'XDG_CONFIG_HOME': str(self.base / 'configuration'), 'XDG_STATE_HOME': str(self.base / 'state'),
            'XDG_CACHE_HOME': str(self.base / 'cache'), 'LANG': 'C.UTF-8',
            'AGENT_WORKFLOW_DISPATCH_PYTHON': sys.executable,
            'INSTALLED_FIXTURE_TOKEN': 'synthetic-private-value-no-live-credential'}
        self.configure_short_tmp()

    def prepare(self):
        if self.phase == 'seed':
            super().prepare()
            path = self.workspace / 'agents.yml'
            configuration = yaml.safe_load(path.read_text())
            configuration['agents']['unused'] = {**configuration['agents']['native'], 'model': 'unused-seed-model'}
            path.write_text(yaml.safe_dump(configuration, sort_keys=False))
        else:
            seed = self.owner.seed
            self.case.assertEqual(runner.source_identity(Path(__file__).resolve().parents[1]), seed['source'])
            self.environment.update(seed['environment'])
            self.environment['TMPDIR'] = str(self.short_tmp)
            self.cli = str(self.base / 'engine/agent-workflow')
            self.installed = self.base / 'relocated installation'
            self.namespace = Path(seed['namespace'])
            installation = snapshot(self.installed)
            self.case.assertEqual(json.loads(json.dumps(installation)), seed['installation'])
            self.original = installation
            self.podman = seed['podman']; self.image = seed['image']; self.runtime_ready = True
            self.case.assertEqual(self.leftovers(), [])
            self.case.assertEqual(digest(Path(self.cli).read_bytes()), seed['engine_cli_sha256'])
            self.case.assertEqual(digest(Path(os.environ['CF_F03C_IMAGE_RECEIPT']).read_bytes()), seed['image_receipt_sha256'])
            configuration = yaml.safe_load((self.workspace / 'agents.yml').read_text())
            self.case.assertEqual(configuration, seed['configuration'])
            (self.workspace / 'agents.yml').write_text(yaml.safe_dump(fixture.change_unused(configuration), sort_keys=False))
        self.request_path = self.base / ('request-' + self.phase + '.json')
        self.request_path.write_bytes(fixture.canonical({'fixture_version': 1, 'phase': self.phase}))

    def leftovers(self):
        result = super().leftovers()
        state = Path(self.environment['XDG_STATE_HOME']) / 'f03c-dispatch'
        if state.exists():
            # Preflight contains A only; cleanup must also retain B's new journals.
            shutil.copytree(state, self.evidence / 'dispatch-evidence', dirs_exist_ok=True)
        return result

    def dispatch_once(self):
        result = self.command('plugin', 'dispatch', '--plugin-root', str(self.installed),
            '--workspace', str(self.workspace), '--request-id', 'scoped-' + self.phase,
            '--request-file', str(self.request_path), fixture.SKILL, limit=3)
        self.receipt.setdefault('dispatch_timing', []).append({'finished_monotonic': time.monotonic()})
        self.receipt['last_dispatch'] = result
        self.receipt['dispatch_observations'] = len(self.receipt['dispatch_timing'])
        return result

    def observed(self):
        engine = self.workspace / '.agent-workflow/state.db'
        actions = records(engine, 'action_attempts')
        root = self.receipt['last_dispatch']['run_id']
        # Every action record belongs to an actual run coordinate, never a guessed ID.
        runs = records(engine, 'runs')
        owners = {r['id'] for r in runs if r['origin_run_id'] == root}
        selected = [a for a in actions if a['context']['run_id'] in owners]
        self.case.assertEqual(len([r for r in runs if r['id'] == root and r['workflow_ref'] == 'workflows/f03c-minigraph.yml']), 1)
        return engine, selected

    def assert_native_prompt(self, native_input, candidate):
        original = yaml.safe_load((self.installed / 'workflows/native.yml').read_text())
        declared = original['jobs']['initial']['steps'][0]['with']['output']
        self.case.assertEqual(declared,
            {'format': 'json', 'repair-attempts': 0, 'schema': 'task-report'})
        schema = original['schemas']['task-report']
        self.case.assertEqual(native_input['output'], {'format': 'json', 'schema': schema})
        # AW8b9104cf2dceb3e203301a53e87a8aac2f1cf412:
        # pkg/workflows/agent_task.go:610 and agent_output.go:141 append this
        # exact instruction to the author prompt. This fixed original schema's
        # sorted indent2 encoding matches Go json.MarshalIndent byte for byte.
        instruction = ('Structured output contract:\n'
            '- Return only valid JSON.\n'
            '- Do not wrap the JSON in markdown.\n'
            '- Do not include prose before or after the JSON.\n'
            '- The JSON must match this schema:\n' +
            json.dumps(schema, sort_keys=True, indent=2, ensure_ascii=False) + '\n')
        self.case.assertEqual(native_input['prompt'], candidate['prompt'] + '\n\n' + instruction)
        self.case.assertEqual(native_input['turns'], candidate['turns'])

    def verify(self, run_id):
        engine, actions = self.observed()
        expected = ['snapshot_request', 'prepare', 'claim'] + (['native_accept'] if self.phase == 'seed' else [])
        self.case.assertCountEqual([a['input'].get('operation', 'native_accept') for a in actions], expected)
        self.case.assertTrue(all(a['state'] == 'completed' for a in actions))
        outputs = {a['input'].get('operation', 'native_accept'): a['result']['output'] for a in actions}
        plan_ref = outputs['prepare']['plan']; plan = artifact(self.namespace, plan_ref)
        task = plan['tasks'][0]; claim_output = outputs['claim']
        ledger = self.namespace / 'runs' / (digest(fixture.REQUEST['logical_run'].encode()) + '.sqlite')
        database = rows(ledger, ('operations',))
        [claim] = database['claims']; assignment = artifact(self.namespace, claim['assignment'])
        from tests import dk_pr_fix  # Registers shipping helpers, never a controller.
        from prfix import app, initial_candidate, initial_runtime, initial_reuse
        from prfix.core import Ledger
        self.case.assertEqual(initial_candidate.validate_plan(plan), fixture.CONTRACT)
        self.case.assertEqual(claim['state'], 'complete')
        candidate = initial_candidate.render({k: v for k, v in assignment.items() if k != 'initial_candidate'}, turns=plan['turns'])
        self.case.assertEqual(assignment['initial_candidate']['digest'], digest(fixture.canonical(candidate)))
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.namespace)}):
            evidence = initial_runtime.validate(self.workspace, assignment, candidate, plan)
        self.case.assertIsNotNone(evidence)
        self.case.assertEqual(claim_output['claim'], claim['id'])
        if self.phase == 'seed':
            [worker] = self.http('/runs/' + run_id + '/workers')
            [message] = self.http('/runs/' + run_id + '/workers/' + worker['id'] + '/messages')
            [turn] = [json.loads(line) for line in (self.workspace / '.fixture-observations/codex-turns.jsonl').read_text().splitlines()]
            [native] = [a for a in records(engine, 'attempts') if a['id'] == message['task_attempt_id']]
            verify_report_association(self.case, worker, message, native, turn)
            self.case.assertNotIn('claim', turn)
            self.case.assertEqual(turn['payload_contract'], fixture.CONTRACT)
            self.case.assertEqual(claim['agent'], worker['id'])
            [accepted] = database['accepted_reports']
            self.case.assertEqual(len(database['submissions']), 1)
            wrapper = artifact(self.namespace, claim['report'])
            self.case.assertEqual((wrapper['claim'], wrapper['agent'], accepted['agent']),
                                  (claim['id'], worker['id'], worker['id']))
            decoded = {k: v for k, v in turn['report'].items() if k not in ('audience', 'commit_message')}
            decoded['deliverables'] = json.loads(decoded['deliverables'])
            self.case.assertEqual(wrapper['report'], decoded)
            self.case.assertEqual(json.loads(accepted['report']), decoded)
            self.case.assertEqual(Path(claim['report']).name, digest(fixture.canonical(wrapper)) + '.json')
            self.case.assertEqual(digest(worker['agent_definition']['bytes'].encode()),
                digest((self.installed / 'workflows/agents/leaf.yaml').read_bytes()))
            for table in ('publication_intents', 'publication_events', 'publication_effects', 'local_commits',
                          'report_rejections', 'native_failures'):
                self.case.assertEqual(database[table], [])
            self.case.assertEqual((native['step_id'], native['status'], native.get('repair_count', 0)), ('task', 'succeeded', 0))
            self.case.assertEqual(native['agent_task']['input']['input'], candidate['task_input'])
            self.assert_native_prompt(native['agent_task']['input'], candidate)
            self.case.assertEqual(evidence['current_run']['root_run_id'], run_id)
            self.case.assertEqual(evidence['current_run']['native_plan_identity'],
                                  self.receipt['result']['engine_status']['plan_identity'])
            self.case.assertEqual(len(records(engine, 'workers')), 1)
            self.case.assertEqual(len(records(engine, 'messages')), 1)
            self.case.assertIs(claim_output['invoke'], True)
            self.case.assertEqual(claim_output['task_input'], candidate['task_input'])
            self.case.assertEqual((claim_output['prompt'], claim_output['definition'], plan['turns']),
                                  (candidate['prompt'], candidate['definition'], 8))
            self.case.assertEqual(turn['input_sha256'], digest(fixture.canonical(candidate['task_input'])))
            self.case.assertEqual((outputs['native_accept']['agent'], outputs['native_accept']['claim'],
                outputs['native_accept']['report']), (worker['id'], claim['id'], claim['report']))
            for key, expected in {'complete': True, 'settled': True, 'retry': False, 'checklist': False}.items():
                self.case.assertIs(outputs['native_accept'][key], expected)
        else:
            seed = self.owner.seed
            self.case.assertEqual(database, seed['ledger_rows'])
            operations = rows(ledger)['operations']
            self.case.assertEqual(operations[:len(seed['operations'])], seed['operations'])
            self.case.assertTrue(all(row['kind'] in ('claim', 'prepare', 'snapshot_request')
                and row['state'] == 'complete' for row in operations[len(seed['operations']):]))
            self.case.assertEqual(records(engine, 'workers'), seed['workers'])
            self.case.assertEqual(records(engine, 'messages'), seed['messages'])
            self.case.assertNotEqual(plan_ref, seed['plan_ref'])
            self.case.assertNotEqual(plan['execution_fingerprint'], seed['execution_fingerprint'])
            expected_plan = copy.deepcopy(seed['plan'])
            expected_plan['execution_fingerprint'] = plan['execution_fingerprint']
            expected_plan['runtime']['execution_fingerprint'] = plan['execution_fingerprint']
            expected_plan['tasks'][0]['runtime_fingerprint'] = plan['execution_fingerprint']
            self.case.assertEqual(plan, expected_plan)
            self.case.assertNotEqual(run_id, seed['run_id'])
            self.case.assertNotEqual(self.receipt['result']['engine_status']['plan_identity'], seed['native_plan_identity'])
            with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.namespace)}), \
                    Ledger(self.workspace, plan['logical_run'], plan['pr']['url'], read_only=True) as connection:
                self.case.assertIsNone(app._current(connection, assignment['snapshot'], task))
            self.case.assertEqual(claim_output, {**claim_output, 'invoke': False, 'complete': True,
                'claim': seed['claim'], 'report': seed['report'], 'task_input': {}})
            self.case.assertEqual((self.workspace / '.fixture-observations/codex-turns.jsonl').read_bytes().hex(), seed['turn_bytes'])
            attempts = records(engine, 'attempts')
            native = [a for a in attempts if a.get('step_id') == 'task']
            self.case.assertEqual(native, seed['native_attempts'])
            old_actions = [a for a in records(engine, 'action_attempts') if a['context']['attempt_id'] in seed['action_ids']]
            self.case.assertEqual(old_actions, seed['actions'])
            self.case.assertTrue(all(a['context']['attempt_id'] not in seed['action_ids'] for a in actions))
            [task_run] = [r for r in records(engine, 'runs') if r['origin_run_id'] == run_id
                          and r['workflow_ref'] == 'workflows/f03c-task.yml']
            self.case.assertEqual(task_run['jobs']['native']['status'], 'skipped')
            self.case.assertTrue(all(a['context']['execution_fingerprint'] != seed['execution_fingerprint'] for a in actions))
            self.owner.check_seed()
            self.receipt['B_candidate_and_projection_equality'] = 'INFERRED: original strict scoped resolver hit after global _current rejection; no B candidate/reply persisted'
        baseline = self.owner.seed if self.phase == 'reuse' else {'workers': [], 'messages': [], 'native_attempts': []}
        counts = {'helpers': len(actions), 'workers': len(records(engine, 'workers')) - len(baseline['workers']),
            'messages': len(records(engine, 'messages')) - len(baseline['messages']),
            'native': len([a for a in records(engine, 'attempts') if a.get('step_id') == 'task']) - len(baseline['native_attempts'])}
        self.case.assertEqual(counts, {'helpers': 4, 'workers': 1, 'messages': 1, 'native': 1}
                             if self.phase == 'seed' else {'helpers': 3, 'workers': 0, 'messages': 0, 'native': 0})
        self.receipt['observed_new_effects'] = counts
        self.receipt.update(plan_ref=plan_ref, execution_fingerprint=plan['execution_fingerprint'],
            claim=claim['id'], report=claim['report'], validated_A_candidate=candidate,
            validated_A_assignment=assignment, validated_A_runtime_evidence=evidence,
            accepted_wrapper=artifact(self.namespace, claim['report']),
            validated_A_projection=initial_reuse._projection(evidence), actions=actions)
        self.retained = {'source': runner.source_identity(Path(__file__).resolve().parents[1]),
            'environment': {k: v for k, v in self.environment.items() if k != 'TMPDIR'},
            'installation': self.original, 'namespace': str(self.namespace), 'podman': self.podman, 'image': self.image,
            'configuration': yaml.safe_load((self.workspace / 'agents.yml').read_text()),
            'engine_cli_sha256': digest(Path(self.cli).read_bytes()),
            'image_receipt_sha256': digest(Path(os.environ['CF_F03C_IMAGE_RECEIPT']).read_bytes()), 'plan': plan,
            'plan_ref': plan_ref, 'execution_fingerprint': plan['execution_fingerprint'], 'run_id': run_id,
            'native_plan_identity': self.receipt['result']['engine_status']['plan_identity'],
            'claim': claim['id'], 'report': claim['report'], 'ledger_rows': database,
            'operations': rows(ledger)['operations'], 'actions': actions,
            'action_ids': [a['context']['attempt_id'] for a in actions],
            'workers': records(engine, 'workers'), 'messages': records(engine, 'messages'),
            'native_attempts': [a for a in records(engine, 'attempts') if a.get('step_id') == 'task'],
            'turn_bytes': (self.workspace / '.fixture-observations/codex-turns.jsonl').read_bytes().hex()}

    def finish(self):
        """Explicit retained-state lifecycle; Leaf's deletion contract is untouched."""
        failure = None
        try:
            signal.setitimer(signal.ITIMER_REAL, 0)
            cleanup_deadline = time.monotonic() + 15
            class CleanupExpired(BaseException):
                pass
            def expired(*_): raise CleanupExpired('scoped phase 15-second cleanup deadline')
            signal.signal(signal.SIGALRM, expired); signal.setitimer(signal.ITIMER_REAL, 15)
            disposition = self.receipt['cleanup_disposition'] = {'status': 'HOLD', 'errors': {}}
            def failed(stage, error):
                nonlocal failure
                disposition['errors'][stage] = type(error).__name__
                if failure is None:
                    failure = error
            stopped = self.controller is None
            if self.controller is not None:
                try:
                    self.command('stop', '--workspace', str(self.workspace), limit=3, cleanup=True)
                    until = time.monotonic() + 3
                    while (self.workspace / '.agent-workflow/controller.address').exists() and time.monotonic() < until:
                        time.sleep(.02)
                except BaseException as error:
                    failed('stop_command', error)
                finally:
                    try:
                        runner._stop(self.controller)
                        stopped = True
                    except BaseException as error:
                        failed('owned_stop', error)
                    finally:
                        try:
                            self.controller_log.close()
                        except BaseException as error:
                            failed('log_close', error)
            poststop = False
            try:
                if time.monotonic() >= cleanup_deadline:
                    raise CleanupExpired('scoped phase 15-second cleanup deadline')
                leftovers = self.leftovers()
                self.receipt['cleanup'] = {'leftover_pids': leftovers,
                    'address_removed': not (self.workspace / '.agent-workflow/controller.address').exists()}
                self.case.assertEqual(leftovers, [])
                self.case.assertTrue(self.receipt['cleanup']['address_removed'])
                poststop = True
            except BaseException as error:
                failed('poststop_evidence', error)
            if stopped and poststop:
                try:
                    if time.monotonic() + 2 >= cleanup_deadline:
                        raise CleanupExpired('insufficient original cleanup budget for scratch removal')
                    self.cleanup_short_tmp()
                    self.case.assertIs(self.receipt['short_tmp']['removed'], True)
                    disposition['status'] = 'complete'
                except BaseException as error:
                    failed('scratch', error)
            if failure is not None:
                raise failure.with_traceback(failure.__traceback__)
            if self.completed and self.phase == 'seed':
                self.retained['paths'] = {str(p.relative_to(self.base)): identity(p)
                    for p in (self.base / 'owner.json', self.workspace / '.agent-workflow/state.db',
                              self.namespace / 'runs' / (digest(fixture.REQUEST['logical_run'].encode()) + '.sqlite'))}
                self.retained['paths'].update({str(p.relative_to(self.base)) + '/': identity(p, True)
                    for p in (self.workspace, self.namespace, self.installed)})
                self.retained['artifacts'] = {str(p.relative_to(self.base)): digest(p.read_bytes())
                    for p in self.namespace.rglob('*.json') if p.is_file()}
                self.retained['artifacts'].update({str(p.relative_to(self.base)): digest(p.read_bytes())
                    for p in [*self.base.joinpath('engine').rglob('*'), self.workspace / 'bridge/codex_app_server.py']
                    if p.is_file()})
                save(self.base / 'seed.json', self.retained)
                save(self.evidence / 'seed-state.json', self.retained)  # Audit metadata, never restored as authority.
                save(self.base / 'status.json', {'status': 'SEEDED'})
                self.receipt['seed_sha256'] = digest((self.base / 'seed.json').read_bytes())
            self.receipt['completed'] = self.completed
            # Final comparison must be durable before successful B removes authority.
            save(self.evidence / 'receipt.json', self.receipt)
            if self.completed and self.phase == 'reuse':
                self.owner.validate(self.owner.record['nonce'])
                for child in self.base.iterdir():
                    if child.is_dir() and not child.is_symlink(): writable(child)
                self.owner.validate(self.owner.record['nonce'])
                shutil.rmtree(self.base)  # Root stays0700 if deletion is interrupted.
        except BaseException as error:
            failure = error
        finally:
            try:
                if failure is not None or not self.completed:
                    self.receipt['completed'] = False
                    try:
                        self.owner.failed()
                    except BaseException as error:
                        self.receipt['owner_failure'] = type(error).__name__ + ': ' + str(error)
                        if failure is None: failure = error
                    try:
                        save(self.evidence / 'receipt.json', self.receipt)
                    except BaseException as error:
                        if failure is None: failure = error
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
                signal.signal(signal.SIGALRM, self.previous_handler)
                signal.setitimer(signal.ITIMER_REAL, *self.previous_alarm)
        if failure is not None: raise failure.with_traceback(failure.__traceback__)
        print('SCOPED_REUSE_RECEIPT ' + str(self.evidence / 'receipt.json'), flush=True)
