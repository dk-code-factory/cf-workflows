"""Detached historical controls and SCRIPTED preparation, never current runtime proof."""
from contextlib import closing
import base64
import copy
import hashlib
import zlib
from urllib.parse import unquote, urlparse
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, runtime_package
from tests import onboard_fresh_component as defaults
from tests import onboard_native_loss_component as source
from tests import test_installed_onboard_native_loss_engine as prepared
from tests.test_installed_dispatch_engine import snapshot


class CompletedNativeLossControls(unittest.TestCase):
    def setUp(self):
        # The source packet copied these raw bytes without opening original SQLite.
        # Every SQL connection below is confined to a NEW disposable control tree.
        self.temporary = tempfile.TemporaryDirectory(prefix='detached completed native ')
        self.addCleanup(self.temporary.cleanup)
        self.detached_root = Path(self.temporary.name).resolve()
        self.detached_manifest = json.loads(source.MANIFEST.read_bytes())
        for kind, snapshot_ in self.detached_manifest['detached_controls'].items():
            for name, record in snapshot_['files'].items():
                raw = zlib.decompress(base64.b64decode(record['zlib_base64'], validate=True))
                self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()),
                                 (record['size'], record['sha256']))
                path = self.detached_root / kind / name
                self.assertTrue(path.is_relative_to(self.detached_root))
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                path.write_bytes(raw)
                path.chmod(record['mode'])
        connect = sqlite3.connect
        def disposable_only(database, *args, **kwargs):
            name = os.fspath(database)
            path = Path(unquote(urlparse(name).path)) if name.startswith('file:') else Path(name)
            self.assertTrue(path.resolve().is_relative_to(self.detached_root),
                            'SQLite must never open an original retained path')
            return connect(database, *args, **kwargs)
        guard = patch.object(sqlite3, 'connect', side_effect=disposable_only)
        guard.start()
        self.addCleanup(guard.stop)

    def control_inputs(self):
        value = copy.deepcopy(self.detached_manifest)
        value['failed_actual_attempt'] = str(self.detached_root / 'failed')
        value['historical_readonly_database'] = str(self.detached_root / 'claude/engine/state.db')
        return value

    def test_actual_public_internal_admission_scope_and_root_associations(self):
        value=self.control_inputs();base=Path(value['failed_actual_attempt'])
        database=base/'engine/state.db'
        before=source.digest(database);capture=source.ordinary_capture(database.parent)
        [parent]=(base/'suite/cf-workflows/installed-sessions').iterdir()
        outer=json.loads((parent/'outer-request.json').read_bytes())
        [session_path]=(parent/'sessions').glob('*.json');session=json.loads(session_path.read_bytes())
        request_id=outer['scope']['request_id']
        proof=source.public_association(capture,request_id,outer,session)
        self.assertEqual(proof['root'],'35f6ecff113572b9ba3bf7f894d7aea1')
        self.assertNotEqual(proof['public_request_id'],proof['admission_id'])
        self.assertEqual(source.retained_public_association(base/'suite',capture,request_id),proof)
        for injury in ('foreign-internal','missing-admission','mixed-admission','foreign-public','mixed-public-scope',
                'mixed-session-scope','foreign-provenance','missing-provenance','foreign-plan','foreign-derived'):
            with self.subTest(injury=injury):
                current,changed_outer,changed_session=map(copy.deepcopy,(capture,outer,session))
                dispatch=current['binding']['dispatch']
                if injury=='foreign-internal':current['request_id']='dispatch-session-'+'0'*64
                elif injury=='missing-admission':dispatch.pop('admission_id')
                elif injury=='mixed-admission':dispatch['admission_id']=current['request_id']='dispatch-session-'+'0'*64
                elif injury=='foreign-public':dispatch['request_id']='foreign'
                elif injury=='mixed-public-scope':changed_outer['scope']['request_id']='foreign'
                elif injury=='mixed-session-scope':changed_session['session']['intent']['scope']['host_digest']='0'*64
                elif injury=='foreign-provenance':dispatch['source_digest']='0'*64
                elif injury=='missing-provenance':dispatch.pop('workspace_digest')
                elif injury=='foreign-plan':changed_session['session']['expected_identity']='0'*64
                else:changed_session['session']['intent']['derived_digest']='0'*64
                with self.assertRaises((AssertionError,KeyError)):
                    source.public_association(current,request_id,changed_outer,changed_session)
        with tempfile.TemporaryDirectory(dir=self.detached_root) as temporary:
            target=Path(temporary)/'state.db'
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as original, \
                    closing(sqlite3.connect(target)) as changed:
                original.backup(changed)
                changed.execute("UPDATE runs SET id=?",('0'*32,));changed.commit()
            with self.assertRaises(AssertionError):source.ordinary_capture(target.parent)
        self.assertEqual(source.digest(database),before)

    def test_frozen_stock_maintenance_and_restore_boundaries_fit_ordinary_capture(self):
        value=self.control_inputs()
        witnesses=value['historical_stock_source']
        def text(name):
            witness=witnesses[name]
            self.assertEqual(hashlib.sha256(witness['text'].encode()).hexdigest(),witness['sha256'])
            return witness['text']
        maintenance=text('cmd/agent-workflow/maintenance.go')
        self.assertIn('executor.ConfigureNativePlanVerification()',maintenance)
        self.assertIn('store.Backup(ctx, path, owner)',maintenance)
        self.assertIn('store.RecoveryBundle(ctx, path, owner)',maintenance)
        self.assertIn('workflows.RestoreDatabase(ctx, dir, path, owner)',maintenance)
        self.assertIn('database maintenance does not execute agents',maintenance)
        self.assertNotIn('Boundary:',maintenance)
        guard=text('pkg/workflows/native_plan_execution.go')
        self.assertIn('} else if env.BoundaryIdentity != "" {',guard)
        restore=text('pkg/workflows/backup.go')
        self.assertIn("SELECT id,record FROM runs WHERE status!='succeeded' AND status!='skipped'",restore)
        self.assertIn("SELECT id,record FROM workers WHERE status!='closed'",restore)
        self.assertIn("SELECT id,record FROM messages WHERE status IN ('queued','running')",restore)

    def test_closed_tuple_source_and_optin_refuse_before_any_command(self):
        value=source.closed_source()
        self.assertTrue(all(value[key] is None for key in ('cli','engine','tuple','receipt')))
        for env in ({},{'CF_ONBOARD_NATIVE_TOTAL_LOSS_COMPONENT':'1','CF_PLAN_ENGINE':'/foreign'}):
            with patch('subprocess.Popen',side_effect=AssertionError('no engine allowed')):
                with self.assertRaisesRegex(RuntimeError,'HOLD'):source.qualify(env)
        real=source.digest
        victim=next(iter(value['sources']))
        with patch.object(source,'digest',side_effect=lambda p:'0'*64 if str(p)==str(source.ROOT/victim) else real(p)):
            with self.assertRaisesRegex(AssertionError,'closed input changed'):source.closed_source()

    def test_actual_retained_native_state_and_copy_injuries_never_relabel_old_evidence(self):
        value = self.control_inputs()
        database = Path(value['historical_readonly_database'])
        before = source.digest(database)
        actual = source.retained(database)
        capture = source.ordinary_capture(database.parent)
        self.assertEqual(capture['engine_build']['commit'], 'a039ab9ab3115ba18822ecfed3f155339a53afff')
        self.assertEqual(actual['root'], '0c1a6258961129e6fa26af26e15c4e00')
        self.assertEqual((actual['consumed_turns'], actual['remaining_turns']), (1, 7))
        for injury in ('open', 'budget', 'unknown', 'invocation', 'attempt', 'foreign-root', 'private-owner', 'not-completed'):
            with self.subTest(injury=injury), tempfile.TemporaryDirectory(dir=self.detached_root) as temporary:
                target = Path(temporary)/'control.db'
                with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True)) as original, closing(sqlite3.connect(target)) as changed:
                    original.backup(changed)
                    table = {'open':'workers','budget':'workers','unknown':'usage_observations',
                        'invocation':'usage_invocations','attempt':'attempts','foreign-root':'runs',
                        'private-owner':'runs','not-completed':'runs'}[injury]
                    record = json.loads(changed.execute('SELECT record FROM '+table).fetchone()[0])
                    if injury == 'open': record['status'] = 'idle'
                    elif injury == 'budget': record['remaining_turns'] = 8
                    elif injury == 'unknown': record['cost_usd'] = 0
                    elif injury == 'invocation': record['task_attempt_id'] = 'foreign'
                    elif injury == 'attempt': record['number'] = 2
                    elif injury == 'foreign-root': record['origin_run_id'] = 'foreign'
                    elif injury == 'private-owner': record['native_plan_owner'] = 'foreign'
                    else: record['status'] = 'waiting'
                    changed.execute('UPDATE '+table+' SET record=?', (json.dumps(record).encode(),)); changed.commit()
                with self.assertRaises(AssertionError): source.retained(target)
        self.assertEqual(source.digest(database), before)

    def test_actual_capture_boundary_and_public_entry_injuries(self):
        value = self.control_inputs(); state=Path(value['historical_readonly_database']).parent
        with closing(sqlite3.connect((state/'state.db').as_uri()+'?mode=ro',uri=True)) as db:
            native=json.loads(db.execute('SELECT snapshot FROM runs').fetchone()[0])['native_plan']
        ref=native['record']; raw=(state/'assets'/ref['origin_run_id']/ref['id']/'files/native-plan.json').read_bytes()
        record=json.loads(raw); source.ordinary_record(record,native['sha256'])
        for injury in ('boundary','identity','entry','role'):
            with self.subTest(injury=injury):
                changed=copy.deepcopy(record)
                if injury=='boundary':changed['selection']['envelope']['boundary_identity']='foreign'
                elif injury=='identity':changed['identity']='0'*64
                elif injury=='entry':changed['selection']['envelope']['package']['binding']['skill']='dk-pr-fix'
                else:changed['selection']['native_role']='foreign'
                with self.assertRaises(AssertionError):source.ordinary_record(changed,native['sha256'])

    def test_remaining_bound_whole_subtree_loss_and_stopped_owner_controls(self):
        self.assertEqual(source.remaining(300, 271), 29)
        self.assertEqual(source.remaining(300, 1), 30)
        for end, now, maximum in ((300,300,30),(300,301,30),(300,1,31)):
            with self.assertRaises(AssertionError): source.remaining(end, now, maximum)
        with tempfile.TemporaryDirectory(dir=self.detached_root) as temporary:
            state, home = Path(temporary)/'engine', Path(temporary)/'home'
            self.assertTrue(source.total_loss(state,home)['engine_subtree_absent'])
            for retained in (state,home):
                retained.mkdir()
                with self.assertRaises(AssertionError): source.total_loss(state,home)
                retained.rmdir()
            # Engine.owned uses the same real flock boundary as maintenance.
            state.mkdir(); (state/'owner.lock').touch()
            engine = source.StockRecoveryEngine(type('Case',(),{'cli':'/unused','environment':{},
                'alarm_started':0,'base':Path(temporary)})(), Path(temporary)/'workspace')
            engine.state = state
            import fcntl
            with (state/'owner.lock').open('rb') as owner:
                fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertTrue(engine.owned())
                with patch.object(engine,'command',side_effect=AssertionError('owned restore must not execute')):
                    from cf_workflows import recovery
                    with self.assertRaisesRegex(recovery.RecoveryError,'stop the engine controller'):
                        engine.restore(Path(temporary)/'database',Path(temporary)/'bundle')
            self.assertFalse(engine.owned())

    def test_actual_command_response_retained_before_failure_and_never_refreshes_end(self):
        with tempfile.TemporaryDirectory(dir=self.detached_root) as temporary:
            case=type('Case',(),{'cli':'/fixed-cli','environment':{},'alarm_started':100,'base':Path(temporary)})()
            engine=source.StockRecoveryEngine(case,Path(temporary))
            for stdout,code in ((b'{"database":"original"}',0),(b'not-json',0),(b'{"error":"refused"}',1)):
                with self.subTest(code=code,stdout=stdout):
                    result=subprocess.CompletedProcess(['/fixed-cli','backup'],code,stdout,b'actual diagnostic')
                    with patch.object(source.time,'monotonic',return_value=371), \
                            patch.object(source.subprocess,'run',return_value=result) as command:
                        if code:
                            with self.assertRaises(AssertionError):engine.command('backup','/original-backup')
                        elif stdout==b'not-json':
                            with self.assertRaises(json.JSONDecodeError):engine.command('backup','/original-backup')
                        else:self.assertEqual(engine.command('backup','/original-backup'),{'database':'original'})
                    self.assertEqual(command.call_args.kwargs['timeout'],29)
                    recorded=json.loads((Path(temporary)/'original maintenance responses.json').read_bytes())[-1]
                    self.assertEqual((recorded['returncode'],recorded['stdout'],recorded['stderr']),
                        (code,stdout.decode(),'actual diagnostic'))
                    self.assertEqual(recorded['original_local_end'],400)
                    self.assertFalse(recorded['timed_out'])
            partial=subprocess.TimeoutExpired(['/fixed-cli','backup'],29,output=b'actual partial',stderr=b'actual timeout')
            with patch.object(source.time,'monotonic',return_value=371), \
                    patch.object(source.subprocess,'run',side_effect=partial):
                with self.assertRaises(subprocess.TimeoutExpired) as caught:engine.command('backup','/original-backup')
            self.assertIs(caught.exception,partial)
            recorded=json.loads((Path(temporary)/'original maintenance responses.json').read_bytes())[-1]
            self.assertEqual((recorded['returncode'],recorded['stdout'],recorded['stderr'],recorded['timed_out']),
                (None,'actual partial','actual timeout',True))
            with patch.object(source.time,'monotonic',return_value=400), \
                    patch.object(source.subprocess,'run',side_effect=AssertionError('expired must not execute')):
                with self.assertRaisesRegex(AssertionError,'expired'):engine.command('backup','/backup')
            with patch.object(source.subprocess,'run',side_effect=AssertionError('never execution')):
                with self.assertRaisesRegex(AssertionError,'no resume'):engine.command('resume','original')

    def test_original_setup_all_staging_and_workspace_before_first_build(self):
        value = {'cli':'/SCRIPTED-stock-cli','engine':{'commit':'SCRIPTED','dirty':'false','source_fingerprint':'0'*64}}
        with tempfile.TemporaryDirectory(dir=self.detached_root) as temporary:
            artifacts = Path(temporary)/'artifacts'; artifacts.mkdir()
            env = {**os.environ,'CF_ONBOARD_NATIVE_TOTAL_LOSS_COMPONENT':'1',
                'CF_ONBOARD_NATIVE_LOSS_ARTIFACTS':str(artifacts),'CF_PLAN_ENGINE':value['cli']}
            case = prepared.InstalledOnboardNativeLossEngine('test_codex_completed_native_report_unknown_usage_after_total_engine_loss')
            previous = signal.getitimer(signal.ITIMER_REAL); seen=[]
            class BeforeBuild(Exception): pass
            def no_effect(argv, **kwargs):
                seen.append(argv)
                if argv == [value['cli'],'version']:
                    return subprocess.CompletedProcess(argv,0,json.dumps(value['engine']),'')
                if argv[:3] == [value['cli'],'plugin','build']:
                    project=Path(argv[-1])
                    self.assertIn('engine-version: 0.2.20',(project/'plugin.yaml').read_text())
                    raise BeforeBuild()
                raise AssertionError(argv)
            try:
                with patch.dict(os.environ,env,clear=True), patch.object(source,'qualify',return_value=value), \
                        patch.object(subprocess,'run',side_effect=no_effect), \
                        patch('subprocess.Popen',side_effect=AssertionError('no controller/native allowed')):
                    case.setUp(); workspace=case.workspace('codex')
                    self.assertFalse((workspace/'.agent-workflow').exists())
                    self.assertFalse(acceptance.locations(case.environment)['configuration'].exists())
                    self.assertFalse(acceptance.locations(case.environment)['ledger'].exists())
                    self.assertEqual(case.request()['inputs']['mode'],'onboard')
                    bridge=(workspace/'bridge/bridge.mjs').read_text()
                    self.assertNotIn('0.3.332',bridge)
                    self.assertEqual(bridge.count('0.3.334'),2)
                    self.assertEqual(json.loads((workspace/'bridge/node_modules/@anthropic-ai/claude-agent-sdk/package.json').read_text()),{'version':'0.3.334'})
                    with self.assertRaises(BeforeBuild): case.installed('codex')
                    self.assertEqual(len(seen),2)
            finally: case.doCleanups()
            self.assertEqual(signal.getitimer(signal.ITIMER_REAL),previous)
            [retained]=artifacts.iterdir()
            self.assertFalse(list(retained.rglob('state.db')))
            self.assertFalse(list(retained.rglob('onboard-provider.jsonl')))

    def test_actual_constructor_holds_before_state_timer_or_process(self):
        case=prepared.InstalledOnboardNativeLossEngine('test_codex_completed_native_report_unknown_usage_after_total_engine_loss')
        previous=signal.getitimer(signal.ITIMER_REAL)
        with patch.dict(os.environ,{'CF_ONBOARD_NATIVE_TOTAL_LOSS_COMPONENT':'1','CF_PLAN_ENGINE':'/foreign'},clear=True), \
                patch.object(tempfile,'TemporaryDirectory',side_effect=AssertionError('no fixture state allowed')), \
                patch.object(subprocess,'run',side_effect=AssertionError('no command allowed')), \
                patch.object(subprocess,'Popen',side_effect=AssertionError('no process allowed')):
            with self.assertRaisesRegex(RuntimeError,'HOLD'):case.setUp()
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL),previous)

    def test_detached_sql_guard_rejects_original_paths_and_controls_are_not_runtime(self):
        with self.assertRaisesRegex(AssertionError,'original retained'):
            sqlite3.connect('/outside-disposable-control/state.db')
        self.assertFalse(self.detached_manifest['runtime_qualified'])
        self.assertFalse(self.detached_manifest['runtime_approved'])
        self.assertFalse(self.detached_manifest['release_qualified'])
        self.assertEqual(self.detached_manifest['detached_controls']['failed']['origin_engine'],
                         '0e71626eeb8b5f7708092a317d5d607444e029a8')
