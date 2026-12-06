"""G2-C source contracts; only low-level engine/native delivery is SCRIPTED."""
import copy
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

from test_installed_main_adapter import MainCase, MainEngine
from test_installed_repository_drafting import RepositoryEngine, ENTRY
from test_dk_pr_review_findings import Fixture as NativeReports
from test_repository_drafting_lifecycle import RepositoryCase
from cf_workflows import (admission, derived_package, dk_pr_fix, installed_dispatch,
    installed_drafting, installed_recovery, installed_workflows, recovery)
import action
from prfix.core import Ledger, read_artifact, state_directory, canonical


class OriginalPublicEngine(RepositoryEngine):
    """Finite existing engine ports, not an engine or native acceptance substitute."""
    inspect_workflow = MainEngine.inspect_workflow
    def projection(self, workflow):
        value = MainEngine.projection(self, workflow)
        value['provenance']['skill'] = ENTRY
        return value
    def start_workflow(self, *, workflow):
        result = MainEngine.start_workflow(self, workflow=workflow)
        self.case.original(workflow)
        if self.case.lose_ack:
            raise OSError('SCRIPTED lost original POST acknowledgement')
        return result


class PublicCase(MainCase):
    report = NativeReports.report
    invoke = RepositoryCase.invoke
    deliver_native = RepositoryCase.deliver_native
    def setUp(self):
        super().setUp()
        self.root = self.repo
        self.native = Counter()
        self.lose_ack = False
        (self.root / 'code.py').write_text('original\n')
        def git(*args):
            import subprocess
            subprocess.run(['git','-C',str(self.root),'-c','user.name=Fixture',
                '-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false',*args],
                check=True,capture_output=True)
        git('add','.')
        git('commit','-qm','Original source')
        (self.root / 'code.py').write_text('local change\n')
        (self.root / 'new.txt').write_text('original untracked input\n')
        self.engine = OriginalPublicEngine(self)
        identity = self.engine.package_identity(root=self.install)
        self.request = {'repository':'github.com/owner/repo','instructions':'Describe only my local changes.',
                        'logical_run':'public_original'}
        self.context['skill'] = self.context['scope']['skill'] = ENTRY
        self.context['scope'].update(original_digest=identity['digest'],host_digest=identity['host_digest'])
        self.context.update(package_digest=identity['digest'],host_digest=identity['host_digest'])
        self.context['request']['inputs'].update(request=self.request,phase='run')
        self.retained = self.state/'cf-workflows/installed-sessions'/installed_recovery.request_key(self.context['scope'])
        self.namespace = dk_pr_fix.state_namespace(self.state,self.root,repository=self.request['repository'])
        self.mount = patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(self.namespace)})
        self.mount.start(); self.addCleanup(self.mount.stop)
        self.renew()
    def renew(self, seconds=20):
        self.context['caller_deadline'] = {'version':1,'clock':'linux-clock-monotonic-v1',
            'end_ns':time.clock_gettime_ns(time.CLOCK_MONOTONIC)+int(seconds*1e9),
            'scope':copy.deepcopy(self.context['scope'])}
    def original(self, workflow):
        """Drive the ORIGINAL helpers; test driver does not claim graph execution."""
        inputs = workflow['intent']['inputs']
        def preparation(operation,payload,key):
            with patch.object(action,'GitHub',side_effect=AssertionError('PR provider forbidden')):
                return action.handle(operation,{'protocol':'action-v1','phase':'execute','input':payload,
                    'context':{'operation_key':key,'execution_fingerprint':'public-original-engine-port'}},self.root)['result']['output']
        snapshot = preparation('snapshot_request',{'request':inputs['request'],'entry':ENTRY},'request')
        controls = {k:copy.deepcopy(v) for k,v in inputs.items() if k!='request'}
        controls.update(entry=ENTRY,mode='fix')
        prepared = preparation('prepare',{'snapshot':snapshot['snapshot'],'controls':controls},'prepare')
        self.reference = prepared['plan'];self.plan = read_artifact(self.root,self.reference)
        self.task_id = self.plan['tasks'][0]['id']
        claimed = self.invoke('claim',{'task':self.task_id})['result']['output']
        accepted = self.deliver_native(claimed)
        self.assertTrue(accepted['output']['complete'],accepted)
        self.writer = Ledger(self.root,self.plan['logical_run'],None,journal_mode='DELETE')
        self.addCleanup(self.writer.close)
        self.completion = self.invoke('completion')['result']['output']
        self.engine.outputs = {k:self.completion[k] for k in ('complete','ready','repository_drafting')}
        self.engine.outputs['provisional'] = self.completion['provisional']['provisional']
    def pins(self):
        return {str(p.relative_to(self.namespace)):(hashlib.sha256(p.read_bytes()).hexdigest(),
                p.stat().st_mode,p.stat().st_ino,p.stat().st_mtime_ns,p.stat().st_ctime_ns)
            for p in self.namespace.rglob('*') if p.is_file()}


