"""Portable CURRENT Read source preparation; artifacts and runtime remain held."""
import hashlib
from pathlib import Path
import stat

from cf_workflows import admission, installed_plans, installed_workflow_state
from tests import public_read_codex_settled as original
from tests import public_entry_read_fixture
from tests.installed_feedback_component import digest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'tests/fixtures/public_read_current/manifest.json'
MANIFEST_SHA256 = 'e4dabc359dafa4ee768bb7a7e94554d5ce4068422fcabaf21e2ebe2c439ff06a'
RUNTIME = 'codex-app-server@0.173.0'
BOUNDS = {'work_seconds': 45, 'foreground_seconds': 30, 'cleanup_seconds': 15, 'piece_seconds': 60}


def source_binding(root=ROOT):
    original.source_binding()
    raw = MANIFEST.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError('CURRENT Read source manifest differs')
    value = admission.load_json(raw)
    if (set(value) != {'version', 'kind', 'base', 'bounds', 'operations', 'native_tasks',
                       'selected_runtime', 'source_files', 'actual_artifacts', 'runtime_approved'}
            or type(value['version']) is not int or value['version'] != 1
            or value['kind'] != 'public-read-current-source-only-v1'
            or value['base'] != 'a122275015d033be8a1f2985c7dd8723424c814b'
            or value['bounds'] != BOUNDS or value['operations'] != public_entry_read_fixture.OPERATIONS
            or value['native_tasks'] != 1 or value['selected_runtime'] != RUNTIME
            or value['actual_artifacts'] is not None or value['runtime_approved'] is not False
            or installed_plans.CODEX_RUNTIME != RUNTIME):
        raise ValueError('CURRENT Read source preparation scope differs')
    root = Path(root)
    for name, expected in value['source_files'].items():
        path = root / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve(strict=True) != path:
            raise ValueError('CURRENT Read source is not one canonical regular file: ' + name)
        raw = path.read_bytes()
        if len(raw) != expected['size'] or hashlib.sha256(raw).hexdigest() != expected['sha256']:
            raise ValueError('CURRENT Read consumed source differs: ' + name)
    return value


def require_runtime():
    # No caller environment, saved historical tuple, or mutable manifest grants
    # execution. A later reviewed component must bind genuine current artifacts.
    raise ValueError('CURRENT Read runtime HOLD: matching artifacts are NULL')


def current_protocol(raw):
    """Change exactly the staged SCRIPTED protocol version, never old inputs."""
    expected = (ROOT / 'tests/fixtures/f03f_feedback_read/hold_codex.py').read_bytes()
    if raw != expected or raw.count(b"VERSION = '0.172.0'") != 1:
        raise ValueError('original Read MODEL protocol differs')
    return raw.replace(b"VERSION = '0.172.0'", b"VERSION = '0.173.0'")


class CurrentReadSource(original.CurrentReadCodexTerminal):
    def __init__(self, case):
        require_runtime()
        super().__init__(case)

    def prepare(self):
        require_runtime()
        return super().prepare()

    def prepare_provider(self):
        bridge = super().prepare_provider()
        protocol = bridge.parent / 'hold_protocol.py'
        protocol.write_bytes(current_protocol(protocol.read_bytes()))
        return bridge

    def require_materials(self):
        capture = self.receipt['material_captures'][-1]
        for name in ('outer-request.json', 'reservation.json', 'private-request.json', 'package-receipt.json',
                     *[n for n in capture['records'] if n.startswith('artifact') or n == 'references']):
            self.case.assertEqual(capture['records'].get(name, {}).get('status'), 'captured', (name, capture))
        values = {name: admission.load_json((Path(capture['directory']) / name).read_bytes())
                  for name in ('outer-request.json', 'reservation.json', 'private-request.json', 'package-receipt.json')}
        outer, saved = values['outer-request.json'], values['reservation.json']
        installed_workflow_state.validate(saved, self.retained, outer['scope'])
        self.case.assertIs(saved['attempted'], True)
        self.case.assertIs(saved['configured']['bound'], True)
        self.case.assertEqual(saved['configured']['selected_role'], 'native')
        self.case.assertEqual(saved['configured']['selected_runtime'], 'codex-app-server@0.173.0')
        self.case.assertEqual(saved['workflow']['expected_identity'], saved['configured']['identity'])
        self.case.assertEqual(saved['binding']['request_inputs_digest'], admission.digest(self.public_fixture().public_request()['inputs']))
        self.case.assertEqual(outer['scope']['workspace'], str(self.workspace))
        self.case.assertEqual(outer['scope']['original_root'], str(self.installed))
        self.case.assertEqual(outer['scope']['request_id'], self.request_id)
        self.case.assertEqual(values['package-receipt.json']['identity'], saved['binding']['identity'])
        self.case.assertEqual(digest(self.public_fixture().canonical(values['private-request.json'])),
                              Path(saved['workflow']['intent']['inputs']['request']).stem)
        return saved
