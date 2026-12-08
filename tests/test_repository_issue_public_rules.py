"""Public repository issue admission decisions with literal values and validated preflight ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, drafting, installed_workflows

ENTRY = 'dk-issue'


def snapshot():
    return {'request': {'pr': None, 'upstream': None, 'repository': 'github.com/owner/repo',
        'original_instructions': 'Draft an issue asking for the missing test.',
        'logical_run': 'public_original_issue', 'authorizations': {}},
        'plan': {'tasks': [{'id': 'issue', 'adapter': 'draft-issue', 'kind': 'task',
            'writes': False, 'definition': 'leaf', 'resources': []}],
            'stages': [{'id': 'stage_1', 'kind': 'tasks', 'phase': 'tasks', 'groups': [['issue']]},
                       {'id': 'stage_2', 'kind': 'publication', 'phase': 'tasks'}]},
        'permissions': {'create_issue': {'effective': False}, 'edit_issue': {'effective': False}},
        'custom': {}, 'options': {'settings': {'value': {'drafting': {ENTRY: {
            'template': '.github/issue_template.md'}}}}}}


class RepositoryIssuePublicRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('public issue rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        guard = patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, strict=False: path)
        guard.start()
        self.addCleanup(guard.stop)
        self.request = {'repository': 'github.com/owner/repo',
            'instructions': 'Draft an issue asking for the missing test.', 'logical_run': 'public_original_issue'}
        self.inputs = {'request': self.request, 'configuration': None,
            'deployment': {'execution': {'mode': 'local', 'image': 'unit'}, 'agents': {}},
            'entry_inputs': {'options': {'template': '.github/issue_template.md'}}}
        self.port = object.__new__(installed_workflows.RepositoryIssueDraftingTransport)
        self.port.context = {'skill': ENTRY, 'request': {'inputs': self.inputs},
            'scope': {'workspace': '/unit/workspace', 'original_root': '/unit/install'}}
        self.port.roots = {'repository': Path('/unit/workspace'), 'cf-workflows': Path('/unit/install')}
        self.port.install = Path('/unit/install')
        self.port._repository_source_closure = 'a' * 64

    def installed(self, inputs):
        self.port.context['request']['inputs'] = inputs
        return drafting.installed(ENTRY, request=inputs['request'], configuration=inputs['configuration'],
            deployment=inputs['deployment'], invocation=inputs.get('invocation'),
            options=inputs['entry_inputs']['options'], repository=Path('/unit/workspace'),
            transport=self.port, install=Path('/unit/install'))

    def test_remote_authority_and_custom_controls_refuse_before_start(self):
        cases = []
        for key, value in [('pr', 'https://github.com/owner/repo/pull/7'), ('authorizations', {})]:
            item = copy.deepcopy(self.inputs)
            item['request'][key] = value
            cases.append((item, 'request'))
        for change in ({'invocation': {'permissions': {'create_issue': True}}},
                       {'invocation': {'prompts': [{'text': 'custom'}]}}):
            cases.append(({**copy.deepcopy(self.inputs), **change}, 'invocation'))
        stop = BaseException('valid read-only issue request reached preflight dependency')
        with patch.object(drafting, 'preflight', side_effect=stop) as preflight:
            for inputs, path in cases:
                with self.subTest(inputs=inputs):
                    result = self.installed(inputs)
                    self.assertEqual(result['preflight'], 'rejected')
                    self.assertEqual(result['error']['path'], path)
            preflight.assert_not_called()
            with self.assertRaises(BaseException) as reached:
                self.installed(copy.deepcopy(self.inputs))
            self.assertIs(reached.exception, stop)
            preflight.assert_called_once_with(ENTRY, request=self.request, configuration=None,
                deployment=self.inputs['deployment'], repository=Path('/unit/workspace'), transport=self.port,
                options=self.inputs['entry_inputs']['options'], roots=None, install=Path('/unit/install'), ledger=None)
        # Preflight is a separately validated dependency. The actual installed
        # projection still checks its accepted snapshot and explicit options.
        for key, value in [('labels', ['bug']), ('assignees', ['owner'])]:
            inputs = copy.deepcopy(self.inputs)
            inputs['entry_inputs']['options'] = {key: value}
            checked = snapshot()
            checked['options']['settings']['value']['drafting'][ENTRY] = {key: value}
            with self.subTest(key=key), patch.object(drafting, 'preflight',
                    return_value={'preflight': 'admitted', 'snapshot': checked}) as preflight:
                result = self.installed(inputs)
                self.assertEqual(result['preflight'], 'rejected')
                self.assertEqual(result['error']['path'], 'metadata')
                preflight.assert_called_once_with(ENTRY, request=inputs['request'], configuration=None,
                    deployment=inputs['deployment'], repository=Path('/unit/workspace'), transport=self.port,
                    options={key: value}, roots=None, install=Path('/unit/install'), ledger=None)

    def test_issue_preset_preserves_empty_publication_barrier_and_no_remote_authority(self):
        original = snapshot()
        self.assertIsNone(drafting._repository_constraints(original, name=ENTRY))
        self.assertEqual(original, snapshot())
        for key in ('labels', 'assignees'):
            empty = snapshot()
            empty['options']['settings']['value']['drafting'][ENTRY][key] = []
            self.assertIsNone(drafting._repository_constraints(empty, name=ENTRY))
        changes = []
        changed = snapshot(); changed['plan']['stages'].pop(); changes.append((changed, 'plan'))
        changed = snapshot(); changed['plan']['tasks'][0]['adapter'] = 'draft-commit-message'; changes.append((changed, 'plan'))
        changed = snapshot(); changed['plan']['tasks'][0]['writes'] = True; changes.append((changed, 'plan'))
        changed = snapshot(); changed['permissions']['create_issue']['effective'] = True; changes.append((changed, 'permissions'))
        changed = snapshot(); changed['custom'] = {'skills': ['custom']}; changes.append((changed, 'custom'))
        changed = snapshot(); changed['plan']['tasks'][0]['resources'] = ['custom']; changes.append((changed, 'custom'))
        changed = snapshot(); changed['request']['authorizations'] = {'create_issue': {}}; changes.append((changed, 'request'))
        for changed, path in changes:
            with self.subTest(path=path), self.assertRaises(admission.AdmissionError) as caught:
                drafting._repository_constraints(changed, name=ENTRY)
            self.assertEqual(caught.exception.path, path)
