"""Source-only fixed Docker controller overlay; no build or runtime entry.

The common F4 CLI/archive/compiler/guardian receipts must be frozen before a
separate build proposal can consume these three files. Common AUTH is unchanged.
"""
import hashlib
from pathlib import Path

SOURCE=Path(__file__).resolve().parent/'fixtures/issue_alternatives/f4_disposition'
OVERLAYS=('controller.go','controller_test.go','bridge.go')


def sources(destination):
    """Materialize exactly the separate reviewed test-controller source overlay."""
    destination=Path(destination)
    destination.mkdir()
    for name in OVERLAYS:
        (destination/name).write_bytes((SOURCE/name).read_bytes())
    return {name:hashlib.sha256((destination/name).read_bytes()).hexdigest() for name in OVERLAYS}
