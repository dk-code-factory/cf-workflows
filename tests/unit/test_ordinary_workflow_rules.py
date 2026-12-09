"""Original-main preparation and retained metadata rules with literal memory ports."""
import contextlib
import copy
import hashlib
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, ordinary_workflow as workflow

SOURCE = Path('/literal/source')
RETAINED = Path('/literal/retained')


def identity():
    return {'name': 'cf-workflows', 'version': '0.1.1', 'engine_version': '0.2.14',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64}


def scope():
    return {'version': 1, 'skill': 'dk-pr-fix', 'request_id': 'original', 'request_digest': '6' * 64,
            'workspace': '/literal/workspace', 'original_root': str(SOURCE),
            'original_digest': '1' * 64, 'host_digest': '2' * 64}


def prepared():
    record = {'profiles': {}, 'skills': {}, 'original': {
            'pr': {'url': 'https://github.com/owner/repo/pull/7'}, 'logical_run': 'literal-run',
            'original_instructions': 'Preserve exactly this source.', 'authorizations': {}},
        'tasks': [{'adapter': 'review'}], 'stages': [], 'prompts': [], 'preferences': [],
        'effective_permissions': {name: {'effective': False} for name in admission.ACTIONS},
        'options': {key: {'value': value} for key, value in {'tasks': ['review'], 'finalizers': [],
            'reviewers': [], 'ci': {}, 'merge_method': 'squash', 'accounts': [], 'settings': {},
            'turns': 8, 'requirements': [], 'prohibitions': []}.items()},
        'adapters': {'review': {'kind': 'review', 'writes': False, 'assignment': 'Inspect.',
            'definition': 'reviewer', 'checklist': [], 'resources': [], 'history': False,
            'head_sensitive': True, 'cacheable': True}}, 'limits': {'max_tasks': 8}}
    return {'preflight': 'prepared', 'structural': 'pending', 'semantic': None,
            'prepared': record, 'prepared_digest': admission.preparation_digest(record)}


def saved_capture():
    owned = prepared()
    current = scope()
    projection = dk_pr_fix.prepared_projection(owned['prepared'])
    key = admission.digest({'prepared_digest': owned['prepared_digest'], 'scope': current, 'projection': projection})
    return {'version': 1, 'kind': workflow.KIND, 'execution_authority': 'none', 'key': key,
        'prepared_digest': owned['prepared_digest'], 'scope': current,
        'original_identity': identity(), 'identity': identity(),
        'configuration': {'mode': 0o644, 'data': 'bGl0ZXJhbA==', 'sha256': hashlib.sha256(b'literal').hexdigest()},
        'request_sha256': 'b' * 64,
        'source': {'capsule_key': 'c' * 64, 'base_manifest': 'd' * 64,
                   'source_records': {}, 'original_route_sha256': {}}}


class SourceReached(BaseException):
    pass


class MemoryPath:
    def __init__(self, path, *, present=True, linked=False, children=('source.json',)):
        self.path = PurePosixPath(path)
        self.present, self.linked, self.children = present, linked, children
    def __truediv__(self, other):
        return MemoryPath(self.path / other, present=self.present, linked=self.linked, children=self.children)
    @property
    def name(self): return self.path.name
    def exists(self): return self.present
    def is_symlink(self): return self.linked
    def is_dir(self): return self.present
    def iterdir(self): return iter(self / name for name in self.children)


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('ordinary workflow rule attempted I/O: ' + target)))


