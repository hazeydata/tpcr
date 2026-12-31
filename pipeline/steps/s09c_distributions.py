"""Optional step: recompute per-park WTI distributions locally.

Not in STEP_ORDER, so the daily run never calls it. Run it by hand with
--step s09c_distributions after it is added to the order, or call
scripts/compute_park_wti_distributions.py directly. It writes only
<output-base>/state/park_wti_distributions.json and never the site.
"""

import importlib.util
from pathlib import Path


def run(cfg, log) -> dict:
    script = Path(__file__).resolve().parents[2] / "scripts" / "compute_park_wti_distributions.py"
    spec = importlib.util.spec_from_file_location("tpcr_compute_park_wti_distributions", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    base = Path(cfg.wti_dir).parent
    rc = module.run(base)
    if rc != 0:
        return {"rows": 0, "action": "failed"}
    return {"rows": 1, "path": str(base / "state" / "park_wti_distributions.json")}
