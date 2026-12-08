# Installed preference operations

The original preference contract returns scoped records or removals with
provenance and readback. It requires exact atomic writes and overlap resolution
without invented precedence ([inventory](../baselines/inventory.json),
`dk-preferences`). The supported operations are `set_preference` and
`remove_preference`, with `add_scope` limited to personal or the target repository
scope. Updates retain saved application modes. See the original
[procedure](configuration-skills.md#saved-changes) and
[scope rules](configuration-skills.md#scoped-preferences).

The current-source checks in
[test_installed_preferences_operations.py](../tests/unit/test_installed_preferences_operations.py)
use the installed public `dk-preferences` dispatcher and its existing
`mode: change` envelope. They add no mode or option. Engine captures, native
outputs and input gates are scripted fail-closed ports; the configuration view,
operation validation, canonical FileStore/CAS, SQLite ledger and suite
backup/delete/restore are actual implementations. Initial saved records are
explicit fixture input, with no fabricated assessment or native receipt.

| Required observation | Catalog selector | Bound |
| --- | --- | --- |
| A list/inspect ask reaches the original assignment with the exact applicable personal and repository records, configuration paths and source IDs; a cancelled proposal reports those records while saving nothing | `installed-preferences-list-inspect-provenance` | 30s |
| A lost-start update reconciles its original claim after suite restore; its stable ID and saved review mode survive a changed default; removing that exact ID reads back the removal and restores the original settled write without another session or effect | `installed-preferences-update-remove-original-recovery` | 30s |
| An overlapping preference writes nothing and opens one original gate; suite restore retains it; only its recorded answer permits replacement, leaving unrelated scopes intact | `installed-preferences-contradiction-original-gate-recovery` | 30s |
| A resolution citing an invented answer rejects before semantic assessment, gate creation, CAS or an effect | `installed-preferences-invented-answer-refusal` | 30s |

Every selector is independent and requires the current installed configuration
fixture, bundled role/control sources and a disposable local filesystem with
SQLite. No engine, provider, container or remote access is required. The
list/inspect case checks the original change procedure's cancelled report and
complete native assignment; it does not claim a new public structured listing
schema. The gate remains engine-port fixture evidence, and suite restore keeps
the scripted engine state available. This is not a whole engine-state-loss test.

The base is actual CF main `f82fc095e2818e30ecbfa3104216c721547da41e`, whose
tree equals the settled CF312 source. Existing historical onboarding/preferences
engine results remain bound to their own inputs. These controls do not establish
current-source native execution, generated-host runtime, live adherence or a
functional release. Those qualifications remain pending.
