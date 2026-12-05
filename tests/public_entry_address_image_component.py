"""Fixed address-image consumer; actual generated-host execution stays opt-in."""
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from cf_workflows import dk_pr_fix
from tests import public_entry_address_fixture as original
from tests.ci_grant_witness import WitnessBoundary, closed_schedule
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_address_component import AddressCodexTerminal
from tests.public_entry_address_image_prerequisite import IMAGE_ID, REFERENCE, content_prerequisite

FIXTURE = Path(__file__).parent / 'fixtures/public_entry_address_image'
MANIFEST_SHA256 = '5b52be1b6e929b4ff6a656378cdce539fe1a84295ce34fd69d3bed0660527b7e'
CASE = 'address-empty-v1'
WORD = 'CCIICIICCCIICIICCIICIICIICIICCCIICIICCIICR'


def commands():
    """Frozen pure-helper order, never learned from the runtime under test."""
    def get(route):
        return ('api', '--hostname', 'github.com', '--method', 'GET', route)
    pr = 'repos/fixture/one-leaf/pulls/17'
    query = ('api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-')
    capture = (get(pr), get('user'), get('repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1'),
               get(pr + '/reviews?per_page=100&page=1'), get(pr + '/comments?per_page=100&page=1'), query, get(pr))
    refusal = get('repos/fixture/one-leaf/commits/a22d2a7aa9bf18290c4acb61f601eee6c950c355/check-runs?filter=latest&per_page=100&page=1')
    # 19 complete ordinary captures,22 issue-query calls,one known refused CI read.
    parts = {'C': capture, 'I': (query,), 'R': (refusal,)}
    return tuple(argv for symbol in WORD for argv in parts[symbol])


class AddressImageFixture:
    __file__ = __file__
    ENTRY, WORKFLOW, SKILLS, REQUEST = original.ENTRY, original.WORKFLOW, original.SKILLS, original.REQUEST
    FIXTURE, ENGINE_FINGERPRINT = original.FIXTURE, original.ENGINE_FINGERPRINT
    IMAGE_ID, IMAGE = IMAGE_ID, REFERENCE
    canonical, digest = staticmethod(original.canonical), staticmethod(original.digest)
    stage, check_contract = staticmethod(original.stage), staticmethod(original.check_contract)

    @staticmethod
    def seed(workspace):
        commits = original.seed(workspace)
        environment = {'PATH': os.defpath, 'HOME': str(Path(workspace).parent / 'git-home'),
            'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
            'GIT_CONFIG_COUNT': '0', 'GIT_CONFIG_PARAMETERS': '', 'GIT_TEMPLATE_DIR': '',
            'LANG': 'C.UTF-8'}
        for key, value in (('user.name', 'F03c Fixture'), ('user.email', 'fixture@example.invalid')):
            subprocess.run(['git', 'config', '--local', key, value], cwd=workspace,
                           env=environment, check=True, capture_output=True, timeout=2)
        return commits

    @staticmethod
    def deployment():
        value = original.deployment()
        value['execution']['image'] = REFERENCE
        return value

    @staticmethod
    def public_request():
        value = original.public_request()
        value['inputs']['deployment'] = AddressImageFixture.deployment()
        return value