class PublicOriginalExecution(PublicCase):
    def test_genuine_public_run_returns_original_current_draft_and_lookup_only(self):
        # Actual caller/child remain in use. Retain its bounded diagnostic
        # stream in the assertion when setup refuses before a current draft.
        import subprocess
        original_popen, original_read = subprocess.Popen, os.read
        diagnostic = bytearray()
        error_fd = []
        def opened(*args, **kwargs):
            child = original_popen(*args, **kwargs)
            if args[0][-1].endswith('repository_drafting_read.py'):
                error_fd.append(child.stderr.fileno())
            return child
        def read(fd, size):
            data = original_read(fd, size)
            if fd in error_fd:
                diagnostic.extend(data)
            return data
        with patch.object(subprocess, 'Popen', opened), patch.object(os, 'read', read):
            observed = self.dispatch()
        self.assertEqual(observed['status'],'complete',str(observed)+' reader stderr='+diagnostic.decode('utf-8','replace'))
        self.assertEqual([observed[k] for k in ('complete','ready','clean_review','provisional')],[True,False,False,False])
        self.assertEqual(observed['local_draft'],read_artifact(self.root,observed['reports'][0])['report']['deliverables']['draft'])
        before = self.pins()
        again = self.dispatch()
        self.assertEqual(again,observed)
        self.assertEqual(self.engine.calls['start'],1)
        self.assertEqual(self.engine.calls['lookup'],1)
        self.assertEqual(self.pins(),before)
        self.assertEqual(self.writer.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],1)

    def test_deadline_refuses_before_capture_or_start_and_unreadable_result_never_reads_a_ledger(self):
        good = copy.deepcopy(self.context['caller_deadline'])
        for kind in ('missing','expired','foreign','type'):
            bad = copy.deepcopy(good)
            if kind == 'expired': bad['end_ns'] = 1
            elif kind == 'foreign': bad['scope']['request_id'] = 'foreign'
            elif kind == 'type': bad['end_ns'] = True
            if kind == 'missing': self.context.pop('caller_deadline',None)
            else: self.context['caller_deadline'] = bad
            before = self.engine.calls.copy()
            with self.subTest(injury=kind), patch.object(derived_package,'stage',side_effect=AssertionError('capture before live end')):
                self.refused(self.dispatch())
            self.assertEqual(self.engine.calls,before)
            self.assertFalse(self.retained.exists())
        self.context['caller_deadline'] = good
        # The original failed/unreadable root stays blocked. No B proof salvage.
        self.engine.status = 'failed'; self.engine.ready = False
        with patch.object(installed_drafting,'current_draft',side_effect=AssertionError('failed-root salvage')):
            result = self.dispatch()
        self.assertEqual(result['status'],'blocked',result)
        self.assertNotIn('local_draft',result)
        self.assertEqual(self.engine.calls['start'],1)

    def test_lost_ack_then_missing_lookup_and_changed_current_inputs_never_start_again(self):
        self.lose_ack = True
        first = self.dispatch()
        self.assertTrue(first['uncertain'],first)
        self.engine.found = False
        self.assertTrue(self.dispatch()['uncertain'])
        self.engine.found = True
        complete = self.dispatch()
        self.assertEqual(complete['status'],'complete',complete)
        before = self.pins()
        config = (self.root/'agents.yml').read_bytes()
        for injury in ('source','config','request','proof','ready','package'):
            hidden = None; original_outputs = copy.deepcopy(self.engine.outputs)
            original_request = copy.deepcopy(self.context['request'])
            try:
                if injury == 'source': (self.root/'new.txt').write_text('changed current input\n')
                elif injury == 'config': (self.root/'agents.yml').write_bytes(config+b'# changed\n')
                elif injury == 'request': self.context['request']['inputs']['request']['instructions'] += 'foreign'
                elif injury == 'proof': self.engine.outputs['repository_drafting']['logical_run'] = 'foreign'
                elif injury == 'ready': self.engine.outputs['ready'] = True
                else:
                    root = Path(self.engine.started[0]['intent']['derived_root'])
                    path = root/'workflows/helpers/repository_drafting_read.py'
                    hidden = path.with_suffix('.held');path.rename(hidden)
                with self.subTest(injury=injury): self.refused(self.dispatch())
            finally:
                (self.root/'new.txt').write_text('original untracked input\n')
                (self.root/'agents.yml').write_bytes(config)
                self.engine.outputs = original_outputs
                self.context['request'] = original_request
                if hidden is not None: hidden.rename(hidden.with_suffix('.py'))
        self.assertEqual(self.engine.calls['start'],1)
        # Original authority bytes stay unchanged; source mutations were inputs.
        self.assertEqual(self.pins(),before)


    def test_original_reader_configuration_is_rechecked_after_the_actual_child(self):
        real = installed_drafting._reader_process
        completed = []
        def changed(*args, **kwargs):
            result = real(*args, **kwargs)
            completed.append(True)
            (self.root/'agents.yml').write_text('agent-runtime: foreign-after-read\n')
            return result
        with patch.object(installed_drafting, '_reader_process', changed):
            self.refused(self.dispatch())
        self.assertEqual(completed,[True], 'the actual original reader must return before this injury')
        self.assertEqual(self.engine.calls['start'],1)
        self.assertEqual(self.writer.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],1)


