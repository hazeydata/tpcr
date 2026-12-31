"""Repeatable shadow back-test for s06b training-data rebuild (without rev2).

Rebuilds per-park actuals training data strictly up to --train-cutoff via
s06b_training_data, trains 6-feature baseline XGBoost models with the same
features and hyperparameters as s07_training.py (no rev2 recent-level feature,
no live wiring), generates
out-of-sample forecasts and WTI matching s08_forecast.py and s09_wti.py, and
compares shadow vs live forecasts against observed WTI from wti_accuracy.parquet.

Usage:
    python -m pipeline.backtest.shadow_s06b_backtest --input-dir SNAPSHOT \
        --output-dir SHADOW --train-cutoff 2026-11-30 \
        --eval-start 2026-12-01 --eval-end 2026-12-29

--train-cutoff must be earlier than --eval-start. A training run requires an
empty or absent OUTPUT_DIR/models. To score saved models again, pass
--skip-train; the harness then checks every saved model's metadata against the
requested cutoff.

Missing features differ from live s07: live s07 fills missing feature values
with 0 and keeps the row, while this harness drops rows with any missing feature
value. The recorded back-test used the dropping behavior.
"""

from __future__ import annotations

import argparse
import gc
import json
import time
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb

from pipeline.config import PipelineConfig
from pipeline.core import encodings, paths
from pipeline.core.db import read_connection
from pipeline.core.logging import PipelineLogger
from pipeline.core.park_codes import PARK_TIMEZONE, entity_to_park, park_code_sql
from pipeline.steps import s06b_training_data
from pipeline.steps.s07_training import BASELINE_FEATURES
from pipeline.steps.s08_forecast import (
    _generate_park_time_grid,
    _load_entity_list,
    _load_operating_calendar_indexed,
    _load_park_hours,
)

WDW_PARKS = ("AK", "EP", "HS", "MK")
SPOTLIGHT_PARKS = ("TDS", "AK", "TDL")


def _summarize_slice(df: pd.DataFrame) -> dict:
    if len(df) == 0:
        return {"n_park_dates": 0, "n_days": 0}
    live_err = df["live_error"].to_numpy(dtype=float)
    live_ae = np.abs(live_err)
    shad_err = df["shadow_error"].to_numpy(dtype=float)
    shad_ae = np.abs(shad_err)
    return {
        "n_park_dates": int(len(df)),
        "n_days": int(df["park_date"].nunique()),
        "mean_actual_wti": round(float(df["actual_wti"].mean()), 2),
        "mean_live_wti": round(float(df["live_wti"].mean()), 2),
        "mean_shadow_wti": round(float(df["shadow_wti"].mean()), 2),
        "live_mae": round(float(np.mean(live_ae)), 3),
        "shadow_mae": round(float(np.mean(shad_ae)), 3),
        "delta_mae": round(float(np.mean(shad_ae) - np.mean(live_ae)), 3),
        "live_bias": round(float(np.mean(live_err)), 3),
        "shadow_bias": round(float(np.mean(shad_err)), 3),
        "live_within3_pct": round(float(np.mean(live_ae <= 3.0) * 100.0), 2),
        "shadow_within3_pct": round(float(np.mean(shad_ae <= 3.0) * 100.0), 2),
        "delta_within3_pp": round(
            float((np.mean(shad_ae <= 3.0) - np.mean(live_ae <= 3.0)) * 100.0), 2
        ),
        "live_within5_pct": round(float(np.mean(live_ae <= 5.0) * 100.0), 2),
        "shadow_within5_pct": round(float(np.mean(shad_ae <= 5.0) * 100.0), 2),
        "live_median_ae": round(float(np.median(live_ae)), 2),
        "shadow_median_ae": round(float(np.median(shad_ae)), 2),
        "live_rmse": round(float(np.sqrt(np.mean(live_err ** 2))), 3),
        "shadow_rmse": round(float(np.sqrt(np.mean(shad_err ** 2))), 3),
    }


