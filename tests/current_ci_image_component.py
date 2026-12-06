"""Current-source image facade for the four unchanged public CI scenarios."""
import copy
from contextlib import closing
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import time

from scripts import current_ci_image as image
from tests import public_entry_ci_fixture as fixture
from cf_workflows import dk_pr_fix, runtime_package
from scripts import container_component_artifacts as engine_artifacts
from tests.public_entry_ci_component import CIRuntimeBoundary
from tests.installed_feedback_component import FeedbackBoundary
from tests.ci_grant_image_prerequisite import COMMITS
from tests.ci_grant_witness import OwnedDirectory, identity

MANIFEST = Path(__file__).parent / 'fixtures/current_ci_image/manifest.json'
ENGINE_MANIFEST = MANIFEST.with_name('engine-component.json')
ENGINE_MANIFEST_SHA256 = '3ece701685729e9b638b256af5217110f097133dc2a73960a6b57b22e6c1085c'
MANIFEST_SHA256 = 'dad83737a1650f04ebc7e404bdde7ac12cf77aff8cd931f90b18cae3c35e71a3'
DEADLINE_MANIFEST = MANIFEST.with_name('caller-deadline.json')
DEADLINE_MANIFEST_SHA256 = 'e014b9a40849a53285014056beb329ccf4c50664c12c59138f7617c44c3d76a4'
INGRESS = MANIFEST.with_name('caller_deadline_ingress.py')


def deadline_binding():
    raw = DEADLINE_MANIFEST.read_bytes()
    image.require(image.sha(raw) == DEADLINE_MANIFEST_SHA256, 'closed current CI deadline input differs')
    value = json.loads(raw)
    image.require(type(value) is dict and set(value) == {'version', 'kind', 'bounds', 'helper_marker',
        'original_helper_sha256', 'derived_helper_sha256', 'requests', 'source_files'}
        and type(value['version']) is int and value['version'] == 1
        and value['kind'] == 'current-ci-original-caller-deadline-v1'
        and value['bounds'] == {'work_seconds': 45, 'dispatch_seconds': 30, 'cleanup_seconds': 15}
        and value['helper_marker'] == 'original-context-v1', 'original current CI bounds required')
    root = Path(__file__).parents[1]
    image.require(all(image.sha((root / path).read_bytes()) == sha
                      for path, sha in value['source_files'].items()), 'current CI deadline source differs')
    return value


def derived_helper(raw):
    text = raw.decode()
    image.require(text.count('      protocol: action-v1\n') == 1
        and text.count('      - /actions/helpers/action.py\n') == 1
        and 'caller-deadline:' not in text, 'original helper declaration differs')
    return text.replace('      protocol: action-v1\n',
        '      protocol: action-v1\n      caller-deadline: original-context-v1\n').replace(
        '      - /actions/helpers/action.py\n', '      - /actions/helpers/current_ci_ingress.py\n').encode()


def clock_pair():
    before = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    wall = time.time_ns()
    after = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    return {'monotonic_before_ns': before, 'wall_ns': wall, 'monotonic_after_ns': after}


def current_request(name):
    request = fixture.Case(name).public_request()
    request['inputs']['deployment']['execution']['image'] = binding()['reference']
    image.require(image.sha(image.canonical(request)) == deadline_binding()['requests'][name],
                  'fixed original CI request differs')
    return request


