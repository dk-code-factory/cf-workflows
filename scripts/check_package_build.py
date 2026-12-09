#!/usr/bin/env python3
"""Build the cf-workflows packages twice with Agent Workflow's plugin toolchain and compare them.

Development verification against exact, unreleased Agent Workflow source. It
builds the CLI from TOOLCHAIN_COMMIT of a local source clone (never fetching,
checking out or mutating it), stages the canonical Python runtime and its
declared host route, runs `plugin check` on two read-only copies of that exact
staged project under different paths with spaces, runs credential-free engine
fixtures on separate copies of the source workflow project, builds both host targets
from each copy, and requires:

- byte-identical SHA256SUMS, ZIP, build.json and marketplace trees;
- checksums that cover exactly the build report, ZIP and marketplace files;
- a ZIP that holds exactly the marketplace tree;
- a runtime payload that is exactly the declared closure (closure.json and the
  files it lists) plus the named generated assets, with every declared file
  shipped byte for byte except the descriptor and skill entry points, which the
  toolchain regenerates around the developer bytes.

Passing establishes no released engine, supported host or certification. With
--output, retain the verified build for development-package publication; nothing
is installed and no live operation runs.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cf_workflows import dk_pr_fix, package, runtime_package  # noqa: E402

# Exact merged development source with opt-in container revalidation.
# Version labels alone do not identify this required tree.
TOOLCHAIN_COMMIT = '4a743e8143761ed683509c52527d52a9b6c97221'
# Runtime payload files the toolchain generates; none exists in the source root.
GENERATED = ('.claude-plugin/plugin.json', '.codex-plugin/plugin.json', 'compatibility.json', 'plugin.json',
             'scripts/agent-workflow', 'scripts/engine_bootstrap.py')
# Host catalogs beside the payload in the marketplace directory.
CATALOGS = ('.agents/plugins/marketplace.json', '.claude-plugin/marketplace.json')
# Fixed builder environment: offline module resolution, no workspace or VCS stamping.
GO_ENV = {'GOFLAGS': '-mod=readonly -trimpath -buildvcs=false', 'GOPROXY': 'off', 'GOWORK': 'off',
          'CGO_ENABLED': '0'}

CONFIGURATION_METHODS = (
    'test_codex_generated_host_saved_change_reentry_and_restart',
    'test_claude_generated_host_saved_change_reentry_and_restart',
    'test_repository_only_codex_host_saved_change_reentry_and_restart',
    'test_repository_only_claude_host_saved_change_reentry_and_restart',
    'test_codex_generated_host_question_reentry_and_answer',
    'test_claude_generated_host_question_reentry_and_answer',
    'test_repository_only_codex_host_question_reentry_and_answer',
    'test_repository_only_claude_host_question_reentry_and_answer',
)


class BuildCheckError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise BuildCheckError(message)


def run(argv, work, umask=0o022, accept=(0,)):
    """Run argv with a scratch HOME; returns stdout bytes or raises with the diagnostic."""
    environment = {'PATH': os.environ.get('PATH', ''), 'HOME': str(work / 'home'), 'LANG': 'C.UTF-8'}
    (work / 'home').mkdir(exist_ok=True)
    completed = subprocess.run(argv, cwd=work, env=environment, capture_output=True, umask=umask, timeout=600)
    if completed.returncode not in accept:
        raise BuildCheckError(f'{" ".join(map(str, argv[1:3]))} failed ({completed.returncode}): '
                              + (completed.stderr or completed.stdout).decode(errors='replace').strip())
    return completed.stdout


def build_cli(engine, work, commit=TOOLCHAIN_COMMIT, *, cache_dir=None):
    """Build pinned source; component callers can explicitly reuse a local cache.

    The default package qualification path still builds a fresh CLI. Cached builds
    use fixed offline settings, declared target knobs, and the actual Go/compiler/
    linker bytes. Other toolchain/module integrity remains Go's trust boundary;
    this identity is not an independently reproduced compiler provenance proof.
    """
    if cache_dir is not None:
        # Lazy import: the cache seam imports source_fingerprint from this module.
        from scripts.engine_artifacts import build_once
        cache_dir = Path(cache_dir).resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)
        go = shutil.which('go')
        require(go is not None, 'cached component build requires Go on PATH')
        go = Path(go).resolve(strict=True)
        # Keep provider/authentication variables out of both compiler execution
        # and persisted identity. Stable compiler scratch paths allow reuse across
        # independent component work directories; no engine runtime uses them.
        home = cache_dir / '.compiler-home'
        home.mkdir(exist_ok=True)
        original_home = Path(os.environ.get('HOME', str(work)))
        original_gopath = os.environ.get('GOPATH', str(original_home / 'go')).split(os.pathsep)[0]
        environment = {key: os.environ[key] for key in (
            'GOOS', 'GOARCH', 'GOAMD64', 'GOARM', 'GOARM64', 'GO386', 'GOMIPS', 'GOMIPS64',
            'GOPPC64', 'GORISCV64', 'GOWASM', 'GOEXPERIMENT', 'GOFIPS140', 'GODEBUG', 'GOROOT')
            if key in os.environ}
        environment.update({'PATH': str(go.parent) + os.pathsep + '/usr/bin' + os.pathsep + '/bin',
            'HOME': str(home), 'LANG': 'C.UTF-8', 'TZ': 'UTC', 'GOENV': 'off', 'GOTOOLCHAIN': 'local',
            'GOSUMDB': 'off', 'GOPATH': str(cache_dir / '.compiler-gopath'),
            'GOMODCACHE': os.environ.get('GOMODCACHE', str(Path(original_gopath) / 'pkg' / 'mod')),
            'GOCACHE': str(cache_dir / '.compiler-cache'), **GO_ENV})
        settings = ('GOVERSION', 'GOOS', 'GOARCH', 'GOAMD64', 'GOARM', 'GOARM64', 'GO386',
                    'GOMIPS', 'GOMIPS64', 'GOPPC64', 'GORISCV64', 'GOWASM', 'GOEXPERIMENT',
                    'GOFIPS140', 'GOROOT', 'GOTOOLDIR')

        def digest(value):
            return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

        def compiler_identity():
            completed = subprocess.run([str(go), 'env', '-json', *settings], cwd=work,
                                       env=environment, capture_output=True, timeout=60)
            require(completed.returncode == 0, 'cannot inspect component Go toolchain')
            try:
                observed = json.loads(completed.stdout)
            except (ValueError, TypeError):
                raise BuildCheckError('Go toolchain inspection returned invalid JSON') from None
            require(isinstance(observed, dict) and set(observed) == set(settings)
                    and all(isinstance(v, str) for v in observed.values())
                    and all(observed[k] for k in ('GOVERSION', 'GOOS', 'GOARCH', 'GOROOT', 'GOTOOLDIR')),
                    'Go toolchain inspection omitted required settings')
            require((Path(observed['GOROOT']) / 'bin' / 'go').resolve(strict=True) == go,
                    'cached builds require the resolved GOROOT Go executable, not a wrapper')
            value = {'settings_sha256': digest(observed), 'version': observed['GOVERSION'],
                     'target_os': observed['GOOS'], 'target_arch': observed['GOARCH']}
            for name, path in [('go', go), ('compiler', Path(observed['GOTOOLDIR']) / 'compile'),
                               ('linker', Path(observed['GOTOOLDIR']) / 'link')]:
                path = path.resolve(strict=True)
                mode = path.stat().st_mode
                require(stat.S_ISREG(mode) and mode & 0o111, 'Go toolchain file must be a regular executable')
                hashed = hashlib.sha256()
                with path.open('rb') as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        hashed.update(block)
                value[name + '_sha256'] = hashed.hexdigest()
                value[name + '_mode'] = oct(stat.S_IMODE(mode))
                value[name + '_path_sha256'] = digest(str(path))
            return value

        compiler = compiler_identity()
        metadata = 'github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
        flags = f'-X {metadata}Commit={commit} -X {metadata}Dirty=false -X {metadata}SourceFingerprint={{fingerprint}}'
        identity = {'toolchain': compiler, 'flags': ['build', '-ldflags', flags, './cmd/agent-workflow'],
                    'environment': {'sha256': digest(environment)}}
        built = False

        def build_component(source, output):
            nonlocal built
            fingerprint = source_fingerprint(engine, commit, source)
            completed = subprocess.run([str(go), 'build', '-ldflags', flags.replace('{fingerprint}', fingerprint),
                                       '-o', str(output), './cmd/agent-workflow'], cwd=source,
                                      env=environment, capture_output=True, timeout=600)
            require(completed.returncode == 0, 'cached component go build failed: '
                    + completed.stderr.decode(errors='replace').strip())
            require(compiler_identity() == compiler, 'Go toolchain changed during component build')
            built = True

        binary = build_once(engine, commit, cache_dir, identity, build_component)
        if not built:
            require(compiler_identity() == compiler, 'Go toolchain changed during component cache lookup')
        return binary

    # Preserve fresh-build qualification behavior when no component cache is selected.
    engine = Path(engine)
    kind = subprocess.run(['git', '-C', str(engine), 'cat-file', '-t', commit + '^{commit}'],
                          capture_output=True).stdout.strip()
    require(kind == b'commit', f'{engine}: missing toolchain commit {commit}; fetch it into the clone first')
    archive = subprocess.run(['git', '-C', str(engine), 'archive', '--format=tar', commit],
                             capture_output=True, check=True).stdout
    source = work / 'agent-workflow source'
    with tarfile.open(fileobj=io.BytesIO(archive)) as stream:
        stream.extractall(source, filter='data')
    fingerprint = source_fingerprint(engine, commit, source)
    cli = work / 'bin' / 'agent-workflow'
    environment = {**os.environ, 'HOME': os.environ.get('HOME', str(work)), **GO_ENV}
    metadata = 'github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
    ldflags = f'-X {metadata}Commit={commit} -X {metadata}Dirty=false -X {metadata}SourceFingerprint={fingerprint}'
    completed = subprocess.run(['go', 'build', '-ldflags', ldflags, '-o', str(cli), './cmd/agent-workflow'], cwd=source,
                               env=environment, capture_output=True, timeout=600)
    require(completed.returncode == 0, 'go build failed (module cache and Go toolchain must be available '
            'offline): ' + completed.stderr.decode(errors='replace').strip())
    require(source_fingerprint(engine, commit, source) == fingerprint, 'archived source changed during build')
    return cli


def source_fingerprint(engine, commit, source):
    """Verify the archived Git tree and hash it in upstream release_lib's index order."""
    require(re.fullmatch(r'[0-9a-f]{40}', commit) is not None, 'build commit must be a full Git object ID')
    entries = subprocess.run(['git', '-C', str(engine), 'ls-tree', '-r', '-z', commit],
                             capture_output=True, check=True, timeout=60).stdout
    tracked = []
    for entry in entries.split(b'\0'):
        if not entry:
            continue
        metadata, name = entry.split(b'\t', 1)
        mode, kind, oid = metadata.split()
        require(kind == b'blob' and mode in (b'100644', b'100755'), 'unsupported archived source entry')
        tracked.append((mode + b' ' + oid + b' 0\t' + name, name, mode, oid))
    contents = tree(source)
    require(set(contents) == {name.decode() for _, name, _, _ in tracked}, 'archived source paths differ from Git tree')
    value = hashlib.sha256()
    for _, name, mode, oid in sorted(tracked):
        data, _ = contents[name.decode()]
        executable = bool((source / name.decode()).stat().st_mode & 0o111)
        actual_mode = b'100755' if executable else b'100644'
        blob = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest().encode()
        require(actual_mode == mode and blob == oid, 'archived source bytes or mode differ from Git tree')
        value.update(actual_mode + b'\0' + name + b'\0' + data + b'\0')
    return value.hexdigest()