class OriginalPublicRecovery(PublicCase):
    def test_real_backup_restore_keeps_the_original_lookup_and_missing_evidence_holds(self):
        import shutil
        observed = self.dispatch()
        self.assertEqual(observed['status'],'complete',observed)
        original = copy.deepcopy(self.engine.started[0]); counts = self.engine.calls.copy()
        self.writer.close()
        audit = recovery.audit(self.state/'cf-workflows')
        self.assertIn('installed_workflow',audit['files'].values())
        backup = self.state.parent/'public-draft-backup'
        recovery.backup(self.state,backup,install=self.install)
        recovery.verify(backup)
        shutil.rmtree(self.state)
        recovery.restore(backup,self.state,install=self.install)
        self.assertEqual(self.engine.calls,counts)
        # Restore preserves a clean canonical rollback database, readable by
        # the original fixed reader without recreating helper effects or WAL.
        self.assertEqual(self.dispatch()['local_draft'],observed['local_draft'])
        old = self.invoke('completion')['result']['output']
        self.assertEqual(old,self.completion)
        self.writer = Ledger(self.root,self.plan['logical_run'],None,journal_mode='DELETE')
        self.addCleanup(self.writer.close)
        self.assertEqual(self.dispatch()['local_draft'],observed['local_draft'])
        self.assertEqual(self.engine.started,[original])
        with patch.object(self.engine,'start_workflow',side_effect=AssertionError('restore cannot start')):
            ref = self.namespace/self.reference
            raw = ref.read_bytes();ref.unlink()
            try: self.refused(self.dispatch())
            finally: ref.write_bytes(raw);ref.chmod(0o600)
        self.assertEqual(self.writer.db.execute('SELECT count(*) FROM claims').fetchone()[0],1)
        self.assertEqual(self.writer.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],1)