def compute_comparison_metrics(
    merged: pd.DataFrame,
    clean_start: date,
    holiday_start: date,
    holiday_end: date,
    dim_dir: Path | None = None,
) -> dict:
    """Compute overall, per-park, holiday, WDW-4, and spotlight metrics."""
    df = merged.copy()
    df["park_date_dt"] = pd.to_datetime(df["park_date"]).dt.date
    df["live_error"] = df["live_wti"] - df["actual_wti"]
    df["shadow_error"] = df["shadow_wti"] - df["actual_wti"]

    clean_df = df[df["park_date_dt"] >= clean_start]
    hol_df = df[(df["park_date_dt"] >= holiday_start) & (df["park_date_dt"] <= holiday_end)]
    non_hol_clean = clean_df[
        (clean_df["park_date_dt"] < holiday_start) | (clean_df["park_date_dt"] > holiday_end)
    ]

    def by_park(sub: pd.DataFrame) -> dict[str, dict]:
        return {
            park: _summarize_slice(grp)
            for park, grp in sorted(sub.groupby("park_code"), key=lambda kv: kv[0])
        }

    dg_lookup: dict[date, str] = {}
    se_lookup: dict[date, str] = {}
    if dim_dir is not None:
        dg_p = dim_dir / "dimdategroupid.csv"
        se_p = dim_dir / "dimseason.csv"
        if dg_p.exists():
            dg = pd.read_csv(dg_p, usecols=["park_date", "date_group_id"])
            dg_lookup = dict(zip(pd.to_datetime(dg["park_date"]).dt.date, dg["date_group_id"]))
        if se_p.exists():
            se = pd.read_csv(se_p, usecols=["park_date", "season"])
            se_lookup = dict(zip(pd.to_datetime(se["park_date"]).dt.date, se["season"]))

    daily_holiday = []
    for d, grp in sorted(hol_df.groupby("park_date_dt"), key=lambda kv: kv[0]):
        wdw_grp = grp[grp["park_code"].isin(WDW_PARKS)]
        daily_holiday.append({
            "park_date": d.isoformat(),
            "date_group_id": dg_lookup.get(d, ""),
            "season": se_lookup.get(d, ""),
            "all_parks": _summarize_slice(grp),
            "wdw4": _summarize_slice(wdw_grp),
        })

    return {
        "windows": {
            "clean_26d": _summarize_slice(clean_df),
            "full_window": _summarize_slice(df),
            "holiday_window": _summarize_slice(hol_df),
            "non_holiday_clean": _summarize_slice(non_hol_clean),
            "wdw4_clean": _summarize_slice(clean_df[clean_df["park_code"].isin(WDW_PARKS)]),
            "wdw4_holiday": _summarize_slice(hol_df[hol_df["park_code"].isin(WDW_PARKS)]),
        },
        "by_park_clean_26d": by_park(clean_df),
        "by_park_full_window": by_park(df),
        "by_park_holiday": by_park(hol_df),
        "daily_holiday": daily_holiday,
        "spotlight_clean_26d": {
            p: _summarize_slice(clean_df[clean_df["park_code"] == p])
            for p in SPOTLIGHT_PARKS
        },
        "spotlight_full_window": {
            p: _summarize_slice(df[df["park_code"] == p])
            for p in SPOTLIGHT_PARKS
        },
        "spotlight_holiday": {
            p: _summarize_slice(hol_df[hol_df["park_code"] == p])
            for p in SPOTLIGHT_PARKS
        },
    }


