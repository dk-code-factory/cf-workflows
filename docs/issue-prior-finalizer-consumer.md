This component adapts the private, unwired disposition consumer to the approved
read-only prior-finalizer interface. The original finalizer job remains literally
held, no disposal node or public helper operation is added, and no build or
runtime qualification is implied. The coordinator owns source integration and
the later frozen engine/package/controller tuple.

The future fixed same-job disposal step must capture
`native-handles: inspect-prior-finalizer-v1`, `finalizer-step: finalize`,
`protocol: action-v1` and `caller-deadline: original-context-v1`. The engine alone
proves that the named finalize step is strictly earlier in the captured source,
belongs to the same original physical root/job/iteration, declared
`close-direct-needs-v1`, and has an actual completed successful ActionAttempt.
This consumer cannot establish those facts from caller inputs or artifacts.

The only transport request is
`{"operation":"get_current_prior_finalizer_v1"}`. Its closed response has
`version: 1`, `kind: helper-prior-finalizer-v1`, `execution_authority: none`,
`current_run`, `finalizer_action` and `native_handles`. The current identity is
the actual fixed disposal coordinate. The separate eight-field finalizer action
is historical: workflow, run_id, job_id, step_id, iteration, attempt_id, attempt
and generation. It must equal the nested native evidence's original action,
whose phase and runtime owner are current. Neither response decoding nor later
validation constructs an envelope or capability for the historical action.

The decoder requires the exact original root, fixed job and finalize/dispose
steps, same original iteration, distinct physical attempt IDs, positive typed
attempt/generation and original generation no greater than current runtime
owner. It compares all original package/provenance/native-plan identities and
requires fresh finalized native evidence, durable fences, all closed/joined
handles and message cleanup. Existing alias/message-owner, failed/partial
history and accepted-session checks remain mandatory. The engine returns no
close authority; this module exposes no finalize transport.

Inside the existing canonical writer transaction, the private sealed authority
authenticates this prior scope, rereads the original O2 owner, verifies the plan
binding and exact terminal status, and requires the ordinary finalization intent
and action receipt both committed. It compares the current engine evidence with
that exact immutable receipt and retained accepted sessions. A historical
receipt alone, an uncertain ordinary row or a worker status label cannot permit
removal. The same check runs before preparing a disposition intent, after
reacquiring the writer lock, before each owned unlink, before rmdir and before
the final absence/tombstone commit. Original inode/marker/restore-chain checks
and the immutable partial assessment history remain in force.

The new `issue-prior-finalizer-decoder-source` selector has three controls and a
ten-second limit: separate current/historical identities and operation-only
read; closed types, scope, owner, action, cleanup and alias refusals; expired
original carrier refusal before RPC. Existing disposition controls now use an
explicitly SCRIPTED prior-reader response and include actual SQLite/restore/
fork behavior, per-unlink fresh-read ordering without another close request,
unknown ordinary receipt refusal, lost read/unlink acknowledgement, owner change
and historical partial preservation. These tests do not prove an authenticated
engine prior-reader invocation or a genuine writer/disposer race.

The first affected source report is retained at
`/tmp/cf-prior-finalizer-source-result.json`. Its only failure was the new unlink
observer intercepting ordinary artifact temporary-file cleanup as well as the
intended dir_fd-owned scratch unlink. The observer now records only the latter;
the production removal and authenticated authority were unchanged by that
fixture correction. The affected disposition report was rerun separately.

The two-gate original Walk reentry race proposal remains source-only. Its
component root must capture this exact prior association on the same finalize
job after receipt commit and its fixed scheduling gate. No arbitrary reader
selector, caller handle/path, impersonated finalizer privilege or second close
is allowed. Both actual writer lock orders, engine source association, original
deadline, partial/uncertain restore and complete cleanup must be qualified on
the coordinator-approved immutable tuple before any disposal activation.

The separate private action-v1 wrapper is source-only and unregistered. Its
bindings phase authenticates the actual fixed disposal current identity using
`get_current_run`; it does not need a physical disposal row or infer terminal
authority. The engine confirmed that the prior reader also supports genuine
preadmission bindings, but this conservative binding contract uses no terminal
query. Execute runs the existing sealed disposition routine. Reconcile and
checkpoint use a read-only SQLite snapshot plus fresh prior audit and committed
ordinary receipt. No disposition row means no_effect; an uncertain intent means
unknown and never supplies a completed result. Only an actual complete
disposition row, matching retained operation and owned absence proof can recover
the exact stored result. No readonly hook calls unlink, writes a receipt or
resends a close/removal. The original issue deadline context bounds the wrapper's
process and SQL work as well as each existing two-second authenticated read.

`issue-private-disposition-protocol-source` has four controls in ten seconds:
preadmission current-identity bindings; no-effect/pending-unknown without resend;
lost execute acknowledgement recovered from committed receipt and absence; and
refusal when a historical committed artifact lacks current authenticated closure.
The first protocol test correctly exposed that the older pending-intent fixture
had patched every os.unlink, failing artifact temporary cleanup before the
scratch boundary. The corrected injury selects only owned dir_fd removal and
asserts the real uncertain disposition row before backup or reconciliation.
Both the initial failure and affected corrected reports are retained. These are
source/real-journal controls with SCRIPTED engine authority, not genuine runtime
uncertainty or race qualification.