class AddressImageCodexTerminal(AddressCodexTerminal, WitnessBoundary):
    """Original complete three-role address path, with the owned GH witness."""
    def __init__(self, case):
        WitnessBoundary.__init__(self, case)
        self.receipt.update(address_runtime_contract=original.check_contract(),
            transport='SCRIPTED Codex MODEL three original address candidates; helpers alone accept')

    def public_fixture(self):
        return AddressImageFixture

    def _fixture_binding(self, case):
        if case != CASE:
            raise ValueError('one fixed fixture case required')
        return FIXTURE, MANIFEST_SHA256, (True,) * 155 + (False,)

    def witness_schedule(self):
        segments = []; position = 0
        for letter in WORD:
            if letter == 'C':
                segments.append({'capture': {'prefix': [position, position + 1],
                    'branches': [[position + 2], [position + 3], [position + 4], [position + 5]],
                    'suffix': [position + 6]}})
                position += 7
            else:
                if letter not in ('I', 'R'):
                    raise ValueError('fixed original Address word required')
                segments.append({'serial': [position]}); position += 1
        expected = commands()
        if position != len(expected) or position != 156 or WORD.count('C') != 19 or WORD.count('I') != 22:
            raise ValueError('fixed original Address schedule differs')
        closed_schedule(expected, expected, segments)
        return segments

    def image_prerequisite(self):
        path = Path(os.environ['CF_F03F_IMAGE_RECEIPT'])
        if path.name != 'phase-B-receipt.json':
            raise ValueError('actual address phase-B receipt required')
        facts = content_prerequisite(path.parent, Path(__file__).parents[1])
        self.case.assertEqual((facts['image_id'], facts['reference']), (IMAGE_ID, REFERENCE))
        self.image = facts['reference']; self.receipt['image_prerequisite'] = facts
        return facts, {'commits': facts['commits']}

    def prepare_provider(self):
        bridge = AddressCodexTerminal.prepare_provider(self)
        directory = self.workspace / '.fixture-observations'
        fd = self.directory(directory)
        try:
            if os.fstat(fd).st_uid != os.getuid():
                raise ValueError('owned fixture directory required')
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
        with (directory / 'scenario.json').open('xb') as stream:
            stream.write((FIXTURE / (CASE + '.descriptor.json')).read_bytes())
            os.fchmod(stream.fileno(), 0o444)
        return bridge

    def prepare(self):
        primary = None
        try:
            try:
                FeedbackBoundary.prepare(self)
                self.initial_repository_state = self.repository_state()
                self.case.assertEqual(self.initial_repository_state[0], self.receipt['git']['head'])
                from tests import dk_pr_fix as _helpers  # noqa: F401
                from prfix.core import STATE_ENV, state_directory
                self.case.assertEqual(dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']), self.workspace), self.namespace)
                self.namespace.mkdir(mode=0o700, parents=True, exist_ok=True)
                with patch.dict(os.environ, {STATE_ENV: str(self.namespace)}):
                    self.case.assertEqual(state_directory(self.workspace, create=True), self.namespace)
                self.reserve_fixture_witness(CASE, commands())
            except BaseException as error:
                primary = error
                try:
                    self.work_failed = True
                    self._arm_failed_work_cleanup()
                except Exception as alarm_error:
                    if alarm_error is self._work_alarm_error and alarm_error is not primary:
                        raise
                    self.deny('work-alarm-handoff-' + type(alarm_error).__name__)
                raise
        except BaseException as alarm_error:
            # Only a NEW signal from this exact installed handler may interrupt
            # the already unwound body's exception bookkeeping/handoff. Work
            # errors (including an original hard alarm) entered the inner guard.
            if alarm_error is not self._work_alarm_error or alarm_error is primary:
                raise
            original_primary = primary if primary is not None else alarm_error.__context__
            try:
                self.work_failed = True
                self._arm_failed_work_cleanup()
            except Exception as retry_error:
                self.deny('work-alarm-handoff-' + type(retry_error).__name__)
            if original_primary is None:
                self.deny('work-alarm-primary-context-unavailable')
                raise
            raise original_primary.with_traceback(original_primary.__traceback__) from None

    def terminal_evidence(self, label, run_id):
        self.verdict(self.snapshot_witness('live'))
        return AddressCodexTerminal.terminal_evidence(self, label, run_id)

    def execute(self):
        primary = None
        try:
            try:
                return AddressCodexTerminal.execute(self)
            except BaseException as error:
                primary = error
                try:
                    self.work_failed = True
                    self._arm_failed_work_cleanup()
                except Exception as alarm_error:
                    if alarm_error is self._work_alarm_error and alarm_error is not primary:
                        raise
                    self.deny('work-alarm-handoff-' + type(alarm_error).__name__)
                raise
        except BaseException as alarm_error:
            # Only a NEW signal from this exact installed handler may interrupt
            # the already unwound body's exception bookkeeping/handoff. Work
            # errors (including an original hard alarm) entered the inner guard.
            if alarm_error is not self._work_alarm_error or alarm_error is primary:
                raise
            original_primary = primary if primary is not None else alarm_error.__context__
            try:
                self.work_failed = True
                self._arm_failed_work_cleanup()
            except Exception as retry_error:
                self.deny('work-alarm-handoff-' + type(retry_error).__name__)
            if original_primary is None:
                self.deny('work-alarm-primary-context-unavailable')
                raise
            raise original_primary.with_traceback(original_primary.__traceback__) from None