def relocate(destination, mtime=None, *, source=package.ROOT):
    """A read-only project copy; mtime, when given, is applied to every file."""
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for directory, _, files in os.walk(destination):
        for name in files:
            if mtime is not None:
                os.utime(Path(directory) / name, (mtime, mtime))
            os.chmod(Path(directory) / name, os.stat(Path(directory) / name).st_mode & 0o555)
        os.chmod(directory, 0o555)
    return destination


def writable(root):
    for directory, _, _ in os.walk(root):
        os.chmod(directory, 0o755)


def tree(root):
    """{relative path: (bytes, executable)} of every regular file; links and special files reject."""
    files = {}
    for directory, names, entries in os.walk(root):
        names.sort()
        for name in names:  # os.walk lists a link to a directory here and never descends into it.
            require(not os.path.islink(Path(directory) / name), f'{Path(directory) / name}: not a regular file')
        for name in sorted(entries):
            path = Path(directory) / name
            mode = os.lstat(path).st_mode
            require(stat.S_ISREG(mode), f'{path}: not a regular file')
            files[path.relative_to(root).as_posix()] = (path.read_bytes(), bool(mode & stat.S_IXUSR))
    return files


def check_plugin(cli, root, work):
    output = run([str(cli), 'plugin', 'check', '--json', str(root)], work, accept=(0, 1))
    try:
        result = json.loads(output)
    except ValueError:
        raise BuildCheckError('plugin check printed no JSON report') from None
    require(result.get('passed') is True and result.get('diagnostics') == [],
            f'plugin check rejected {root}: {json.dumps(result.get("diagnostics"))}')


