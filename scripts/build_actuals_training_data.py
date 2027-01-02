#!/usr/bin/env python3
"""
Build Actuals-Only Training Data (ACTUALS-FIRST methodology)

Creates training rows for forecast models that predict actual wait time from
temporal features ONLY — no posted_time. POSTED is used only for conversion
(synthetic actuals); forecasting deals in actuals.

Data sources:
- Synthetic actuals (90M+ rows) — weight 1.0
- Real ACTUAL observations (2.5M rows) — weight 3.5× / 10× (set by s07)

Output: matched_pairs/actuals_training_v2/{PARK}.parquet (per park, read by s07)
        and optionally matched_pairs/actuals_training_v2.parquet (combined copy).
Every output file is written to a temp path and renamed into place only after
all parks built, so a crash leaves the previous complete files untouched.

Encodings come from state/encoding_mappings.json. A label that is not in the
mapping raises UnmappedLabelError instead of silently dropping the row; run
pipeline.core.encodings.refresh_mappings_file (s06b does) first.
"""

from __future__ import annotations

import argparse
import logging
import os
import resource
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

import duckdb
import pandas as pd

if str(Path(__file__).parent.parent / "src") not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from pipeline.config import PipelineConfig
from pipeline.core.encodings import UnmappedLabelError, load_mappings
from pipeline.core.park_codes import entity_to_park, park_code_sql

DEFAULT_OUTPUT_BASE = Path("/home/wilma/hazeydata/pipeline")


class TrainingBuildError(RuntimeError):
    pass


@dataclass(frozen=True)
class TrainingInputs:
    synth_dir: Path
    parquet_dir: Path
    dim_dir: Path
    encodings_path: Path
    oc_path: Path
    season_path: Path | None = None

    @classmethod
    def under(cls, base: Path) -> "TrainingInputs":
        return cls(
            synth_dir=base / "synthetic_actuals",
            parquet_dir=base / "fact_tables" / "parquet",
            dim_dir=base / "dimension_tables",
            encodings_path=base / "state" / "encoding_mappings.json",
            oc_path=base / "operating_calendar" / "operating_calendar.parquet",
        )


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )
    return logging.getLogger(__name__)


def _peak_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def _register_mapping_table(con: duckdb.DuckDBPyConnection, table_name: str, mapping: dict[str, int]) -> None:
    df = pd.DataFrame({"label": list(mapping.keys()), "code": [int(v) for v in mapping.values()]})
    con.register(f"_{table_name}_df", df)
    con.execute(f"CREATE OR REPLACE TEMP TABLE {table_name} AS SELECT CAST(label AS VARCHAR) AS label, CAST(code AS BIGINT) AS code FROM _{table_name}_df")
    con.unregister(f"_{table_name}_df")


def _synth_source_for_park(synth_dir: Path, park_code: str) -> str:
    direct = synth_dir / f"{park_code}.parquet"
    if direct.exists():
        return direct.as_posix()
    if park_code in ("TDL", "TDS") and (synth_dir / "TD.parquet").exists():
        return (synth_dir / "TD.parquet").as_posix()
    return (synth_dir / "*.parquet").as_posix()