def _train_shadow_entity(
    entity_code: str,
    entity_df: pd.DataFrame,
    cfg: PipelineConfig,
    models_dir: Path,
    reference_date: date,
    nthread: int,
) -> dict | None:
    min_samples = getattr(cfg, "training_min_obs_lite", 100)
    if len(entity_df) < min_samples:
        return None

    df = entity_df.reset_index(drop=True)
    if "day_of_week" not in df.columns:
        df["day_of_week"] = pd.to_datetime(df["park_date"]).dt.day_of_week.astype(np.float32)

    missing = [f for f in BASELINE_FEATURES if f not in df.columns]
    if missing:
        return None

    X_all = np.column_stack([
        pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=np.float32, na_value=np.nan)
        for col in BASELINE_FEATURES
    ])
    y_all = pd.to_numeric(df["actual_time"], errors="coerce").to_numpy(dtype=np.float32, na_value=np.nan)
    valid_mask = ~np.isnan(y_all) & (y_all > 0) & ~np.any(np.isnan(X_all), axis=1)
    if int(valid_mask.sum()) < min_samples:
        return None

    X = X_all[valid_mask]
    y = y_all[valid_mask]
    valid_dates = pd.to_datetime(df.loc[valid_mask, "park_date"]).dt.date
    max_d = max(valid_dates)
    min_d = min(valid_dates)
    if max_d > reference_date:
        raise RuntimeError(
            f"Leakage detected for {entity_code}: max_date={max_d} > cutoff={reference_date}"
        )

    days_old = np.array([(reference_date - d).days for d in valid_dates], dtype=np.float32)
    weights = np.float32(0.5) ** (days_old / cfg.geo_decay_halflife_days)
    if "is_synthetic" in df.columns:
        is_synth = df.loc[valid_mask, "is_synthetic"].values.astype(bool)
        weights = weights * np.where(is_synth, cfg.synthetic_weight, cfg.real_actual_weight)

    n = len(y)
    split = int(n * 0.85)
    if n - split < 10:
        return None

    dtrain = xgb.DMatrix(X[:split], label=y[:split], weight=weights[:split])
    dval = xgb.DMatrix(X[split:], label=y[split:])
    params = {
        "max_depth": cfg.training_max_depth,
        "eta": cfg.training_eta,
        "min_child_weight": 1,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "objective": "reg:squarederror",
        "seed": 42,
        "verbosity": 0,
        "nthread": nthread,
    }
    bst = xgb.train(
        params,
        dtrain,
        num_boost_round=cfg.training_rounds,
        evals=[(dtrain, "train"), (dval, "eval")],
        early_stopping_rounds=cfg.training_early_stopping,
        verbose_eval=False,
    )
    pred = bst.predict(dval)
    mae = float(np.mean(np.abs(y[split:] - pred)))
    best_trees = int(getattr(bst, "best_iteration", cfg.training_rounds))

    entity_dir = models_dir / entity_code
    entity_dir.mkdir(parents=True, exist_ok=True)
    bst.save_model(str(entity_dir / "model_baseline.json"))
    metadata = {
        "model_label": "SHADOW_S06B_BASELINE",
        "entity_code": entity_code,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "train_cutoff": reference_date.isoformat(),
        "min_park_date": min_d.isoformat(),
        "max_park_date": max_d.isoformat(),
        "n_train": int(split),
        "n_val": int(n - split),
        "n_total": int(n),
        "mae": round(mae, 3),
        "best_trees": best_trees,
        "features": list(BASELINE_FEATURES),
        "uses_geo_decay_weights": True,
        "geo_decay_halflife_days": cfg.geo_decay_halflife_days,
        "real_actual_weight": cfg.real_actual_weight,
        "synthetic_weight": cfg.synthetic_weight,
        "hyperparameters": params,
    }
    with open(entity_dir / "metadata_baseline.json", "w") as f:
        json.dump(metadata, f, indent=2)
    return metadata


