# Baseline component controls inspection

This opt-in inspection reads one captured baseline leaf's effective controls. It
is separate from the existing whole-plan inspection and carries no execution,
publication or application-reuse authority. Application assignments, settings,
fingerprints and global dispatch/capture guards are unchanged.

The existing admission envelope accepts `component_controls: true` only with
`phase: inspect` and the `dk-pr-feedback-read` entry. Omission preserves existing
behavior. The response keeps its legacy plan and adds `component_controls` with
`status: inspected` and validated `evidence`, or `status: unsupported` and a
bounded diagnostic code. Unsupported controls do not invalidate the separate
legacy inspection.

The host sends exactly one `inspect_component_controls_v1` RPC. Its `intent`
contains the original engine scope, captured derived package root/digest,
admitted helper inputs and the existing secret reference mapping. The selected
coordinate is `workflows/native.yml/jobs/initial/steps/1`. Partial nonsecret
inputs are `{mode: initial, definition: leaf, turns: <admitted turns>}`; no future
claim, prompt, native report or helper result is fabricated. Independent hashes
bind both component files and the selected leaf definition. Expected package,
request, host, workspace, configuration and partial-input identities come from
the actual captured inspection, rather than the report being validated.

Reusable-shaped evidence must have version 1, kind
`dispatcher-component-controls-v1`, status `controls_admitted`,
`execution_authority: none` and `task_payload: not_validated`. Validate exact
provenance, selected role/runtime, definition and effective controls, plus the
engine's separate scoped runtime/workspace identities. This version accepts only
`skill_status: none`; selected skills, pending/inactive/unsupported evidence and
malformed or foreign reports cannot become baseline controls evidence. Opaque
engine source/closure identities remain receipts from the trusted engine port,
not caller-issued authority.

The pinned engine requires a Codex credential-file reference for scoped native
authentication. Inspection never opens the credential or executes the configured
command. An environment-only native reference may still have a valid legacy
plan while component reuse evidence remains unsupported.

Later application reuse requires separate integration with retained successful
work, occurrence identity and complete application semantics. This inspection
does not narrow settings, rewrite assignments or establish selective reuse.

The actual component fixture uses the verified pinned CLI to generate a genuine
Codex host package with `plugin build` under a 12-second setup deadline, then
relocates it and verifies the engine-produced host dispatcher manifest against
the staged source/resource closure. It preserves the recorded file modes and
guards the relocated root from writes. No Go compilation or workflow execution
is part of this setup. The first source-only attempt failed in 0.129 seconds
before the host or any RPC: the engine requires the generated
`dispatchers/dk-pr-feedback-read.json`. That failure is retained separately; a
source-staged package alone is not a qualified installed dispatcher artifact.

The canonical inspection's read-only allowlist consists of `read_asset` for the
captured source-installation record and validator bootstrap definition,
`package_identity`, `inspect_plan_pure_v1` and this component RPC. Asset reads
return exact manifest bytes; pure inspection handlers are independent of
controller callbacks. The fixture rejects every other engine operation. Its
first generated-package attempt stopped in 0.352 seconds because that asset
read was missing from the instrumentation allowlist; no component RPC ran.
Both setup failures are retained and do not count as successful inspection.
