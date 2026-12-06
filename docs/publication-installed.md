# Fixed installed publication entries

`phase: run` now bridges `dk-pr-publish` and `dk-ci-approve` to their original
installed procedures. Publication selects changes or incoming-review merge from
the original explicit grants. Fork-CI approval retains its incoming review and
only its own grant. The original helper journals, current-evidence checks,
manual authority and uncertain-effect reconciliation remain the effect owners.
No new publisher or automatic approval is introduced.

The original four outputs are retained. `clean_review` is null for changes when
the merge job is skipped; it is boolean for incoming review. Reentry first loads
the captured original package, request and selected preset. A lost start response
is reconciled through lookup, including after suite backup and restore.

`installed-publication-original-presets` runs eight deterministic scripted-port
tests with a 15-second bound, using the checked-in source package and generated
Codex and Claude envelopes. It observes fixed inputs, explicit permissions,
typed outputs, original-attempt reuse, retained tamper refusal and backup/restore.
It requires only the repository Python test dependencies, no engine or network.
This is adapter evidence. Genuine installed helper/native review, manual gates,
remote effects and live conformance remain pending for these two entries.
