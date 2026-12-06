"""Actual Git descendants under the fixed reader owner; no engine/provider calls."""
import ctypes
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from cf_workflows import installed_drafting


class ReaderGitDeadline(unittest.TestCase):
    def test_real_git_and_its_descendant_stop_within_the_original_caller_end(self):
        # Adopt only this isolated test's children so every stopped descendant
        # can be reaped instead of depending on the host's PID 1.
        libc = ctypes.CDLL(None, use_errno=True)
        previous = ctypes.c_int()
        self.assertEqual(libc.prctl(37, ctypes.byref(previous), 0, 0, 0), 0)
        self.assertEqual(libc.prctl(36, 1, 0, 0, 0), 0)
        self.addCleanup(lambda: self.assertEqual(libc.prctl(36, previous.value, 0, 0, 0), 0))
        with tempfile.TemporaryDirectory(prefix='draft-reader-git-') as directory:
            marker = Path(directory) / 'owned-processes.json'
            descendant = ('import json,os,sys,time; from pathlib import Path; '
                'Path(sys.argv[1]+".new").write_text(json.dumps({'
                '"leaf":os.getpid(),"group":os.getpgrp()})); '
                'os.replace(sys.argv[1]+".new",sys.argv[1]); time.sleep(30)')
            reader = '''import json,os,shlex,subprocess,sys,time
leaf, marker = sys.argv[1:]
command = shlex.join([sys.executable, '-B', '-c', leaf, marker])
git = subprocess.Popen(['git', '-c', 'alias.cfwait=!' + command, 'cfwait'])
while not os.path.exists(marker):
    if git.poll() is not None:
        raise RuntimeError('Git descendant did not start')
    time.sleep(.001)
with open(marker) as stream:
    value = json.load(stream)
value.update(reader=os.getpid(), git=git.pid)
with open(marker, 'w') as stream:
    json.dump(value, stream)
git.wait()
'''
            children = []
            launch = subprocess.Popen
            def observed(*args, **kwargs):
                child = launch(*args, **kwargs)
                children.append(child)
                return child
            end = time.clock_gettime_ns(time.CLOCK_MONOTONIC) + 2_000_000_000
            try:
                with patch.object(subprocess, 'Popen', observed), self.assertRaises(TimeoutError):
                    installed_drafting._reader_process(
                        [sys.executable, '-B', '-c', reader, descendant, str(marker)], b'{}',
                        workspace=directory, environment={'PATH': os.defpath,
                            'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}, end_ns=end)
                self.assertLessEqual(time.clock_gettime_ns(time.CLOCK_MONOTONIC), end)
                value = json.loads(marker.read_bytes())
                self.assertEqual(value['reader'], children[0].pid)
                self.assertEqual(value['group'], children[0].pid)
                self.assertNotEqual(value['git'], value['leaf'])
                self.assertIsNotNone(children[0].returncode)
                reaped = set()
                while True:
                    try:
                        pid, _ = os.waitpid(-1, os.WNOHANG)
                    except ChildProcessError:
                        break
                    if pid:
                        reaped.add(pid)
                    else:
                        left = (end - time.clock_gettime_ns(time.CLOCK_MONOTONIC)) / 1_000_000_000
                        self.assertGreater(left, 0, 'Git descendant outlived the original caller end')
                        time.sleep(min(.001, left))
                # Git or its alias shell can reap the leaf before the reader
                # stops. Only surviving orphans are adopted by this process;
                # either parent may have reaped an already stopped process.
                for pid in (value['git'], value['leaf']):
                    self.assertFalse(Path('/proc', str(pid)).exists(),
                                     'owned Git descendant is still present')
                self.assertLessEqual(time.clock_gettime_ns(time.CLOCK_MONOTONIC), end)
            finally:
                # _reader_process owns and reserves the leader until it signals
                # the group. Any failed observation still reaps adopted children.
                for child in children:
                    if child.returncode is None:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait(timeout=1)
                while True:
                    try:
                        pid, _ = os.waitpid(-1, os.WNOHANG)
                    except ChildProcessError:
                        break
                    if pid == 0:
                        self.fail('reader left an executing adopted descendant')
