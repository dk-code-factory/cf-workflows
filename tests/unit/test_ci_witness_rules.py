"""Witness verdict and retained-end rules over literal acquired journal records.

Authentication, filesystem identities, signal delivery and disposal retain their
real boundary tests in test_ci_grant_witness.
"""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import ci_grant_witness as witness
from tests.ci_grant_witness import WitnessBoundary
from tests.test_ci_grant_witness import COMMAND, full_failure_commands

# Literal acquired recorder rows. No live fixture, source admission, inode or
# transcript constructor is needed to exercise the consumer's verdict.
SUCCESS_ROW = b'{"accepted":true,"argv_sha256":"ea43fb9b64f9c4da0f3f13fc7be2f7de0306c20ea681e2ecffcddb93371b63d5","case":"ci-success-v1","category":"api","descriptor_sha256":"806ab5d6181a744ab60b04a8b0ac849fc567160f19c94cf24d9eb57e6c1ae733","method":"GET","route_sha256":"04f8996da763b7a969b1028ee3007569eaf3a635486ddab211d512c85b9df8fb"}\n'
FAILURE_ROWS = {
    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17'):
        b'{"accepted":true,"argv_sha256":"811516d406d255941d5a6f3f1ce251fe073870a4d7c5e7676512e933b1fb0b4a","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"3d3588c01e5067ac2c8f92c80c691321ae247d2dd59b95ba0d7906925daf9c33"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'user'):
        b'{"accepted":true,"argv_sha256":"ea43fb9b64f9c4da0f3f13fc7be2f7de0306c20ea681e2ecffcddb93371b63d5","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"04f8996da763b7a969b1028ee3007569eaf3a635486ddab211d512c85b9df8fb"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1'):
        b'{"accepted":true,"argv_sha256":"e89308ef18838f192bc5405c795edee2ea6ee27d9de1a90f74815b102dbde5b5","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"6408d3cc2dcea20b048c78f73e25aa9bb9c47b9220bf7a5b8cd8d880af5e2c95"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17/reviews?per_page=100&page=1'):
        b'{"accepted":true,"argv_sha256":"01ff0e602a6b084a8a87631f8951c2babd8d57a719fe8754d2c8660763713af6","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"9ba54db09b4a08ab6411b5a9bd1fd9d012ad6b5d7af2df97a5f691370b919de2"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17/comments?per_page=100&page=1'):
        b'{"accepted":true,"argv_sha256":"22f16e7334deda5cc9896c42b39a994a94460999d5e18fc6d7a9f7f9c71236b3","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"dce24dee917fa07e0da48eee00e3e5aca114573cec965fc97ce0a0bd824cb7a6"}\n',
    ('api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-'):
        b'{"accepted":true,"argv_sha256":"1107e0ef3e8c20933c8de2e5fd8826ad8ca4bf4adf075d106ad63084b9a97ed9","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"POST","route_sha256":"aed31c11881f20f3691240ece722db9c529d06e17515bb47208b1099c48591dc"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/commits/a22d2a7aa9bf18290c4acb61f601eee6c950c355/check-runs?filter=latest&per_page=100&page=1'):
        b'{"accepted":true,"argv_sha256":"5871d99c0eb66c9f3803f3428d45c6559e29e1edbae6f804b98eb7fc6fb36ee9","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"f45722431cef47a0cf5a2e7e1fd4ff42c8e0fcc6f382e5f16318befcbe093a50"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/commits/a22d2a7aa9bf18290c4acb61f601eee6c950c355/statuses?per_page=100&page=1'):
        b'{"accepted":true,"argv_sha256":"8dd5c5777766958a4e965506343c624e68b6f6b505fc85d1129e2b8f2badc43d","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"9d7c648b3140ea700e39742ffe77c298a9f37a040503c993a021ca3c1550b15f"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/actions/jobs/802'):
        b'{"accepted":true,"argv_sha256":"2f6d3efe562cbf4feb0270aeca3b89c540ab422e9f0033630ee3e23ea8240674","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"e4d1427348e705bc8516f656dfc1caae08ff581e11d629a379397e9ecbde0182"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/actions/runs/702'):
        b'{"accepted":true,"argv_sha256":"f35aeff947b7e48df0842d16038b80648ca9ed03f9ed89ec3cd305611545eccc","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"7ce113c02674b713b9a6c210295e000ddfbda6b09367f5b82b779e8590650adf"}\n',
    ('run', 'view', '702', '--job', '802', '--attempt', '1', '--log-failed', '--repo', 'github.com/fixture/one-leaf'):
        b'{"accepted":true,"argv_sha256":"5f80ff6020d0ad0e44891fc335c7ff7434eed2ce28d12a939a00591b8a66b4d7","case":"ci-failure-v1","category":"command","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"","route_sha256":"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"}\n',
    ('api', '--hostname', 'github.com', '--method', 'GET', 'search/issues?q=repo%3Afixture%2Fone-leaf+is%3Aissue+is%3Aopen+%22TestFixture%22&per_page=100&page=1'):
        b'{"accepted":true,"argv_sha256":"3e928d90d2ca2f58d5dea106ece2b813d7f34598c23d4145110dd5f0c0e5ad3f","case":"ci-failure-v1","category":"api","descriptor_sha256":"fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22","method":"GET","route_sha256":"2f55fddbd5e6a7283550c8a097ca42c408c19185f242a44adc24e1a2458f46c4"}\n',
}


