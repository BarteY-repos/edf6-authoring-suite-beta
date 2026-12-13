from __future__ import annotations
import sys
from pathlib import Path
CORE=Path(__file__).resolve().parent/'Backend'/'Core'
if str(CORE) not in sys.path:sys.path.insert(0,str(CORE))
from static_scatter_core import SCHEMA,ScatterError,validate_spec,expand_set,expand_spec,load_and_expand,verify_project_static_scatter,placements_sha256
