The original Codex and Claude finalizer components prove actual scope closure,
manager join, retained handles, cleanup, reentry and restore. Their successful
runs do not prove recovery from a lost finalizer RPC response.

The earlier source-only `IssueFinalization` unit test manually called execute
after read-only reconciliation returned `unknown`. That was an insufficient model
of engine recovery: `reconcileAction` refuses unknown outcomes before any subsequent
execute. If the engine closed the sessions but its response was lost before the
ordinary receipt commit, the historical component preserved its uncertain intent and scratch but could
not complete through that unit test's manual path.
The original failed and successful runtime evidence remains historical.

`issue-finalizer-response-loss-transport` is an independent transport preparation,
with three controls and a ten-second bound. Its Unix proxy forwards the exact
original capability request and upstream response. It drops only one successful
`finalize_current_native_handles_v1` response whose actual body says finalized.
An exclusive, fsynced marker retains the observed response digest before the
acknowledgement is dropped; later proxy starts preserve that marker. Evidence
contains operation, status, length and digest, without credentials or handle
payloads. Each request clips the existing original end with the existing two-second
transport cap. The proxy joins its threads and closes private sockets.

The upstream in those controls is scripted. This fixture is not wired into a
runtime consumer, does not implement any engine operation, and proves neither
engine recovery nor disposal. The source now prepares a fixed two-step receipt continuation, still under the
original literal job hold. The original finalize step returns its exact
engine-authenticated closed-handle observation with immutable receipt identity.
Read-only reconcile/checkpoint independently read that original finalized audit;
reconcile can return completed without changing the ordinary uncertain rows.
The same original ActionAttempt can therefore be checkpointed by the engine.

The subsequent `commit_finalization` step receives only the engine-resolved
`${{ steps.finalize.outputs }}` projection. It has no native-handles declaration
and sends no close request. Its operation-only original-root source read authenticates
the original O2/root/current inline coordinate, capture identity and exact authored
root bytes (or the one finite literal-hold component recipe). No public/root
input accepts a closure. It checks the immutable intent, accepted analysis and
all physical handle/message snapshot shapes before committing the ordinary
receipt under the canonical writer lock. The original intent artifact is never
rewritten. Ordinary read-only hooks remain read-only.

`issue-finalization-receipt-continuation` and its `-case-2` through `-case-5`
pieces each have a ten-second bound, after the existing O1/O2/analysis fixtures.
Together these five controls prove readonly completed
recovery with uncertain ordinary state, fixed-source/foreign-owner refusals,
unknown/tampered/nonterminal refusals and lost local receipt response reentry.
Its engine ports are scripted, so this is not genuine recovery qualification.
The existing source finalization and disposition selectors remain separate.

The unwired disposal continuation still requires a fresh authenticated audit for
the *original* finalize coordinate and an ordinary committed receipt. The later
commit step does not inherit that capability. No authored path currently invokes
disposal after the commit; a separately reviewed finite original-finalizer reader
or continuation is still needed. Disposal and runtime injury execution remain
held. The prior immutable dual-host runtime receipts remain historical; they do
not qualify this changed source or its additional original-root source reader.
