"""Owned disposable parent-loss harness; source and paths come from test only."""
import json,sys,time
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from prfix import capture,ordinary_process
ordinary_process._GUARDIAN=Path(sys.argv[2])
# The transport derives its ONE fixed worker sibling from __file__. Tests supply
# a declared copied mechanism worker, never a production path or environment opt.
capture.__file__=str(Path(sys.argv[3])/'prfix/capture.py')
packet=json.loads(Path(sys.argv[4]).read_bytes())
capture._run_original_helper(Path(sys.argv[3]),'invoke',json.dumps(packet).encode(),time.monotonic()+2)