def build_actuals_training_data(
    logger,
    inputs: TrainingInputs,
    output_dir: Path,
    min_training_year: Callable[[str], int],
    write_combined: bool = True,
    max_park_date: date | None = None,
    parks_filter: set[str] | None = None,
    memory_limit: str = "3GB",
    threads: int = 2,
) -> dict:
    """Build actuals-only training data (synthetic + real, no posted_time).

    Streams per-park parquet directly from DuckDB with bounded memory so large
    parks (MK, DL) do not spike RSS. Returns a receipt with per-park counts and
    max_park_date. Raises TrainingBuildError or UnmappedLabelError.
    """
    synth_dir = inputs.synth_dir
    parquet_dir = inputs.parquet_dir
    dim_dir = inputs.dim_dir
    oc_path = inputs.oc_path

    logger.info("=" * 60)
    logger.info("BUILDING ACTUALS-ONLY TRAINING DATA (ACTUALS-FIRST)")
    logger.info("=" * 60)

    start_time = time.time()

    if not synth_dir.exists() or not any(synth_dir.glob("*.parquet")):
        raise TrainingBuildError(f"Synthetic actuals not found: {synth_dir}")

    dategroupid_path = dim_dir / "dimdategroupid.csv"
    season_path = inputs.season_path or dim_dir / "dimseason.csv"
    parkhours_path = dim_dir / "dimparkhours.csv"
    entity_path = dim_dir / "dimentity.csv"

    for p in [dategroupid_path, season_path, entity_path]:
        if not p.exists():
            raise TrainingBuildError(f"Required dimension table not found: {p}")

    if not inputs.encodings_path.exists():
        raise TrainingBuildError(f"Encoding mappings not found: {inputs.encodings_path}")

    encodings = load_mappings(inputs.encodings_path)
    dg_mapping = encodings["date_group_id"]
    season_mapping = encodings["season"]
    sy_mapping = encodings["season_year"]

    use_operating_calendar = oc_path.exists()
    if use_operating_calendar:
        logger.info(f"Using operating calendar: {oc_path}")
    else:
        logger.info("Operating calendar not found; assuming all operating")

    output_dir.mkdir(parents=True, exist_ok=True)
    chunk_dir = output_dir / f".actuals_training_v2.staging-{os.getpid()}"
    duck_tmp = chunk_dir / "_duckdb_tmp"
    if chunk_dir.exists():
        shutil.rmtree(chunk_dir)
    duck_tmp.mkdir(parents=True)

    con = duckdb.connect()
    con.execute(f"SET memory_limit='{memory_limit}'")
    con.execute(f"SET threads={int(threads)}")
    con.execute(f"SET temp_directory='{duck_tmp.as_posix()}'")

    _register_mapping_table(con, "enc_dg", dg_mapping)
    _register_mapping_table(con, "enc_season", season_mapping)
    _register_mapping_table(con, "enc_sy", sy_mapping)

    synth_pattern = (synth_dir / "*.parquet").as_posix()
    parquet_str = parquet_dir.as_posix()
    dg_path = dategroupid_path.as_posix()
    season_path_str = season_path.as_posix()
    ph_path = parkhours_path.as_posix()
    entity_path_str = entity_path.as_posix()

    if use_operating_calendar:
        oc_str = oc_path.as_posix()
        operating_filter = f"""
        operating AS (
            SELECT entity_code, CAST(park_date AS DATE) as park_date
            FROM read_parquet('{oc_str}')
            WHERE is_operating = TRUE
        ),
        """
        actual_filter = "AND EXISTS (SELECT 1 FROM operating o WHERE o.entity_code = a.entity_code AND o.park_date = CAST(a.park_date AS DATE))"
        synth_filter = "AND EXISTS (SELECT 1 FROM operating o WHERE o.entity_code = s.entity_code AND o.park_date = CAST(s.park_date AS DATE))"
    else:
        operating_filter = ""
        actual_filter = ""
        synth_filter = ""

    if parkhours_path.exists():
        parkhours_cte = f"""
        parkhours AS (
            SELECT park, CAST(date AS DATE) as park_date,
                   EXTRACT(HOUR FROM CAST(opening_time AS TIMESTAMP)) as open_hour,
                   EXTRACT(MINUTE FROM CAST(opening_time AS TIMESTAMP)) as open_minute
            FROM read_csv('{ph_path}', AUTO_DETECT=TRUE)
            WHERE opening_time IS NOT NULL
        ),
        """
        parkhours_join_synth = f"""
        LEFT JOIN parkhours ph ON ({park_code_sql("s.entity_code")}) = UPPER(ph.park) AND CAST(s.park_date AS DATE) = ph.park_date
        """
        parkhours_join_actual = f"""
        LEFT JOIN parkhours ph ON ({park_code_sql("a.entity_code")}) = UPPER(ph.park) AND CAST(a.park_date AS DATE) = ph.park_date
        """
        mins_since_open_synth = """
        CASE WHEN ph.open_hour IS NOT NULL THEN
            (EXTRACT(HOUR FROM CAST(s.observed_at AS TIMESTAMP)) - ph.open_hour) * 60 +
            (EXTRACT(MINUTE FROM CAST(s.observed_at AS TIMESTAMP)) - ph.open_minute)
        ELSE NULL END
        """
        mins_since_open_actual = """
        CASE WHEN ph.open_hour IS NOT NULL THEN
            (EXTRACT(HOUR FROM a.observed_at_ts) - ph.open_hour) * 60 +
            (EXTRACT(MINUTE FROM a.observed_at_ts) - ph.open_minute)
        ELSE NULL END
        """
    else:
        parkhours_cte = ""
        parkhours_join_synth = ""
        parkhours_join_actual = ""
        mins_since_open_synth = "NULL"
        mins_since_open_actual = "NULL"

    valid_entities = f"""
    valid_entities AS (
        SELECT code as entity_code
        FROM read_csv('{entity_path_str}', AUTO_DETECT=TRUE)
        WHERE fastpass_booth = FALSE
    ),
    """

    total_rows = 0
    total_synthetic = 0
    total_real = 0
    by_park: dict[str, dict] = {}
    try:
        entities = sorted(
            r[0] for r in con.execute(
                f"SELECT DISTINCT entity_code FROM read_parquet('{synth_pattern}') WHERE entity_code IS NOT NULL"
            ).fetchall()
        )
        park_to_entities: dict[str, list[str]] = {}
        for e in entities:
            park = entity_to_park(e)
            park_to_entities.setdefault(park, []).append(e)
        parks = sorted(park_to_entities.keys())
        if parks_filter:
            parks = [p for p in parks if p in parks_filter]
        logger.info(f"Chunking by park: {len(parks)} parks, {sum(len(park_to_entities[p]) for p in parks)} entities")

        cutoff_iso = max_park_date.isoformat() if max_park_date is not None else None
        cutoff_filter_actual = f"AND CAST(a.park_date AS DATE) <= DATE '{cutoff_iso}'" if cutoff_iso else ""
        cutoff_filter_synth = f"AND CAST(s.park_date AS DATE) <= DATE '{cutoff_iso}'" if cutoff_iso else ""

        for park_idx, park_code in enumerate(parks, 1):
            park_start = time.time()
            chunk_entities = park_to_entities[park_code]
            entity_list = "', '".join(chunk_entities)
            entity_filter = f"AND s.entity_code IN ('{entity_list}')"
            entity_filter_actual = f"AND a.entity_code IN ('{entity_list}')"
            park_synth_src = _synth_source_for_park(synth_dir, park_code)

            min_year = min_training_year(park_code)
            year_filter_actual = f"AND EXTRACT(YEAR FROM CAST(a.park_date AS DATE)) >= {min_year}" if min_year > 0 else ""
            year_filter_synth = f"AND EXTRACT(YEAR FROM CAST(s.park_date AS DATE)) >= {min_year}" if min_year > 0 else ""
            if min_year > 0:
                logger.info(f"  [{park_idx}/{len(parks)}] {park_code}: applying min_training_year={min_year} (real + synthetic)")

            base_cte = f"""
            WITH {operating_filter}
            {valid_entities}
            {parkhours_cte}
            synthetic AS (
                SELECT
                    s.entity_code,
                    CAST(s.park_date AS DATE) as park_date,
                    CAST(s.observed_at AS VARCHAR) as observed_at,
                    CAST(s.observed_at AS TIMESTAMP) as observed_at_ts,
                    CAST(s.synthetic_actual AS DOUBLE) as actual_time,
                    dg.date_group_id,
                    se.season,
                    se.season_year,
                    EXTRACT(HOUR FROM CAST(s.observed_at AS TIMESTAMP)) as hour_of_day,
                    (EXTRACT(HOUR FROM CAST(s.observed_at AS TIMESTAMP)) - 6) * 60 + EXTRACT(MINUTE FROM CAST(s.observed_at AS TIMESTAMP)) as mins_since_6am,
                    {mins_since_open_synth} as mins_since_open
                FROM read_parquet('{park_synth_src}') s
                INNER JOIN valid_entities ve ON s.entity_code = ve.entity_code
                LEFT JOIN read_csv('{dg_path}', AUTO_DETECT=TRUE) dg ON CAST(s.park_date AS DATE) = CAST(dg.park_date AS DATE)
                LEFT JOIN read_csv('{season_path_str}', AUTO_DETECT=TRUE) se ON CAST(s.park_date AS DATE) = CAST(se.park_date AS DATE)
                {parkhours_join_synth}
                WHERE dg.date_group_id IS NOT NULL AND se.season IS NOT NULL AND se.season_year IS NOT NULL
                  AND s.synthetic_actual > 0
                  {entity_filter}
                  {synth_filter}
                  {year_filter_synth}
                  {cutoff_filter_synth}
            ),
            real_actuals AS (
                SELECT
                    a.entity_code,
                    CAST(a.park_date AS DATE) as park_date,
                    CAST(a.observed_at AS VARCHAR) as observed_at,
                    a.observed_at_ts,
                    CAST(a.wait_time_minutes AS DOUBLE) as actual_time,
                    dg.date_group_id,
                    se.season,
                    se.season_year,
                    EXTRACT(HOUR FROM a.observed_at_ts) as hour_of_day,
                    (EXTRACT(HOUR FROM a.observed_at_ts) - 6) * 60 + EXTRACT(MINUTE FROM a.observed_at_ts) as mins_since_6am,
                    {mins_since_open_actual} as mins_since_open
                FROM read_parquet('{parquet_str}/*.parquet') a
                INNER JOIN valid_entities ve ON a.entity_code = ve.entity_code
                LEFT JOIN read_csv('{dg_path}', AUTO_DETECT=TRUE) dg ON CAST(a.park_date AS DATE) = CAST(dg.park_date AS DATE)
                LEFT JOIN read_csv('{season_path_str}', AUTO_DETECT=TRUE) se ON CAST(a.park_date AS DATE) = CAST(se.park_date AS DATE)
                {parkhours_join_actual}
                WHERE a.wait_time_type = 'ACTUAL'
                  AND a.wait_time_minutes IS NOT NULL
                  AND a.wait_time_minutes > 0
                  AND dg.date_group_id IS NOT NULL AND se.season IS NOT NULL AND se.season_year IS NOT NULL
                  {entity_filter_actual}
                  {year_filter_actual}
                  {actual_filter}
                  {cutoff_filter_actual}
            ),
            combined AS (
                SELECT entity_code, park_date, observed_at, observed_at_ts, actual_time,
                       date_group_id, season, season_year, hour_of_day, mins_since_6am, mins_since_open,
                       TRUE as is_synthetic FROM synthetic
                UNION ALL
                SELECT entity_code, park_date, observed_at, observed_at_ts, actual_time,
                       date_group_id, season, season_year, hour_of_day, mins_since_6am, mins_since_open,
                       FALSE as is_synthetic FROM real_actuals
            ),
            encoded AS (
                SELECT
                    c.entity_code,
                    c.park_date,
                    c.observed_at,
                    c.observed_at_ts,
                    c.actual_time,
                    c.date_group_id,
                    c.season,
                    c.season_year,
                    c.hour_of_day,
                    c.mins_since_6am,
                    c.mins_since_open,
                    c.is_synthetic,
                    edg.code AS date_group_id_encoded,
                    ese.code AS season_encoded,
                    esy.code AS season_year_encoded
                FROM combined c
                LEFT JOIN enc_dg edg ON CAST(c.date_group_id AS VARCHAR) = edg.label
                LEFT JOIN enc_season ese ON CAST(c.season AS VARCHAR) = ese.label
                LEFT JOIN enc_sy esy ON CAST(c.season_year AS VARCHAR) = esy.label
            )
            """

            dest = chunk_dir / f"{park_code}.parquet"
            con.execute(f"""
                COPY (
                    {base_cte}
                    SELECT * FROM encoded ORDER BY entity_code, observed_at
                ) TO '{dest.as_posix()}' (FORMAT PARQUET)
            """)

            stats_row = con.execute(f"""
                SELECT
                    COUNT(*) AS n_rows,
                    SUM(CASE WHEN is_synthetic THEN 1 ELSE 0 END) AS n_synth,
                    SUM(CASE WHEN NOT is_synthetic THEN 1 ELSE 0 END) AS n_real,
                    CAST(MAX(park_date) AS VARCHAR) AS max_d,
                    CAST(MAX(CASE WHEN NOT is_synthetic THEN park_date END) AS VARCHAR) AS max_real_d,
                    SUM(CASE WHEN date_group_id_encoded IS NULL THEN 1 ELSE 0 END) AS bad_dg,
                    SUM(CASE WHEN season_encoded IS NULL THEN 1 ELSE 0 END) AS bad_se,
                    SUM(CASE WHEN season_year_encoded IS NULL THEN 1 ELSE 0 END) AS bad_sy
                FROM read_parquet('{dest.as_posix()}')
            """).fetchone()

            n_rows = int(stats_row[0] or 0)
            if n_rows == 0:
                dest.unlink(missing_ok=True)
                logger.info(f"  [{park_idx}/{len(parks)}] {park_code}: 0 rows (skip)")
                continue

            if stats_row[5] or stats_row[6] or stats_row[7]:
                unmapped: dict[str, list[str]] = {}
                for col, code_col in (
                    ("date_group_id", "date_group_id_encoded"),
                    ("season", "season_encoded"),
                    ("season_year", "season_year_encoded"),
                ):
                    vals = [
                        str(r[0]) for r in con.execute(
                            f"SELECT DISTINCT {col} FROM read_parquet('{dest.as_posix()}') WHERE {code_col} IS NULL"
                        ).fetchall()
                    ]
                    if vals:
                        unmapped[col] = vals
                raise UnmappedLabelError(unmapped)

            n_synth = int(stats_row[1] or 0)
            n_real = int(stats_row[2] or 0)
            by_park[park_code] = {
                "rows": n_rows,
                "real_rows": n_real,
                "max_park_date": stats_row[3],
                "max_real_park_date": stats_row[4],
                "dropped_no_dimension": 0,
                "seconds": round(time.time() - park_start, 1),
                "peak_rss_mb": _peak_rss_mb(),
            }
            logger.info(f"  [{park_idx}/{len(parks)}] {park_code}: {n_rows:,} rows (synth: {n_synth:,}, real: {n_real:,}) in {by_park[park_code]['seconds']}s")
    except BaseException:
        shutil.rmtree(chunk_dir, ignore_errors=True)
        raise
    finally:
        con.close()

    shutil.rmtree(duck_tmp, ignore_errors=True)

    for stats in by_park.values():
        total_rows += stats["rows"]
        total_real += stats["real_rows"]
        total_synthetic += stats["rows"] - stats["real_rows"]

    if total_rows == 0:
        shutil.rmtree(chunk_dir, ignore_errors=True)
        raise TrainingBuildError("No actuals training rows generated")

    output_dir_parks = output_dir / "actuals_training_v2"
    output_dir_parks.mkdir(exist_ok=True)
    for park_code in sorted(by_park):
        os.replace(chunk_dir / f"{park_code}.parquet", output_dir_parks / f"{park_code}.parquet")
    shutil.rmtree(chunk_dir, ignore_errors=True)

    combined_path = output_dir / "actuals_training_v2.parquet"
    if write_combined:
        combined_tmp = output_dir / f".actuals_training_v2.parquet.tmp-{os.getpid()}"
        pattern = (output_dir_parks / "*.parquet").as_posix()
        con2 = duckdb.connect()
        try:
            con2.execute(f"SET memory_limit='{memory_limit}'")
            con2.execute(f"SET threads={int(threads)}")
            con2.execute(f"""
                COPY (
                    SELECT * FROM read_parquet('{pattern}')
                    ORDER BY entity_code, observed_at
                ) TO '{combined_tmp.as_posix()}' (FORMAT PARQUET)
            """)
        except BaseException:
            combined_tmp.unlink(missing_ok=True)
            raise
        finally:
            con2.close()
        os.replace(combined_tmp, combined_path)

    elapsed = time.time() - start_time
    logger.info("=" * 60)
    logger.info("ACTUALS TRAINING DATA BUILD COMPLETE")
    logger.info("=" * 60)
    logger.info(f"Output: {output_dir_parks}/ (per-park){' + ' + str(combined_path) if write_combined else ''}")
    logger.info(f"Rows: {total_rows:,} (synthetic: {total_synthetic:,}, real: {total_real:,})")
    logger.info(f"Build time: {elapsed:.1f}s, peak RSS {_peak_rss_mb()} MB")

    return {
        "rows": total_rows,
        "real_rows": total_real,
        "synthetic_rows": total_synthetic,
        "seconds": round(elapsed, 1),
        "peak_rss_mb": _peak_rss_mb(),
        "by_park": by_park,
        "output_dir": str(output_dir_parks),
    }


def main():
    parser = argparse.ArgumentParser(description="Build actuals-only training data")
    parser.add_argument("--output-base", type=Path, default=DEFAULT_OUTPUT_BASE)
    args = parser.parse_args()

    logger = setup_logging()
    output_base = args.output_base.resolve()
    cfg = PipelineConfig(output_base=output_base)
    try:
        build_actuals_training_data(
            logger,
            TrainingInputs.under(output_base),
            output_base / "matched_pairs",
            cfg.get_min_training_year,
        )
    except Exception as e:
        logger.error(f"Build failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
