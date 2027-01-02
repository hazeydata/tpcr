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