def verify_deadline_records(cli, snapshots, requests):
    image.require(bool(cli) and bool(snapshots) and bool(requests), 'actual deadline evidence required')
    original = cli[0]
    end = original['end_ns']
    image.require(type(end) is int and end > 0, 'original raw CLI end required')
    for ingress in cli:
        image.require(ingress['monotonic_before_ns'] <= ingress['monotonic_after_ns']
            and type(ingress['end_ns']) is int
            and ingress['end_ns'] <= Fraction.from_float(ingress['component_end_monotonic']) * 1_000_000_000
            and ingress['end_ns'] <= Fraction.from_float(ingress['started_monotonic'] +
                ingress['timeout_seconds']) * 1_000_000_000
            and 0 < ingress['timeout_seconds'] <= 30, 'CLI end exceeds original allocation')
    captured = snapshots[0]
    image.require(type(captured) is dict and set(captured) == {'version', 'clock', 'end_ns', 'boot_id'}
        and type(captured['version']) is int and captured['version'] == 1
        and captured['clock'] == 'linux-clock-monotonic-v1'
        and type(captured['end_ns']) is int and 0 < captured['end_ns'] <= end
        and captured['boot_id'] == original['boot_id']
        and all(value == captured for value in snapshots), 'admitted original end changed')
    for request, observation in requests:
        control = request.get('caller_deadline')
        image.require(type(control) is dict and set(control) == {'version', 'clock', 'end_ns', 'scope'}
            and type(control['version']) is int and control['version'] == 1
            and control['clock'] == 'linux-clock-monotonic-v1'
            and type(control['end_ns']) is int and 0 < control['end_ns'] <= captured['end_ns'],
            'actual helper raw end exceeds original admitted end')
        context = {key: value for key, value in request['context'].items()
                   if key not in ('execution_fingerprint', 'credential_refs')}
        image.require(control['scope'] == {'phase': request['phase'], 'context': context,
            'runtime_owner': request['runtime_owner']}, 'helper end has a foreign action scope')
        image.require(observation['monotonic_before_ns'] <= observation['monotonic_after_ns']
            and observation['caller_deadline'] == control, 'paired actual helper ingress differs')
    return {'cli_end_ns': end, 'admitted_end_ns': captured['end_ns'], 'helpers': len(requests),
        'max_helper_end_ns': max(request['caller_deadline']['end_ns'] for request, _ in requests),
        'provider_calls': 0, 'measured_provider_cost_usd': 0}


class RetainedCurrentCIDirectory(OwnedDirectory):
    def __init__(self, prefix):
        root = Path(os.environ['CF_F03F_RECEIPTS'])
        info = root.lstat()
        image.require(root == root.resolve(strict=True) and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
            'private explicit current CI evidence root required')
        self.name = tempfile.mkdtemp(prefix=prefix, dir=root)
        self.reserved = identity(os.stat(self.name, follow_symlinks=False))
        self.allowed = False


def binding():
    raw = MANIFEST.read_bytes()
    image.require(hashlib.sha256(raw).hexdigest() == MANIFEST_SHA256,
                  'frozen current image consumer binding differs')
    value = json.loads(raw)
    image.require(set(value) == {'schema_version', 'kind', 'receipt_sha256', 'image_id', 'reference',
        'source_files', 'recipe_sha256', 'producer_sha256', 'application_runtime_qualified'}
        and type(value['schema_version']) is int and value['schema_version'] == 1
        and value['kind'] == 'current-ci-image-consumer-binding-v1'
        and value['application_runtime_qualified'] is False, 'closed current consumer binding required')
    image.require(value['source_files'] == image.source_files()
        and value['recipe_sha256'] == image.sha(image.recipe().encode())
        and value['producer_sha256'] == image.sha(Path(image.__file__).read_bytes()),
        'current consumer source binding differs')
    return value


def engine_binding():
    raw = ENGINE_MANIFEST.read_bytes()
    image.require(image.sha(raw) == ENGINE_MANIFEST_SHA256, 'frozen current engine component differs')
    value = json.loads(raw)
    image.require(set(value) == {'schema_version', 'kind', 'engine_identity', 'bundle',
        'prerequisites', 'application_runtime_qualified', 'released'}
        and type(value['schema_version']) is int and value['schema_version'] == 1
        and value['kind'] == 'current-ci-engine-component-binding-v1'
        and value['application_runtime_qualified'] is False and value['released'] is False,
        'closed local current engine component binding required')
    return value


def current_engine():
    frozen = engine_binding()
    original = engine_artifacts._load(Path(os.environ['CF_F03F_BUNDLE']).resolve(strict=True))
    image.require(original == frozen['bundle'], 'current engine bundle differs from fixed component')
    cli = Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True)
    image.require(cli.name == 'agent-workflow' and engine_artifacts._load(
        cli.parent, original['build'], check_key=False) == original,
        'current engine CLI or guardians differ from fixed component')
    return frozen


