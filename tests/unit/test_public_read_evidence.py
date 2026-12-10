"""Pure closed Read collector geometry; no engine/workflow/runtime qualification."""
from contextlib import ExitStack
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml

from cf_workflows import admission, package
from tests import installed_feedback_component as feedback_component
from tests import installed_feedback_evidence as evidence
from tests import public_entry_read_component as read_component
from tests import public_read_codex_settled as driver
from tests import public_read_evidence as profile
from tests import test_installed_feedback_component_runtime as existing
from tests import test_public_entry_read_runtime_runtime as original
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_read_component import ReadCodexTerminal


def _nest(path, value):
    for key in reversed(path):
        value = [value] if key == 0 else {key: value}
    return value


def _fixture(case, directory):
    helper = existing.FeedbackBoundaryContract()
    c = helper.component(directory); c.case = case
    rows = helper.closure_fixture(c)
    root_id = rows['root']['id']; native_sha = 'd' * 64; source_id = 'f' * 64
    declarations = {}
    for name in profile._WORKFLOWS:
        raw = (package.ROOT / name).read_bytes()
        if name in driver.COUNTS:raw = driver.derived_workflow(name, raw)
        declarations[name] = raw
    native = {'version': 1, 'sha256': native_sha, 'source': {'version': 1,
        'origin_run_id': root_id, 'id': source_id, 'entries': [{'path': name,
        'kind': 'file', 'mode': 0o644, 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
            for name,raw in declarations.items()]}}
    with sqlite3.connect(rows['engine']) as db:
        db.execute('ALTER TABLE runs ADD COLUMN snapshot TEXT')
        for row in (rows['root'], rows['child']):
            row.update(origin_run_id=root_id, native_plan_sha=native_sha)
            db.execute('UPDATE runs SET record=?,snapshot=? WHERE id=?',
                       (json.dumps(row), json.dumps({'native_plan': native}), row['id']))
    files = rows['engine'].parent / 'assets' / root_id / source_id / 'files'
    for name,raw in declarations.items():
        path = files / name;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw);path.chmod(0o444)
    path = files / 'workflows/feedback-read.yml'
    path.parent.chmod(0o555);path.parent.parent.chmod(0o555)
    return c, rows, path


def _bound(case, directory, name='closure'):
    c, rows, declaration = _fixture(case, directory)
    observed = time.monotonic()
    closure = profile._OriginalReadClosure(c.base, c.namespace, c.evidence / name,
                                         observed + 1.5)
    # These controls injure source geometry after the fixture copy. Keep backup
    # setup independent of scheduling, then restore real time before each injury.
    # Standalone backup/deadline controls retain their own real clocks.
    with patch.object(evidence, 'time', SimpleNamespace(monotonic=lambda: observed)):
        closure.backup(rows['engine'], 'engine.sqlite')
    return c, rows, declaration, closure