# This synthetic profile is a fixture contract, never a production policy allowlist.
FIXTURE_POLICY_PROFILE = 'fixture-local-claude-read-only-v1'
POLICY_CASES = {
    'config-explain-policy-recovery': 'explain',
    'config-change-policy-recovery': 'change',
    'preferences-change-policy-recovery': 'change',
    'onboard-policy-recovery': 'onboard',
}
POLICY_REJECTIONS = ('config-policy-missing-receipt', 'config-policy-broader-grant',
                     'config-policy-foreign-session')


def policy_fixture_evidence(cases):
    """Verify original controller identities in recovered installed-workflow outputs.

    Fixture data supplies the native response; the real engine must retain its
    typed receipt and expose it through the unchanged reusable workflow. This
    proves fixture control flow only, outside the Python host entry procedure.
    """
    indexed = {case['name']: case for case in cases}
    require(len(indexed) == len(cases), 'duplicate fixture case names')
    evidence = []
    grant = {'mode': 'read-only', 'provider': 'claude-sdk', 'profile': FIXTURE_POLICY_PROFILE,
             'native_tools': []}
    for name, mode in POLICY_CASES.items():
        case = indexed.get(name, {})
        calls = case.get('invocations', [])
        require(case.get('state') == 'succeeded' and case.get('invocation-count') == 1 and len(calls) == 1,
                f'{name}: policy recovery must retain one successful original turn')
        call = calls[0]
        require(call.get('uses') == 'agent/run' and call.get('phase') == 'execute' and call.get('call') == 1
                and call.get('runtime') == 'claude-sdk' and call.get('native-policy') == grant
                and call.get('requested-session', '') == '', f'{name}: original admitted native turn differs')
        for key in ('worker', 'invocation', 'session'):
            require(isinstance(call.get(key), str) and bool(call[key]), f'{name}: missing original {key}')
        outputs = case.get('outputs', {})
        active = outputs.get(mode)
        require(isinstance(active, dict) and all(value is None for key, value in outputs.items() if key != mode),
                f'{name}: wrong active mode output')
        policy = active.get('tool_policy')
        require(isinstance(policy, dict) and set(policy) == {'grant', 'agent', 'invocation_id',
                'task_attempt_id', 'session_fingerprint', 'formatting_tool'}, f'{name}: missing typed receipt')
        require(policy['grant'] == grant and policy['agent'] == call['worker']
                and active.get('agent') == call['worker'] and policy['invocation_id'] == call['invocation']
                and isinstance(policy['task_attempt_id'], str) and bool(policy['task_attempt_id'])
                and policy['session_fingerprint'] == hashlib.sha256(call['session'].encode()).hexdigest()
                and policy['formatting_tool'] is True, f'{name}: recovered controller receipt differs')
        structured = active.get('structured')
        required = {'explain': {'explanation', 'citations'},
                    'change': {'outcome', 'summary', 'operations', 'questions', 'resolutions'},
                    'onboard': {'sources', 'rules', 'facts', 'configuration', 'conflicts', 'gaps', 'outcome'}}[mode]
        require(isinstance(structured, dict) and set(structured) == required,
                f'{name}: business output is not separate from the receipt')
        try:
            original = json.loads(active.get('text', ''))
        except (TypeError, ValueError):
            raise BuildCheckError(f'{name}: missing original schema result') from None
        require(original == structured and active.get('schema_repair_count') == 0,
                f'{name}: schema result changed or was repaired')
        evidence.append({'case': name, 'mode': mode, 'executions': 1, 'profile': FIXTURE_POLICY_PROFILE,
                         'receipt_verified': True})
    for name in POLICY_REJECTIONS:
        case = indexed.get(name, {})
        calls = case.get('invocations', [])
        require(case.get('state') == 'needs_attention' and case.get('invocation-count') == 1
                and len(calls) == 1 and calls[0].get('native-policy') == grant,
                f'{name}: invalid receipt did not reach its original admitted turn')
        require(not any(isinstance(value, dict) and value.get('tool_policy') is not None
                        for value in case.get('outputs', {}).values()),
                f'{name}: invalid receipt escaped as verified policy')
    return evidence


