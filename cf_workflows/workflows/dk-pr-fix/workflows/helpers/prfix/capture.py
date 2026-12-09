"""One-shot, bounded Git/GitHub observations for the portable PR application.

This module never launches a provider, selects a workflow stage or writes Git.
The caller owns storage of ``GitHub.last_capture`` as immutable evidence.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context

import hashlib
import math
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import time
from urllib.parse import parse_qsl, quote, unquote_plus, urlencode, urlsplit

from .core import GENERATED, LEGACY_FORMAT, bounded_json, canonical, digest, ledger_path, state_directory


MAX_OUTPUT = 16 << 20
MAX_STDERR = 1 << 20
MAX_PAGES = 100
MAX_FILES = 10000
MAX_FILE_BYTES = 64 << 20
SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$")
REPO_PART = re.compile(r"^[A-Za-z0-9_.-]+$")
CI_OPTIONS = ("ci", "ci_timeout_seconds", "ci_classifications", "ci_exceptions")
# Settings that shape only finding publication text (findings.py); they never bind analysis.
PUBLICATION_SETTINGS = ("include_summary", "request_changes")


def _text(value, label):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(label + " requires nonempty text")
    value.encode("utf-8", errors="strict")
    return value


def identity(raw):
    """Require canonical HTTPS identities; never derive API routes from URLs."""
    parsed = urlsplit(_text(raw, "PR URL"))
    parts = parsed.path.strip("/").split("/")
    if (parsed.scheme != "https" or parsed.netloc != parsed.hostname
            or not HOST.fullmatch(parsed.hostname or "") or parsed.query
            or parsed.fragment or "%" in parsed.path or len(parts) != 4
            or parts[2] != "pull" or not parts[3].isdigit()
            or int(parts[3]) <= 0 or str(int(parts[3])) != parts[3]
            or parsed.path != "/" + "/".join(parts)
            or any(not REPO_PART.fullmatch(p) or p in (".", "..")
                   for p in parts[:2])):
        raise ValueError("canonical HTTPS PR URL required")
    host, owner, name = parsed.hostname.lower(), parts[0].lower(), parts[1].lower()
    repository = host + "/" + owner + "/" + name
    return {"url": "https://" + repository + "/pull/" + parts[3],
            "host": host, "owner": owner, "name": name,
            "number": int(parts[3]), "repository": repository}


def _identity(value):
    expected = identity(value["url"])
    if value != expected:
        raise ValueError("PR identity fields differ from canonical URL")
    return expected


def _positive(value, label):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(label + " requires a positive integer")
    return value


def _kill_process_group(child):
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        # macOS can report EPERM for a group containing only an exited,
        # unreaped child. Preserve the original transport failure in that case,
        # but never suppress denied cleanup while the child is still running.
        if child.poll() is None:
            raise


def _route(method, value):
    """Keep API paths literal; permit only the CI learner's encoded query."""
    error = "relative GitHub API route required"
    if method not in ("GET", "POST", "PATCH", "PUT", "DELETE"):
        raise ValueError("unsupported GitHub method")
    if (not isinstance(value, str) or not value or value.startswith(("/", "-"))
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
            or any(c in value for c in ("\\", "#")) or "//" in value):
        raise ValueError(error)
    path, separator, query = value.partition("?")
    if (urlsplit(value).scheme or "%" in path
            or any(part in (".", "..") for part in path.split("/"))):
        raise ValueError(error)
    if path != "search/issues":
        if "%" in value:
            raise ValueError(error)
        return
    try:
        if method != "GET" or not separator or len(value.encode("utf-8")) > 16384:
            raise ValueError(error)
        pairs = query.split("&")
        if (not 1 <= len(pairs) <= 3 or not pairs[0].startswith("q=")
                or len(pairs) > 1 and pairs[1] != "per_page=100"
                or len(pairs) > 2 and not re.fullmatch(r"page=[1-9][0-9]*", pairs[2])
                or len(pairs) > 2 and int(pairs[2][5:]) > MAX_PAGES):
            raise ValueError(error)
        encoded = pairs[0][2:]
        if (not encoded.isascii() or re.search(r"%(?![0-9A-F]{2})", encoded)):
            raise ValueError(error)
        decoded = unquote_plus(encoded, encoding="utf-8", errors="strict")
        if (len(decoded.encode("utf-8")) > 4096 or encoded not in
                (quote(decoded, safe=""), urlencode({"q": decoded})[2:])):
            raise ValueError(error)
        match = re.fullmatch(r'repo:([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+) is:issue is:open "([^\s"\\%#\x00-\x1f\x7f]+)"', decoded)
        if (not match or any(part in (".", "..") or part != part.lower()
                             for part in match.group(1, 2))):
            raise ValueError(error)
    except (UnicodeError, ValueError):
        raise ValueError(error) from None


