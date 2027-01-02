from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.config import PipelineConfig
from pipeline.core.encodings import UnmappedLabelError
from pipeline.steps import STEP_ORDER, s06b_training_data, s07_training, s08_forecast
from src.build_dimseason import assign_seasons

LOG = logging.getLogger("test")


def _calendar(start: str, end: str) -> pd.DataFrame:
    days = pd.date_range(start, end)
    return pd.DataFrame({
        "park_date": days.strftime("%Y-%m-%d"),
        "date_group_id": "DEC_WEEK1_MON",
        "year": days.year,
        "month": days.month,
        "day": days.day,
    })


def test_daily_order_rebuilds_training_data_before_training() -> None:
    assert "s06b_training_data" in STEP_ORDER
    assert STEP_ORDER.index("s06b_training_data") == STEP_ORDER.index("s07_training") - 1
    assert STEP_ORDER.index("s06_synthetic") < STEP_ORDER.index("s06b_training_data")


def test_training_keeps_the_six_baseline_features() -> None:
    assert s07_training.BASELINE_FEATURES == [
        "mins_since_6am",
        "mins_since_open",
        "date_group_id_encoded",
        "season_encoded",
        "season_year_encoded",
        "day_of_week",
    ]


def test_christmas_season_covers_dec_26_to_jan_3_with_peak_dec_27_to_jan_1() -> None:
    out = assign_seasons(_calendar("2026-12-20", "2027-01-06"), LOG).set_index("park_date")
    season = out["season"].to_dict()
    assert season["2026-12-22"] == "WINTER"
    for d in ("2026-12-26", "2027-01-02", "2027-01-03"):
        assert season[d] == "CHRISTMAS", d
    for d in ("2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"):
        assert season[d] == "CHRISTMAS_PEAK", d
    assert season["2027-01-04"] == "WINTER"
    assert out.loc["2027-01-03", "season_year"] == "CHRISTMAS_2026"
    assert out.loc["2027-01-02", "season_year"] == "CHRISTMAS_2026"


def _forecast_base(tmp_path: Path, season_rows: list[tuple[str, str, str]], mappings: dict) -> PipelineConfig:
    dim = tmp_path / "dimension_tables"
    dim.mkdir()
    pd.DataFrame({
        "park_date": [r[0] for r in season_rows],
        "date_group_id": ["DEC_WEEK4_SAT"] * len(season_rows),
    }).to_csv(dim / "dimdategroupid.csv", index=False)
    pd.DataFrame(season_rows, columns=["park_date", "season", "season_year"]).to_csv(
        dim / "dimseason.csv", index=False
    )
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "encoding_mappings.json").write_text(json.dumps(mappings))
    return PipelineConfig(output_base=tmp_path)


MAPPINGS = {
    "date_group_id": {"DEC_WEEK4_SAT": 5},
    "season": {"AFTER_EASTER": 0, "CHRISTMAS": 3, "CHRISTMAS_PEAK": 4},
    "season_year": {"AFTER_EASTER_2010": 0, "CHRISTMAS_2025": 62, "CHRISTMAS_2026": 301, "CHRISTMAS_PEAK_2026": 302},
}


class _Log:
    def info(self, *a, **k):
        pass


def test_forecast_encodes_christmas_2026_from_the_refreshed_mappings(tmp_path: Path) -> None:
    cfg = _forecast_base(tmp_path, [
        ("2026-12-26", "CHRISTMAS", "CHRISTMAS_2026"),
        ("2026-12-27", "CHRISTMAS_PEAK", "CHRISTMAS_PEAK_2026"),
        ("2027-01-03", "CHRISTMAS", "CHRISTMAS_2026"),
    ], MAPPINGS)
    feats = s08_forecast._load_date_features(cfg, _Log())
    assert feats[date(2026, 12, 26)]["season_year_encoded"] == 301
    assert feats[date(2026, 12, 27)]["season_year_encoded"] == 302
    assert feats[date(2027, 1, 3)]["season_year_encoded"] == 301
    assert feats[date(2027, 1, 3)]["season_encoded"] == 3


def test_forecast_reads_the_season_dimension_rebuilt_by_s06b(tmp_path: Path) -> None:
    cfg = _forecast_base(tmp_path, [("2027-01-03", "WINTER", "WINTER_2027")], MAPPINGS | {
        "season": MAPPINGS["season"] | {"WINTER": 9},
        "season_year": MAPPINGS["season_year"] | {"WINTER_2027": 303},
    })
    groups = pd.read_csv(cfg.dimension_dir / "dimdategroupid.csv")
    groups["park_date"] = "2027-01-03"
    rebuilt = tmp_path / "dimension_tables"
    pd.DataFrame({"park_date": ["2027-01-03"], "season": ["CHRISTMAS"], "season_year": ["CHRISTMAS_2026"]}).to_csv(
        rebuilt / "dimseason.csv", index=False
    )
    feats = s08_forecast._load_date_features(cfg, _Log())
    assert feats[date(2027, 1, 3)]["season_year"] == "CHRISTMAS_2026"