def test_plugin(cli, root, work):
    """Run the real engine fixture runner; all boundaries remain scripted and credential free."""
    output = run([str(cli), 'plugin', 'test', '--json', str(root)], work, accept=(0, 1))
    try:
        result = json.loads(output)
    except ValueError:
        raise BuildCheckError('plugin test printed no JSON report') from None
    require(result.get('passed') is True and result.get('diagnostics') == []
            and result.get('evidence') == 'fixture-control-flow' and result.get('cases'),
            f'plugin test rejected {root}: {json.dumps(result.get("diagnostics"))}')
    require(all(case.get('passed') is True for case in result['cases']), 'plugin test contains a failed case')
    policy_fixture_evidence(result['cases'])
    return result


def build(cli, root, output, targets, work, umask):
    run([str(cli), 'plugin', 'build', '--target', targets, '--output', str(output), str(root)], work, umask)
    return output


def compare_builds(first, second):
    """Byte-for-byte identity of the reports, ZIP and the whole output trees."""
    report = json.loads((first / 'build.json').read_bytes())
    for name in ('SHA256SUMS', report['archive'], 'build.json'):
        require((first / name).read_bytes() == (second / name).read_bytes(), f'{name} differs between builds')
    left, right = tree(first), tree(second)
    require(left.keys() == right.keys(), 'build outputs list different files: '
            + str(sorted(left.keys() ^ right.keys())))
    changed = sorted(path for path in left if left[path] != right[path])
    require(not changed, 'build outputs differ in ' + str(changed))
    return report


