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