class CommandFailed(RuntimeError):
    """A nonzero exit. Keeps the bounded standard output, never standard error."""

    def __init__(self, program, code, stdout):
        super().__init__(program + " exited with status " + str(code))
        self.code = code
        self.stdout = stdout


class HTTPFailure(RuntimeError):
    """A GitHub write answered with an HTTP error status.

    ``status`` is the exact status line code and ``body`` the decoded JSON
    object, or ``None`` when the body was not one. Response headers are dropped.
    The transport classifies nothing; publication policy decides whether a
    failure is conclusive.
    """

    def __init__(self, status, body):
        super().__init__("GitHub write failed with HTTP status " + str(status))
        self.status = status
        self.body = body


_STATUS = re.compile(r"HTTP/[0-9](?:\.[0-9])? ([1-5][0-9]{2})(?: [^\r\n]*)?")


def _included(raw):
    """Split ``gh api --include`` output into its exact status and body."""
    parts = re.split(r"\r?\n\r?\n", raw.decode("utf-8", errors="strict"), maxsplit=1)
    status = _STATUS.fullmatch(parts[0].splitlines()[0]) if parts[0] else None
    if status is None:
        raise ValueError("malformed GitHub response status")
    # Headers without a following blank line mean an empty body.
    return int(status.group(1)), parts[1] if len(parts) == 2 else ""


_READ_END = ContextVar('ordinary_original_read_end', default=None)


@contextmanager
def _read_deadline(end):
    """Private original absolute end; nested reads cannot add time allowance."""
    if type(end) not in (int, float) or not math.isfinite(end):
        raise ValueError('invalid original read deadline')
    previous = _READ_END.get()
    clipped = min(end, previous) if previous is not None else end
    if clipped <= time.monotonic():
        raise TimeoutError('original read deadline expired')
    token = _READ_END.set(clipped)
    try:
        yield
        if time.monotonic() >= clipped:
            raise TimeoutError('original read deadline expired')
    finally:
        _READ_END.reset(token)


def _submit_read(pool, function, *args):
    if _READ_END.get() is None:
        return pool.submit(function, *args)
    # One independent Context per branch; never enter one Context concurrently.
    return pool.submit(copy_context().run, function, *args)


def run(root, argv, data=None, *, timeout=60, limit=MAX_OUTPUT, env=None, export_deadline=False, original_end=None):
    """Bound both pipes while the process runs, including diagnostic output.

    Reading after ``communicate`` would only discover an oversized result after
    allocating it. Separate process groups also bound a failed gh credential
    subprocess; the enclosing container guardian remains the lifetime owner.
    """
    if not argv or any(not isinstance(a, str) or "\0" in a for a in argv):
        raise ValueError("invalid command arguments")
    if data is not None and len(data) > 1 << 20:
        raise ValueError("command input exceeds 1 MiB")
    # One existing command end, shared with a bounded child journal waiter.
    from . import issue_deadline
    deadline = min(time.monotonic() + timeout, issue_deadline.end() or float('inf'))
    issue_deadline.remaining(timeout)
    if original_end is not None:
        if type(original_end) not in (int, float) or not math.isfinite(original_end) or original_end <= time.monotonic():
            raise TimeoutError("original command deadline elapsed")
        deadline = min(deadline, original_end)
    active_end = _READ_END.get()
    if active_end is not None:
        deadline = min(deadline, active_end)
        if deadline <= time.monotonic():
            raise TimeoutError('original read deadline expired before command: ' + argv[0])
    if export_deadline:
        env = dict(os.environ if env is None else env)
        env["CF_WORKFLOWS_COMMAND_DEADLINE_NS"] = str(int(deadline * 1000000000))
    if original_end is not None and deadline <= time.monotonic():
        raise TimeoutError('original read deadline expired before command: ' + argv[0])
    with subprocess.Popen(argv, cwd=root, stdin=subprocess.PIPE if data is not None
                          else subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, start_new_session=True, env=env) as child:
        return _bounded_output(child, data, limit, deadline)


