from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.config import PipelineConfig
from pipeline.core.encodings import UnmappedLabelError
from pipeline.steps import STEP_ORDER, s03_dimensions, s08_forecast
from src.build_dimseason import assign_seasons

LOG = logging.getLogger("test")


def _calendar(start: str, end: str) -> pd.DataFrame:
    days = pd.date_range(start, end)
    return pd.DataFrame({
        "park_date": days.strftime("%Y-%m-%d"),
        "date_group_id": "DEC_WEEK4_SAT",
        "year": days.year,
        "month": days.month,
        "day": days.day,
    })


def test_labels_only_leaves_s06b_out_of_step_order() -> None:
    assert "s06b_training_data" not in STEP_ORDER
    assert STEP_ORDER.index("s03_dimensions") < STEP_ORDER.index("s08_forecast")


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


class _Log:
    def info(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass


def test_s03_rebuilds_dimseason_and_refreshes_encodings_for_s08(tmp_path: Path) -> None:
    dim = tmp_path / "dimension_tables"
    state = tmp_path / "state"
    dim.mkdir()
    state.mkdir()
    _calendar("2026-12-20", "2027-01-06").to_csv(dim / "dimdategroupid.csv", index=False)
    pd.DataFrame({"park_date": ["2026-12-20"], "season": ["WINTER"], "season_year": ["WINTER_2026"]}).to_csv(
        dim / "dimseason.csv", index=False
    )
    (state / "encoding_mappings.json").write_text(json.dumps({
        "date_group_id": {"DEC_WEEK4_SAT": 5},
        "season": {"AFTER_EASTER": 0, "WINTER": 19},
        "season_year": {"AFTER_EASTER_2010": 0, "WINTER_2026": 298},
    }))
    cfg = PipelineConfig(output_base=tmp_path)
    s03_dimensions.run(cfg, _Log())
    feats = s08_forecast._load_date_features(cfg, _Log())
    assert feats[date(2026, 12, 26)]["season_year"] == "CHRISTMAS_2026"
    assert feats[date(2026, 12, 27)]["season_year"] == "CHRISTMAS_PEAK_2026"
    assert feats[date(2027, 1, 3)]["season_year"] == "CHRISTMAS_2026"
    assert feats[date(2026, 12, 26)]["season_year_encoded"] != 0
    assert feats[date(2026, 12, 27)]["season_year_encoded"] != 0


def test_s08_raises_on_unseen_season_label_instead_of_code_0(tmp_path: Path) -> None:
    dim = tmp_path / "dimension_tables"
    state = tmp_path / "state"
    dim.mkdir()
    state.mkdir()
    _calendar("2026-12-27", "2026-12-28").to_csv(dim / "dimdategroupid.csv", index=False)
    pd.DataFrame({
        "park_date": ["2026-12-27", "2026-12-28"],
        "season": ["CHRISTMAS_PEAK", "CHRISTMAS_PEAK"],
        "season_year": ["CHRISTMAS_PEAK_2026", "CHRISTMAS_PEAK_2026"],
    }).to_csv(dim / "dimseason.csv", index=False)
    (state / "encoding_mappings.json").write_text(json.dumps({
        "date_group_id": {"DEC_WEEK4_SAT": 5},
        "season": {"AFTER_EASTER": 0, "CHRISTMAS_PEAK": 4},
        "season_year": {"AFTER_EASTER_2010": 0},
    }))
    cfg = PipelineConfig(output_base=tmp_path)
    with pytest.raises(UnmappedLabelError, match="CHRISTMAS_PEAK_2026"):
        s08_forecast._load_date_features(cfg, _Log())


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
