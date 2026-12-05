# Occurrence effort source assets

`derived_package._native_control_assets(record, original_files)` is a private,
pure codec over a locally prepared record and captured original package bytes.
The caller owns source capture and semantic admission. It neither stages a
package nor authorizes a native task. Explicit native controls still HOLD.

A requested supported definition effort changes only the original role's
canonical `reasoning-effort` line, or appends that line when absent. All other
bytes survive, including an inherited model. A separately requested model is
bound as a request and is not substituted into the role. Explicit `none` stays
literal. An equal original effort reuses its exact selector/path/bytes.
Absent, empty and model-only agent declarations emit no effort assets.

The fixed recipe changes only the initial native definition catalog. Each
occurrence has a `{task, native_control}` draft binding; the control is closed
and retains the full request/base digest. Private aliases use a truncated
binding hash with independent full-hash and alias collision checks. The draft
manifest records all source/asset bytes and modes and says
`execution_authority: false`. It is not a retained staging/recovery receipt.

At most 40 original task occurrences and the existing package limits apply.
Definitions and the manifest are bounded to 1 MiB. Current definition literals
are `none`, `minimal`, `low`, `medium`, `high`, `xhigh`; `max` and `ultra` refuse.
This is source derivation, not provider availability or observed effort proof.
Actual staging, claim/currentness/recovery consumers, genuine native model and
effort observations, selected resources/children, both hosts and the complete
original F08/#16 scope remain separate prerequisites. No guard is lifted.