def check_output(output, descriptor, source):
    """Checksums, ZIP and payload of one build against the descriptor and the source plugin root."""
    report = json.loads((output / 'build.json').read_bytes())
    name, version = descriptor['name'], descriptor['version']
    require((report.get('name'), report.get('version'), report.get('engine_version'), report.get('targets'),
             report.get('archive')) == (name, version, descriptor['engine-version'], sorted(descriptor['hosts']),
                                        f'{name}-{version}.zip'), 'build.json does not match the descriptor')
    files = tree(output)
    sums = {}
    for line in files.pop('SHA256SUMS')[0].decode().splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  (.+)', line)
        require(match and match[2] not in sums, 'malformed SHA256SUMS line ' + json.dumps(line))
        sums[match[2]] = match[1]
    require(set(sums) == set(files), 'SHA256SUMS does not cover exactly the build output: '
            + str(sorted(set(sums) ^ set(files))))
    for path, digest in sums.items():
        require(hashlib.sha256(files[path][0]).hexdigest() == digest, path + ': checksum mismatch')
    marketplace = {path: entry for path, entry in files.items() if path.startswith(name + '/')}
    require(set(files) - set(marketplace) == {'build.json', report['archive']},
            'unexpected file beside the marketplace: ' + str(sorted(set(files) - set(marketplace))))
    with zipfile.ZipFile(io.BytesIO(files[report['archive']][0])) as archive:
        members = {info.filename: archive.read(info) for info in archive.infolist() if not info.is_dir()}
    require(members == {path: entry[0] for path, entry in marketplace.items()},
            'the ZIP does not hold exactly the marketplace tree')
    prefix = f'{name}/plugins/{name}/'
    payload = {path[len(prefix):]: entry for path, entry in marketplace.items() if path.startswith(prefix)}
    require(set(marketplace) - {prefix + path for path in payload} == {f'{name}/{path}' for path in CATALOGS},
            'the marketplace holds files other than the payload and both host catalogs')
    check_payload(payload, source, descriptor)
    return report, payload


def generated_assets(descriptor):
    return (*GENERATED, *(f'dispatchers/{skill["name"]}.json' for skill in descriptor['skills']
                          if 'host-dispatcher' in skill))


def check_payload(payload, source, descriptor):
    """Payload minus the generated assets is exactly the declared closure, shipped unchanged."""
    closure = json.loads((source / dk_pr_fix.CLOSURE).read_bytes())['files']
    declared = set(closure) | {dk_pr_fix.CLOSURE}
    generated = set(generated_assets(descriptor))
    missing = sorted(generated - set(payload))
    require(not missing, 'generated assets missing from the payload: ' + str(missing))
    shipped = set(payload) - generated
    require(shipped == declared, 'payload differs from closure.json: undeclared '
            + str(sorted(shipped - declared)) + ', missing ' + str(sorted(declared - shipped)))
    rewritten = {package.DESCRIPTOR} | {skill['path'] for skill in descriptor['skills']}
    for path in sorted(declared):
        data, executable = payload[path]
        original = (source / path).read_bytes()
        require(executable == bool(os.stat(source / path).st_mode & stat.S_IXUSR), path + ': executable bit changed')
        if path not in rewritten:
            require(data == original, path + ': shipped bytes differ from the source')
        elif path != package.DESCRIPTOR:
            require(data.startswith(original), path + ': generated entry point drops the developer instructions')
    for skill in descriptor['skills']:
        if 'host-dispatcher' in skill:
            path = f'dispatchers/{skill["name"]}.json'
            try:
                actual = json.loads(payload[path][0])
            except ValueError:
                raise BuildCheckError(path + ': generated dispatcher record is not JSON') from None
            require(actual == package.dispatcher_manifest(source, skill, build_modes=True),
                    path + ': generated dispatcher record differs from captured runtime')
            require(not payload[path][1], path + ': generated dispatcher record is executable')
    # The regenerated descriptor keeps the identity and declares exactly the payload.
    text = payload[package.DESCRIPTOR][0].decode()
    for key in ('name', 'version', 'engine-version'):
        require(re.search(rf'^{key}: {re.escape(descriptor[key])}$', text, re.M),
                f'{package.DESCRIPTOR}: generated descriptor changed {key}')
    resources = re.search(r'^resources:\n((?:[ ]+- .+\n?)*)', text, re.M)
    require(resources, f'{package.DESCRIPTOR}: generated descriptor has no resource list')
    listed = {line.strip()[2:] for line in resources[1].splitlines()}
    files = set(payload) - {package.DESCRIPTOR}
    parents = {str(parent) for path in files for parent in PurePosixPath(path).parents if str(parent) != '.'}
    require(files <= listed <= files | parents, f'{package.DESCRIPTOR}: generated resources differ from the payload')