def _train_all_shadow_models(
    cfg: PipelineConfig,
    log: PipelineLogger,
    train_cutoff: date,
    models_dir: Path,
    nthread: int,
    parks_filter: set[str] | None = None,
) -> dict:
    actuals_dir = paths.training_data_dir(cfg)
    park_files = sorted(actuals_dir.glob("*.parquet"))
    if not park_files:
        raise FileNotFoundError(f"No per-park training parquets in {actuals_dir}")

    t0 = time.time()
    successful = 0
    failed = 0
    skipped = 0
    per_park: dict[str, dict] = {}

    for pf in park_files:
        park_code = pf.stem
        if park_code in cfg.ignore_parks:
            continue
        if parks_filter and park_code not in parks_filter:
            continue

        pt0 = time.time()
        min_year = cfg.get_min_training_year(park_code)
        year_clause = f"AND EXTRACT(YEAR FROM CAST(park_date AS DATE)) >= {min_year}" if min_year > 0 else ""
        pf_str = pf.as_posix()

        with read_connection() as con:
            entities = [
                str(r[0]) for r in con.execute(
                    f"SELECT DISTINCT entity_code FROM read_parquet('{pf_str}') WHERE entity_code IS NOT NULL {year_clause} ORDER BY entity_code"
                ).fetchall()
            ]

        p_ok = p_fail = p_skip = 0
        p_mae_sum = 0.0
        with read_connection() as con:
            for entity_code in entities:
                try:
                    grp = con.execute(f"""
                        SELECT entity_code, park_date, actual_time,
                               mins_since_6am, mins_since_open,
                               date_group_id_encoded, season_encoded, season_year_encoded,
                               is_synthetic
                        FROM read_parquet('{pf_str}')
                        WHERE entity_code = ? {year_clause}
                        ORDER BY observed_at
                    """, [entity_code]).fetchdf()
                    res = _train_shadow_entity(
                        entity_code, grp, cfg, models_dir, train_cutoff, nthread
                    )
                    del grp
                    if res is not None:
                        p_ok += 1
                        p_mae_sum += res["mae"]
                    else:
                        p_skip += 1
                except Exception as exc:
                    log.warning(f"  {entity_code}: train failed — {exc}")
                    p_fail += 1

        successful += p_ok
        failed += p_fail
        skipped += p_skip
        per_park[park_code] = {
            "entities_trained": p_ok,
            "entities_skipped": p_skip,
            "entities_failed": p_fail,
            "avg_val_mae": round(p_mae_sum / p_ok, 3) if p_ok else None,
            "seconds": round(time.time() - pt0, 1),
        }
        log.info(
            f"  Trained {park_code}: {p_ok} models (skip {p_skip}, fail {p_fail}) in {per_park[park_code]['seconds']}s"
        )
        gc.collect()

    return {
        "entities_trained": successful,
        "entities_skipped": skipped,
        "entities_failed": failed,
        "seconds": round(time.time() - t0, 1),
        "by_park": per_park,
    }


def _load_refreshed_date_features(
    dim_dir: Path, encodings_path: Path, eval_start: date, eval_end: date
) -> tuple[dict, int]:
    mappings = encodings.load_mappings(encodings_path)
    dg_map = mappings["date_group_id"]
    se_map = mappings["season"]
    sy_map = mappings["season_year"]

    dim_str = str(dim_dir).replace('\\', '/')
    with read_connection() as con:
        df = con.execute(f"""
            SELECT CAST(d.park_date AS DATE) as park_date,
                   d.date_group_id, s.season, s.season_year
            FROM read_csv_auto('{dim_str}/dimdategroupid.csv') d
            JOIN read_csv_auto('{dim_str}/dimseason.csv') s
                ON d.park_date = s.park_date
            WHERE CAST(d.park_date AS DATE) BETWEEN DATE '{eval_start.isoformat()}'
                                                AND DATE '{eval_end.isoformat()}'
        """).fetchdf()

    features = {}
    unmapped = 0
    for _, row in df.iterrows():
        pd_date = pd.Timestamp(row["park_date"]).date()
        dg_c = encodings.lookup(dg_map, row["date_group_id"])
        se_c = encodings.lookup(se_map, row["season"])
        sy_c = encodings.lookup(sy_map, row["season_year"])
        if dg_c is None or se_c is None or sy_c is None:
            unmapped += 1
            continue
        features[pd_date] = {
            "date_group_id": row["date_group_id"],
            "date_group_id_encoded": dg_c,
            "season": row["season"],
            "season_encoded": se_c,
            "season_year": row["season_year"],
            "season_year_encoded": sy_c,
        }
    return features, unmapped


