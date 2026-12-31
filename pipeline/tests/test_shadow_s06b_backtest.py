"""Unit tests for TPCR-JAN-04 s06b shadow back-test harness."""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.backtest.shadow_s06b_backtest import compute_comparison_metrics
from pipeline.core import encodings
from scripts.build_actuals_training_data import TrainingInputs, build_actuals_training_data


def test_refresh_mappings_append_only_preserves_existing_codes(tmp_path: Path) -> None:
    dim_dir = tmp_path / "dimension_tables"
    dim_dir.mkdir()
    pd.DataFrame({
        "park_date": ["2026-11-30", "2026-12-24"],
        "date_group_id": ["NOV_MON", "CHRISTMAS_EVE"],
    }).to_csv(dim_dir / "dimdategroupid.csv", index=False)
    pd.DataFrame({
        "park_date": ["2026-11-30", "2026-12-24"],
        "season": ["AUTUMN", "CHRISTMAS"],
        "season_year": ["AUTUMN_2026", "CHRISTMAS_2026"],
    }).to_csv(dim_dir / "dimseason.csv", index=False)

    src = tmp_path / "src_encodings.json"
    src.write_text(json.dumps({
        "date_group_id": {"NOV_MON": 7},
        "season": {"AUTUMN": 3},
        "season_year": {"AUTUMN_2025": 41},
    }))
    dst = tmp_path / "dst_encodings.json"

    receipt = encodings.refresh_mappings_file(src, dst, dim_dir)
    loaded = encodings.load_mappings(dst)

    assert loaded["date_group_id"]["NOV_MON"] == 7
    assert loaded["date_group_id"]["CHRISTMAS_EVE"] == 8
    assert loaded["season"]["AUTUMN"] == 3
    assert loaded["season"]["CHRISTMAS"] == 4
    assert loaded["season_year"]["AUTUMN_2025"] == 41
    assert loaded["season_year"]["AUTUMN_2026"] == 42
    assert loaded["season_year"]["CHRISTMAS_2026"] == 43
    assert receipt["n_added"] == 4


def test_build_actuals_respects_max_park_date_cutoff(tmp_path: Path) -> None:
    synth_dir = tmp_path / "synthetic_actuals"
    parquet_dir = tmp_path / "fact_tables" / "parquet"
    dim_dir = tmp_path / "dimension_tables"
    synth_dir.mkdir(parents=True)
    parquet_dir.mkdir(parents=True)
    dim_dir.mkdir(parents=True)

    pd.DataFrame({
        "entity_code": ["AK01", "AK01"],
        "park_date": [date(2026, 11, 30), date(2026, 12, 1)],
        "observed_at": ["2026-11-30 10:00:00", "2026-12-01 10:00:00"],
        "synthetic_actual": [25.0, 40.0],
    }).to_parquet(synth_dir / "AK.parquet", index=False)

    pd.DataFrame({
        "entity_code": ["AK01", "AK01"],
        "park_date": [date(2026, 11, 30), date(2026, 12, 1)],
        "observed_at": ["2026-11-30 10:15:00", "2026-12-01 10:15:00"],
        "observed_at_ts": pd.to_datetime(["2026-11-30 10:15:00", "2026-12-01 10:15:00"]),
        "wait_time_type": ["ACTUAL", "ACTUAL"],
        "wait_time_minutes": [22.0, 55.0],
    }).to_parquet(parquet_dir / "2026-11.parquet", index=False)

    pd.DataFrame({"code": ["AK01"], "has_posted": [True], "fastpass_booth": [False]}).to_csv(dim_dir / "dimentity.csv", index=False)
    pd.DataFrame({
        "park_date": ["2026-11-30", "2026-12-01"],
        "date_group_id": ["NOV_MON", "DEC_TUE"],
    }).to_csv(dim_dir / "dimdategroupid.csv", index=False)
    pd.DataFrame({
        "park_date": ["2026-11-30", "2026-12-01"],
        "season": ["AUTUMN", "WINTER"],
        "season_year": ["AUTUMN_2026", "WINTER_2026"],
    }).to_csv(dim_dir / "dimseason.csv", index=False)

    enc_path = tmp_path / "encodings.json"
    enc_path.write_text(json.dumps({
        "date_group_id": {"NOV_MON": 0, "DEC_TUE": 1},
        "season": {"AUTUMN": 0, "WINTER": 1},
        "season_year": {"AUTUMN_2026": 0, "WINTER_2026": 1},
    }))

    inputs = TrainingInputs(
        synth_dir=synth_dir,
        parquet_dir=parquet_dir,
        dim_dir=dim_dir,
        encodings_path=enc_path,
        oc_path=tmp_path / "nonexistent_oc.parquet",
    )
    out_dir = tmp_path / "matched_pairs"
    receipt = build_actuals_training_data(
        logging.getLogger("test_s06b"),
        inputs,
        out_dir,
        lambda _p: 2016,
        write_combined=False,
        max_park_date=date(2026, 11, 30),
    )

    assert receipt["by_park"]["AK"]["max_park_date"] == "2026-11-30"
    assert receipt["rows"] == 2
    assert receipt["real_rows"] == 1
    assert not (out_dir / "actuals_training_v2.parquet").exists()