def verify(cli, work, output=None):
    """Check and build two relocated read-only copies; returns a summary or raises BuildCheckError."""
    work = Path(work)
    staged = runtime_package.stage(work / 'staged source')
    first = relocate(work / 'first copy' / 'cf workflows', source=staged)
    second = relocate(work / 'second copy' / 'plugin root', mtime=1, source=staged)
    try:
        source = package.check(first)
        outputs = []
        fixture_projects = []
        for number, (root, targets, umask) in enumerate(((first, 'codex,claude', 0o022),
                                                         (second, 'claude,codex', 0o077)), 1):
            require(package.check(root)['closure_digest'] == source['closure_digest'], 'relocated copy differs')
            check_plugin(cli, root, work)
            legacy = relocate(root.parent / 'workflow fixture project', source=package.ROOT,
                              mtime=1 if number == 2 else None)
            fixture_projects.append((legacy, package.check(legacy)['closure_digest']))
            fixtures = test_plugin(cli, legacy, work)
            outputs.append(build(cli, root, work / f'build output {number}', targets, work, umask))
        report = compare_builds(*outputs)
        _, payload = check_output(outputs[0], source['descriptor'], first)
        for root in (first, second):
            require(package.check(root)['closure_digest'] == source['closure_digest'], 'the build changed the source')
        for root, digest in fixture_projects:
            require(package.check(root)['closure_digest'] == digest, 'fixtures changed the source project')
        if output is not None:
            shutil.copytree(outputs[0], output)
    finally:
        writable(first.parent.parent)
    return {'schema_version': 1, 'kind': 'package_build_check', 'toolchain_commit': TOOLCHAIN_COMMIT,
            'released': False, 'targets': report['targets'], 'engine_version': report['engine_version'],
            'closure_digest': source['closure_digest'], 'source_digest': report['source_digest'],
            'package_digest': report['package_digest'], 'payload_files': len(payload),
            'generated': list(generated_assets(source['descriptor'])), 'fixture_cases': len(fixtures['cases']),
            'fixture_evidence': fixtures['evidence'], 'fixture_project': 'source-workflows',
            'fixture_policy': policy_fixture_evidence(fixtures['cases']),
            'fixture_helpers': [
                {'case': case['name'], 'executions': case['invocation-count'],
                 'operations': [call['input']['operation'] for call in case.get('invocations', [])
                                if call['uses'] == 'action-v1' and call['phase'] == 'execute'],
                 'recovery': [call['phase'] for call in case.get('invocations', [])
                              if call['phase'] in ('reconcile', 'validate_checkpoint')]}
                for case in fixtures['cases'] if any(call.get('uses') == 'action-v1'
                                                   for call in case.get('invocations', []))]}


def installed_configuration_gate(environment):
    """All eight fresh cases, each with its own unchanged fixture deadline.

    The aggregate has at most eight 480-second outer waits, including cleanup;
    no case shares a remainder or resets its 300-second local deadline.
    """
    for method in CONFIGURATION_METHODS:
        completed = subprocess.run([sys.executable, '-B', '-m', 'unittest',
            'test_installed_configuration_engine_runtime.InstalledConfigurationEngine.' + method],
            cwd=ROOT, env=environment, capture_output=True, timeout=480)
        evidence = (completed.stderr + completed.stdout).decode(errors='replace')
        require(completed.returncode == 0, 'installed configuration fixture failed: ' + evidence)
        require(re.search(r'^Ran 1 test in ', evidence, re.M) and 'skipped' not in evidence,
                'installed configuration fixture must execute without skips: ' + evidence)
    return {'installed_configuration_tests': len(CONFIGURATION_METHODS),
            'installed_configuration_cases': list(CONFIGURATION_METHODS)}


def main_host_jobs(environment):
    value = environment.get('CF_MAIN_HOST_JOBS', '1')
    require(value in ('1', '2'), 'CF_MAIN_HOST_JOBS must be 1 or 2')
    return int(value)


