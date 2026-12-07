"""Fixed original post-rmdir rollback entry; no selectable injury."""
from pathlib import Path
import runpy
runpy.run_path(str(Path(__file__).with_name("driver.py")))["run"]("post-rmdir-rollback")