def test_compute_comparison_metrics_slices_correctly() -> None:
    df = pd.DataFrame([
        {"park_code": "TDS", "park_date": date(2026, 12, 1), "live_wti": 10.0, "shadow_wti": 20.0, "actual_wti": 25.0},
        {"park_code": "TDS", "park_date": date(2026, 12, 5), "live_wti": 10.0, "shadow_wti": 24.0, "actual_wti": 26.0},
        {"park_code": "AK", "park_date": date(2026, 12, 24), "live_wti": 30.0, "shadow_wti": 12.0, "actual_wti": 10.0},
        {"park_code": "TDL", "park_date": date(2026, 12, 24), "live_wti": 15.0, "shadow_wti": 19.0, "actual_wti": 20.0},
    ])
    res = compute_comparison_metrics(
        df,
        clean_start=date(2026, 12, 4),
        holiday_start=date(2026, 12, 20),
        holiday_end=date(2026, 12, 29),
    )
    assert res["windows"]["full_window"]["n_park_dates"] == 4
    assert res["windows"]["clean_26d"]["n_park_dates"] == 3
    assert res["windows"]["holiday_window"]["n_park_dates"] == 2
    assert res["spotlight_clean_26d"]["TDS"]["live_mae"] == pytest.approx(16.0)
    assert res["spotlight_clean_26d"]["TDS"]["shadow_mae"] == pytest.approx(2.0)
    assert res["spotlight_clean_26d"]["TDS"]["shadow_within3_pct"] == pytest.approx(100.0)
    assert res["windows"]["wdw4_holiday"]["live_mae"] == pytest.approx(20.0)
    assert res["windows"]["wdw4_holiday"]["shadow_mae"] == pytest.approx(2.0)


def test_train_shadow_entity_handles_nullable_pd_na(tmp_path: Path) -> None:
    from pipeline.backtest.shadow_s06b_backtest import _train_shadow_entity
    from pipeline.config import PipelineConfig

    n = 150
    df = pd.DataFrame({
        "entity_code": ["EU01"] * n,
        "park_date": pd.date_range("2026-06-01", periods=n, freq="D").date,
        "actual_time": [30.0 + (i % 10) for i in range(n)],
        "mins_since_6am": [240 + (i % 120) for i in range(n)],
        "mins_since_open": pd.array([pd.NA if i < 10 else 60 + (i % 120) for i in range(n)], dtype="Int64"),
        "date_group_id_encoded": [5] * n,
        "season_encoded": [2] * n,
        "season_year_encoded": [100] * n,
        "is_synthetic": [True] * n,
    })
    cfg = PipelineConfig(output_base=tmp_path)
    meta = _train_shadow_entity("EU01", df, cfg, tmp_path / "models", date(2026, 11, 30), nthread=1)
    assert meta is not None
    assert meta["n_total"] == 140
    assert (tmp_path / "models" / "EU01" / "model_baseline.json").exists()
