# Installed PR-fix main execution

The generated `dk-pr-fix` host route accepts `phase: run` in the existing
`cf-workflows-admission` envelope. It prepares the existing PR-fix inputs and
stages the exact private request before using Agent Workflow's typed enclosing
workflow API. The installed `workflows/main.yml` and all of its reusable workflow
bytes remain unchanged. The selected public workflow stays `workflows/main.yml`;
no subsidiary result coordinate, caller-selected workflow or provider launcher
is accepted.

```json
{
  "inputs": {
    "schema_version": 1,
    "kind": "cf-workflows-admission",
    "phase": "run",
    "request": {
      "pr": "https://github.com/owner/repo/pull/7",
      "instructions": "The exact original request."
    },
    "deployment": {"controller": {}, "execution": {}, "agents": {}},
    "configuration": null
  }
}
```

The deployment is schematic and must satisfy the existing complete contract.
The narrow execution route currently requires the selected stock
`codex-app-server@0.172.0` provider and no custom prompt, policy, adapter or
supplied-skill inputs. Host packaging is independent of the provider: both
generated Codex and Claude packages can select that runtime. Existing custom
configuration and semantic-assessment routes retain their separate contracts.
Other shared public entries still expose admission or prospective inspection.
The remaining #16 installed execution integration owns connecting accepted
custom semantic snapshots and supplied-skill selections to this main route.
The #12 semantic and #13 saved-configuration contracts are already delivered;
the narrow no-custom run boundary does not replace or remove them.

## Intent and recovery

Local installation, request, deployment and declared-resource checks precede
engine inspection. Pure evidence binds the original scope, actual workspace
configuration and complete prepared inputs. A bound pending graph keeps the
engine's imminent occurrence checks; it does not admit future occurrences in
advance. Configured inspection must select the same runtime and role, then
supplies the exact execution plan identity.

An external immutable reservation records that exact workflow intent and both
plan identities before the start attempt. Reentry uses `lookup_workflow` for
the original request and checks its root, package, provenance and plan identity.
After any uncertain start, a missing lookup remains a reconciliation hold. It
never permits another start. A changed scope or plan rejects. The ordinary
engine ownership, provider controls, ledger and helper checkpoint rules govern
every actual effect.

The route returns `waiting`, `blocked`, or `engine_complete`, with `run_id`,
`engine_status`, `engine_terminal`, `engine_succeeded` and `plan_identity` once
the original root is available. `needs_attention` is blocked but nonterminal;
`interrupted` remains waiting on that same root. Reopening a completed root
after controller restart is distinct from resuming an interrupted running root.
The current typed host bridge exposes lookup/status/gates but no resume action;
this route does not authorize a replacement root to recover interruption.

Engine success establishes only engine lifecycle. The public result keeps
`application_completion: pending` and `ready: null` until an application result
can be independently proved through a supported read boundary. Workflow output
text is not used as readiness evidence. Remote publication permissions remain
governed by the retained original authorization and helper policy.

## Deterministic qualification

The development toolchain source is pinned to merged Agent Workflow PR #319,
`10ddff075243760b9935ba202c717d448a203ce8`, version `0.2.14`, with tracked
source/mode fingerprint
`7153624889d842d13c595850ec7a8b8d0154e1224b00ce6adc240b1a960702fc`.
This source includes the bounded checkpoint decoding improvement from #311,
marker checks from #312 and strict JSON token decoding changes from #319.
Their presence does not establish the full consumer graph's performance qualification.

`tests/test_installed_main_engine.py` builds a fixture-only controller command
against a verified archive of those production packages. The command's own
source and binary digests are recorded separately; it is excluded from the
installed plugin. Its explicit boundary invokes the installed real Python
helpers and SQLite ledger with a read-only synthetic GitHub port. Every
unconfigured effect fails. The port supplies only captured PR evidence,
exact-head successful CI and the exact configured repository merge-requirements
query; it rejects other queries, variables and mutations. Native turns use the real runner against a synthetic
app-server protocol process with skill-discovery controls. No real provider,
SDK, authentication store, container or publication service runs.

Each generated host fixture uses the shipped default nine task entries, four
finalizers and reviewer, without a shorter task configuration. The original
root has a 3600-second observation bound and bounded cleanup. Reentry and
completed-root controller restart must preserve original identities and effect
counts. This no-findings scenario fixes eleven separate native sessions and
57 helper execution boundaries: twelve task calls account for 24 claim/status
calls and eleven native acceptance calls; the remaining 22 are preparation,
decision, response, publication-list, CI, coverage and completion operations.
The selected response stage runs its responder once and later reuses it; the
independent verifier and empty-findings fixer each retain a separate session.
The package gate runs both hosts; the source-enabled package test repeats
that complete gate independently.

Before a full root, a fast real-helper check accepts all eleven reports,
settles responses and checks CI, final coverage and application readiness. An
empty finding verification preserves earlier feedback-fix coverage; a later
actual finding invalidates the earlier fix and verifier. The fixture controller
uses the same configured operational limits as the stock CLI, including the
declared two-hour run timeout; the independent root observation bound remains
3600 seconds. A source-bound Go test checks the actual server configuration
before the controller binary is built.

Historical candidate commits `152df53aba955aef359ea58440c77c894a70f580` and
`3472e6ee48e2a46112e93e19cbad840437b158d7` and their full harness were unavailable
in the retained repository and artifacts. This fixture reconstructs the full
default scenario from current shipped source. It does not claim byte-identical
historical harness provenance or infer the historical exact invocation counts.
The historical ten native/56 helper count differs from this current complete
real-helper scenario; neither selected responses nor the fixer is omitted to
force that earlier total.
Qualification results and any remaining acceptance gaps must be recorded before
closing the broad readiness issue. Deterministic fixture evidence establishes
neither released-engine nor live host/provider qualification.

The deterministic full-main lifecycle harness runs on Linux. It starts the
controller in an isolated session, captures its PID birth/session/UID identity
and checks the connected Unix socket peer before sending shutdown. Bounded
fallback signals use PID descriptors and apply only to that owned session,
including provider children in separate process groups. A graceful timeout,
surviving owned process or stale address/socket remains a cleanup failure;
the harness retains those artifacts and records each cleanup attempt without
replacing the original test failure. Shared scoped-session replacement tests
retain their separate lifecycle helper.

Earlier runs on merged #311 source exceeded the unchanged 3600-second root
bound in both ordinary and independent package gates, each at 36 helper execute
boundaries and nine native sessions. Neither reached the Claude host or the
required 57/11 completion. Their separate bounded cleanup failures and retained
root evidence remain failures. Fresh actual-source positive controls and both
complete two-host gates are required for the #319 pin; older candidate or #311
reports do not qualify it.
