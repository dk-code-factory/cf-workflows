"""CURRENT CI source prerequisites; no artifact or runtime admission."""
from fractions import Fraction
import hashlib
from pathlib import Path
import stat
import sys
import time

from cf_workflows import admission
from tests import current_ci_image_component as original
from tests import public_entry_ci_fixture as fixture
from tests import public_read_current
from tests.current_ci_image_component import clock_pair

ROOT=Path(__file__).resolve().parents[1]
MANIFEST=ROOT/'tests/fixtures/public_ci_current/manifest.json'
MANIFEST_SHA256 = '1816227646e18505d00fb7780da5be9262d3c1c5c7393d7c5e787fbed33e9e01'
BOUNDS={'work_seconds':45,'foreground_seconds':30,'cleanup_seconds':15,'piece_seconds':60}
CASES=(('success','codex'),('failure','codex'),('configured-exception','codex'),('success','claude'))


def source_binding(root=ROOT):
    public_read_current.source_binding()
    raw=MANIFEST.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=MANIFEST_SHA256:
        raise ValueError('CURRENT CI source manifest differs')
    value=admission.load_json(raw)
    if (set(value)!={'version','kind','base','bounds','cases','selected_runtime','source_files',
                     'work_carrier_tokens_sha256','actual_artifacts','runtime_approved'}
            or type(value['version'])is not int or value['version']!=1
            or value['kind']!='public-ci-current-source-only-v1'
            or value['base']!='ce53fa238faeb39bf82e6abb25228e9710dd6f80'
            or value['bounds']!=BOUNDS or value['cases']!=[list(v)for v in CASES]
            or value['selected_runtime']!=public_read_current.RUNTIME
            or value['actual_artifacts']is not None or value['runtime_approved']is not False):
        raise ValueError('CURRENT CI source preparation scope differs')
    root=Path(root)
    for name,expected in value['source_files'].items():
        path=root/name;info=path.lstat()
        if not stat.S_ISREG(info.st_mode)or info.st_nlink!=1 or path.resolve(strict=True)!=path:
            raise ValueError('CURRENT CI source is not one canonical regular file: '+name)
        raw=path.read_bytes()
        if len(raw)!=expected['size']or hashlib.sha256(raw).hexdigest()!=expected['sha256']:
            raise ValueError('CURRENT CI consumed source differs: '+name)
    fixture.check_contract()
    return value


def require_runtime():
    raise ValueError('CURRENT CI runtime HOLD: matching artifacts are NULL')


class CurrentCISource(original.CurrentCIRuntimeBoundary):
    # Exact original material assertions with only the current runtime literal.
    require_materials=public_read_current.CurrentReadSource.require_materials

    def __init__(self,case,name='success',host='codex'):
        if(name,host)not in CASES:
            raise ValueError('only the four original CI scenarios are admitted')
        require_runtime()
        super().__init__(case,name,host)

    def prepare(self):
        require_runtime()
        return super().prepare()

    def prepare_provider(self):
        bridge=super().prepare_provider()
        bridge.write_bytes(public_read_current.current_protocol(bridge.read_bytes()))
        return bridge

    def _dispatch_argv(self, args, started, timeout):
        if args[:2] != ('plugin', 'dispatch'):
            return args
        if (sys.platform != 'linux' or time.get_clock_info('monotonic').implementation !=
                'clock_gettime(CLOCK_MONOTONIC)'):
            raise ValueError('caller end requires the original Linux CLOCK_MONOTONIC owner')
        # This component already owns one 45s work end. Each foreground CLI
        # still has its separate <=30s cap in command(); neither end is renewed.
        end_ns = int(Fraction.from_float(self.deadline) * 1_000_000_000)
        if end_ns <= time.clock_gettime_ns(time.CLOCK_MONOTONIC):
            raise TimeoutError('original caller end elapsed before dispatch')
        self.receipt.setdefault('caller_deadline_cli_ingresses', []).append({
            **clock_pair(), 'end_ns': end_ns, 'started_monotonic': started,
            'timeout_seconds': timeout, 'component_end_monotonic': self.deadline,
            'foreground_end_ns': int(Fraction.from_float(min(self.deadline, started + timeout)) * 1_000_000_000),
            'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
        return (*args[:2], '--caller-end-monotonic-ns', str(end_ns), *args[2:])
