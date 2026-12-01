# Installed configuration inspection

The development package builder stages the canonical Python sources and
bootstrap data beneath `host/cf_workflows`, then declares the engine-owned
host-dispatcher route for `cf-workflows:dk-config`. The checked-in descriptor
remains a valid workflow project. Staging adds this bounded route and its
resource closure; it changes no workflow YAML. Agent Workflow generates the
launcher, isolated Python loader and dispatcher record. No Python source is
imported from the target checkout. Legacy direct-workflow fixtures remain
unchanged under `testdata/workflow-fixtures` in staged packages. Their 41
control-flow cases run on the original project; the public host route has its
own mandatory recorded-engine gate. The workflow fixture interpreter cannot
bypass an installed host dispatcher.

Only `mode: explain` is supported through this route. Changes, custom prompts,
supplied skills and other entry procedures retain their existing integration
requirements. The default eight-turn bound remains fixed; an optional model
must match the effective engine controls.

The public workflow input envelope contains `mode`, `prompt`, optional `model`
and `turns`, and this private `input` object:

```json
{
  "schema_version": 1,
  "request": {
    "instructions": "Explain this captured configuration.",
    "repository": "github.com/owner/repo"
  },
  "deployment": {"execution": {}, "agents": {}},
  "configuration": null,
  "phase": "inspect"
}
```

The deployment above is schematic: callers must supply the existing complete
[deployment contract](admission.md), including the pinned helper-image identity
and requested provider roles. No helper is started by this route. `prompt` must
equal the exact original request instruction. `configuration` is a captured
suite configuration document or `null` for defaults, rather than an arbitrary
filesystem path. Inspection never writes it or claims that it reread a saved
file. No remote-write authorization is accepted.

## Admission and execution

Local installation, request, deployment, guidance and resource checks precede
engine queries. The captured source-installation record distinguishes the
toolchain's descriptor rewrite and appended skill guidance from changed
developer resources. Engine-owned package capture then independently verifies
the original and derived package identities and unchanged host closure.

The derived package selects the existing `configure-explain.yml` leaf under the
same public skill. It retains every workflow and host byte and has its own
content-addressed retained identity. It omits only the unused bundled
`agents.yml` deployment template, whose package path would otherwise collide
with the actual workspace configuration captured by the engine. The original
installation retains that template. Derived descriptor and closure metadata
record the selection and omission. No orchestration is generated, and the public
graph for already admitted runs is not replaced.

The first `inspect_plan_pure_v1` call binds the prepared request and exact
selected leaf, definition, runtime, model, tool policy and output contract.
Only the selected role receives scoped evidence; generic provider booleans
grant nothing. Pending branches, broader native tools, broker grants and
unrecognized controls reject. Pure evidence remains `captured-config-only`,
with execution authority `none` and runtime/live checks `not_checked`.

The existing configuration procedure builds its exact assignment with that
binding. A second pure inspection must preserve the same stable source,
configuration, selected role, controls and output identities. Full plan/input
identities and the engine's input-bound role identity remain outside the
assignment's capability snapshot to avoid recursive hashes.
The final exact pure identity is carried unchanged into configured inspection
and session admission.

`phase: inspect` returns `status: inspected` and the final pure report. Its
temporary derived package is removed. It creates no retained target journal,
controller state, session, provider call, helper operation or configuration
write. `inspected` is a structural result, not completion of the explanation.

`phase: run` enters the configured controller only after pure admission. It
reserves the enclosing request before configured inspection and durably records
the original intent before session start. The reservation uses the canonical
workspace, selected skill and enclosing request ID; changed configuration,
instructions or assignment claims cannot select a fresh session for that request.
Pending native work returns `status: waiting`; reopening reconciles the original
session. A lost acknowledgement or a receipt with missing lookup never permits
a replacement start. Missing or changed retained derived bytes hold rather
than regenerate an original. The configured controller independently checks the
pure binding and its own execution identity before current-request work.

Retained state uses `$XDG_STATE_HOME/cf-workflows` (fallback
`~/.local/state/cf-workflows`). Encoded canonical workspace and enclosing request
identities partition this repository and run namespace. Neither mutable request
content nor the derived assignment claim chooses the namespace. State roots
must be absolute, free of symlink components and disjoint from both the installed
package and target checkout. Selecting a root creates no files.

Results require independent retained definition, model, agent, attempt,
invocation and tool-policy evidence. Structured business output cannot supply
those receipts. The existing configuration procedure validates the explanation
and its citations before returning `complete`.

## Verification limits

`tests/test_installed_dispatch_engine.py` uses the recorded pinned CLI to build
both host targets and invoke the actual public dispatcher from relocated
packages. Command and network sentinels cover pure inspection and rejected
grants. Package bytes and modes remain unchanged. A root-directory mode guard
supplements those assertions; it is not an enforced read-only mount under root.

`tests/test_installed_sessions.py` uses fail-closed engine ports for pending
sessions, lost acknowledgements, original-claim recovery, missing retained
packages and forged independent evidence. These tests establish application
control flow; they do not establish real provider execution or adherence.

`tests/test_installed_session_engine.py` adds actual installed `phase: run`
execution for both generated hosts. A Node standard-library script implements
the pinned provider protocol with synthetic authentication; the SDK itself is
never loaded. The production controller executes and retains the session. The
fixture checks completion, unchanged re-entry and controller restart with the
same run and public evidence reference, one scripted provider turn, unchanged
installed bytes/modes and external suite state. This is the seventh mandatory
source-enabled build gate. It supplements the fake-port uncertainty cases with
actual deterministic session/restart evidence. It adds no live-provider or
native skill-adherence claim.

The development build remains pinned to unreleased engine source. All 29 skill
rows retain their unfinished qualification status, and no host/provider/engine
combination is verified. Released-engine, complete installed-runtime recovery
and separately authorized native/live/publication qualification remain pending.

The current pinned engine can reject session preparation after its own
admission lock stalls the scheduler heartbeat. This is tracked in
[Agent Workflow #247](https://github.com/dk-code-factory/agent-workflow/issues/247).
The seventh gate remains blocking until that failure is fixed and the complete
fixture passes again. An earlier successful run does not waive the later
readiness failure or establish completed runtime qualification.