def installed_main_gate(environment, engine, work, cli):
    """Each generated host executes the full default root with its own 3600s bound."""
    jobs = main_host_jobs(environment)
    completed = subprocess.run([sys.executable, '-B', '-m', 'unittest',
        'tests.test_main_fixture_reports.NativeReports.test_full_default_reports_finish_and_invalidate_only_on_real_findings'],
        cwd=ROOT, env=environment, capture_output=True, timeout=60)
    evidence = (completed.stderr + completed.stdout).decode(errors='replace')
    require(completed.returncode == 0 and re.search(r'^Ran 1 test in ', evidence, re.M)
            and 'skipped' not in evidence, 'full main synthetic report acceptance failed: ' + evidence)
    from tests.test_installed_main_engine_runtime import build_controller
    _, controller = build_controller(engine, work, cli=cli)
    fixture_environment = {**environment, 'CF_MAIN_CONTROLLER': str(controller),
        'CF_MAIN_CONTROLLER_RECEIPT_SHA256': hashlib.sha256(controller.with_suffix('.json').read_bytes()).hexdigest()}
    if os.environ.get('CF_MAIN_ARTIFACTS'):
        artifacts = Path(os.environ['CF_MAIN_ARTIFACTS']).resolve()
        artifacts.mkdir(parents=True, exist_ok=True)
        fixture_environment['CF_MAIN_ARTIFACTS'] = str(artifacts)
    methods = ('test_codex_full_default_main_original_root', 'test_claude_full_default_main_original_root')
    def run_host(method):
        completed = subprocess.run([sys.executable, '-B', '-m', 'unittest',
            'tests.test_installed_main_engine_runtime.InstalledMainEngine.' + method],
            cwd=ROOT, env=fixture_environment, capture_output=True, timeout=3780)
        evidence = (completed.stderr + completed.stdout).decode(errors='replace')
        require(completed.returncode == 0, 'installed full main fixture failed: ' + evidence)
        require(re.search(r'^Ran 1 test in ', evidence, re.M) and 'skipped' not in evidence,
                'installed full main fixture must execute without skips: ' + evidence)
    if jobs == 1:
        for method in methods:
            run_host(method)
    else:
        # Only subprocess waits share threads. Each unittest process owns its
        # workspace, root deadline and controller cleanup. Join both bounded
        # workers on failure rather than abandoning a running controller.
        with ThreadPoolExecutor(max_workers=jobs) as executor:
            pending = [executor.submit(run_host, method) for method in methods]
            for finished in as_completed(pending):
                finished.result()
    return {'installed_main_tests': len(methods), 'installed_main_cases': list(methods),
            'installed_main_report_tests': 1, 'installed_main_host_jobs': jobs}