def _bounded_output(child, data, limit, deadline, *, lifetime=None):
    # Only _run_original_helper supplies the concrete private lifetime object.
    if lifetime is not None and type(lifetime) is not _OriginalHelperLifetime:
        raise ValueError('invalid original helper lifetime')
    streams = {child.stdout: (bytearray(), limit),
               child.stderr: (bytearray(), MAX_STDERR)}
    selector = selectors.DefaultSelector()
    pending = memoryview(data or b"")
    completed = False
    try:
        for stream in streams:
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ)
        if child.stdin is not None:
            os.set_blocking(child.stdin.fileno(), False)
            if pending:
                selector.register(child.stdin, selectors.EVENT_WRITE)
            else:
                child.stdin.close()
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("command deadline exceeded: " + child.args[0])
            for key, events in selector.select(min(remaining, 1)):
                stream = key.fileobj
                if events & selectors.EVENT_WRITE:
                    try:
                        count = os.write(stream.fileno(), pending[:65536])
                    except BrokenPipeError:
                        count = len(pending)
                    pending = pending[count:]
                    if not pending:
                        selector.unregister(stream)
                        stream.close()
                    continue
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    selector.unregister(stream)
                    continue
                output, bound = streams[stream]
                if len(output) + len(chunk) > bound:
                    raise ValueError("command output exceeds retained limit: " + child.args[0])
                output.extend(chunk)
        code = child.wait(timeout=max(.001, deadline - time.monotonic()))
        if code:
            # Avoid copying credential-bearing gh diagnostics into durable
            # application state. The enclosing runtime owns redaction.
            raise CommandFailed(child.args[0], code, bytes(streams[child.stdout][0]))
        if lifetime is not None and time.monotonic() >= deadline:
            raise TimeoutError('original helper deadline expired before response')
        completed = True
        return bytes(streams[child.stdout][0])
    finally:
        selector.close()
        if lifetime is not None:
            # The existing engine guardian must survive to kill/reap its worker
            # AND adopted nested sessions. Closing its private lifetime pipe is
            # cancellation; killing the guardian first would abandon ownership.
            lifetime.close()
            child.wait(timeout=5)
        elif not completed or child.poll() is None:
            _kill_process_group(child)
            child.wait(timeout=5)


class _OriginalHelperLifetime:
    def __init__(self, writer):
        self.writer = writer

    def close(self):
        if self.writer is not None:
            writer, self.writer = self.writer, None
            os.close(writer)


def _run_original_helper(root, operation, request, end):
    """One fixed capsule worker under the existing mounted engine guardian.

    No caller argv, guardian path, process mode or environment switch exists.
    The original envelope alone occupies the unchanged 1MiB stdin boundary.
    """
    import sys
    from . import ordinary_process
    if (operation not in ('invoke', 'native_accept') and not (operation=='check_prepare' and
            isinstance(request,bytes) and ordinary_process._selected(operation,bounded_json(request)))) or not isinstance(request, bytes) or len(request) > 1 << 20:
        raise ValueError('invalid original helper transport')
    if _READ_END.get() is not None:
        end = min(end, _READ_END.get())
    if not math.isfinite(end) or time.monotonic() >= end:
        raise TimeoutError('original helper expired before spawn')
    guardian = ordinary_process._guardian()
    worker = Path(__file__).parent.parent / 'ordinary_child.py'
    end_ns = int(end * 1_000_000_000)
    reader, writer = os.pipe2(os.O_CLOEXEC)
    lifetime = _OriginalHelperLifetime(writer)
    try:
        if time.monotonic() >= end:
            raise TimeoutError('original helper expired before spawn')
        with subprocess.Popen([str(guardian), '__agent_workflow_guardian_v1', str(reader), '--',
                sys.executable, '-I', '-B', str(worker), operation, str(end_ns)], cwd=root,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                pass_fds=(reader,), start_new_session=True) as child:
            os.close(reader); reader = None
            return _bounded_output(child, request, 1 << 20, end, lifetime=lifetime)
    finally:
        lifetime.close()
        if reader is not None:
            os.close(reader)


def _decode(raw):
    return bounded_json(raw.decode("utf-8", errors="strict"), MAX_OUTPUT)


