"""Generated identity guards on literal captured package bytes."""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, generated_installation, package


def encoded(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode()


def generated_values():
    descriptor = ('schema-version: 1\nname: cf-workflows\nversion: 1.2.3\nengine-version: 0.2.15\n'
        'hosts: [codex, claude]\nskills:\n  - name: dk-issue\n    path: skills/dk-issue/SKILL.md\n'
        '    workflow: workflows/main.yml\n    host-dispatcher:\n      protocol-version: 1\n'
        '      entrypoint: host/main.py\nresources: []\n')
    entry = '---\nname: dk-issue\ndescription: Review.\n---\nReview only.\n'
    original = {'descriptor': descriptor, 'entries': {'skills/dk-issue/SKILL.md': entry}}
    source = {'plugin.yaml': descriptor.encode(), 'skills/dk-issue/SKILL.md': entry.encode(),
              'workflows/main.yml': b'on: workflow_call\n', 'host/main.py': b'# dispatcher source\n',
              generated_installation.RECORD: encoded(original)}
    closure = dict(schema_version=1, kind='resource_closure', suite=admission.SUITE,
        workflow=dk_pr_fix.WORKFLOW, entry=dk_pr_fix.ENTRY,
        files={name: hashlib.sha256(raw).hexdigest() for name, raw in source.items()})
    files = {name: (0o644, raw) for name, raw in source.items()}
    files['skills/dk-issue/SKILL.md'] = (0o644, entry.encode() + b'Generated invocation guidance.\n')
    files[dk_pr_fix.CLOSURE] = (0o644, encoded(closure))
    manifest = dict(version=1, protocol_version=1, skill='dk-issue', entrypoint='host/main.py', module_root='host',
        entries=[dict(path='host/main.py', kind='file', mode=0o644, size=len(source['host/main.py']),
                      sha256=hashlib.sha256(source['host/main.py']).hexdigest())])
    description = 'Engine-backed workflow skills for cf-workflows.'
    files['.codex-plugin/plugin.json'] = (0o644, encoded(dict(name='cf-workflows', version='1.2.3',
                                                         description=description, skills='./skills/')))
    files['plugin.json'] = (0o644, encoded({'$schema': 'https://agent-plugins.org/schemas/1.0.0/plugin.schema.json',
                             'name': 'cf-workflows', 'version': '1.2.3', 'description': description}))
    files['compatibility.json'] = (0o644, encoded(dict(schema_version=1, engine_version='0.2.15',
        repository='dk-code-factory/agent-workflow', release_workflow='dk-code-factory/agent-workflow/.github/workflows/release.yml')))
    files['dispatchers/dk-issue.json'] = (0o644, encoded(manifest))
    files['scripts/agent-workflow'] = (0o755, b'# never executed\n')
    files['scripts/engine_bootstrap.py'] = (0o644, b'# never executed\n')
    actual = descriptor.replace('hosts: [codex, claude]', 'hosts: [codex]').split('\nresources:', 1)[0]
    actual += '\nresources:\n' + ''.join('  - ' + name + '\n' for name in sorted(files) if name != 'plugin.yaml')
    files['plugin.yaml'] = (0o644, actual.encode())
    directories = sorted({p.as_posix() for name in files for p in Path(name).parents if p.as_posix() != '.'})
    return files, directories, manifest


class GeneratedIdentityRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('generated identity unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.root = Path('/unit/generated')
        self.files, self.directories, self.manifest = generated_values()
        def read(root, name, where):
            self.assertEqual((root, where), (self.root, 'generated_installation'))
            return self.files[name][1]
        for target, attribute, kwargs in (
            (admission, 'read_file', {'side_effect': read}),
            (generated_installation.derived_package, '_files', {'side_effect': lambda root: (copy.deepcopy(self.files), list(self.directories))}),
            (dk_pr_fix, '_files', {'return_value': {}}),
            (generated_installation, 'verify_source_installation', {'return_value': 'a' * 64}),
            (package, 'dispatcher_manifest', {'return_value': self.manifest})):
            guard = patch.object(target, attribute, **kwargs)
            mock = guard.start(); self.addCleanup(guard.stop)
            if attribute == 'dispatcher_manifest': self.compiler = mock
            elif attribute == 'verify_source_installation': self.source = mock
            elif target is generated_installation.derived_package: self.capture = mock

    def identity(self):
        return generated_installation.identity(self.root)

    def mutate_json(self, name, key, value):
        mode, raw = self.files[name]
        record = json.loads(raw)
        record[key] = value
        self.files[name] = mode, encoded(record)

    def test_literal_generated_identity_validates_transformations_and_binds_exact_bytes(self):
        original = copy.deepcopy(self.files)
        value = self.identity()
        self.assertEqual((value['kind'], value['version'], value['engine_version']),
                         ('generated_installation_v1', '1.2.3', '0.2.15'))
        self.assertEqual(value['source_closure'], 'a' * 64)
        self.assertEqual(value['host_digests'], {'dk-issue': hashlib.sha256(encoded(self.manifest)).hexdigest()})
        self.assertEqual(self.files, original)
        self.assertEqual(self.capture.call_args_list, [unittest.mock.call(self.root)] * 2)
        self.compiler.assert_called_once_with(self.root, package.parse_descriptor(self.files['plugin.yaml'][1])['skills'][0], build_modes=True)
        root, read = self.source.call_args.args
        self.assertEqual(root, self.root)
        self.assertEqual(read(generated_installation.RECORD), self.files[generated_installation.RECORD][1])
        self.files['scripts/engine_bootstrap.py'] = (0o644, b'# changed bytes\n')
        self.assertNotEqual(self.identity()['closure'], value['closure'])

    def test_boolean_values_cannot_replace_generated_schema_or_protocol_integers(self):
        for name, key in (('compatibility.json', 'schema_version'),
                          ('dispatchers/dk-issue.json', 'version'), ('dispatchers/dk-issue.json', 'protocol_version')):
            original = self.files[name]
            self.mutate_json(name, key, True)
            with self.subTest(name=name, key=key), self.assertRaises(ValueError): self.identity()
            self.files[name] = original

    def test_host_portable_dispatcher_and_compatibility_content_drift_reject(self):
        for name in ('.codex-plugin/plugin.json', 'plugin.json', 'dispatchers/dk-issue.json', 'compatibility.json'):
            original = self.files[name]
            self.files[name] = (original[0], b'{}')
            with self.subTest(name=name), self.assertRaises(ValueError): self.identity()
            self.files[name] = original

    def test_original_descriptor_and_entry_record_shape_rejects_before_source_verification(self):
        for original in ([], {}, {'descriptor': False, 'entries': {}}, {'descriptor': 'x', 'entries': []},
                         {'descriptor': 'x', 'entries': {'skills/dk-issue/SKILL.md': 3}}):
            self.files[generated_installation.RECORD] = (0o644, encoded(original))
            with self.subTest(original=original), self.assertRaisesRegex(ValueError, 'invalid original descriptor or entry bytes'):
                self.identity()
        self.source.assert_not_called()

    def test_original_closure_schema_version_kind_and_exact_fields_reject(self):
        baseline = self.files[dk_pr_fix.CLOSURE]
        for key, value in (('schema_version', True), ('kind', 'foreign'), ('suite', 'foreign'),
                           ('workflow', 'foreign'), ('entry', 'foreign'), ('files', []), ('unknown', True)):
            self.files[dk_pr_fix.CLOSURE] = baseline
            self.mutate_json(dk_pr_fix.CLOSURE, key, value)
            with self.subTest(key=key), self.assertRaises(ValueError): self.identity()

    def test_generated_executable_and_data_modes_reject(self):
        for name, mode in (('scripts/agent-workflow', 0o644), ('scripts/engine_bootstrap.py', 0o755),
                            ('dispatchers/dk-issue.json', 0o755), ('.codex-plugin/plugin.json', 0o755)):
            original = self.files[name]
            self.files[name] = mode, original[1]
            with self.subTest(name=name), self.assertRaises(ValueError): self.identity()
            self.files[name] = original