def test_forecast_raises_on_an_unseen_season_label_instead_of_code_0(tmp_path: Path) -> None:
    mappings = MAPPINGS | {"season_year": {"AFTER_EASTER_2010": 0, "CHRISTMAS_2025": 62}}
    cfg = _forecast_base(tmp_path, [("2026-12-28", "CHRISTMAS_PEAK", "CHRISTMAS_PEAK_2026")], mappings)
    with pytest.raises(UnmappedLabelError, match="CHRISTMAS_PEAK_2026"):
        s08_forecast._load_date_features(cfg, _Log())


def test_training_data_end_date_is_the_latest_park_date(tmp_path: Path) -> None:
    a = tmp_path / "A.parquet"
    b = tmp_path / "B.parquet"
    pd.DataFrame({"park_date": ["2026-03-08", "2026-03-09"]}).to_parquet(a)
    pd.DataFrame({"park_date": ["2026-12-31", "2027-01-01"]}).to_parquet(b)
    assert s07_training._training_data_end_date([a, b]) == "2027-01-01"


def test_s06b_rebuilds_the_season_dimension_with_the_christmas_season(tmp_path: Path) -> None:
    src = tmp_path / "prod" / "dimension_tables"
    src.mkdir(parents=True)
    _calendar("2026-12-20", "2027-01-06").to_csv(src / "dimdategroupid.csv", index=False)
    target = tmp_path / "shadow" / "dimension_tables"
    out = pd.read_csv(s06b_training_data.rebuild_dimseason(src, target)).set_index("park_date")
    assert out.loc["2027-01-03", "season"] == "CHRISTMAS"
    assert out.loc["2026-12-27", "season"] == "CHRISTMAS_PEAK"
    assert (target / "dimdategroupid.csv").exists()
    assert not (src / "dimseason.csv").exists()

def _builder_fixture(tmp_path: Path, *, dup_season: bool = False, dup_parkhours: bool = False) -> Path:
    base = tmp_path / "base"
    dim = base / "dimension_tables"
    synth = base / "synthetic_actuals"
    fact = base / "fact_tables" / "parquet"
    oc_dir = base / "operating_calendar"
    state = base / "state"
    for d in (dim, synth, fact, oc_dir, state):
        d.mkdir(parents=True)

    pd.DataFrame({
        "park_date": ["2026-12-26", "2026-12-27"],
        "date_group_id": ["DEC_WEEK4_SAT", "DEC_WEEK4_SUN"],
    }).to_csv(dim / "dimdategroupid.csv", index=False)

    season_rows = [
        ("2026-12-26", "CHRISTMAS", "CHRISTMAS_2026"),
        ("2026-12-27", "CHRISTMAS_PEAK", "CHRISTMAS_PEAK_2026"),
    ]
    if dup_season:
        season_rows.append(("2026-12-26", "CHRISTMAS", "CHRISTMAS_2026"))
    pd.DataFrame(season_rows, columns=["park_date", "season", "season_year"]).to_csv(
        dim / "dimseason.csv", index=False
    )

    pd.DataFrame({
        "code": ["EP01", "EP99"],
        "fastpass_booth": [False, True],
    }).to_csv(dim / "dimentity.csv", index=False)

    ph_rows = [
        ("EP", "2026-12-26", "2026-12-26 09:00:00"),
        ("EP", "2026-12-27", "2026-12-27 09:00:00"),
    ]
    if dup_parkhours:
        ph_rows.append(("EP", "2026-12-26", "2026-12-26 09:00:00"))
    pd.DataFrame(ph_rows, columns=["park", "date", "opening_time"]).to_csv(
        dim / "dimparkhours.csv", index=False
    )

    # Include a duplicate operating row and a non-operating row to verify deduplication and filtering.
    pd.DataFrame({
        "entity_code": ["EP01", "EP01", "EP01"],
        "park_date": ["2026-12-26", "2026-12-26", "2026-12-27"],
        "is_operating": [True, True, False],
    }).to_parquet(oc_dir / "operating_calendar.parquet", index=False)

    pd.DataFrame({
        "entity_code": ["EP01", "EP01", "EP99"],
        "park_date": ["2026-12-26", "2026-12-27", "2026-12-26"],
        "observed_at": ["2026-12-26 10:30:00", "2026-12-27 10:30:00", "2026-12-26 10:30:00"],
        "synthetic_actual": [35.0, 40.0, 20.0],
    }).to_parquet(synth / "EP.parquet", index=False)

    pd.DataFrame({
        "entity_code": ["EP01", "EP01"],
        "park_date": ["2026-12-26", "2026-12-27"],
        "observed_at": ["2026-12-26 11:00:00", "2026-12-27 11:00:00"],
        "observed_at_ts": pd.to_datetime(["2026-12-26 11:00:00", "2026-12-27 11:00:00"]),
        "wait_time_type": ["ACTUAL", "ACTUAL"],
        "wait_time_minutes": [42.0, 50.0],
    }).to_parquet(fact / "2026-12.parquet", index=False)

    (state / "encoding_mappings.json").write_text(json.dumps({
        "date_group_id": {"DEC_WEEK4_SAT": 5, "DEC_WEEK4_SUN": 6},
        "season": {"CHRISTMAS": 3, "CHRISTMAS_PEAK": 4},
        "season_year": {"CHRISTMAS_2026": 301, "CHRISTMAS_PEAK_2026": 302},
    }))
    return base


