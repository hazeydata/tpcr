"""Step 6b (REFRESH-ONLY ablation): rebuild actuals_training_v2 with OLD season rules.

Uses the existing dimseason.csv rules (no Christmas rule change) and extends
state/encoding_mappings.json only for labels appearing on or before max_park_date
(or run_date) so s06b can encode the rebuilt training rows without falling back to
code 0 while leaving future unseen season_year labels (e.g. CHRISTMAS_2026) unmapped.
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from pipeline.config import PipelineConfig
from pipeline.core import paths
from pipeline.core.encodings import extend_mappings, load_mappings, write_json_atomic
from pipeline.core.logging import PipelineLogger

_repo = Path(__file__).resolve().parents[2]
if str(_repo / "scripts") not in sys.path:
    sys.path.insert(0, str(_repo / "scripts"))

from build_actuals_training_data import TrainingInputs, build_actuals_training_data

STEP = "s06b_training_data"
MAX_STALENESS_DAYS = 2


def _refresh_mappings_through_cutoff(source: Path, target: Path, dim_dir: Path, cutoff: date) -> dict:
    existing = load_mappings(source)
    dg = pd.read_csv(dim_dir / "dimdategroupid.csv")
    se = pd.read_csv(dim_dir / "dimseason.csv")
    cutoff_iso = cutoff.isoformat()
    dg_sub = dg[dg["park_date"].astype(str) <= cutoff_iso]
    se_sub = se[se["park_date"].astype(str) <= cutoff_iso]
    extended, added = extend_mappings(
        existing,
        {
            "date_group_id": dg_sub["date_group_id"].dropna().unique(),
            "season": se_sub["season"].dropna().unique(),
            "season_year": se_sub["season_year"].dropna().unique(),
        },
    )
    write_json_atomic(target, extended)
    return {"target": str(target), "n_added": sum(len(v) for v in added.values()), "added": added}


def stale_parks(max_dates: dict[str, str | None], run_date: date) -> dict[str, str | None]:
    floor = run_date - timedelta(days=MAX_STALENESS_DAYS)
    return {
        park: d for park, d in sorted(max_dates.items())
        if d is None or date.fromisoformat(d) < floor
    }


def run(
    cfg: PipelineConfig,
    log: PipelineLogger,
    run_date: date | None = None,
    max_park_date: date | None = None,
    write_combined: bool = True,
    parks_filter: set[str] | None = None,
) -> dict:
    run_date = run_date or date.today()
    started = datetime.now(timezone.utc).isoformat()
    cutoff = max_park_date or run_date

    mappings = _refresh_mappings_through_cutoff(
        source=paths.encoding_mappings_path(cfg),
        target=paths.encoding_mappings_write_path(cfg),
        dim_dir=cfg.dimension_dir,
        cutoff=cutoff,
    )
    log.info(f"Encoding mappings (cutoff <= {cutoff.isoformat()}): {mappings['n_added']} labels added -> {mappings['target']}")

    inputs = TrainingInputs(
        synth_dir=paths.synthetic_actuals_dir(cfg),
        parquet_dir=cfg.parquet_dir,
        dim_dir=cfg.dimension_dir,
        encodings_path=paths.encoding_mappings_write_path(cfg),
        oc_path=paths.operating_calendar_path(cfg),
    )
    built = build_actuals_training_data(
        log,
        inputs,
        cfg.write_base / "matched_pairs",
        cfg.get_min_training_year,
        write_combined=write_combined,
        max_park_date=max_park_date,
        parks_filter=parks_filter,
    )

    max_dates = {p: s["max_park_date"] for p, s in built["by_park"].items()}
    ignored = {p: d for p, d in max_dates.items() if p in cfg.ignore_parks}
    stale = stale_parks({p: d for p, d in max_dates.items() if p not in cfg.ignore_parks}, run_date)
    receipt = {
        "step": STEP,
        "status": "degraded" if stale else "ok",
        "started": started,
        "finished": datetime.now(timezone.utc).isoformat(),
        "run_date": run_date.isoformat(),
        "rows_by_park": {p: s["rows"] for p, s in built["by_park"].items()},
        "real_rows_by_park": {p: s["real_rows"] for p, s in built["by_park"].items()},
        "max_park_date_by_park": max_dates,
        "training_data_end_date": max((d for d in max_dates.values() if d), default=None),
        "stale_parks": stale,
        "ignored_parks_max_park_date": ignored,
        "seconds_by_park": {p: s["seconds"] for p, s in built["by_park"].items()},
        "peak_rss_mb_by_park": {p: s["peak_rss_mb"] for p, s in built["by_park"].items()},
        "reason": (
            f"max park_date older than {run_date - timedelta(days=MAX_STALENESS_DAYS)}: {stale}"
            if stale else None
        ),
        "encodings": mappings,
        "output_dir": built["output_dir"],
    }
    write_json_atomic(paths.step_receipt_path(cfg, STEP, run_date.isoformat()), receipt)
    if stale:
        log.warning(f"s06b degraded: {receipt['reason']}")
    return {"rows": built["rows"], "receipt": receipt}