def main(engine, commit=TOOLCHAIN_COMMIT, output=None):
    jobs = main_host_jobs(os.environ)
    if output is not None:
        output = Path(output).absolute()
        require(not output.exists(), f'{output}: output must not exist')
    with tempfile.TemporaryDirectory(prefix='cf package build ') as temp:
        work = Path(temp)
        try:
            cli = build_cli(engine, work, commit)
            summary = verify(cli, work)
            # These cases derive real supplied-skill specializations through
            # source preflight, then run their unchanged entry graphs. Fixtures
            # are added only to disposable copies, never release payloads.
            environment = {'PATH': os.environ.get('PATH', ''), 'HOME': str(work / 'home'),
                           'PYTHONPATH': os.pathsep.join((str(ROOT / 'tests/unit'), str(ROOT / 'tests/integration'), str(ROOT / 'tests'))), 'CF_SKILL_ENGINE': str(cli), 'CF_ASSESS_ENGINE': str(cli),
                           'CF_CONFIG_ENGINE': str(cli), 'CF_REVIEW_SKILL_ENGINE': str(cli), 'CF_PLAN_ENGINE': str(cli),
                           'CF_MAIN_HOST_JOBS': str(jobs)}
            completed = subprocess.run([
                sys.executable, '-B', '-m', 'unittest',
                'test_skill_installation_runtime.Specialization.test_engine_runs_selected_skill_and_plain_sibling_with_completed_recovery'],
                cwd=ROOT, env=environment, capture_output=True, timeout=180)
            require(completed.returncode == 0, 'supplied-skill fixtures failed: '
                    + (completed.stderr + completed.stdout).decode(errors='replace'))
            summary['supplied_skill_fixture_cases'] = 5
            completed = subprocess.run([
                sys.executable, '-B', '-m', 'unittest',
                'test_assessment_engine_runtime.EngineFixtures.test_static_assessment_graphs_keep_receipts_and_answers_on_reopen'],
                cwd=ROOT, env=environment, capture_output=True, timeout=180)
            require(completed.returncode == 0, 'internal assessment fixtures failed: '
                    + (completed.stderr + completed.stdout).decode(errors='replace'))
            summary['internal_assessment_fixture_cases'] = 4
            completed = subprocess.run([
                sys.executable, '-B', '-m', 'unittest',
                'test_configuration_engine_runtime.EngineFixtures.test_static_configuration_modes_retain_original_controller_receipts'],
                cwd=ROOT, env=environment, capture_output=True, timeout=180)
            require(completed.returncode == 0, 'internal configuration fixtures failed: '
                    + (completed.stderr + completed.stdout).decode(errors='replace'))
            summary['internal_configuration_fixture_cases'] = 4
            completed = subprocess.run([
                sys.executable, '-B', '-m', 'unittest',
                'test_review_skill_installation_runtime.ReviewFixtures.test_engine_review_checks_independent_dispatch_and_selected_skill_recovery'],
                cwd=ROOT, env=environment, capture_output=True, timeout=180)
            require(completed.returncode == 0, 'incoming-review supplied-skill fixtures failed: '
                    + (completed.stderr + completed.stdout).decode(errors='replace'))
            summary['incoming_review_skill_fixture_cases'] = 4
            completed = subprocess.run([
                sys.executable, '-B', '-m', 'unittest',
                'test_plan_admission_engine_runtime.EngineFixtures.test_recorded_cli_binds_parameterized_leaves_and_keeps_runtime_branches_pending'],
                cwd=ROOT, env=environment, capture_output=True, timeout=180)
            require(completed.returncode == 0, 'captured native-plan fixtures failed: '
                    + (completed.stderr + completed.stdout).decode(errors='replace'))
            summary['native_plan_fixture_cases'] = 11
            completed = subprocess.run([
                sys.executable, '-B', '-m', 'unittest',
                'test_installed_dispatch_engine_runtime.InstalledDispatcherEngine'],
                cwd=ROOT, env=environment, capture_output=True, timeout=180)
            require(completed.returncode == 0, 'installed pure-entry fixtures failed: '
                    + (completed.stderr + completed.stdout).decode(errors='replace'))
            evidence = (completed.stderr + completed.stdout).decode(errors='replace')
            require(re.search(r'^Ran 4 tests in ', evidence, re.M) and 'skipped' not in evidence,
                    'installed pure-entry fixtures must execute all four tests without skips: ' + evidence)
            summary['installed_dispatch_tests'] = 4
            summary['installed_dispatch_fixture_cases'] = 18
            completed = subprocess.run([
                sys.executable, '-B', '-m', 'unittest',
                'test_installed_plans_engine_runtime.InstalledProspectivePlans'],
                cwd=ROOT, env=environment, capture_output=True, timeout=180)
            evidence = (completed.stderr + completed.stdout).decode(errors='replace')
            require(completed.returncode == 0, 'installed prospective-plan fixtures failed: ' + evidence)
            require(re.search(r'^Ran 2 tests in ', evidence, re.M) and 'skipped' not in evidence,
                    'installed prospective-plan fixtures must execute both tests without skips: ' + evidence)
            summary['installed_prospective_tests'] = 2
            summary['installed_prospective_fixture_cases'] = 42
            # Each method owns a fresh local deadline and its controller cleanup.
            # Give each a separate outer process bound, never a shared remainder.
            for method in (
                    'test_both_hosts_complete_reopen_and_restart_without_another_provider_turn',
                    'test_assertion_cleanup_stops_cold_started_replacement_after_tracked_process_exits'):
                completed = subprocess.run([
                    sys.executable, '-B', '-m', 'unittest',
                    'test_installed_session_engine_runtime.InstalledSessionEngine.' + method],
                    cwd=ROOT, env=environment, capture_output=True, timeout=480)
                require(completed.returncode == 0, 'installed session fixture failed: '
                        + (completed.stderr + completed.stdout).decode(errors='replace'))
                evidence = (completed.stderr + completed.stdout).decode(errors='replace')
                require(re.search(r'^Ran 1 test in ', evidence, re.M) and 'skipped' not in evidence,
                        'installed session fixture must execute without skips: ' + evidence)
            summary['installed_session_tests'] = 2
            summary['installed_session_fixture_cases'] = 3
            for method in (
                    'test_actual_acceptance_reuse_and_restart_codex_host',
                    'test_actual_rejection_has_no_target_claude_host',
                    'test_actual_question_revised_proposal_claude_host'):
                completed = subprocess.run([
                    sys.executable, '-B', '-m', 'unittest',
                    'test_installed_semantic_engine_runtime.InstalledSemanticEngine.' + method],
                    cwd=ROOT, env=environment, capture_output=True, timeout=480)
                evidence = (completed.stderr + completed.stdout).decode(errors='replace')
                require(completed.returncode == 0, 'installed semantic fixture failed: ' + evidence)
                require(re.search(r'^Ran 1 test in ', evidence, re.M) and 'skipped' not in evidence,
                        'installed semantic fixture must execute without skips: ' + evidence)
            summary['installed_semantic_tests'] = 3
            summary.update(installed_configuration_gate(environment))
            summary.update(installed_main_gate(environment, engine, work, cli))
            if output is not None:
                shutil.copytree(work / 'build output 1', output)
            return summary
        finally:
            writable(work)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--agent-workflow', required=True, type=Path,
                        help='local agent-workflow clone that contains the toolchain commit')
    parser.add_argument('--output', type=Path, help='retain the verified build in a new directory')
    args = parser.parse_args()
    try:
        print(json.dumps(main(args.agent_workflow, output=args.output), indent=2))
    except (BuildCheckError, package.PackageError, OSError) as error:
        print(json.dumps({'schema_version': 1, 'kind': 'package_build_check', 'error': str(error)}, indent=2))
        sys.exit(1)