class GitHub:
    """A gh-backed transport. Credentials are environment references only."""

    def __init__(self, root, host="github.com", *, original_end=None):
        self.root = Path(root)
        if not isinstance(host, str) or not HOST.fullmatch(host):
            raise ValueError("invalid GitHub host")
        self.host = host.lower()
        self.original_end = original_end
        self.last_capture = None
        self.last_ci = None

    def _bind(self, pr):
        pr = _identity(pr)
        self.host = pr["host"]
        return "repos/" + pr["owner"] + "/" + pr["name"]

    def _environment(self):
        if self.host != "github.com" and os.environ.get("GH_TOKEN") and not os.environ.get("GH_ENTERPRISE_TOKEN"):
            return {**os.environ, "GH_ENTERPRISE_TOKEN": os.environ["GH_TOKEN"]}
        return None

    def _request(self, method, path, payload=None, *, raw=False):
        _route(method, path)
        args = ["gh", "api", "--hostname", self.host, "--method", method, path]
        # Writes include the status line so an HTTP failure keeps its exact
        # status and body as evidence; headers are dropped.
        include = method != "GET"
        if include:
            args.append("--include")
        data = None
        if payload is not None:
            data = canonical(payload)
            args += ["--input", "-"]
        try:
            limits = {} if self.original_end is None else {"original_end": self.original_end}
            observed = run(self.root, args, data, env=self._environment(), export_deadline=True, **limits)
        except CommandFailed as failed:
            if not include:
                raise
            try:
                status, body = _included(failed.stdout)
            except (ValueError, UnicodeError):
                raise failed from None
            if status < 400:
                raise failed
            try:
                decoded = _decode(body.encode())
            except (ValueError, UnicodeError):
                decoded = None
            raise HTTPFailure(status, decoded if isinstance(decoded, dict) else None) from None
        if include:
            status, body = _included(observed)
            if status >= 400:
                raise ValueError("GitHub reported an HTTP error with a successful exit")
            observed = body.encode()
        if raw:
            return observed.decode("utf-8", errors="strict")
        return _decode(observed) if observed.strip() else {}

    def request(self, method, path, payload=None):
        return self._request(method, path, payload)

    def pages(self, path, *, key=None):
        _route("GET", path)
        parsed = urlsplit(path)
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if "page" in query or query.get("per_page", "100") != "100":
            raise ValueError("pagination is owned by the transport")
        query.pop("per_page", None)
        rows = []
        seen = set()
        total = None
        for page in range(1, MAX_PAGES + 1):
            route = parsed.path + "?" + urlencode(dict(query, per_page=100, page=page))
            value = self.request("GET", route)
            batch = value if key is None else value.get(key)
            if not isinstance(batch, list) or any(not isinstance(v, dict) for v in batch):
                raise ValueError("malformed GitHub pagination response")
            if key is not None and "total_count" in value:
                count = value["total_count"]
                if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                    raise ValueError("invalid GitHub pagination count")
                if total is not None and total != count:
                    raise ValueError("GitHub collection changed during pagination")
                total = count
            for row in batch:
                key_value = row.get("id")
                if key_value is not None:
                    if key_value in seen:
                        raise ValueError("duplicate GitHub row across pages")
                    seen.add(key_value)
            rows.extend(batch)
            if len(batch) < 100:
                if total is not None and len(rows) != total:
                    raise ValueError("incomplete GitHub collection")
                return rows
        raise ValueError("GitHub collection exceeds bounded pagination")

    def _capture_threads(self, pr):
        collected = []
        cursor = None
        seen = set()
        cursors = set()
        first_total = None
        query = ("query($owner:String!,$name:String!,$number:Int!,$cursor:String){"
                 "repository(owner:$owner,name:$name){pullRequest(number:$number){"
                 "reviewThreads(first:100,after:$cursor){totalCount "
                 "nodes{id isResolved isOutdated comments(first:1){nodes{id databaseId}}} "
                 "pageInfo{hasNextPage endCursor}}}}}")
        for _ in range(MAX_PAGES):
            response = self.request("POST", "graphql", {"query": query, "variables": {
                "owner": pr["owner"], "name": pr["name"], "number": pr["number"],
                "cursor": cursor}})
            if response.get("errors"):
                raise ValueError("complete review threads unavailable")
            try:
                threads = response["data"]["repository"]["pullRequest"]["reviewThreads"]
                nodes, info, total = threads["nodes"], threads["pageInfo"], threads["totalCount"]
                if (not isinstance(nodes, list) or not isinstance(total, int)
                        or isinstance(total, bool) or total < 0):
                    raise ValueError("malformed review thread enumeration")
                if first_total is not None and total != first_total:
                    raise ValueError("review thread collection changed during pagination")
                first_total = total
                for node in nodes:
                    key = _text(node.get("id"), "review thread ID")
                    if key in seen:
                        raise ValueError("duplicate review thread")
                    seen.add(key)
                collected.extend(nodes)
                if info["hasNextPage"] is False:
                    if len(collected) != total:
                        raise ValueError("incomplete review thread enumeration")
                    break
                if info["hasNextPage"] is not True:
                    raise ValueError("malformed review thread page status")
                next_cursor = _text(info["endCursor"], "review thread cursor")
                if next_cursor in cursors:
                    raise ValueError("review thread cursor did not advance")
                cursors.add(next_cursor)
                cursor = next_cursor
            except (KeyError, TypeError) as error:
                raise ValueError("complete review thread enumeration unavailable") from error
        else:
            raise ValueError("review threads exceed bounded pagination")
        return collected

    def capture(self, pr):
        prefix = self._bind(pr)
        route = prefix + "/pulls/" + str(pr["number"])
        metadata = self.request("GET", route)
        if (identity(metadata.get("html_url")) != pr
                or metadata.get("number") != pr["number"]):
            raise ValueError("GitHub returned another PR")
        viewer = self.request("GET", "user")
        _positive(viewer.get("id"), "viewer ID")
        _text(viewer.get("login"), "viewer login")
        # Fixed read branches; each original pagination chain stays serial.
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = []
            try:
                futures.append(_submit_read(pool, self.pages, prefix + "/issues/" + str(pr["number"]) + "/comments"))
                futures.append(_submit_read(pool, self.pages, route + "/reviews"))
                futures.append(_submit_read(pool, self.pages, route + "/comments"))
                futures.append(_submit_read(pool, self._capture_threads, pr))
                comments, reviews, inline, threads = [future.result() for future in futures]
            except BaseException:
                for future in futures:
                    future.cancel()
                # submit() can queue work before raising without returning its Future.
                # Drain even that queued work, and join every started original owner.
                pool.shutdown(wait=True, cancel_futures=True)
                raise
        result = {"metadata": metadata, "viewer": {"id": viewer["id"], "login": viewer["login"]},
                  "comments": comments, "reviews": reviews, "inline": inline, "threads": threads}
        after = self.request("GET", route)
        def pin(value):
            refs = []
            for name in ("head", "base"):
                ref = value.get(name, {})
                repository = ref.get("repo") or {}
                refs.append([ref.get("sha"), ref.get("ref"), repository.get("id"), repository.get("full_name")])
            # Repository statistics also change when another branch or PR is
            # updated. They are not changes to this PR's captured discussion.
            return [refs, *[value.get(k) for k in ("updated_at", "state", "merged", "draft")]]
        before_pin = pin(metadata)
        after_pin = pin(after)
        if before_pin != after_pin:
            raise ValueError("PR changed during capture; retry this read")
        self.last_capture = result
        return result

    def pull_ref(self, pr):
        """The service's Git ref for this PR's head, unvalidated; capture() checks it."""
        prefix = self._bind(pr)
        return self.request("GET", prefix + "/git/ref/pull/" + str(pr["number"]) + "/head")

    def observe_ci(self, pr, head):
        if not isinstance(head, str) or not SHA.fullmatch(head):
            raise ValueError("CI requires an immutable head")
        prefix = self._bind(pr)
        commit = prefix + "/commits/" + head
        checks = self.pages(commit + "/check-runs?filter=latest", key="check_runs")
        statuses = self.pages(commit + "/statuses")
        observed = []
        for check in checks:
            if check.get("head_sha") != head:
                raise ValueError("CI check belongs to another head")
            check_id = str(_positive(check.get("id"), "check ID"))
            row = {"id": check_id, "name": _text(check.get("name"), "check name"),
                   "status": check.get("status"), "conclusion": check.get("conclusion"),
                   "url": check.get("html_url") or "", "run_id": "", "job_id": "", "attempt": 0}
            link = urlsplit(check.get("details_url") or row["url"])
            parts = link.path.strip("/").split("/")
            if (link.scheme == "https" and link.netloc.lower() == pr["host"]
                    and len(parts) == 7 and [p.lower() for p in parts[:2]] == [pr["owner"], pr["name"]]
                    and parts[2:4] == ["actions", "runs"] and parts[4].isdigit()
                    and parts[5] == "job" and parts[6].isdigit()):
                job = self.request("GET", prefix + "/actions/jobs/" + parts[6])
                if (job.get("head_sha") != head or str(job.get("run_id")) != parts[4]
                        or str(job.get("id")) != parts[6]
                        or not str(job.get("check_run_url", "")).endswith("/check-runs/" + check_id)):
                    raise ValueError("Actions job does not match exact check/head")
                row.update(run_id=parts[4], job_id=parts[6],
                           attempt=_positive(job.get("run_attempt"), "Actions attempt"))
            observed.append(row)
        contexts = set()
        for status in statuses:
            name = _text(status.get("context"), "commit status context")
            if name in contexts:
                continue  # GitHub returns newest statuses first.
            contexts.add(name)
            state = status.get("state")
            observed.append({"id": "status:" + str(_positive(status.get("id"), "status ID")),
                             "name": name, "status": "pending" if state == "pending" else "completed",
                             "conclusion": state, "url": status.get("target_url") or "",
                             "run_id": "", "job_id": "", "attempt": 0})
        # Freshness includes the PR head itself, not merely a successful response
        # from the old commit's CI endpoint.
        metadata = self.request("GET", prefix + "/pulls/" + str(pr["number"]))
        if metadata.get("head", {}).get("sha") != head:
            raise ValueError("PR head changed while observing CI")
        result = {"head": head, "checks": sorted(observed, key=lambda c: c["id"]),
                  "evidence": digest({"head": head, "check_runs": checks, "statuses": statuses})}
        self.last_ci = {"observation": result, "check_runs": checks, "statuses": statuses}
        return result

    def failure_logs(self, pr, run_id, job_id, attempt):
        return self._job_log(pr, run_id, job_id, attempt, "--log-failed")

    def job_logs(self, pr, run_id, job_id, attempt):
        """Complete logs of one exact job attempt: named pass evidence for the CI registry."""
        return self._job_log(pr, run_id, job_id, attempt, "--log")

    def _job_log(self, pr, run_id, job_id, attempt, selection):
        self._bind(pr)
        if (not str(run_id).isdigit() or not str(job_id).isdigit()
                or isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1):
            raise ValueError("exact run/job/attempt required")
        return run(self.root, ["gh", "run", "view", str(run_id), "--job", str(job_id),
                               "--attempt", str(attempt), selection, "--repo",
                               pr["repository"]], env=self._environment()).decode("utf-8", errors="strict")


