"""Opt-in adapter checks with a tiny fake Go executable; no actual Go build."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import check_package_build as build_check

MEASUREMENTS = {}


class ComponentEngineCacheAdapter(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='component cache adapter ')
        self.addCleanup(self.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / 'repository'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        (self.repo / 'main.go').write_text('fixture source\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Fixture source')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        self.cache = self.root / 'cache'
        self.goroot = self.root / 'toolchain'
        (self.goroot / 'bin').mkdir(parents=True)
        self.tools = self.goroot / 'pkg' / 'tool' / 'fixture'
        self.tools.mkdir(parents=True)
        for name in ('compile', 'link'):
            path = self.tools / name
            path.write_text('#!/bin/sh\nexit 0\n')
            path.chmod(0o755)
        self.log = self.root / 'builds.jsonl'
        self.settings = self.root / 'settings.json'
        self.write_settings()
        self.go = self.goroot / 'bin' / 'go'
        self.go.write_text('#!' + sys.executable + '\n' + r'''
import json
import os
from pathlib import Path
import sys
settings = json.loads(Path(SETTINGS).read_text())
if sys.argv[1:3] == ['env', '-json']:
    values = {key: os.environ.get(key, settings.get(key, '')) for key in sys.argv[3:]}
    print(json.dumps(values))
elif sys.argv[1] == 'build':
    record = {'argv': sys.argv[1:], 'source': str(Path.cwd()),
              'auth_present': 'CF_ADAPTER_TEST_SECRET' in os.environ,
              'environment': {k: os.environ.get(k) for k in ('GOFLAGS', 'GOENV', 'GOTOOLCHAIN', 'GOPROXY', 'CGO_ENABLED')}}
    with Path(LOG).open('a') as stream:
        stream.write(json.dumps(record) + '\n')
    if settings.get('_fail'):
        print('fixture compilation failed', file=sys.stderr)
        raise SystemExit(2)
    output = Path(sys.argv[sys.argv.index('-o') + 1])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text('#!/bin/sh\nprintf "fixture adapter only\\n"\n')
    output.chmod(0o755)
    if settings.get('_mutate_compiler'):
        with (Path(settings['GOTOOLDIR']) / 'compile').open('a') as stream:
            stream.write('# changed during build\n')
    if settings.get('_mutate_source'):
        source = Path('main.go')
        source.chmod(0o644)
        source.write_text('changed during build\n')
else:
    raise SystemExit('unsupported fixture command')
'''.replace('SETTINGS', repr(str(self.settings))).replace('LOG', repr(str(self.log))))
        self.go.chmod(0o755)
        self.environment = patch.dict(os.environ, {'PATH': str(self.go.parent) + os.pathsep + os.environ['PATH'],
                            'GOOS': 'linux', 'GOARCH': 'amd64', 'GOROOT': str(self.goroot), 'GODEBUG': '',
                            'CF_ADAPTER_TEST_SECRET': 'synthetic-must-not-persist'})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.request_number = 0

    def cleanup(self):
        if hasattr(self, 'root') and self.root.exists():
            for path in [self.root, *self.root.rglob('*')]:
                if path.is_dir() and not path.is_symlink():
                    path.chmod(0o700)
        self.temporary.cleanup()

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], check=True,
                              capture_output=True, timeout=5).stdout

    def write_settings(self, **extra):
        value = {'GOVERSION': 'go-fixture-1', 'GOOS': 'linux', 'GOARCH': 'amd64',
                 'GOROOT': str(self.goroot), 'GOTOOLDIR': str(self.tools)}
        value.update(extra)
        self.settings.write_text(json.dumps(value))

    def build(self, *, cached=True):
        self.request_number += 1
        work = self.root / ('request-' + str(self.request_number))
        work.mkdir()
        kwargs = {'cache_dir': self.cache} if cached else {}
        return build_check.build_cli(self.repo, work, self.commit, **kwargs)

    def builds(self):
        return [json.loads(row) for row in self.log.read_text().splitlines()] if self.log.exists() else []

    def entries(self):
        return list(self.cache.glob('*/build.json')) if self.cache.exists() else []

    def test_two_component_requests_build_once_with_private_source_and_bound_buildinfo(self):
        started = time.perf_counter()
        first = self.build()
        MEASUREMENTS['synthetic_cold_request_seconds'] = time.perf_counter() - started
        started = time.perf_counter()
        second = self.build()
        MEASUREMENTS['synthetic_warm_request_seconds'] = time.perf_counter() - started
        self.assertEqual(second, first)
        self.assertEqual(len(self.builds()), 1)
        build = self.builds()[0]
        self.assertIn('cf engine source ', build['source'])
        self.assertFalse(Path(build['source']).exists())
        flags = build['argv'][build['argv'].index('-ldflags') + 1]
        self.assertIn('Commit=' + self.commit, flags)
        self.assertIn('Dirty=false', flags)
        record = json.loads(self.entries()[0].read_bytes())
        self.assertIn('SourceFingerprint=' + record['build']['source_fingerprint'], flags)
        self.assertEqual(subprocess.run([str(first)], capture_output=True, check=True, timeout=1).stdout,
                         b'fixture adapter only\n')

    def test_default_qualification_requests_do_not_use_cache(self):
        first, second = self.build(cached=False), self.build(cached=False)
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.builds()), 2)
        self.assertFalse(self.cache.exists())
        self.assertTrue(all(row['auth_present'] for row in self.builds()))

    def test_cache_environment_is_hermetic_and_records_only_its_digest(self):
        self.build()
        build = self.builds()[0]
        self.assertFalse(build['auth_present'])
        self.assertEqual(build['environment'], {'GOFLAGS': build_check.GO_ENV['GOFLAGS'], 'GOENV': 'off',
                         'GOTOOLCHAIN': 'local', 'GOPROXY': 'off', 'CGO_ENABLED': '0'})
        raw = self.entries()[0].read_text()
        self.assertNotIn('synthetic-must-not-persist', raw)
        self.assertNotIn('CF_ADAPTER_TEST_SECRET', raw)
        environment = json.loads(raw)['build']['identity']['environment']
        self.assertEqual(set(environment), {'sha256'})
        self.assertEqual(len(environment['sha256']), 64)

    def test_compiler_linker_and_go_binary_changes_get_fresh_builds(self):
        original = self.build()
        binaries = [original]
        for path in (self.tools / 'compile', self.tools / 'link', self.go):
            with path.open('a') as stream:
                stream.write('\n# changed fixture tool\n')
            binaries.append(self.build())
        self.assertEqual(len(set(binaries)), 4)
        self.assertEqual(len(self.builds()), 4)

    def test_version_platform_flags_and_effective_environment_changes_get_fresh_builds(self):
        binaries = [self.build()]
        self.write_settings(GOVERSION='go-fixture-2')
        binaries.append(self.build())
        with patch.dict(os.environ, {'GOARCH': 'arm64'}):
            binaries.append(self.build())
        with patch.dict(build_check.GO_ENV, {'GOFLAGS': '-mod=readonly -trimpath -buildvcs=false -tags=fixture'}):
            binaries.append(self.build())
        with patch.dict(os.environ, {'GODEBUG': 'fixture=value'}):
            binaries.append(self.build())
        self.assertEqual(len(set(binaries)), 5)
        self.assertEqual(len(self.builds()), 5)

    def test_changed_source_pin_gets_a_new_build(self):
        first = self.build()
        (self.repo / 'main.go').write_text('new committed fixture\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Change fixture source')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        self.assertNotEqual(first, self.build())
        self.assertEqual(len(self.builds()), 2)

    def test_compiler_mutation_during_build_is_refused(self):
        self.write_settings(_mutate_compiler=True)
        with self.assertRaisesRegex(build_check.BuildCheckError, 'toolchain changed'):
            self.build()
        self.assertEqual(self.entries(), [])

    def test_source_mutation_during_build_is_refused(self):
        self.write_settings(_mutate_source=True)
        with self.assertRaisesRegex(build_check.BuildCheckError, 'bytes or mode differ'):
            self.build()
        self.assertEqual(self.entries(), [])

    def test_failed_build_is_not_published(self):
        self.write_settings(_fail=True)
        with self.assertRaisesRegex(build_check.BuildCheckError, 'fixture compilation failed'):
            self.build()
        self.assertEqual(self.entries(), [])
        self.write_settings()
        self.build()
        self.assertEqual(len(self.builds()), 2)

    def test_incomplete_toolchain_inspection_refuses_build(self):
        self.write_settings(GOTOOLDIR='')
        with self.assertRaisesRegex(build_check.BuildCheckError, 'omitted required settings'):
            self.build()
        self.assertEqual(self.builds(), [])

    def test_build_keeps_existing_deadline_and_does_not_publish_timeout(self):
        real_run = subprocess.run
        def timeout_build(argv, **kwargs):
            if Path(argv[0]).name == 'go' and argv[1] == 'build':
                self.assertEqual(kwargs['timeout'], 600)
                raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
            return real_run(argv, **kwargs)
        with patch.object(build_check.subprocess, 'run', side_effect=timeout_build):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.build()
        self.assertEqual(self.entries(), [])

    def test_go_wrapper_outside_reported_goroot_is_refused(self):
        other = self.root / 'other-goroot'
        (other / 'bin').mkdir(parents=True)
        (other / 'bin' / 'go').write_text('different driver')
        with patch.dict(os.environ, {'GOROOT': str(other)}):
            with self.assertRaisesRegex(build_check.BuildCheckError, 'not a wrapper'):
                self.build()
        self.assertEqual(self.builds(), [])


if __name__ == '__main__':
    unittest.main()
