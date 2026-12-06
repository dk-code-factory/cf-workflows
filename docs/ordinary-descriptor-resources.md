The private original-main producer already captures the complete ordinary
capsule as explicit Sources. Its unchanged plugin descriptor omits the retained
native-control originals, ordinary-input originals and native-controls.json.
The new `ordinary_resources.stage` source producer creates a finite outer
descriptor wrapper around an already validated ordinary capsule. It performs no
engine inspection, admission or execution. Public execution remains HOLD.

The wrapper archives the original plugin.yaml and closure.json under
`.ordinary-resource-originals/` and adds one typed
`workflows/helpers/prfix/ordinary_resources.json` record. That record binds the
complete validated input inventory, including every helper present in the
original stage, its modes and SHA-256 digests, the original capsule identity and
its dispatcher provenance. No maintained helper-name list or directory glob
selects extra files. Literal resource entries for every validated file and the
three wrapper files are appended to the existing block-style resources list.
Original descriptor bytes remain in order; skill, dispatcher and workflow
bindings stay exact. The producer accepts the existing authored two-space and
generated four-space list indentation, and refuses unsupported descriptor forms.

Before the original ordinary capsule validator runs, the fixed helper codec
verifies the complete wrapper file set, exact derived descriptor, archive modes
and bytes, current closure and capsule association. It restores the exact
original descriptor and closure. The original capsule validator then restores its
original v2 closure and invokes the unchanged strict v2 validator. An absent
wrapper returns the existing source dictionary unchanged. A wrapper is source
data, never evidence of execution authority or of an authenticated current owner.
The original retained-source reader still independently authenticates the actual
engine capture, helper aliases, mounted bytes, current physical owner and original
caller deadline before and after consumption.

The stable resource-package reservation derives from the original input,
prepared digest and provenance. A replay validates only the original retained
wrapper before consulting mutable source. Lost receipts, missing archives or
changed retained bytes refuse without repair. Lost responses after publication
and concurrent matching first writers reopen one exact retained package. A
different valid source candidate under the same original input refuses rather
than adopting the first writer's package. The existing full-source A request
producer consumes the wrapper through these same validators without changing the
original main/cycle/stage/batch/group/task/native graph or controls.

`ordinary-descriptor-resource-closure` is a 15-second pure source piece in
`tests/ordinary_descriptor_resources_pieces.json`. Its prerequisite is corrected
original-main source producer dd7f0fc and its native-control-v2/ordinary-capsule
source dependencies. It checks actual package.declared_closure/package.check,
both original validators, the existing A request producer, actual runtime staging
of host-dispatcher metadata, missing/extra/foreign/mutated/rehashed wrappers,
symlinks, source mutation, source removal, partial loss, concurrent publication,
and the scripted authenticated retained-reader deadline/owner/mount fences.
This is not an engine runtime or generated-package acceptance result.

The qualified engine C collector's source path is
`plugins.Capture -> loadCaptured -> descriptor resources -> resource ->
resourcePath -> localPath/checkSourcePath/read`. `localPath` permits literal dot
components such as `.native-control-originals/closure.json`; it rejects absolute
paths, traversal, backslashes, NUL and expressions. Each explicit file is lstat
checked and read through the rooted no-symlink path, with regular-file, size,
mode, identity and before/after checks. No hidden-file filter or glob is applied
to these resource strings. Captured file bytes, modes and resource provenance
are copied into the package manifest. The source qualification packet binds the
exact descriptor.go, closure.go and capture.go hashes from qualified engine C.
No engine collector or build semantics are changed here; actual generated
package qualification remains a separate coordinator gate.