import unittest
class FixedReaderOwnership(unittest.TestCase):
    @staticmethod
    def _reader_clock():
        # Fixture observation only. Production retains its own actual clock.
        return time.clock_gettime_ns(time.CLOCK_MONOTONIC)

    def _check_actual_child(self, script, expected, error):
        import subprocess
        children=[]; events=[]; finished=[]
        popen=subprocess.Popen;killpg=os.killpg
        def launch(*a,**k):
            child=popen(*a,**k);children.append(child);return child
        def stop(pid,signal):
            self.assertIsNone(children[0].returncode,'group signal after leader reap')
            events.append(('stop',pid));return killpg(pid,signal)
        end=self._reader_clock()+700_000_000
        def read():
            try:
                return installed_drafting._reader_process([sys.executable,'-B','-c',script],b'{}',
                    workspace=os.getcwd(),environment={'PATH':os.defpath},end_ns=end)
            finally:
                # Observe the actual call, before exception assertion handling
                # or unrelated ownership assertions can be descheduled.
                finished.append(self._reader_clock())
        with patch.object(subprocess,'Popen',launch), patch.object(os,'killpg',stop):
            if error:
                with self.assertRaises(error):read()
            else:
                self.assertEqual(read(),expected)
        self.assertEqual(events,[('stop',children[0].pid)])
        self.assertIsNotNone(children[0].returncode)
        with self.assertRaises(ChildProcessError):os.waitid(os.P_PID,children[0].pid,os.WEXITED|os.WNOHANG)
        self.assertEqual(len(finished),1)
        self.assertLessEqual(finished[0],end)

    def test_actual_child_normal_error_oversize_and_blocked_io_stop_before_reap(self):
        cases = [('normal',"import sys;sys.stdout.buffer.write(b'original')",b'original',None),
            ('error',"import sys;sys.stderr.write('fixed refusal');sys.exit(7)",None,ValueError),
            ('oversize',"import sys;sys.stdout.buffer.write(b'x'*(2<<20))",None,ValueError),
            ('blocked',"import time;time.sleep(10)",None,TimeoutError)]
        for name,script,expected,error in cases:
            with self.subTest(case=name):self._check_actual_child(script,expected,error)

    def test_actual_call_deadline_observation_precedes_post_reap_assertions(self):
        actual_waitid=os.waitid
        post_reap=[]
        def waited(pid_kind,pid,flags):
            try:return actual_waitid(pid_kind,pid,flags)
            finally:
                # The production exit observation uses WNOWAIT. This is only
                # the fixture's later assertion that the child is reaped.
                if flags == os.WEXITED|os.WNOHANG:post_reap.append(True)
        def fixture_clock():
            self.assertFalse(post_reap,'deadline sampled after unrelated post-reap assertion')
            return time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        # No production clock is mocked and the actual normal child must still
        # stop/reap under its unchanged 700ms end. Only a late fixture clock
        # probe is refused deterministically, without sleeping or raising a cap.
        with patch.object(os,'waitid',waited), patch.object(self,'_reader_clock',side_effect=fixture_clock) as observed:
            self._check_actual_child("import sys;sys.stdout.buffer.write(b'original')",b'original',None)
        self.assertEqual(post_reap,[True])
        self.assertEqual(observed.call_count,2)

    def test_first_io_failure_survives_cleanup_failure_and_all_pipes_close(self):
        import subprocess
        original=subprocess.Popen; children=[]
        def start(*a,**kw):
            child=original(*a,**kw);children.append(child);return child
        # The real child exits normally. Inject only the low-level read and
        # group-stop error; actual wait/reap/pipe finalization still run.
        actual_read, actual_stop = os.read, os.killpg
        def fail_read(fd, size):
            if children and fd == children[0].stdout.fileno():
                raise OSError('first I/O')
            return actual_read(fd, size)
        def fail_stop(pid, sig):
            actual_stop(pid, sig)
            raise OSError('second cleanup error after actual owned stop')
        with patch.object(subprocess,'Popen',start), patch.object(os,'read',fail_read), patch.object(os,'killpg',fail_stop):
            with self.assertRaisesRegex(OSError,'first I/O') as caught:
                installed_drafting._reader_process([sys.executable,'-B','-c','print("ready")'],b'{}',
                    workspace=os.getcwd(),environment={'PATH':os.defpath},
                    end_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+1_000_000_000)
        self.assertEqual(caught.exception.__notes__, ['original reader cleanup also failed: OSError'])
        self.assertIsNotNone(children[0].returncode)
        self.assertTrue(all(s.closed for s in (children[0].stdin,children[0].stdout,children[0].stderr)))

    def test_selector_refusal_precedes_child_and_expired_setup_cannot_launch(self):
        import selectors
        import subprocess
        with patch.object(selectors,'DefaultSelector',side_effect=OSError('selector unavailable')), \
                patch.object(subprocess,'Popen',side_effect=AssertionError('child before setup')):
            with self.assertRaisesRegex(OSError,'selector unavailable'):
                installed_drafting._reader_process([sys.executable,'-c','pass'],b'{}',workspace=os.getcwd(),
                    environment={'PATH':os.defpath},end_ns=time.clock_gettime_ns(time.CLOCK_MONOTONIC)+1_000_000_000)
        real = selectors.DefaultSelector
        closed = []
        class Spent:
            def close(self):closed.append(True)
        with patch.object(selectors,'DefaultSelector',return_value=Spent()), \
                patch('time.clock_gettime_ns',side_effect=[1,2_000_000_000]), \
                patch.object(subprocess,'Popen',side_effect=AssertionError('expired setup launch')):
            with self.assertRaises(TimeoutError):
                installed_drafting._reader_process([sys.executable,'-c','pass'],b'{}',workspace=os.getcwd(),
                    environment={'PATH':os.defpath},end_ns=1_000_000_000)
        self.assertEqual(closed,[True])
