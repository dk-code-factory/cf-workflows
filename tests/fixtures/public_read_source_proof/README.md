The test-only `original_evidence.py` is the exact original fixed Read collector
from commit `99dc09d1286bdd591b790dea9252e043c01a3877`, SHA-256
`fc31dc5ba6d25e2a5546b9142f75d853128a4cc2a79af8016bdbb0e4beeabd52`.
It provides the byte-for-byte full-capture differential oracle in
`test_public_read_source_proof.py`; no product module imports it. Shipping this
fixed test input avoids depending on an unpublished historical Git object.
The test retains every output field, normalizes only the two destination paths,
and compares every captured file byte. No workflow/runtime success is claimed.