def _forecast_and_compute_wti(
    cfg: PipelineConfig,
    log: PipelineLogger,
    models_dir: Path,
    encodings_path: Path,
    eval_start: date,
    eval_end: date,
    forecast_file: Path,
    parks_filter: set[str] | None = None,
) -> tuple[pd.DataFrame, dict]:
    date_features, unmapped = _load_refreshed_date_features(
        cfg.dimension_dir, encodings_path, eval_start, eval_end
    )
    park_hours = _load_park_hours(cfg, log)
    entity_list = _load_entity_list(cfg, log)
    oc_by_entity = _load_operating_calendar_indexed(cfg, log)

    park_entities: dict[str, list[str]] = {}
    for entity in entity_list:
        park = entity_to_park(entity)
        if park in cfg.ignore_parks:
            continue
        if parks_filter and park not in parks_filter:
            continue
        park_entities.setdefault(park, []).append(entity)

    all_frames = []
    n_entities_scored = 0
    n_missing_models = 0

    for park_code in sorted(park_entities):
        park_tz = PARK_TIMEZONE.get(park_code, "America/New_York")
        time_grid = _generate_park_time_grid(
            eval_start, eval_end, date_features, park_hours, park_code, park_tz
        )
        if time_grid is None or len(time_grid) == 0:
            continue
        time_grid["day_of_week"] = pd.to_datetime(time_grid["park_date"]).dt.day_of_week.astype(
            np.float32
        )

        park_open_mins = {}
        for d in pd.date_range(eval_start, eval_end).date:
            ht = park_hours.get((park_code, d))
            park_open_mins[d] = ht[0] if (ht and ht[0] is not None) else 6 * 60

        park_open_series = time_grid["park_date"].map(park_open_mins).fillna(6 * 60)
        time_grid["mins_since_open"] = (
            time_grid["mins_since_6am"] + 6 * 60 - park_open_series
        ).clip(lower=0)

        for entity_code in park_entities[park_code]:
            model_path = models_dir / entity_code / "model_baseline.json"
            if not model_path.exists():
                n_missing_models += 1
                continue

            df = time_grid
            if oc_by_entity is not None:
                entity_dates = oc_by_entity.get(entity_code.upper())
                if entity_dates is not None:
                    if len(entity_dates) == 0:
                        continue
                    df = time_grid[time_grid["park_date"].isin(entity_dates)]
                    if len(df) == 0:
                        continue

            model = xgb.XGBRegressor()
            model.load_model(str(model_path))
            X = df[BASELINE_FEATURES].values.astype(np.float32)
            preds = np.round(np.clip(model.predict(X), 0, 300)).astype(int)

            out = pd.DataFrame({
                "entity_code": entity_code,
                "park_date": df["park_date"].values,
                "time_slot": df["time_slot"].values,
                "predicted_actual": preds,
                "prediction_method": "model_baseline",
            })
            all_frames.append(out)
            n_entities_scored += 1

    if not all_frames:
        raise RuntimeError("No shadow forecasts generated")

    forecast_file.parent.mkdir(parents=True, exist_ok=True)
    combined = pd.concat(all_frames, ignore_index=True)
    combined.to_parquet(forecast_file, index=False)
    n_preds = len(combined)
    del combined, all_frames
    gc.collect()

    # Exact s09_wti._compute_forecast_wti aggregation
    forecast_str = str(forecast_file).replace('\\', '/')
    oc_path = paths.operating_calendar_path(cfg)
    dim_str = str(cfg.dimension_dir / "dimentity.csv").replace('\\', '/')
    pc_f = park_code_sql("f.entity_code")

    with read_connection() as con:
        con.execute(f"""
            CREATE TEMP TABLE posted_entities AS
            SELECT code as entity_code
            FROM read_csv_auto('{dim_str}')
            WHERE has_posted = TRUE
        """)
        oc_str = str(oc_path).replace('\\', '/')
        wti_df = con.execute(f"""
            SELECT {pc_f} as park_code,
                   CAST(f.park_date AS DATE) as park_date,
                   ROUND(AVG(f.predicted_actual), 1) as shadow_wti,
                   COUNT(DISTINCT f.entity_code) as shadow_n_entities
            FROM read_parquet('{forecast_str}') f
            JOIN read_parquet('{oc_str}') oc
                ON f.entity_code = oc.entity_code
                AND CAST(f.park_date AS DATE) = CAST(oc.park_date AS DATE)
            JOIN posted_entities pe ON f.entity_code = pe.entity_code
            WHERE f.predicted_actual > 0
              AND oc.is_operating = TRUE
              AND f.prediction_method NOT IN ('fallback_ratio')
            GROUP BY {pc_f}, CAST(f.park_date AS DATE)
            ORDER BY park_code, park_date
        """).fetchdf()

    stats = {
        "unmapped_eval_dates": unmapped,
        "entities_scored": n_entities_scored,
        "entities_missing_model": n_missing_models,
        "total_slot_predictions": n_preds,
        "wti_park_dates": len(wti_df),
    }
    return wti_df, stats