def _git(root, *args, raw=False):
    value = run(root, ["git", "-c", "core.quotePath=false", *args])
    return value if raw else value.decode("utf-8", errors="strict").strip()


def _pull_ref(provider, pr):
    """Validate the service's Git ref for this exact PR; anything else is an error."""
    value = provider.pull_ref(pr)
    if not isinstance(value, dict) or not isinstance(value.get("object"), dict):
        raise ValueError("PR Git ref observation is corrupt")
    if value.get("ref") != "refs/pull/" + str(pr["number"]) + "/head":
        raise ValueError("PR Git ref belongs to another PR")
    target = value["object"]
    if target.get("type") != "commit" or not isinstance(target.get("sha"), str) or not SHA.fullmatch(target["sha"]):
        raise ValueError("PR Git ref observation is corrupt")
    return target["sha"]


def _pin(root, provider, pr, plan, metadata_head, local_head):
    """Choose the analyzed PR revision and record its identities.

    Normally the PR metadata head is the revision. When the metadata reports a
    head that the checkout neither is nor builds on through retained controlled
    commits, the service's Git ref for this PR is read. Only a Git ref that
    differs from the metadata and that the checkout is (or builds on) counts
    as metadata lag: the checkout is then pinned to that revision for private,
    provisional analysis, and the metadata head is kept as observed. Anything
    else (another PR's ref, a corrupt or missing ref, a checkout at neither
    revision) remains an error.
    """
    chain = plan.get("local_chain", []) if plan.get("allow_local_head") == local_head else []
    # Revisions a recorded splitting operation of this run rewrote or extended into the checkout.
    moved = plan.get("split_origins", []) if plan.get("allow_split_head") == local_head else []

    def covers(revision):
        if local_head == revision or revision in moved:
            return True
        if revision not in chain:
            return False
        _git(root, "merge-base", "--is-ancestor", revision, local_head)
        return True

    if covers(metadata_head):
        return metadata_head, {"current": True, "pin": metadata_head, "metadata_head": metadata_head,
                               "git_head": None, "mismatched": []}
    git_head = _pull_ref(provider, pr)
    if git_head == metadata_head or not covers(git_head):
        raise ValueError("local HEAD differs from PR head without retained local commit")
    return git_head, {"current": False, "pin": git_head, "metadata_head": metadata_head,
                      "git_head": git_head, "mismatched": ["head"],
                      "reason": "PR metadata reports another head than the PR's Git ref; analysis of the pinned Git revision is provisional"}


