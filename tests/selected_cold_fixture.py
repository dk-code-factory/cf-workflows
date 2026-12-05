"""Owned cold-test process capture/deadline/disposal, shared by A and PRE-P1 only."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import time
from scripts import run_test_pieces as runner

def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(root):
    result = {}
    for path in sorted(root.rglob('*')):
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            result[path.relative_to(root).as_posix()] = [mode & 0o777, digest(path.read_bytes())]
        elif stat.S_ISDIR(mode):
            result[path.relative_to(root).as_posix()] = [mode & 0o777, None]
        else:
            raise AssertionError('nonregular cold fixture path: ' + str(path))
    return result


def finish_fixture(base, destination, receipt, *, disposable):
    """Release only this successful fixture after exact durable receipt readback."""
    receipt['base'] = str(base)
    receipt['base_disposal'] = 'eligible' if disposable else 'preserved'
    if destination is not None:
        raw = (json.dumps(receipt, indent=2) + '\n').encode()
        with destination.open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        if destination.read_bytes() != raw:
            raise ValueError('cold receipt readback differs')
        if disposable:
            shutil.rmtree(base)


@contextmanager
def cold_fixture(test, *, prefix, receipt, directory=None):
    started = time.monotonic()
    work_end, cleanup_end = started + 45, started + 60
    prior_handler = signal.getsignal(signal.SIGALRM)
    prior_delay, prior_interval = signal.getitimer(signal.ITIMER_REAL)
    prior_end = started + prior_delay if prior_delay else None
    def expired(_signum, _frame):
        raise TimeoutError('selected cold controls original case deadline expired')
    # Default A allocation is unchanged. New cases explicitly retain their owned
    # allocation beside the approved external receipt, outside worker cleanup.
    if directory is None:
        base = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    else:
        signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL,
            max(.001, min(work_end, prior_end or work_end) - time.monotonic()))
        try:
            directory = Path(directory)
            if (not directory.is_absolute() or directory != directory.resolve(strict=True) or
                    any(path.is_symlink() for path in (directory, *directory.parents))):
                raise ValueError('cold evidence parent must be canonical and unlinked')
            info = directory.lstat()
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or
                    stat.S_IMODE(info.st_mode) != 0o700):
                raise ValueError('cold evidence parent must be an owned private directory')
            source = Path(__file__).resolve().parents[1]
            worker = Path(os.environ.get('TMPDIR', tempfile.gettempdir())).resolve()
            if any(directory.is_relative_to(path) or path.is_relative_to(directory)
                   for path in (source, worker)):
                raise ValueError('cold evidence parent overlaps source or worker cleanup')
            if time.monotonic() >= min(work_end, prior_end or work_end):
                raise TimeoutError('cold evidence allocation exhausted original work deadline')
            base = Path(tempfile.mkdtemp(prefix=prefix, dir=directory)).resolve()
            after = directory.lstat()
            if (after.st_dev, after.st_ino, after.st_uid, stat.S_IMODE(after.st_mode)) != (
                    info.st_dev, info.st_ino, info.st_uid, 0o700):
                raise ValueError('cold evidence parent changed during allocation')
        except BaseException:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, prior_handler)
            if prior_end is not None:
                signal.setitimer(signal.ITIMER_REAL, max(.001, prior_end - time.monotonic()), prior_interval)
            raise
    process = None
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, max(.001, min(work_end, prior_end or work_end) - time.monotonic()))
    destination = None
    primary = None
    cleanup_deadline = None
    def begin_cleanup():
        nonlocal cleanup_deadline
        if cleanup_deadline is None:
            cleanup_deadline = min(cleanup_end, time.monotonic() + 15, prior_end or cleanup_end)
        signal.setitimer(signal.ITIMER_REAL, max(.001, cleanup_deadline - time.monotonic()))
    def command(argv, cwd, limit):
        nonlocal process
        remaining = min(work_end, prior_end or work_end) - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('cold command has no original work budget')
        end = time.monotonic() + min(limit, remaining)
        at = time.monotonic()
        number = len(receipt['commands'])
        record = {'argv': argv, 'cwd': str(cwd), 'returncode': None,
            'stdout_path': f'command-{number}.stdout', 'stderr_path': f'command-{number}.stderr',
            'capture_complete': False, 'stopped': False}
        receipt['commands'].append(record)  # Reserve identity before launch.
        failure = None
        stdout = stderr = ''
        with (base / record['stdout_path']).open('x+b') as output, \
                (base / record['stderr_path']).open('x+b') as errors:
            try:
                process = subprocess.Popen(argv, cwd=cwd, env=owned['environment'], stdin=subprocess.DEVNULL,
                    stdout=output, stderr=errors, start_new_session=True)
                while not runner._leader_exited(process):
                    if time.monotonic() >= end:
                        raise TimeoutError('bounded cold command expired')
                    time.sleep(.01)
            except BaseException as error:
                failure = error
                record['failure'] = type(error).__name__ + ': ' + str(error)
                begin_cleanup()
                raise
            finally:
                cleanup_error = None
                try:
                    if process is not None:
                        runner._stop(process)
                        record.update(returncode=process.returncode, stopped=process.returncode is not None)
                except BaseException as error:
                    record['stop_failure'] = type(error).__name__ + ': ' + str(error)
                    cleanup_error = error
                    # A work alarm may have interrupted stop itself;
                    # raw capture still uses the original cleanup end.
                    begin_cleanup()
                finally:
                    # Persistent owned files survive every failed stop/read/write.
                    # Capture while handles still exist, including on alarm unwind.
                    try:
                        for stream in (output, errors):
                            stream.flush()
                            os.fsync(stream.fileno())
                        raw = [os.pread(stream.fileno(), (16 << 20) + 1, 0) for stream in (output, errors)]
                        stdout, stderr = [value.decode('utf-8', errors='replace') for value in raw]
                        record.update(stdout=stdout, stderr=stderr,
                            stdout_sha256=digest(raw[0]), stderr_sha256=digest(raw[1]))
                        if any(len(value) > 16 << 20 for value in raw):
                            raise ValueError('cold command raw capture exceeds bound')
                        record['capture_complete'] = True
                    except BaseException as error:
                        record['capture_failure'] = type(error).__name__ + ': ' + str(error)
                        cleanup_error = cleanup_error or error
                    record['seconds'] = time.monotonic() - at
                if cleanup_error is not None and failure is None:
                    raise cleanup_error
        test.assertEqual(process.returncode, 0, stdout + stderr)
        process = None
        return stdout

    owned = {'base': base, 'receipt': receipt, 'command': command, 'destination': None,
             'work_end': work_end, 'prior_end': prior_end}
    try:
        yield owned
    except BaseException as error:
        primary = error
        receipt.update(success=False, failure=type(error).__name__ + ': ' + str(error))
        raise
    finally:
        # Existing runner ports retain each CLI leader until owned-group
        # stop; no controller, provider or unowned process is discovered.
        try:
            begin_cleanup()
            if process is not None and process.returncode is None:
                runner._stop(process)
            receipt['seconds'] = time.monotonic() - started
            disposable = primary is None and receipt.get('success') is True and all(
                item['capture_complete'] and item['stopped'] for item in receipt['commands'])
            finish_fixture(base, owned['destination'], receipt, disposable=disposable)
        except BaseException:
            if primary is None:
                raise
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, prior_handler)
            if prior_end is not None:
                signal.setitimer(signal.ITIMER_REAL, max(.001, prior_end - time.monotonic()), prior_interval)
