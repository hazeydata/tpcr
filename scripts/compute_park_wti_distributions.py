#!/usr/bin/env python3
"""
Compute per-park WTI distributions from historical data.

Output: <output-base>/state/park_wti_distributions.json
With --site-dir PATH (a hazeydata.ai checkout), also writes both site copies,
PATH/theme-park-crowd-report/year-view-data/distributions.json and
PATH/year-view-data/distributions.json. Without --site-dir nothing is written
into the site.

Used by all visual surfaces (Discord bot, stream dashboard, web) for
per-park Benedictus color scaling. A "red day" at MK means busy FOR MK,
not compared to all parks.

Run after WTI calculation. The optional pipeline step s09c_distributions is
not in the daily step order; run it with --step s09c_distributions.
"""

import argparse
import json
import logging
import sys
from pathlib import Path

import duckdb

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

DEFAULT_OUTPUT_BASE = Path.home() / "hazeydata" / "pipeline"
SITE_COPIES = (
    Path("theme-park-crowd-report") / "year-view-data" / "distributions.json",
    Path("year-view-data") / "distributions.json",
)


def compute(wti_path):
    con = duckdb.connect()
    df = con.execute(f"""
        SELECT
            park_code,
            COUNT(*) as n_days,
            ROUND(MIN(wti), 1) as min,
            ROUND(PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY wti), 1) as p5,
            ROUND(PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY wti), 1) as p25,
            ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY wti), 1) as median,
            ROUND(PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY wti), 1) as p75,
            ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY wti), 1) as p95,
            ROUND(MAX(wti), 1) as max
        FROM read_parquet('{wti_path}')
        WHERE source = 'historical'
        GROUP BY park_code
        HAVING COUNT(*) >= 30
        ORDER BY park_code
    """).fetchdf()

    if df.empty:
        con.close()
        return None

    all_df = con.execute(f"""
        SELECT
            COUNT(*) as n_days,
            ROUND(MIN(wti), 1) as min,
            ROUND(PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY wti), 1) as p5,
            ROUND(PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY wti), 1) as p25,
            ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY wti), 1) as median,
            ROUND(PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY wti), 1) as p75,
            ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY wti), 1) as p95,
            ROUND(MAX(wti), 1) as max
        FROM read_parquet('{wti_path}')
        WHERE source = 'historical'
    """).fetchdf()
    con.close()

    def row_dict(row):
        return {
            "p5": float(row["p5"]),
            "p25": float(row["p25"]),
            "median": float(row["median"]),
            "p75": float(row["p75"]),
            "p95": float(row["p95"]),
            "min": float(row["min"]),
            "max": float(row["max"]),
            "n_days": int(row["n_days"]),
        }

    all_row = all_df.iloc[0]
    distributions = {"ALL": row_dict(all_row)}
    log.info("  ALL: p5=%.1f  median=%.1f  p95=%.1f  (n=%d days)", all_row["p5"], all_row["median"], all_row["p95"], all_row["n_days"])
    for _, row in df.iterrows():
        park = row["park_code"]
        distributions[park] = row_dict(row)
        log.info(
            "  %s: p5=%.1f  median=%.1f  p95=%.1f  (n=%d days)",
            park, row["p5"], row["median"], row["p95"], row["n_days"],
        )
    return distributions


def run(output_base, site_dir=None):
    output_base = Path(output_base)
    wti_path = output_base / "wti" / "wti.parquet"
    log.info("=" * 60)
    log.info("COMPUTE PARK WTI DISTRIBUTIONS")
    log.info("=" * 60)

    if not wti_path.is_file():
        log.error("WTI file not found: %s", wti_path)
        return 1

    distributions = compute(wti_path)
    if distributions is None:
        log.error("No historical WTI data found")
        return 1

    state_path = output_base / "state" / "park_wti_distributions.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    with open(state_path, "w") as f:
        json.dump(distributions, f, indent=2)
    log.info("Wrote %s (%d parks)", state_path, len(distributions))

    if site_dir is not None:
        for rel in SITE_COPIES:
            path = Path(site_dir) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w") as f:
                json.dump(distributions, f, separators=(",", ":"))
            log.info("Wrote %s", path)

    log.info("=" * 60)
    log.info("Done — %d parks with distributions", len(distributions))
    log.info("=" * 60)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compute per-park WTI distributions")
    parser.add_argument("--output-base", type=Path, default=DEFAULT_OUTPUT_BASE,
                        help="Pipeline data directory (default ~/hazeydata/pipeline)")
    parser.add_argument("--site-dir", type=Path, default=None,
                        help="hazeydata.ai checkout; writes both distributions.json copies there")
    args = parser.parse_args(argv)
    return run(args.output_base, args.site_dir)


if __name__ == "__main__":
    sys.exit(main())