def stage_current_project(destination):
    # Only this newly owned fixture staging changes engine version. Developer
    # bytes and the suite's shipped pin remain the historical source evidence.
    project = fixture.stage(destination)
    descriptor = project / 'plugin.yaml'
    text = descriptor.read_text()
    marker = 'engine-version: 0.2.15\n'
    image.require(text.count(marker) == 1, 'original staged engine version differs')
    text = text.replace(marker, 'engine-version: ' + engine_binding()['engine_identity']['version'] + '\n')
    descriptor.write_text(text)
    source = project / runtime_package.MODULES / 'source-installation.json'
    record = json.loads(source.read_bytes())
    record['descriptor'] = text
    control = deadline_binding()
    helper = project / 'workflows/helper.yml'
    image.require(image.sha(helper.read_bytes()) == control['original_helper_sha256'],
                  'original staged helper differs')
    helper.write_bytes(derived_helper(helper.read_bytes()))
    image.require(image.sha(helper.read_bytes()) == control['derived_helper_sha256'],
                  'captured helper deadline derivation differs')
    (project / 'workflows/helpers/current_ci_ingress.py').write_bytes(INGRESS.read_bytes())
    # The captured host verifies this original-source record before admission.
    # Both component-only source changes belong to that same derived package.
    record['files']['workflows/helper.yml'] = image.sha(helper.read_bytes())
    record['files']['workflows/helpers/current_ci_ingress.py'] = image.sha(INGRESS.read_bytes())
    source.write_text(json.dumps(record, sort_keys=True, indent=2) + '\n')
    dk_pr_fix.write_closure(project)
    return project


def current_receipt():
    frozen = binding()
    value = image.read_receipt(Path(os.environ['CF_CURRENT_CI_IMAGE_RECEIPT']), frozen['receipt_sha256'])
    image.require(all(value[key] == frozen[key] for key in
        ('image_id', 'reference', 'source_files', 'recipe_sha256', 'producer_sha256')),
        'current image differs from frozen consumer')
    return value