def test_s06b_builder_rejects_duplicate_dimension_keys(tmp_path: Path) -> None:
    from scripts.build_actuals_training_data import (
        TrainingBuildError,
        TrainingInputs,
        build_actuals_training_data,
    )

    base_s = _builder_fixture(tmp_path / "dup_season", dup_season=True)
    with pytest.raises(TrainingBuildError, match="Duplicate keys in dim_season"):
        build_actuals_training_data(
            LOG, TrainingInputs.under(base_s), base_s / "matched_pairs", lambda _: 2016
        )

    base_p = _builder_fixture(tmp_path / "dup_ph", dup_parkhours=True)
    with pytest.raises(TrainingBuildError, match="Duplicate keys in dim_parkhours"):
        build_actuals_training_data(
            LOG, TrainingInputs.under(base_p), base_p / "matched_pairs", lambda _: 2016
        )


def test_s06b_builder_preserves_exact_rows_with_deduped_operating_and_parkhours(tmp_path: Path) -> None:
    from scripts.build_actuals_training_data import (
        TrainingInputs,
        build_actuals_training_data,
    )

    base = _builder_fixture(tmp_path)
    out = build_actuals_training_data(
        LOG, TrainingInputs.under(base), base / "matched_pairs", lambda _: 2016, write_combined=True
    )
    assert out["rows"] == 2
    assert out["synthetic_rows"] == 1
    assert out["real_rows"] == 1

    ep_df = pd.read_parquet(base / "matched_pairs" / "actuals_training_v2" / "EP.parquet")
    comb_df = pd.read_parquet(base / "matched_pairs" / "actuals_training_v2.parquet")
    assert len(ep_df) == 2
    assert len(comb_df) == 2
    assert ep_df["mins_since_open"].tolist() == [90, 120]
    assert ep_df["season_year_encoded"].tolist() == [301, 301]


def test_winter_season_year_splits_december_from_prior_jan_feb_and_no_code_has_60d_gap() -> None:
    days = pd.date_range("2024-01-01", "2027-12-31")
    dg = []
    for d in days:
        if d.month == 12 and d.day <= 23:
            dg.append("DEC_WEEK2_SAT")
        elif d.month == 12 and d.day >= 24:
            dg.append("CHRISTMAS_DAY")
        elif d.month == 1 and d.day <= 3:
            dg.append("NEW_YEARS_DAY")
        elif d.month in (1, 2):
            dg.append("JAN_WEEK2_SAT")
        elif d.month in (3, 4):
            dg.append("AFTER_EASTER_SAT")
        elif d.month == 5:
            dg.append("MAY_WEEK2_SAT")
        elif d.month in (6, 7, 8):
            dg.append("JUL_WEEK2_SAT")
        else:
            dg.append("OCT_WEEK2_SAT")
    cal = pd.DataFrame({
        "park_date": days.strftime("%Y-%m-%d"),
        "date_group_id": dg,
        "year": days.year,
        "month": days.month,
        "day": days.day,
    })
    out = assign_seasons(cal, LOG)
    by_date = out.set_index("park_date")["season_year"].to_dict()
    assert by_date["2026-01-15"] == "WINTER_2026"
    assert by_date["2026-02-20"] == "WINTER_2026"
    assert by_date["2025-12-10"] == "WINTER_2026"
    assert by_date["2026-12-10"] == "WINTER_2027"
    assert by_date["2026-12-22"] == "WINTER_2027"
    assert by_date["2027-01-15"] == "WINTER_2027"
    assert by_date["2026-12-10"] != by_date["2026-01-15"]

    out["dt"] = pd.to_datetime(out["park_date"])
    for sy, g in out.groupby("season_year"):
        diffs = g["dt"].sort_values().diff().dt.days.dropna()
        max_gap = int(diffs.max()) if len(diffs) else 0
        assert max_gap <= 60, f"{sy} spans non-contiguous ranges with {max_gap}d gap"