def _check_live_unmapped_season_years(
    input_dir: Path, eval_start: date, eval_end: date
) -> dict:
    pairs_path = input_dir / "all_pairs_v2.parquet"
    if not pairs_path.exists():
        pairs_path = input_dir / "matched_pairs" / "all_pairs_v2.parquet"
    if not pairs_path.exists():
        return {"available": False}

    dim_str = str(input_dir / "dimension_tables").replace('\\', '/')
    pairs_str = str(pairs_path).replace('\\', '/')
    with read_connection() as con:
        sy_known = set(
            r[0]
            for r in con.execute(
                f"SELECT DISTINCT season_year FROM read_parquet('{pairs_str}')"
            ).fetchall()
        )
        eval_sy = con.execute(f"""
            SELECT CAST(park_date AS DATE) as park_date, season, season_year
            FROM read_csv_auto('{dim_str}/dimseason.csv')
            WHERE CAST(park_date AS DATE) BETWEEN DATE '{eval_start.isoformat()}'
                                              AND DATE '{eval_end.isoformat()}'
            ORDER BY park_date
        """).fetchdf()

    eval_sy["in_live_pairs"] = eval_sy["season_year"].isin(sy_known)
    unmapped_labels = sorted(eval_sy.loc[~eval_sy["in_live_pairs"], "season_year"].unique().tolist())
    return {
        "available": True,
        "n_eval_dates": int(len(eval_sy)),
        "n_unmapped_in_live_pairs": int((~eval_sy["in_live_pairs"]).sum()),
        "unmapped_season_years": unmapped_labels,
    }


