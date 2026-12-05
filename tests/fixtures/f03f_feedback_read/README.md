This fixture qualifies two independently selected original public feedback-read
boundaries: pending same-request reentry, and explicit public cancellation
followed by same-root restart/readback. The generated Codex host uses the
unchanged public phase=run dispatcher and complete original eight-helper
workflow. Main/cycle/stage/task/native sources, helper sources, definition maps,
guards and model settings remain unchanged. These boundaries do not qualify
application completion, native completion or full-workflow success.

The pending case admits and starts one original root, repeats the exact public
request, and requires waiting, terminal=false, succeeded=false, ready=false,
without outputs or a completion field. It retains one original root/admission;
ordinary asynchronous progress may occur. One actual run passed this limited
boundary in 8.120734 seconds of test time on source b26d704. Historical receipts
retain that source attribution.

The public-canceled-restart case observes the original root running while the
first owned controller remains alive. It retains the original root and full
read-only SQLite evidence before an explicit public run-cancel command. One
shared five-second setup allocation is clamped to the original remaining work
budget. Each of at most two cancel commands has a two-second maximum and
retains bounded private stdout/stderr before assertions. A cancel acknowledgment
proves a durable request, not terminal completion. The second command is allowed
only after observed needs_attention; the stock API decides active versus
inactive under its own mutex. No public active-release fence is invented.
Continued attention at the setup deadline fails qualification without a third
command or additional controller.

An actual failed/canceled/skipped root must be observed before the first stock
stop. Full pre-second-cancel root/jobs/failure-class and SQLite records preserve
unsafe evidence; terminal cancellation must retain the same jobs and failure
class. Cancellation may legitimately change root status, error and finished
time. The no-new-effects baseline starts after terminal observation and stock
stop/reap. A second owned controller repeats the original public request and
must recover the same original root as blocked, terminal=true, succeeded=false,
ready=false, with no outputs/completion. Root generation1, origin, owner, plan
and exact record bytes; request/agents/storage/scripted-provider hashes; one
admission; run/attempt/action/worker/message/invocation counts and action/provider
observations must match that stopped baseline. No resume, direct DB mutation,
synthetic report or clearing of unsafe evidence is permitted.

One actual explicit-cancel/restart run passed in 9.503788 seconds of test time on
source 9b79759. It used two public cancels: the first settled to attention, and
the second produced canceled before stop. The second controller returned the
same blocked terminal root without new execution effects. Actual prefix counts
were 3 runs (one root/two descendants), 1 admission, 1 cleaned binding invocation and
zero action attempts, helper executes, native workers, messages, turns, claims
or reports. The configured query was bound=true/pending=true/admitted=false;
actual root admission is proven separately by retained engine records.

Stock-stop-alone terminal recovery and stopped-attention recovery are not
published runtime selectors. Their internal test-only branches and pure
contract checks remain available for explicit manual diagnosis. Their removed
TestCase wrappers and raw source remain in immutable historical commits. The
optional attention actual on 17422c9 failed because its authentic stopped root
was canceled rather than the required needs_attention; it remains failed and
unqualified. No skip, quarantine or discovery exception hides these cases.

A separate scripted Codex app-server HOLD endpoint implements the pinned stock
protocol. If the original read-feedback/inspection leaf is reached, it verifies
its authentic instructions, read-only controls and typed task, records that
assignment, and acknowledges a turn without a report/completion. It holds until
cancellation/EOF or a ten-second lifetime bound. Native/provider prefix counts
race ordinary progress and are recorded as observed; pure port counters are
separate. No live provider is qualified.

The immutable synthetic-gh image is copied from the reviewed prerequisite and
bound by RepoDigest/image ID. Unknown requests fail closed. There is no
build/pull fallback, real credential, network, workspace HOME, host runtime
socket or engine-database container grant. Current source requires published AW
candidate `57df9e58f77bc056882a8135f023fdcdcc73d874` and canonical release fingerprint
`f16e795450cbe9fbf46f5e957b94f47867040a51568f7cc49e7593e95a7d2f5a`. It is the unmerged PR #380/#379
stack, with one source-bound canonical CLI/keyed guardian build and no output
execution. That static evidence supplies no current application or runtime
qualification. Earlier receipts retain original source attribution.

Each case owns fresh Git, SQLite/state, controller and receipts. Cleanup uses
stock stop for the current workspace owner, followed by the reserved original
foreground leader. No discovered PID is signaled. Owner pins reset only after
stop/reap. Original reservation, staged private request, package receipt and
referenced artifact bodies are copied before assertions/failure teardown.
After boundary assertions, stock stop/reap precedes a stable SQLite snapshot
and bounded known-reference closure before private namespace deletion,
including completed=True. Descendant/action/attempt/worker/message records,
preparation receipts and application claim ledgers seed the closure. Immutable
artifact names are enumerated nonrecursively to preserve bodies published
before their checkpoint; canonical bytes and hashes must match. Transitive
bodies use owned anchored no-symlink reads. Missing/corrupt/overflow/unproven
evidence fails cleanup without replacing an original test exception.

Closure limits remain 1MiB per JSON/SQLite record, 8MiB total parsed JSON, 50,000
nodes, depth 32, 512 SQL rows, 128 files/references. Only known preparations/runs
namespaces (32 entries each) and artifacts (128 entries) are enumerated. SQLite
backup calls have a separate .4s time bound without a database-size cap. Stable
closure is limited to 1.5s and final callback to 2s within the 15s cleanup reserve.
Read-only captures cannot substitute for public result readback.

Each runtime selector retains 45 seconds shared work, 15 seconds cleanup, cap 60 and
jobs 1. Public dispatch is at most 30 seconds clamped to remaining work; owned
Unix HTTP reads preserve their absolute deadline through headers/body. All
historical failed attempts and the two limited actual PASS receipts retain
their original source identities. Publication source changes only catalog,
wrapper and fixture-boundary documentation/metadata; required runtime functions
and wrappers remain exact 9b79759. No actual rerun or current-head qualification
is implied by this fixture's presence.
