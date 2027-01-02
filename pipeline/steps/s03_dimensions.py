"""Step 3: Dimension Tables + Park Hours + Closures.

Loads dimension tables, rebuilds dimseason.csv from dimdategroupid.csv with the
current season rules into the write base, and refreshes state/encoding_mappings.json
(append-only) so s08_forecast never sees unmapped season labels.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

import pandas as pd

from pipeline.config import PipelineConfig
from pipeline.core import paths
from pipeline.core.encodings import refresh_mappings_file
from pipeline.core.logging import PipelineLogger
from pipeline.core.validation import require_file

_repo = Path(__file__).resolve().parents[2]
if str(_repo / "src") not in sys.path:
    sys.path.insert(0, str(_repo / "src"))

from build_dimseason import assign_seasons


def rebuild_dimseason(source_dim_dir: Path, target_dim_dir: Path) -> Path:
    target_dim_dir.mkdir(parents=True, exist_ok=True)
    source_groups = source_dim_dir / "dimdategroupid.csv"
    target_groups = target_dim_dir / "dimdategroupid.csv"
    if source_groups.resolve() != target_groups.resolve():
        shutil.copyfile(source_groups, target_groups)
    seasons = assign_seasons(pd.read_csv(source_groups, low_memory=False), logging.getLogger("s03_dimensions"))
    out = seasons[["park_date", "season", "season_year"]].sort_values("park_date").reset_index(drop=True)
    target = target_dim_dir / "dimseason.csv"
    tmp = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    out.to_csv(tmp, index=False)
    os.replace(tmp, target)
    return target


def run(cfg: PipelineConfig, log: PipelineLogger) -> dict:
    """Load, validate, and refresh dimension tables and encoding mappings."""

    log.info("=" * 60)
    log.info("STEP 3: DIMENSIONS + PARK HOURS + CLOSURES")
    log.info("=" * 60)

    if cfg.shadow:
        log.info("Shadow mode: validating production dimension tables exist")

    critical_files = [
        (cfg.dimension_dir / "dimentity.csv", "Entity dimension table"),
        (cfg.dimension_dir / "dimdategroupid.csv", "Date group ID dimension"),
        (cfg.dimension_dir / "dimseason.csv", "Season dimension"),
        (cfg.dimension_dir / "dimparkhours.csv", "Park hours dimension"),
    ]

    found = 0
    for path, desc in critical_files:
        try:
            require_file(path, desc)
            found += 1
            log.info(f"  \u2714 {desc}: {path.name}")
        except Exception as e:
            log.warning(f"  \u2718 {desc}: {e}")

    dim_dir = cfg.write_base / "dimension_tables"
    if (cfg.dimension_dir / "dimdategroupid.csv").exists():
        season_path = rebuild_dimseason(cfg.dimension_dir, dim_dir)
        log.info(f"Season dimension rebuilt from the current rules -> {season_path}")
        if paths.encoding_mappings_path(cfg).exists():
            mappings = refresh_mappings_file(
                source=paths.encoding_mappings_path(cfg),
                target=paths.encoding_mappings_write_path(cfg),
                dim_dir=dim_dir,
            )
            log.info(f"Encoding mappings: {mappings['n_added']} labels added -> {mappings['target']}")

    oc_path = cfg.output_base / "operating_calendar" / "operating_calendar.parquet"
    if oc_path.exists():
        log.info(f"  \u2714 Operating calendar: {oc_path.name}")
        found += 1
    else:
        log.warning("  \u2718 Operating calendar not found \u2014 forecasts will assume all entities operating")

    log.info(f"Dimensions: {found}/{len(critical_files) + 1} files present")
    return {"rows": 0, "files_found": found}