def _owned_exclusions(root, plan):
    """Only omit state/generation directories carrying this application's marker."""
    exclusions = []
    for name in (GENERATED,):
        path = root / name
        if not path.exists():
            continue
        marker = path / ".owned-by-portable-pr-fix"
        if (path.is_symlink() or not path.is_dir() or marker.is_symlink()
                or not marker.is_file() or marker.stat().st_size > 1024
                or bounded_json(marker.read_bytes()) != {"format": LEGACY_FORMAT}):
            raise ValueError("application directory lacks ownership marker: " + name)
        if _git(root, "ls-files", "-z", "--", name, raw=True):
            raise ValueError("application state namespace contains tracked files: " + name)
        exclusions.append(":(exclude)" + name)
    return exclusions


def _untracked(root, names):
    entries = {}
    remaining = MAX_FILE_BYTES
    for raw in names.split(b"\0"):
        if not raw:
            continue
        name = raw.decode("utf-8", errors="strict")
        if len(entries) >= MAX_FILES:
            raise ValueError("untracked snapshot exceeds 10000 files")
        path = root / name
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            value = os.readlink(path).encode("utf-8", errors="strict")
            remaining -= len(value)
            hashed = hashlib.sha256(value).hexdigest()
        elif stat.S_ISREG(info.st_mode):
            if info.st_size > remaining:
                raise ValueError("untracked snapshot exceeds 64 MiB")
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(path, flags)
            with os.fdopen(fd, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if (not stat.S_ISREG(opened.st_mode) or opened.st_dev != info.st_dev
                        or opened.st_ino != info.st_ino):
                    raise ValueError("untracked file changed before capture")
                hashed_value = hashlib.sha256()
                read = 0
                while True:
                    chunk = stream.read(min(65536, remaining + 1))
                    if not chunk:
                        break
                    read += len(chunk)
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("untracked snapshot exceeds 64 MiB")
                    hashed_value.update(chunk)
                final = os.fstat(stream.fileno())
                if (read != opened.st_size or final.st_size != opened.st_size
                        or final.st_mtime_ns != opened.st_mtime_ns):
                    raise ValueError("untracked file changed during capture")
                hashed = hashed_value.hexdigest()
        else:
            raise ValueError("untracked snapshot requires regular files or symlinks")
        if remaining < 0:
            raise ValueError("untracked snapshot exceeds 64 MiB")
        entries[name] = {"sha256": hashed, "mode": stat.S_IMODE(info.st_mode),
                         "symlink": stat.S_ISLNK(info.st_mode)}
    return entries


def capture(root, provider, plan, *, clean=False):
    root = Path(root).resolve(strict=True)
    pr = _identity(plan["pr"])
    observed = provider.capture(pr)
    metadata, viewer = observed["metadata"], observed["viewer"]
    # Every transport's snapshot must describe this exact PR.
    if identity(metadata.get("html_url")) != pr or metadata.get("number") != pr["number"]:
        raise ValueError("PR snapshot belongs to another PR")
    head, target = metadata["head"]["sha"], metadata["base"]["sha"]
    if not SHA.fullmatch(head) or not SHA.fullmatch(target):
        raise ValueError("complete immutable PR and target heads required")
    if metadata.get("state") != "open" or metadata.get("merged"):
        raise ValueError("an open PR is required")
    author = metadata["user"]
    _positive(author.get("id"), "author ID")
    _positive(viewer.get("id"), "viewer ID")
    _text(author.get("login"), "author login")
    _text(viewer.get("login"), "viewer login")
    accounts = plan.get("options", {}).get("accounts", [])
    owned = author["id"] == viewer["id"] or any(
        a.get("host", "").lower() == pr["host"] and a.get("id") == author["id"] for a in accounts)
    # Incoming review reads another author's PR without maintaining it; every
    # other plan maintains the PR and needs ownership or explicit authority.
    if not owned and plan.get("mode", "fix") != "review":
        authority = plan.get("maintain_other") or plan.get("authorizations", {}).get("maintain_other")
        if not isinstance(authority, dict) or any(not authority.get(k) for k in ("request_id", "instruction", "source")):
            raise ValueError("maintaining another author's PR requires explicit authority")
    for ref in (metadata["head"]["ref"], metadata["base"]["ref"]):
        _git(root, "check-ref-format", "refs/heads/" + ref)
    # A deleted fork is reported as a null head repository.
    head_repository = (metadata["head"].get("repo") or {}).get("full_name")
    if (not isinstance(head_repository, str) or len(head_repository.split("/")) != 2
            or any(not REPO_PART.fullmatch(p) or p in (".", "..") for p in head_repository.split("/"))):
        raise ValueError("complete head repository identity required")
    local_head = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    # A local head other than the PR head needs the exact retained local commit;
    # a caller cannot merely set an unrestricted boolean to bypass this.
    head, identities = _pin(root, provider, pr, plan, head, local_head)
    base = _git(root, "merge-base", target, local_head)
    trees = {name: _git(root, "rev-parse", "--verify", pin + "^{tree}")
             for name, pin in (("target_tree", target), ("base_tree", base), ("head_tree", head),
                               ("local_tree", local_head))}
    exclusions = _owned_exclusions(root, plan)
    status = _git(root, "status", "--porcelain=v1", "--untracked-files=all", "-z", "--", ".", *exclusions, raw=True)
    if clean and status:
        raise ValueError("initial PR capture requires a clean worktree")
    diff = _git(root, "diff", "--binary", "--no-ext-diff", "--no-renames", base,
                "--", ".", *exclusions, raw=True)
    tracked_paths = _git(root, "diff", "--name-only", "--no-renames", "-z", base,
                         "--", ".", *exclusions, raw=True)
    names = _git(root, "ls-files", "--others", "--exclude-standard", "-z",
                 "--", ".", *exclusions, raw=True)
    untracked = _untracked(root, names)
    history = _git(root, "log", "--format=raw", target + ".." + local_head, raw=True)
    paths = sorted(set([p.decode("utf-8", errors="strict") for p in tracked_paths.split(b"\0") if p] + list(untracked)))
    instruction_files = {}
    ancestors = {root}
    for changed in paths:
        ancestors.update((root / changed).parents)
    for directory in sorted(ancestors):
        if not directory.is_relative_to(root):
            continue
        if any(parent.is_symlink() for parent in (directory, *directory.parents)
               if parent.is_relative_to(root)):
            raise ValueError("repository instruction path traverses a symlink")
        path = directory / "AGENTS.md"
        if path.is_symlink():
            raise ValueError("repository instruction file must not be a symlink")
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            if path.stat().st_size > 1 << 20:
                raise ValueError("repository instruction file exceeds 1 MiB")
            instruction_files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    # Selections and limits never bind analysis. CI controls bind only CI repair,
    # and the merge method only the final merge, so changing them keeps siblings.
    options = {k: v for k, v in plan.get("options", {}).items()
               if k not in ("tasks", "finalizers", "reviewers", "limits", "merge_method") and k not in CI_OPTIONS}
    if plan.get("mode") == "review":
        # Incoming review's native reports never become writes, so its publication
        # permissions (findings, approval, merge) never shape analysis: a later
        # dk-pr-review-post or merge reuses current review.
        options.pop("permissions", None)
    ci_options = {k: v for k, v in plan.get("options", {}).items() if k in CI_OPTIONS}
    discussion = {"title": metadata.get("title"), "body": metadata.get("body"),
                  **{k: observed[k] for k in ("comments", "reviews", "inline", "threads")}}
    state = state_directory(root, missing_ok=True)
    if state is not None and ledger_path(state, plan["logical_run"]).is_file():
        from .core import Ledger
        from .publication import original_discussion
        with Ledger(root, plan["logical_run"], pr["url"], read_only=True) as ledger:
            discussion = original_discussion(ledger, plan, discussion)
    resources = resource_digests(root, plan.get("resources", {}))
    # ``head`` is the analyzed PR revision. ``identities`` keeps the metadata
    # head as observed and whether it currently agrees; analysis fingerprints
    # never bind that agreement, so reconciliation to the same revision reuses.
    result = {"pr": pr, "head": head, "target": target, "base": base, "identities": identities,
              "local_head": local_head, **trees, "author": author["login"],
              "author_id": author["id"], "viewer": viewer["login"], "actor_id": viewer["id"],
              "head_repository": pr["host"] + "/" + head_repository.lower(),
              "head_branch": metadata["head"]["ref"], "target_branch": metadata["base"]["ref"],
              "open": True, "draft": bool(metadata.get("draft")), "paths": paths,
              "diff": digest({"tracked": hashlib.sha256(diff).hexdigest(), "untracked": untracked}),
              "history": hashlib.sha256(history).hexdigest(), "discussion": digest(discussion),
              "instructions": digest({"request": plan["instructions"], "repository": instruction_files}),
              # Finding-publication settings shape only the review text (findings.py).
              "settings": digest({"options": options, "settings": {
                  k: v for k, v in plan.get("settings", {}).items() if k not in PUBLICATION_SETTINGS}}),
              "ci_settings": digest(ci_options),
              "resources": digest(resources),
              "definitions": digest(plan.get("definitions", {})),
              "resource_digests": resources,
              "definition_digests": _decode(canonical(plan.get("definitions", {}))),
              "status_fingerprint": hashlib.sha256(status).hexdigest(),
              "dirty": bool(status),
              "evidence": digest({"pr": observed, "identities": identities, "status": status.hex(), "untracked": untracked,
                                  "diff": hashlib.sha256(diff).hexdigest(), "history": hashlib.sha256(history).hexdigest()})}
    if status:
        result["local_tree"] = digest({"head_tree": trees["local_tree"], "diff": result["diff"],
                                      "status": status.hex()})
    return result


def resource_digests(root, resources):
    result = {}
    for name in resources:
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("resources must be workspace-relative")
        path = root / relative
        for parent in [path, *path.parents]:
            if parent == root:
                break
            if parent.is_symlink():
                raise ValueError("resources must not traverse symlinks")
        if not path.is_file() or path.stat().st_size > 4 << 20:
            raise ValueError("resources must be bounded regular files")
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("resources must be regular files")
            content = stream.read((4 << 20) + 1)
        if len(content) > 4 << 20:
            raise ValueError("resource exceeds byte bound")
        result[name] = hashlib.sha256(content).hexdigest()
    return result


def fingerprint(snapshot, task):
    keys = ("pr", "author_id", "actor_id", "head_repository", "head_branch", "target_branch",
            "target_tree", "base_tree", "local_tree", "diff", "discussion", "instructions",
            "settings")
    selected = {k: snapshot[k] for k in keys}
    resources = task.get("resources", [])
    if any(path not in snapshot.get("resource_digests", {}) for path in resources):
        raise ValueError("task resource is absent from captured resource identities")
    selected["resources"] = {path: snapshot.get("resource_digests", {}).get(path)
                             for path in resources}
    selected["definition"] = task.get("definition_digest") or snapshot.get("definition_digests", {}).get(task.get("definition"))
    if task.get("history"):
        selected["history"] = snapshot["history"]
    if task.get("head_sensitive") or task.get("head-sensitive"):
        selected.update({k: snapshot[k] for k in ("head", "target", "local_head")})
    if task.get("id") in ("ci_repair", "ci_diagnosis"):
        selected["ci_settings"] = snapshot.get("ci_settings")
    # Whether an occurrence is required changes how its result gates the plan,
    # not the analysis, so toggling it keeps a completed result reusable.
    return digest({"snapshot": selected, "task": {k: v for k, v in task.items() if k != "required"}})