class OriginalIdentityRules(RuleCase):
    def test_original_main_identity_is_closed_typed_and_bound_to_the_fixed_workflow(self):
        good = identity()
        self.assertEqual(workflow._identity(good), good)
        for key in good:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                workflow._identity({name: value for name, value in good.items() if name != key})
        for field, value in (('name', 'foreign'), ('skill', 'foreign'), ('workflow', 'foreign'),
                             ('version', ''), ('version', True), ('engine_version', ''), ('engine_version', 1),
                             ('digest', 'foreign'), ('digest', 'A' * 64), ('host_digest', None),
                             ('host_digest', 'a' * 63), ('extra', True)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                workflow._identity({**good, field: value})
        self.assertEqual(workflow._identity({**good, 'version': 'future', 'engine_version': 'future'}),
                         {**good, 'version': 'future', 'engine_version': 'future'})

    def test_identity_result_is_detached_from_the_engine_owned_record(self):
        original = identity()
        checked = workflow._identity(original)
        checked['digest'] = 'f' * 64
        self.assertEqual(original, identity())


class PreparationRules(RuleCase):
    def test_capture_requires_intact_pending_no_skill_preparation_before_retention(self):
        owned = prepared()
        variants = [{**owned, 'preflight': 'admitted'}, {**owned, 'structural': 'accepted'},
                    {**owned, 'semantic': 'accepted'}, {**owned, 'prepared_digest': 'f' * 64},
                    {**owned, 'extra': True}]
        selected = copy.deepcopy(owned)
        selected['prepared']['skills'] = {'literal': {}}
        selected['prepared_digest'] = admission.preparation_digest(selected['prepared'])
        variants.append(selected)
        altered = copy.deepcopy(owned); altered['prepared']['original']['original_instructions'] += ' changed'
        variants.append(altered)
        with patch.object(workflow.derived_package, 'safe_directory', side_effect=SourceReached) as retained:
            for value in variants:
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'capture unavailable'):
                    workflow.capture(value, SOURCE, RETAINED, original_scope=scope(), engine=object())
            retained.assert_not_called()
            with self.assertRaises(SourceReached): workflow.capture(owned, SOURCE, RETAINED, original_scope=scope(), engine=object())
            retained.assert_called_once_with(RETAINED / 'ordinary-main-sources')

    def test_scope_fields_and_original_source_root_are_checked_before_retention(self):
        original = scope()
        variants = [{**original, 'original_root': '/foreign/source'}, {**original, 'extra': True},
                    *({key: value for key, value in original.items() if key != field} for field in original)]
        with patch.object(workflow.derived_package, 'safe_directory', side_effect=SourceReached) as retained:
            for value in variants:
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'capture unavailable'):
                    workflow.capture(prepared(), SOURCE, RETAINED, original_scope=value, engine=object())
            retained.assert_not_called()


class RetainedMetadataRules(RuleCase):
    def reopen(self, saved, *, witness=None, children=('source.json',), linked=False, present=True):
        parent = MemoryPath('/literal/retained/ordinary-main-sources', present=present, linked=linked, children=children)
        def read(path):
            self.assertEqual(path.name in (saved_capture()['key'] + '.json', 'source.json'), True)
            return copy.deepcopy(saved if witness is None or path.name != 'source.json' else witness)
        with patch.object(workflow.derived_package, 'safe_directory', return_value=parent), \
                patch.object(workflow.derived_package, 'lock', side_effect=lambda path: contextlib.nullcontext()), \
                patch.object(workflow.derived_package, 'read', side_effect=read), \
                patch.object(workflow.ordinary_inputs, 'stage', side_effect=SourceReached):
            return workflow.capture(prepared(), SOURCE, RETAINED, original_scope=scope(), engine=object())

    def test_retained_capture_schema_scope_key_and_preparation_are_exact(self):
        good = saved_capture()
        with self.assertRaises(SourceReached): self.reopen(good)
        for field, value in (('version', True), ('version', 2), ('kind', 'foreign'),
                             ('execution_authority', 'execute'), ('key', 'f' * 64),
                             ('prepared_digest', 'e' * 64), ('scope', {**scope(), 'request_id': 'foreign'}), ('extra', True)):
            changed = {**good, field: value}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'capture unavailable'): self.reopen(changed)
        for field in good:
            with self.subTest(missing=field), self.assertRaisesRegex(ValueError, 'capture unavailable'):
                self.reopen({key: value for key, value in good.items() if key != field})

    def test_retained_original_and_derived_protected_identity_must_agree_with_dispatcher(self):
        good = saved_capture()
        with self.assertRaises(SourceReached): self.reopen(good)
        for section, key, value in (('original_identity', 'digest', 'f' * 64),
                                   ('original_identity', 'host_digest', 'f' * 64),
                                   ('identity', 'host_digest', 'f' * 64),
                                   ('original_identity', 'workflow', 'foreign'),
                                   ('original_identity', 'skill', 'foreign'),
                                   ('identity', 'version', 'future'), ('identity', 'engine_version', 'future')):
            changed = copy.deepcopy(good); changed[section][key] = value
            with self.subTest(section=section, key=key), self.assertRaisesRegex(ValueError, 'capture unavailable'):
                self.reopen(changed)

    def test_retained_witness_is_exact_and_never_treated_as_reconstructable_metadata(self):
        good = saved_capture()
        with self.assertRaises(SourceReached): self.reopen(good)
        for field, value in (('request_sha256', '0' * 64), ('source', {}),
                             ('identity', {**identity(), 'digest': '0' * 64}),
                             ('configuration', {**good['configuration'], 'data': 'Y2hhbmdlZA=='})):
            changed = {**good, field: value}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'capture unavailable'):
                self.reopen(changed, witness=good)
        for options in ({'children': ()}, {'children': ('source.json', 'extra')}, {'linked': True}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'capture unavailable'):
                self.reopen(good, **options)