def _validate_run(
    output_dir: Path,
    train_cutoff: date,
    eval_start: date,
    eval_end: date,
    skip_train: bool,
) -> None:
    """Reject overlapping windows and unsafe model-directory reuse before writing."""
    if train_cutoff >= eval_start:
        raise ValueError(
            f"Training cutoff {train_cutoff} must be before evaluation start {eval_start}"
        )
    if eval_end < eval_start:
        raise ValueError(
            f"Evaluation end {eval_end} is before evaluation start {eval_start}"
        )

    models_dir = output_dir / "models"
    if not skip_train:
        if models_dir.exists() and (not models_dir.is_dir() or any(models_dir.iterdir())):
            raise ValueError(
                f"Model directory {models_dir} is not empty. Use a new output directory, "
                "or pass --skip-train to score the saved models."
            )
        return

    model_files = sorted(models_dir.glob("*/model_baseline.json"))
    if not model_files:
        raise ValueError(f"--skip-train needs saved models in {models_dir}")
    for model_path in model_files:
        entity = model_path.parent.name
        meta_path = model_path.with_name("metadata_baseline.json")
        try:
            meta = json.loads(meta_path.read_text())
            saved_cutoff = date.fromisoformat(meta["train_cutoff"])
            max_date = date.fromisoformat(meta["max_park_date"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"Cannot verify saved model {entity}: {meta_path} is missing or invalid") from exc
        if saved_cutoff != train_cutoff or max_date > train_cutoff or max_date >= eval_start:
            raise ValueError(
                f"Saved model {entity} has cutoff {saved_cutoff} and last training date {max_date}; "
                f"requested cutoff {train_cutoff}, evaluation start {eval_start}"
            )
        if meta.get("features") != list(BASELINE_FEATURES):
            raise ValueError(f"Saved model {entity} does not use the six baseline features")


def run_backtest(
    input_dir: Path,
    output_dir: Path,
    train_cutoff: date,
    eval_start: date,
    eval_end: date,
    clean_start: date,
    holiday_start: date,
    holiday_end: date,
    parks_filter: set[str] | None = None,
    nthread: int = 4,
    skip_rebuild: bool = False,
    skip_train: bool = False,
) -> dict:
    _validate_run(output_dir, train_cutoff, eval_start, eval_end, skip_train)
    output_dir.mkdir(parents=True, exist_ok=True)
    cfg = PipelineConfig(
        output_base=input_dir,
        shadow=True,
        shadow_output_base=output_dir,
        write_base=output_dir,
        dimension_dir=input_dir / "dimension_tables",
        parquet_dir=input_dir / "fact_tables" / "parquet",
        logs_dir=output_dir / "logs",
    )
    log = PipelineLogger(step_name="shadow_s06b_backtest", log_dir=output_dir / "logs")

    if not skip_rebuild:
        rebuild_receipt = s06b_training_data.run(
            cfg,
            log,
            run_date=train_cutoff,
            max_park_date=train_cutoff,
            write_combined=False,
            parks_filter=parks_filter,
        )
        max_dates_map = rebuild_receipt.get("max_park_date_by_park") or rebuild_receipt.get("receipt", {}).get("max_park_date_by_park", {})
        for p, d_str in max_dates_map.items():
            if p not in cfg.ignore_parks and d_str is not None:
                if date.fromisoformat(d_str) > train_cutoff:
                    raise RuntimeError(f"Rebuild leakage for {p}: {d_str} > {train_cutoff}")
    else:
        rebuild_receipt = {"skipped": True}

    models_dir = output_dir / "models"
    if not skip_train:
        train_stats = _train_all_shadow_models(
            cfg, log, train_cutoff, models_dir, nthread=nthread, parks_filter=parks_filter
        )
    else:
        train_stats = {"skipped": True}

    encodings_path = paths.encoding_mappings_write_path(cfg)
    if not encodings_path.exists():
        encodings_path = paths.encoding_mappings_path(cfg)

    forecast_file = output_dir / "forecasts" / "shadow_forecasts.parquet"
    shadow_wti_df, forecast_stats = _forecast_and_compute_wti(
        cfg,
        log,
        models_dir,
        encodings_path,
        eval_start,
        eval_end,
        forecast_file,
        parks_filter=parks_filter,
    )

    live_acc = pd.read_parquet(input_dir / "accuracy" / "wti_accuracy.parquet")
    live_acc["park_date"] = pd.to_datetime(live_acc["park_date"]).dt.date
    shadow_wti_df["park_date"] = pd.to_datetime(shadow_wti_df["park_date"]).dt.date

    live_sub = live_acc[
        (live_acc["park_date"] >= eval_start) & (live_acc["park_date"] <= eval_end)
    ].rename(columns={"forecast_wti": "live_wti"})

    merged = live_sub.merge(shadow_wti_df, on=["park_code", "park_date"], how="inner")
    merged["live_error"] = merged["live_wti"] - merged["actual_wti"]
    merged["shadow_error"] = merged["shadow_wti"] - merged["actual_wti"]
    merged["live_abs_error"] = merged["live_error"].abs()
    merged["shadow_abs_error"] = merged["shadow_error"].abs()

    metrics = compute_comparison_metrics(
        merged,
        clean_start=clean_start,
        holiday_start=holiday_start,
        holiday_end=holiday_end,
        dim_dir=cfg.dimension_dir,
    )
    live_sy_diag = _check_live_unmapped_season_years(input_dir, eval_start, eval_end)

    results_dir = output_dir / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(results_dir / "park_day_comparison.parquet", index=False)

    payload = {
        "config": {
            "train_cutoff": train_cutoff.isoformat(),
            "eval_start": eval_start.isoformat(),
            "eval_end": eval_end.isoformat(),
            "clean_start": clean_start.isoformat(),
            "holiday_start": holiday_start.isoformat(),
            "holiday_end": holiday_end.isoformat(),
            "features": list(BASELINE_FEATURES),
            "geo_decay_halflife_days": cfg.geo_decay_halflife_days,
            "real_actual_weight": cfg.real_actual_weight,
            "synthetic_weight": cfg.synthetic_weight,
            "min_training_year_per_park": cfg.min_training_year_per_park,
        },
        "rebuild": rebuild_receipt,
        "training": train_stats,
        "forecast": forecast_stats,
        "live_season_year_diagnostic": live_sy_diag,
        "metrics": metrics,
    }
    with open(results_dir / "backtest_results.json", "w") as f:
        json.dump(payload, f, indent=2, default=str)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Shadow back-test for s06b training rebuild")
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--train-cutoff", type=date.fromisoformat, required=True)
    parser.add_argument("--eval-start", type=date.fromisoformat, required=True)
    parser.add_argument("--eval-end", type=date.fromisoformat, required=True)
    parser.add_argument("--clean-start", type=date.fromisoformat, default=date(2026, 12, 4))
    parser.add_argument("--holiday-start", type=date.fromisoformat, default=date(2026, 12, 20))
    parser.add_argument("--holiday-end", type=date.fromisoformat, default=date(2026, 12, 29))
    parser.add_argument("--parks", type=str, default=None)
    parser.add_argument("--nthread", type=int, default=4)
    parser.add_argument("--skip-rebuild", action="store_true")
    parser.add_argument("--skip-train", action="store_true")
    args = parser.parse_args()

    try:
        _validate_run(args.output_dir.resolve(), args.train_cutoff, args.eval_start, args.eval_end, args.skip_train)
    except ValueError as exc:
        parser.error(str(exc))

    parks_filter = (
        {p.strip().upper() for p in args.parks.split(",") if p.strip()}
        if args.parks
        else None
    )
    res = run_backtest(
        input_dir=args.input_dir.resolve(),
        output_dir=args.output_dir.resolve(),
        train_cutoff=args.train_cutoff,
        eval_start=args.eval_start,
        eval_end=args.eval_end,
        clean_start=args.clean_start,
        holiday_start=args.holiday_start,
        holiday_end=args.holiday_end,
        parks_filter=parks_filter,
        nthread=args.nthread,
        skip_rebuild=args.skip_rebuild,
        skip_train=args.skip_train,
    )
    print(json.dumps(res["metrics"]["windows"], indent=2))


if __name__ == "__main__":
    main()