def component(expected=(COMMAND,), case='ci-success-v1'):
    value = object.__new__(WitnessBoundary)
    value.reservation = {'case': case, 'descriptor_sha256':
        '806ab5d6181a744ab60b04a8b0ac849fc567160f19c94cf24d9eb57e6c1ae733'
        if case == 'ci-success-v1' else
        'fcf73546d7934dd186c2644dd368afd30f1d966c156ef8925eb429f5faf33b22',
        'expected': expected}
    value.preserve_reason = None
    value.eligible = True
    value.receipt = {}
    value.base = Path('/unit/witness')
    value.cleanup_end = value.stopped_end = None
    value.deadline = 120
    return value


class SignalPort:
    SIGALRM, ITIMER_REAL = 14, 0
    def __init__(self, timer=(0, 0)):
        self.handler = object()
        self.timer = timer
        self.changes = []
    def getsignal(self, which): return self.handler
    def getitimer(self, which): return self.timer
    def signal(self, which, handler): self.handler = handler
    def setitimer(self, which, seconds, interval=0):
        self.timer = (seconds, interval)
        self.changes.append(self.timer)


class AdvancingSignalPort:
    """Acquired clock/alarm port whose remaining timer decreases with time."""
    SIGALRM, ITIMER_REAL = 14, 0
    def __init__(self, now):
        self.now=now;self.handler=object();self.due=None;self.interval=0;self.armed=[]
    def getsignal(self, which):return self.handler
    def getitimer(self, which):
        return (max(0,self.due-self.now[0]) if self.due is not None else 0,self.interval)
    def signal(self, which, handler):self.handler=handler
    def setitimer(self, which, seconds, interval=0):
        self.due=self.now[0]+seconds if seconds else None;self.interval=interval
        if seconds:self.armed.append((self.now[0],self.due))


class WitnessRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('witness rules attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def verdict(self, value, raw, changes=None):
        record = {'status': 'captured', 'complete': True, 'path': '/unit/acquired.jsonl',
                  'sha256': witness.sha(raw), **(changes or {})}
        def read(path):
            self.assertEqual(path, Path(record['path']))
            return raw
        with patch.object(Path, 'read_bytes', new=read):
            return value.verdict(record)

    def test_full_five_cycle_literal_failure_transcript_has_exact_D2_verdict(self):
        expected = full_failure_commands()
        self.assertEqual(len(expected), 216)
        raw = b''.join(FAILURE_ROWS[command] for command in expected)
        self.assertEqual(len(raw), 69798)
        value = component(expected, 'ci-failure-v1')
        self.assertEqual(self.verdict(value, raw), raw)
        lines = raw.splitlines(keepends=True)
        for injury in ('reordered', 'extra', 'refused', 'foreign'):
            changed = list(lines)
            if injury == 'reordered': changed[0], changed[1] = changed[1], changed[0]
            elif injury == 'extra': changed.append(changed[-1])
            elif injury == 'refused': changed[0] = changed[0].replace(b'"accepted":true', b'"accepted":false')
            else: changed[0] = changed[0].replace(b'ci-failure-v1', b'ci-success-v1')
            with self.subTest(injury=injury), self.assertRaisesRegex(ValueError, '^closed witness transcript differs$'):
                self.verdict(value, b''.join(changed))

    def test_256_real_rows_pass_but_257_and_oversized_rows_refuse(self):
        value = component((COMMAND,) * 256)
        raw = SUCCESS_ROW * 256
        self.assertEqual(self.verdict(value, raw), raw)
        oversized = SUCCESS_ROW[:-1] + b' ' * (1024 - len(SUCCESS_ROW) + 1) + b'\n' + SUCCESS_ROW * 255
        for changed in (raw + SUCCESS_ROW, oversized):
            self.assertLess(len(changed), 131072)
            with self.subTest(length=len(changed)), self.assertRaisesRegex(ValueError, '^finite witness rows required$'):
                self.verdict(value, changed)

    def test_refused_foreign_duplicate_nonfinite_and_wrong_transcript_keep_original(self):
        value = component()
        self.assertEqual(self.verdict(value, SUCCESS_ROW), SUCCESS_ROW)
        cases = {'refused': SUCCESS_ROW.replace(b'"accepted":true', b'"accepted":false'),
            'foreign': SUCCESS_ROW.replace(b'ci-success-v1', b'ci-failure-v1'),
            'duplicate': SUCCESS_ROW.replace(b'{', b'{"accepted":true,', 1),
            'nonfinite': SUCCESS_ROW.replace(b'"accepted":true', b'"accepted":NaN'),
            'sequence': SUCCESS_ROW * 2}
        for injury, raw in cases.items():
            with self.subTest(injury=injury), self.assertRaises(ValueError): self.verdict(value, raw)
        value.reservation['accepted'] = (False,)
        refused = cases['refused']
        self.assertEqual(self.verdict(value, refused), refused)
        with self.assertRaises(ValueError): self.verdict(value, SUCCESS_ROW)

    def test_witness_requires_complete_status_original_digest_framing_and_exact_fields(self):
        value = component()
        self.assertEqual(self.verdict(value, SUCCESS_ROW), SUCCESS_ROW)
        for changes in ({'status': 'error'}, {'complete': False}, {'sha256': '0' * 64}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.verdict(value, SUCCESS_ROW, changes)
        row = admission.load_json(SUCCESS_ROW)
        malformed = [b'', SUCCESS_ROW[:-1], b'[]\n', admission.canonical({**row, 'accepted': 1}) + b'\n',
            admission.canonical({**row, 'extra': True}) + b'\n',
            admission.canonical({key: item for key, item in row.items() if key != 'method'}) + b'\n']
        for raw in malformed:
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError): self.verdict(value, raw)

    def test_phase_end_uses_earliest_original_end_and_copy_cap(self):
        value = component()
        with patch.object(witness, 'time', SimpleNamespace(monotonic=lambda: 100)):
            self.assertEqual(value.phase_end(), 100.25)
            value.deadline = 100.1
            self.assertEqual(value.phase_end(), 100.1)
            value.cleanup_end, value.stopped_end = 100.2, 100.15
            self.assertEqual(value.phase_end(), 100.15)
            value.cleanup_end = 100.1
            self.assertEqual(value.phase_end(), 100.1)
            value.stopped_end = 99
            self.assertEqual(value.phase_end(), 99)
            value.cleanup_end = value.deadline = None
            with self.assertRaisesRegex(ValueError, 'original stopped evidence timer missing'): value.phase_end()

    def test_alarm_policy_preserves_previous_end_and_nested_abort_without_renewal(self):
        value = component()
        signal = SignalPort((.3, .7))
        original = signal.handler
        now = [100]
        with patch.object(witness, 'signal', signal), \
             patch.object(witness, 'time', SimpleNamespace(monotonic=lambda: now[0])):
            with value.bounded(101, abort_delegated=True):
                self.assertAlmostEqual(signal.timer[0], .3)
                self.assertTrue(value._delegated_evidence_abort)
                with value.bounded(102):
                    self.assertTrue(value._delegated_evidence_abort)
                    self.assertLessEqual(signal.timer[0], .3)
                now[0] = 100.1
            self.assertAlmostEqual(signal.timer[0], .2)
            self.assertEqual(signal.timer[1], .7)
            self.assertIs(signal.handler, original)
            self.assertFalse(value._delegated_evidence_abort)
            for delegated, error in ((False, TimeoutError), (True, witness._DelegatedEvidenceDeadline)):
                with self.subTest(delegated=delegated), self.assertRaises(error):
                    with value.bounded(100, abort_delegated=delegated): self.fail('expired scope entered')
            self.assertEqual(value.preserve_reason, 'deadline-exhausted')
            self.assertFalse(value.eligible)

    def test_first_preservation_reason_survives_later_refusals(self):
        value = component()
        value.deny('original-work-failure')
        value.deny('secondary-capture-failure')
        self.assertEqual(value.preserve_reason, 'original-work-failure')
        self.assertFalse(value.eligible)
        self.assertEqual(value.receipt['witness_preservation'],
                         {'reason': 'original-work-failure', 'base': '/unit/witness'})

    def test_target_fsync_bound_excludes_two_genuine_earlier_copy_delays(self):
        value=component();value.witnesses=[];value.evidence=Path('/unit/evidence')
        value.cleanup_end=103;value.stopped_end=102
        descriptor=b'{"case":"ci-success-v1","schema_version":1}\n'
        value.reservation.update(descriptor=Path('/unit/descriptor.json'),
            descriptor_sha256=witness.sha(descriptor),descriptor_stat=(len(descriptor),1),
            descriptor_coordinate='acquired descriptor',log=Path('/unit/gh.jsonl'),coordinate='acquired log')
        now=[100.0];signal=AdvancingSignalPort(now);original_handler=signal.handler
        def read(path,limit,coordinate):
            raw=descriptor if path==value.reservation['descriptor'] else SUCCESS_ROW
            return raw,None,SimpleNamespace(st_size=len(raw),st_mtime_ns=1)
        copies=[]
        def immutable(name,raw):
            entered=now[0];due=signal.due;retained=value.stopped_end
            if name in ('fixture-gh-stopped-01.jsonl','fixture-gh-stopped-02.jsonl'):
                now[0]+=.22  # Logical earlier copy delay, independent of host fsync speed.
            if name=='fixture-gh-stopped-03.jsonl':
                # Model the blocked fsync boundary by delivering the currently
                # armed alarm at its exact end. The real bounded handler runs.
                now[0]=due
                signal.handler(signal.SIGALRM,None)
                self.fail('expired target copy returned')
            now[0]+=.001
            self.assertLess(now[0],due)
            copies.append((name,entered,now[0],due,retained,value.stopped_end))
            return str(value.evidence/name)
        with patch.object(witness,'time',SimpleNamespace(monotonic=lambda:now[0])), \
             patch.object(witness,'signal',signal),patch.object(value,'read',side_effect=read), \
             patch.object(value,'immutable',side_effect=immutable):
            first=value.snapshot_witness('stopped');second=value.snapshot_witness('stopped')
            before_target=now[0];original_end=value.stopped_end
            value.stopped_end=min(original_end,before_target+.08)
            target=value.snapshot_witness('stopped')
        self.assertEqual([r['status'] for r in (first,second,target)],['captured','captured','error'])
        self.assertEqual(target['error_type'],'TimeoutError')
        self.assertEqual([row[0] for row in copies],['fixture-gh-stopped-01.jsonl','fixture-gh-stopped-01.json',
                                                   'fixture-gh-stopped-02.jsonl','fixture-gh-stopped-02.json'])
        for name,entered,finished,due,before_end,after_end in copies:
            self.assertLessEqual(finished,due);self.assertLessEqual(due,before_end)
            self.assertEqual(before_end,after_end)
            if name.endswith('.jsonl'):
                self.assertAlmostEqual(due-entered,.25);self.assertGreaterEqual(finished-entered,.22)
        self.assertAlmostEqual(now[0]-before_target,.08)
        self.assertGreater(now[0]-100,.5)
        self.assertLessEqual(value.stopped_end,original_end)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL),(0,0))
        self.assertIs(signal.handler,original_handler)
        self.assertEqual(value.preserve_reason,'deadline-exhausted');self.assertFalse(value.eligible)
