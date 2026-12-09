"""Host exports of the installed operations' canonical persistence implementation."""
from .helper_sources import load

_shared = load('persistence')
canonical = _shared.canonical
digest = _shared.digest
loads = _shared.loads
dumps = _shared.dumps
connect = _shared.connect
transaction = _shared.transaction
Database = _shared.Database