class CurrentCIRuntimeBoundary(CIRuntimeBoundary):
    propagate_caller_deadline = True

    def _temporary_directory(self, prefix):
        return RetainedCurrentCIDirectory(prefix)

    def _dispatch_argv(self, args, started, timeout):
        bounded = super()._dispatch_argv(args, started, timeout)
        if args[:2] == ('plugin', 'dispatch'):
            self.receipt.setdefault('caller_deadline_cli_ingresses', []).append({
                **clock_pair(), 'end_ns': int(bounded[3]), 'started_monotonic': started,
                'timeout_seconds': timeout, 'component_end_monotonic': self.deadline,
                'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
        return bounded

    def __init__(self, case, name='success', host='codex'):
        super().__init__(case, name, host)
        self.current_image = current_receipt()
        self.current_engine = current_engine()
        selected = self.current_image
        class CurrentCase(fixture.Case):
            IMAGE_ID, IMAGE = selected['image_id'], selected['reference']
            stage = staticmethod(stage_current_project)
            @staticmethod
            def deployment():
                value = fixture.deployment()
                value['execution']['image'] = selected['reference']
                return value
            def public_request(inner):
                return current_request(name)
        self.current_facade = CurrentCase(name)
        self.receipt['current_engine_component'] = self.current_engine
        self.receipt['current_image_binding'] = binding()
        self.receipt['current_image_consumer_sha256'] = image.sha(Path(__file__).read_bytes())
        self.receipt['caller_deadline_component'] = deadline_binding()
        self.receipt['provider_calls'] = 0
        self.receipt['measured_provider_cost_usd'] = 0
        self.receipt['qualification'] = 'current-source image; original public CI acceptance required'

    def retain_full_runtime(self):
        image.require(isinstance(self.temp, RetainedCurrentCIDirectory)
            and identity(self.base.lstat()) == self.temp.reserved,
            'original retained runtime ownership changed')
        files, total = {}, 0
        for path in sorted(self.base.rglob('*')):
            info = path.lstat()
            name = path.relative_to(self.base).as_posix()
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
                image.require(total <= 256 * 1024 * 1024 and info.st_size <= 64 * 1024 * 1024,
                              'original private full-capture disk budget exceeded')
                files[name] = {'bytes': info.st_size, 'mode': stat.S_IMODE(info.st_mode),
                               'sha256': image.sha(path.read_bytes())}
            elif stat.S_ISLNK(info.st_mode):
                files[name] = {'symlink': os.readlink(path)}
            else:
                image.require(stat.S_ISDIR(info.st_mode), 'unexpected retained runtime special file')
        self.temp.allowed = False
        self.receipt['base_disposal'] = 'retained-full-private-capture'
        self.receipt['full_runtime_capture'] = {'base': str(self.base), 'bytes': total,
            'max_bytes': 256 * 1024 * 1024, 'files': files, 'retained': True}

    def prepare(self):
        # Reserve only this component's bounded complete private source capture;
        # provider, controller and all acceptance scheduling stay inherited.
        import shutil
        image.require(shutil.disk_usage(self.base).free >= 1024 * 1024 * 1024,
                      'one GiB free for original current CI full private capture required')
        return super().prepare()

    def capture_deadline_proof(self):
        directory = self.namespace / 'current-ci-deadline-ingress'
        requests = []
        for path in sorted(directory.glob('*.ingress.json')):
            raw_path = path.with_name(path.name.replace('.ingress.json', '.request.json'))
            raw, _, _ = self.read(raw_path, 262144)
            observation_raw, _, _ = self.read(path, 262144)
            observation = json.loads(observation_raw)
            image.require(observation['raw_sha256'] == image.sha(raw)
                and observation['raw_bytes'] == len(raw), 'actual raw helper request changed')
            requests.append((json.loads(raw), observation))
        database = self.workspace / '.agent-workflow/state.db'
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            inventory = [{'run_id': row[0], 'caller_deadline': json.loads(row[1]).get('caller_deadline')}
                         for row in db.execute('SELECT id,snapshot FROM runs')]
        self.receipt['retained_caller_deadline_inventory'] = inventory
        snapshots = [row['caller_deadline'] for row in inventory]
        proof = verify_deadline_records(self.receipt.get('caller_deadline_cli_ingresses'), snapshots, requests)
        expected = deadline_binding()['derived_helper_sha256']
        captured = list((self.workspace / '.agent-workflow/assets').glob('*/*/files/workflows/helper.yml'))
        image.require(bool(captured) and all(image.sha(path.read_bytes()) == expected for path in captured),
                      'actual captured helper marker differs')
        self.receipt['actual_original_helper_deadline_proof'] = {**proof,
            'captured_helper_files': len(captured), 'captured_helper_sha256': expected}

    def dispose_verified_base(self, decision_end):
        with self.bounded(self.cleanup_end):
            self.capture_deadline_proof()
            self.retain_full_runtime()
            self.immutable('fixture-gh-retention-decision.json', image.canonical({
                'base': str(self.base), 'decision': 'retain-full-private-capture'}) + b'\n')

    def finish(self):
        try:
            return super().finish()
        finally:
            # Also retain complete bytes on timeout/refusal. Nothing below can
            # renew the original cleanup end or release the guarded directory.
            self.temp.allowed = False
            with self.bounded(self.cleanup_end):
                self.receipt['cleanup_clock_pair'] = clock_pair()
                self.receipt['measured_elapsed_seconds'] = time.monotonic() - self.started
                if 'actual_original_helper_deadline_proof' not in self.receipt:
                    try:
                        self.capture_deadline_proof()
                    except Exception as error:
                        self.receipt['deadline_proof_error'] = type(error).__name__
                if 'full_runtime_capture' not in self.receipt:
                    self.retain_full_runtime()
                FeedbackBoundary._write_receipt(self)

    def engine_identity(self):
        return current_engine()['engine_identity']

    def public_fixture(self):
        return self.current_facade if hasattr(self, 'current_facade') else self.facade

    def image_prerequisite(self):
        value = current_receipt()
        self.case.assertEqual(value, self.current_image)
        facts = {'image_id': value['image_id'], 'reference': value['reference'], 'image': value['image'],
            'podman_info': value['podman_info'], 'commits': copy.deepcopy(COMMITS),
            'content_files': value['content_files'], 'application_runtime_qualified': False}
        self.image = facts['reference']
        self.receipt['image_prerequisite'] = facts
        return facts, {'commits': facts['commits']}
