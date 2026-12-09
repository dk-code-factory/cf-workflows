"""Validate original repository draft proofs within the live caller deadline."""
import re
import hashlib

from . import admission


def check_proof(value):
    """The host accepts coordinates, never requested paths, draft text or readiness."""
    admission.fields(value, 'repository_drafting', ('version', 'kind', 'plan', 'completion_operation',
        'plan_fingerprint', 'logical_run', 'target_digest', 'input_digest', 'reports'))
    admission.require(type(value['version']) is int and value['version'] == 1 and
        value['kind'] == 'repository-drafting-public-proof-v1' and
        isinstance(value['plan'], str) and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', value['plan']) and
        all(isinstance(value[k], str) and admission.SHA256.fullmatch(value[k]) for k in
            ('completion_operation', 'plan_fingerprint', 'target_digest', 'input_digest')) and
        isinstance(value['logical_run'], str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value['logical_run']) and
        isinstance(value['reports'], list) and len(value['reports']) == 1 and
        all(isinstance(ref, str) and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', ref)
            for ref in value['reports']), 'repository_drafting', 'closed original completion proof differs')
    return value


def _reader_process(argv, payload, *, workspace, environment, end_ns):
    """One fixed reader group, stopped while its leader is still reserved.

    The fixed source-owned reader and its read-only Git children never detach.
    The outer dispatcher guardian remains independent; this owner uses only the
    original absolute caller end and never manufactures a cleanup duration.
    """
    import os
    import selectors
    import signal
    import subprocess
    import time

    now = lambda: time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    remaining = end_ns - now()
    if remaining <= 0:
        raise TimeoutError('original caller end elapsed before reader start')
    # Reserve part of the SAME remainder for final stop/reap, not a renewed end.
    work_end = end_ns - min(100_000_000, remaining // 4)
    selector = selectors.DefaultSelector()
    try:
        if now() >= work_end:
            raise TimeoutError('original caller end elapsed before reader start')
        child = subprocess.Popen(argv, cwd=workspace, env=environment, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True, start_new_session=True)
    except BaseException:
        selector.close()
        raise
    primary = None
    output, errors = bytearray(), bytearray()
    try:
        for stream in (child.stdin, child.stdout, child.stderr):
            os.set_blocking(stream.fileno(), False)
        selector.register(child.stdin, selectors.EVENT_WRITE, 'input')
        selector.register(child.stdout, selectors.EVENT_READ, output)
        selector.register(child.stderr, selectors.EVENT_READ, errors)
        position = 0
        while selector.get_map():
            left = (work_end - now()) / 1_000_000_000
            if left <= 0:
                raise TimeoutError('original caller end reached while reading original draft')
            for key, _ in selector.select(left):
                stream = key.fileobj
                if key.data == 'input':
                    sent = os.write(stream.fileno(), payload[position:position + (64 << 10)])
                    position += sent
                    if position == len(payload):
                        selector.unregister(stream)
                        stream.close()
                else:
                    data = os.read(stream.fileno(), 64 << 10)
                    if not data:
                        selector.unregister(stream)
                        stream.close()
                    else:
                        key.data.extend(data)
                        if len(key.data) > 1 << 20:
                            raise ValueError('original reader output exceeds byte bound')
        while os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
            if now() >= work_end:
                raise TimeoutError('original caller end reached before reader exit')
            time.sleep(min(.001, (work_end - now()) / 1_000_000_000))
    except BaseException as error:
        primary = error
    finally:
        selector.close()
        # Popen.poll/wait has not reaped this leader. Its PGID cannot have been
        # recycled, including when waitid observed an already-exited leader.
        cleanup_errors = []
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except BaseException as error:
            cleanup_errors.append(error)
        for stream in (child.stdin, child.stdout, child.stderr):
            try:
                stream.close()
            except BaseException as error:
                cleanup_errors.append(error)
        try:
            left = (end_ns - now()) / 1_000_000_000
            if left <= 0:
                raise TimeoutError('original caller end elapsed during reader stop/reap')
            child.wait(timeout=left)
        except BaseException as error:
            cleanup_errors.append(error)
        for cleanup in cleanup_errors:
            if primary is None:
                primary = cleanup
            else:
                primary.add_note('original reader cleanup also failed: ' + type(cleanup).__name__)
    if primary is not None:
        raise primary
    if child.returncode:
        raise ValueError('original read-only draft validation refused')
    return bytes(output)


class _CapturedReader:
    """One private capture/deadline/configuration boundary for both proof families."""
    def __init__(self, transport):
        from pathlib import Path
        from . import derived_package, dk_pr_fix, installed_workflow_state
        transport.caller_end_ns()  # Missing/expired/foreign authority precedes I/O.
        scope = transport.context['scope']
        workspace = Path(scope['workspace'])
        admission.require(workspace == Path(transport.roots['repository']).resolve(strict=True),
                          'repository_drafting', 'reader workspace differs from captured scope')
        workflow = transport._repository_workflow
        root = Path(workflow['intent']['derived_root'])
        identity = transport.engine.package_identity(root=str(root))
        admission.require(identity == transport.identity, 'repository_drafting', 'captured original package changed')
        dk_pr_fix.verify_installation(root)
        reservation = derived_package.read(transport.retained_root / 'workflows' / (transport.request_key + '.json'))
        installed_workflow_state.validate(reservation, transport.retained_root, scope)
        config = admission.read_file(workspace, 'agents.yml', 'engine_configuration')
        admission.require(reservation['workflow'] == workflow and
            hashlib.sha256(config).hexdigest() ==
                reservation['binding']['pure']['config_sha256'],
            'repository_drafting', 'original current engine configuration differs')
        before = derived_package._files(root)
        self.transport, self.workspace, self.workflow = transport, workspace, workflow
        self.root, self.identity, self.config, self.before = root, identity, config, before

    def read(self, helper_name, kind, proof, repository, *, process=None):
        import os
        import sys
        from . import dk_pr_fix
        transport, root, workspace, before = self.transport, self.root, self.workspace, self.before
        relative = 'workflows/helpers/' + helper_name
        admission.require(relative in before[0], 'repository_drafting', 'captured original reader is missing')
        namespace = dk_pr_fix.state_namespace(dk_pr_fix.state_home(), workspace,
                                             repository=repository)
        admission.require(all(dk_pr_fix._disjoint(namespace, p) for p in (workspace, root)),
                          'repository_drafting', 'reader state overlaps captured source')
        environment = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1', 'CF_WORKFLOWS_STATE': str(namespace),
            'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0'}
        # Preserve only the original local guidance/config locations, no Python or
        # loader overrides and no provider/credential environment.
        for key in ('HOME', 'XDG_CONFIG_HOME', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM'):
            if key in os.environ:
                environment[key] = os.environ[key]
        payload = admission.canonical({'version': 1, 'kind': kind,
            'request': self.workflow['intent']['inputs']['request'], 'proof': proof})
        admission.require(len(payload) <= 1 << 20, 'repository_drafting', 'reader input exceeds bound')
        raw = (process or _reader_process)([sys.executable, '-B', str(root / relative)], payload,
            workspace=str(workspace), environment=environment, end_ns=transport.caller_end_ns())
        value = admission.load_json(raw)
        admission.fields(value, 'repository_drafting.reader', ('version', 'kind', 'result', 'landlock_abi'))
        admission.require(type(value['version']) is int and value['version'] == 1 and
            value['kind'] == kind and type(value['landlock_abi']) is int and value['landlock_abi'] >= 3,
            'repository_drafting.reader', 'original kernel reader evidence differs')
        return value['result']

    def finish(self):
        from . import derived_package
        transport, root, workspace = self.transport, self.root, self.workspace
        identity, config, before = self.identity, self.config, self.before
        admission.require(derived_package._files(root) == before and
            admission.read_file(workspace, 'agents.yml', 'engine_configuration') == config and
            transport.engine.package_identity(root=str(root)) == identity,
            'repository_drafting', 'captured original source changed during read')
        transport.caller_end_ns()


def current_draft(transport, proof):
    """Read the original read-only drafting proof through its captured package."""
    proof = check_proof(proof)
    reader = _CapturedReader(transport)
    target = transport.context['request']['inputs']['request']
    # The original read-only issue producer removes an explicit empty grant
    # map. Normalize that exact no-authority spelling for the same target.
    if (transport.contract.entry == 'dk-issue' and target.get('authorizations') == {}
            and reader.workflow['intent']['inputs']['permissions'] == {}):
        target = {key: value for key, value in target.items() if key != 'authorizations'}
    expected_target = {'version': 1, 'kind': 'repository_drafting', 'entry': transport.contract.entry,
        'repository': target['repository'], 'request': target, 'request_digest': admission.digest(target)}
    admission.require(proof['target_digest'] == admission.digest(expected_target),
        'repository_drafting', 'original draft proof belongs to another entry or request')
    observed = reader.read('repository_drafting_read.py', 'repository-drafting-reader-v1', proof,
                           target['repository'])
    result = admission.fields(observed, 'repository_drafting.result',
        ('complete','ready','clean_review','provisional','local_draft','repository','logical_run','plan','reports','proof'))
    admission.require(all(type(result[k]) is bool and result[k] is expected for k, expected in
        (('complete',True),('ready',False),('clean_review',False),('provisional',False))) and
        admission.canonical(result['proof']) == admission.canonical(proof) and
        result['repository'] == target['repository'] and result['logical_run'] == proof['logical_run'] and
        ('logical_run' not in target or result['logical_run'] == target['logical_run']) and
        result['plan'] == proof['plan'] and result['reports'] == proof['reports'] and
        isinstance(result['local_draft'], dict), 'repository_drafting.result', 'original current draft association differs')
    reader.finish()
    return result