class ReadEvidenceProfile(unittest.TestCase):
    def test_source_geometry_keeps_original_graph_and_exact_report_text_and_structured(self):
        with tempfile.TemporaryDirectory() as directory:
            c, rows, declaration, closure = _bound(self, directory)
            (c.workspace / 'source.txt').write_text('one fixture change\n')
            _, endpoint = original.endpoint_module()
            report = endpoint.report(c.workspace)
            prefix = ['jobs', 'feedback', 'child_jobs', 'cycles', 'child_jobs', 'stages',
                'outputs', 'items', 0, 'jobs', 'tasks', 'child_jobs', 'groups', 'outputs',
                'items', 0, 'jobs', 'tasks', 'outputs', 'items', 0, 'jobs', 'native',
                'child_jobs', 'initial', 'iterations', 0, 'steps', 'task', 'outputs']
            self.assertEqual(len(prefix), 30)
            # Literal source edges establish all reusable/ordered mirrors;
            # the model is a geometry oracle, never a reconstructed Run.
            chain = [('feedback-read', 'feedback', 'main'), ('main', 'cycles', 'cycle'),
                ('cycle', 'stages', 'stage'), ('stage', 'tasks', 'batch'),
                ('batch', 'groups', 'group'), ('group', 'tasks', 'task'), ('task', 'native', 'native')]
            for source, job, child in chain:
                value = yaml.safe_load((package.ROOT / ('workflows/' + source + '.yml')).read_bytes())
                self.assertEqual(value['jobs'][job]['uses'], 'workflows/' + child + '.yml')
            for source, job in [('cycle', 'stages'), ('batch', 'groups'), ('group', 'tasks')]:
                value = yaml.safe_load((package.ROOT / ('workflows/' + source + '.yml')).read_bytes())
                self.assertIn('for-each', value['jobs'][job])
            parsed = _nest(prefix, {'structured': report})
            full = _nest(prefix, {'structured': report, 'text': json.dumps(report), 'response': json.dumps(report)})
            closure.scan(parsed); closure.scan(full)
            self.assertEqual(driver.source_binding()['operations'], original.fixture.OPERATIONS)
            self.assertEqual(driver.source_binding()['native_tasks'], 1)

    def test_profile_needs_actual_admission_and_immutable_declared_source_not_names(self):
        for injury in ('missing-source', 'writable-source', 'writable-tree', 'aliased-source'):
            with self.subTest(injury=injury), tempfile.TemporaryDirectory() as directory:
                c, rows, path = _fixture(self, directory)
                if injury in ('missing-source', 'aliased-source'):
                    path.parent.chmod(0o755);path.unlink()
                    if injury == 'aliased-source':path.symlink_to(package.ROOT / 'workflows/feedback-read.yml')
                if injury == 'writable-source':path.chmod(0o644)
                if injury == 'writable-tree':path.parent.chmod(0o755)
                closure = profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'closed',time.monotonic()+1.5)
                with self.assertRaises((ValueError,FileNotFoundError)):
                    closure.backup(rows['engine'],'engine.sqlite')
                self.assertIsNone(closure._read_binding)

    def test_empty_pre_admission_stays_default32_and_source_or_bound_mutation_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            c, rows, path = _fixture(self, directory)
            with sqlite3.connect(rows['engine']) as db:
                db.execute('DELETE FROM admission_requests');db.execute('DELETE FROM runs')
            closure = profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'empty',time.monotonic()+1.5)
            closure.backup(rows['engine'],'engine.sqlite')
            self.assertEqual(closure._depth_limit(),32)
            with self.assertRaisesRegex(ValueError,'depth limit'):closure.scan(_nest([0]*33,0))
        for injury in ('source', 'profile', 'declaration', 'same-bytes-new-inode', 'changed-directory', 'bound-root'):
            with self.subTest(injury=injury), tempfile.TemporaryDirectory() as directory:
                c, rows, path, closure = _bound(self,directory)
                if injury in ('source','profile'):
                    value=driver.source_binding()
                    if injury=='source':value['source_files']['tests/public_read_evidence.py']='0'*64
                    else:value['evidence_profile']['depth']=37
                    manifest=Path(directory)/'changed.json';manifest.write_bytes(admission.canonical(value))
                    with patch.object(driver,'MANIFEST',manifest),patch.object(driver,'MANIFEST_SHA256',hashlib.sha256(manifest.read_bytes()).hexdigest()):
                        with self.assertRaises(ValueError):closure.scan(_nest([0]*36,0))
                else:
                    if injury=='declaration':path.chmod(0o644);path.chmod(0o444)
                    elif injury=='same-bytes-new-inode':
                        path.parent.chmod(0o755);raw=path.read_bytes();path.unlink();path.write_bytes(raw)
                        path.chmod(0o444);path.parent.chmod(0o555)
                    elif injury=='changed-directory':
                        path.parent.chmod(0o755);path.parent.chmod(0o555)
                    else:
                        with sqlite3.connect(closure._read_binding['engine']) as db:
                            db.execute('UPDATE runs SET record=? WHERE id=?',('{}',rows['root']['id']))
                    with self.assertRaisesRegex(ValueError,'profile binding differs'):closure.scan(_nest([0]*36,0))

    def test_same_origin_foreign_transitive_and_native_helper_carrier_mutations_refuse(self):
        for name in ('main.yml','native.yml','helper.yml'):
            for when in ('before-binding','after-binding'):
                with self.subTest(name=name,when=when),tempfile.TemporaryDirectory() as directory:
                    if when=='before-binding':c,rows,path=_fixture(self,directory)
                    else:c,rows,path,closure=_bound(self,directory)
                    selected=path.parent/name;raw=selected.read_bytes()
                    if name=='main.yml':changed=raw+b'\n# foreign same-origin graph\n'
                    else:
                        self.assertIn(b'caller-deadline: original-context-v1',raw)
                        changed=raw.replace(b'      caller-deadline: original-context-v1\n',b'')
                    selected.chmod(0o644);selected.write_bytes(changed);selected.chmod(0o444)
                    if when=='before-binding':
                        with sqlite3.connect(rows['engine']) as db:
                            root=rows['root']['id']
                            value=json.loads(db.execute('SELECT snapshot FROM runs WHERE id=?',(root,)).fetchone()[0])
                            entry=next(x for x in value['native_plan']['source']['entries'] if x['path']=='workflows/'+name)
                            entry.update(size=len(changed),sha256=hashlib.sha256(changed).hexdigest())
                            db.execute('UPDATE runs SET snapshot=? WHERE id=?',(json.dumps(value),root))
                        closure=profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'foreign',time.monotonic()+1.5)
                        with self.assertRaisesRegex(ValueError,'profile binding differs'):
                            closure.backup(rows['engine'],'engine.sqlite')
                    else:
                        with self.assertRaisesRegex(ValueError,'profile binding differs'):closure.scan(0)

    def test_profile_reference_capture_keeps_canonical_and_physical_refusals(self):
        for injury in ('missing','corrupt','noncanonical','symlink','hardlink','outside','foreign-owner','directory'):
            with self.subTest(injury=injury),tempfile.TemporaryDirectory() as directory:
                c,rows,path,closure=_bound(self,directory)
                source=c.namespace/rows['assignment'];reference=rows['assignment']
                if injury=='missing':source.unlink()
                if injury=='corrupt':source.write_bytes(b'{}')
                if injury=='noncanonical':
                    source.write_bytes(b'{ "value": 1 }');reference='artifacts/'+hashlib.sha256(source.read_bytes()).hexdigest()+'.json'
                if injury=='symlink':
                    raw=source.read_bytes();source.unlink();other=Path(directory)/'other';other.write_bytes(raw);source.symlink_to(other)
                if injury=='hardlink':os.link(source,Path(directory)/'second-link')
                if injury=='outside':source=Path(directory)/'outside';source.write_bytes(b'{}')
                if injury=='directory':
                    for n in range(33):(c.namespace/'preparations'/str(n)).write_text('{}')
                    with self.assertRaisesRegex(ValueError,'entry limit'):closure.known_directory(c.namespace/'preparations')
                    continue
                if injury=='foreign-owner':
                    real=evidence.os.fstat
                    def foreign(fd):
                        info=real(fd);attrs={name:getattr(info,name) for name in dir(info) if name.startswith('st_')}
                        return SimpleNamespace(**{**attrs,'st_uid':os.getuid()+1})
                    with patch.object(evidence.os,'fstat',foreign),self.assertRaises(ValueError):
                        closure.copy_json(source,'ref.json',reference=reference)
                else:
                    with self.assertRaises((ValueError,FileNotFoundError,OSError)):
                        closure.copy_json(source,'ref.json',reference=reference)

    def test_profile_full_closure_still_retains_all_rows_references_and_preparation_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            c,rows,path=_fixture(self,directory)
            closure=profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'complete',time.monotonic()+1.5)
            result=closure.capture(rows['engine'],rows['root']['id'])
            self.assertEqual(set(result['references']),rows['references'])
            self.assertEqual(len(result['root_records']),2)
            self.assertEqual(len(result['preparation_receipts']),1);self.assertEqual(len(result['ledgers']),1)
            self.assertEqual(result['files']['read-profile-feedback-read.yml']['sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
            for ref in rows['references']:
                raw=(Path(result['directory'])/ref.replace('/','-')).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(),Path(ref).stem)
            with sqlite3.connect(result['engine_database']) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM runs').fetchone()[0],2)

    def test_wal_cut_and_final_mutation_refuse_without_per_node_sql_or_source_proofs(self):
        with tempfile.TemporaryDirectory() as directory:
            c,rows,path=_fixture(self,directory)
            with sqlite3.connect(rows['engine']) as db:db.execute('PRAGMA journal_mode=WAL')
            closure=profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'wal',time.monotonic()+1.5)
            retained=closure.backup(rows['engine'],'engine.sqlite')
            with sqlite3.connect(retained.as_uri()+'?mode=ro',uri=True) as reader:
                self.assertEqual(len(list(closure.records(reader,'runs'))),2)
            # The original readonly SQLite open may make empty WAL/SHM.
            # No new sidecar permission policy is involved.
            with patch.object(profile,'_source_bound',wraps=profile._source_bound) as source, \
                    patch.object(closure,'query',wraps=closure.query) as queries:
                before=closure.nodes;closure.scan([0]*1000)
                self.assertEqual(closure.nodes-before,1001)
                self.assertEqual(source.call_count,1);self.assertEqual(queries.call_count,1)
                self.assertEqual(closure._depth_limit(),36)
                self.assertEqual(source.call_count,1);self.assertEqual(queries.call_count,1)
            main=hashlib.sha256(retained.read_bytes()).hexdigest()
            with sqlite3.connect(retained) as writer:
                writer.execute('UPDATE runs SET record=? WHERE id=?',('{}',rows['root']['id']));writer.commit()
                self.assertEqual(hashlib.sha256(retained.read_bytes()).hexdigest(),main)
                with self.assertRaisesRegex(ValueError,'profile binding differs'):closure.scan(0)
        for changed in ('root','native-plan'):
            with self.subTest(changed=changed),tempfile.TemporaryDirectory() as directory:
                c,rows,path=_fixture(self,directory)
                closure=profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'final',time.monotonic()+1.5)
                capture=evidence.Closure.capture
                def late(*args,**kwargs):
                    result=capture(*args,**kwargs)
                    with sqlite3.connect(result['engine_database']) as writer:
                        if changed=='root':writer.execute('UPDATE runs SET record=? WHERE id=?',('{}',rows['root']['id']))
                        else:writer.execute('UPDATE runs SET snapshot=? WHERE id=?',('{}',rows['root']['id']))
                    return result
                with patch.object(evidence.Closure,'capture',late),self.assertRaisesRegex(ValueError,'profile binding differs'):
                    closure.capture(rows['engine'],rows['root']['id'])

    def test_all_capture_constructor_routes_use_same_profile_and_original_deadlines(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as clocks:
            original_c,rows,path=_fixture(self,directory)
            now=[time.monotonic()]
            clock=SimpleNamespace(monotonic=lambda:now[0])
            # Inspect routing independently of real capture/source I/O duration.
            # Standalone backup/deadline controls retain their real clocks.
            for module in (evidence,feedback_component,read_component):
                clocks.enter_context(patch.object(module,'time',clock))
            c=driver.CurrentReadCodexTerminal.__new__(driver.CurrentReadCodexTerminal)
            c.__dict__.update(original_c.__dict__);c.terminal_facade=driver.facade()
            c.deadline=clock.monotonic()+2;fixed_end=c.deadline
            c.capture_materials=lambda label:None
            c.capture_provider_witness=lambda label:{'status':'captured','complete':True}
            c.budget=lambda limit:min(limit,max(0,c.deadline-clock.monotonic()))
            factory=c._evidence_closure;seen=[]
            def observed(target,end):
                # Stopped/failure evidence has its own original cleanup cap;
                # only active/terminal reads consume the retained work end.
                observed_now=clock.monotonic()
                cap=.8 if target.name in ('runtime-records','failure-records') else 1.5
                self.assertGreater(end,observed_now);self.assertLessEqual(end,observed_now+cap)
                if target.name in ('runtime-records','terminal'):
                    self.assertLessEqual(end,fixed_end)
                value=factory(target,end)
                self.assertIsInstance(value,profile._OriginalReadClosure);seen.append((target,end));return value
            c._evidence_closure=observed
            value=c.runtime_snapshot('runtime',until=fixed_end)
            self.assertEqual(value['admission_root_ids'],[rows['root']['id']])
            # Failure capture uses the same runtime snapshot factory. Other
            # diagnostic absence is retained without claiming full acceptance.
            FeedbackBoundary.capture_failure_evidence(c)
            self.assertEqual(c.receipt['failure_evidence']['engine_database'],'captured')
            # Terminal capture consumes the original work end. Exercise it
            # before deliberately expiring that end for the stopped route.
            now[0]=fixed_end-.5
            with self.assertRaises(AssertionError):
                ReadCodexTerminal.terminal_evidence(c,'terminal',rows['root']['id'])
            self.assertTrue((c.evidence/'terminal/closure.json').is_file())
            now[0]=fixed_end+.01
            self.assertGreater(clock.monotonic(),fixed_end)
            FeedbackBoundary.capture_stable(c,'stopped')
            self.assertGreater(seen[-1][1],fixed_end)
            self.assertEqual([p.name for p,end in seen],['runtime-records','failure-records','terminal','stable-stopped'])
            self.assertEqual(c.deadline,fixed_end)
            self.assertIs(driver.CurrentReadCodexTerminal.owned_get,FeedbackBoundary.owned_get)
            self.assertIs(driver.CurrentReadCodexTerminal.start_original,ReadCodexTerminal.start_original)

