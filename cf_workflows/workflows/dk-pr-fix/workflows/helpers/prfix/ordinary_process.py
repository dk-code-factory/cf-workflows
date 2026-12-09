"""Finite capsule-only process boundary, not admission or effect evidence."""
import hashlib
import math
import os
from pathlib import Path
import platform
import stat
import time

from . import capture, core, runtime_controls as rc

_GUARDIAN = Path('/engine-guardian/guardian')
_PHASES = {'bindings', 'execute', 'validate_checkpoint', 'reconcile'}


def _selected(operation, envelope):
    if operation=='check_prepare':
        return (Path(__file__).with_name('selected_current_input_capsule.json').is_file() and
            type(envelope)is dict and envelope.get('phase')in _PHASES)
    if type(envelope) is not dict or envelope.get('phase') not in _PHASES:
        return False
    if operation == 'invoke':
        value = envelope.get('input')
        return type(value) is dict and value.get('operation') in ('prepare', 'claim')
    return operation == 'native_accept'


def _guardian():
    """Match the engine-owned fixed mount to this captured resource pin."""
    if platform.system() != 'Linux':
        raise ValueError('ordinary process boundary requires the mounted Linux guardian')
    arch = {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(platform.machine())
    pin = core.bounded_json(Path(__file__).with_name('ordinary_guardian.json').read_bytes())
    if (type(pin) is not dict or set(pin) != {'version', 'kind', 'protocol', 'guardians'} or
            type(pin['version']) is not int or pin['version'] != 1 or
            pin['kind'] != 'cf-ordinary-guardian-pin-v1' or
            pin['protocol'] != '__agent_workflow_guardian_v1' or
            set(pin['guardians']) != {'amd64', 'arm64'} or arch not in pin['guardians']):
        raise ValueError('original guardian resource differs')
    for record in pin['guardians'].values():
        if (type(record) is not dict or set(record) != {'sha256', 'size'} or
                type(record['size']) is not int or not 0 < record['size'] <= 16 << 20):
            raise ValueError('original guardian resource differs')
        rc._sha(record['sha256'])
    row = pin['guardians'][arch]
    descriptor = os.open(_GUARDIAN, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(descriptor, 'rb') as stream:
        metadata = os.fstat(stream.fileno())
        if (not stat.S_ISREG(metadata.st_mode) or not metadata.st_mode & 0o111 or
                metadata.st_mode & 0o222 or metadata.st_size != row['size'] or
                hashlib.file_digest(stream, 'sha256').hexdigest() != row['sha256']):
            raise ValueError('mounted original guardian differs')
    return _GUARDIAN


def invoke(operation, envelope, root=None, provider=None):
    """Parent-only route: one end, no Ledger or captured effect inference."""
    if not _selected(operation, envelope):
        raise ValueError('unsupported ordinary worker operation')
    root = Path(root or Path.cwd()).resolve(strict=True)
    # Production action.py constructs this exact original transport. Arbitrary
    # Python provider objects cannot cross or bypass the process boundary.
    if provider is not None and (type(provider) is not capture.GitHub or
            Path(provider.root).resolve(strict=True) != root or provider.host != 'github.com'):
        raise ValueError('ordinary process boundary requires the original GitHub transport')
    raw = core.canonical(envelope)
    if len(raw) > core.MAX_JSON:
        raise ValueError('helper request exceeds 1 MiB')
    end = rc.caller_deadline(envelope)
    if capture._READ_END.get() is not None:
        end = min(end, capture._READ_END.get())
    with capture._read_deadline(end):
        raw_result = capture._run_original_helper(root, operation, raw, end)
        value = core.bounded_json(raw_result)
        if (type(value) is not dict or value.get('protocol') != 'action-v1' or
                value.get('phase') != envelope['phase'] or time.monotonic() >= end):
            raise ValueError('original helper response differs or expired')
        return value


def worker_end(operation, envelope, raw_end):
    if (not _selected(operation, envelope) or not isinstance(raw_end, str) or
            not raw_end.isascii() or not raw_end.isdecimal() or
            raw_end.startswith('0') or len(raw_end) > 19):
        raise ValueError('invalid fixed ordinary worker request')
    end_ns = int(raw_end)
    caller = rc._caller_deadline_end(envelope, required=True)
    if not 0 < end_ns <= caller:
        raise ValueError('ordinary worker end exceeds original caller')
    end = math.nextafter(end_ns / 1_000_000_000, -math.inf)
    if time.monotonic() >= end:
        raise TimeoutError('ordinary worker expired before original handler')
    return end
