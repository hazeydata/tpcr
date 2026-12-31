"""Step 9b: write daily year-view JSON locally after WTI calculation."""

import importlib.util
import logging
from pathlib import Path


class ForwardLog(logging.Handler):
    def __init__(self, log):
        super().__init__(logging.INFO)
        self.log = log

    def emit(self, record):
        message = record.getMessage()
        if record.levelno >= logging.ERROR:
            self.log.error(message)
        elif record.levelno >= logging.WARNING:
            self.log.warning(message)
        else:
            self.log.info(message)


def run(cfg, log) -> dict:
    script = Path(__file__).resolve().parents[2] / "scripts" / "export_year_view_data.py"
    try:
        spec = importlib.util.spec_from_file_location("tpcr_export_year_view_data", script)
        exporter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(exporter)
        handler = ForwardLog(log)
        exporter.log.addHandler(handler)
        exporter.log.setLevel(logging.INFO)
        exporter.log.propagate = False
        try:
            base = Path(cfg.wti_dir).parent
            rc = exporter.run_from_base(base, forecast_dir=cfg.forecast_dir, dimension_dir=cfg.dimension_dir)
        finally:
            exporter.log.removeHandler(handler)
        if rc != 0:
            raise RuntimeError("Year-view export failed; see exporter log")
    except Exception as e:
        log.error(f"Year-view refresh failed; continuing with remaining pipeline steps: {e}")
        return {"rows": 0, "action": "failed"}

    output = base / "year-view-data"
    return {"rows": len(exporter.PARK_NAMES), "path": str(output)}
