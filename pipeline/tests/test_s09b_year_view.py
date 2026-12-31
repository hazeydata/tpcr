import json
from datetime import date, timedelta

import duckdb
import pandas as pd

from pipeline.steps import STEP_ORDER, s09b_year_view
from scripts.export_year_view_data import HEADLINERS, PARK_NAMES


def make_inputs(base):
    today = date.today()
    dates = [today + timedelta(days=i) for i in range(381)]
    for sub in ("wti", "curves/forecast_parquet", "dimension_tables"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    wti = pd.DataFrame([
        {"park_code": park, "park_date": pd.Timestamp(d), "wti": 10.0 + i % 20}
        for park in PARK_NAMES for i, d in enumerate(dates)
    ])
    forecasts = pd.DataFrame([
        {"entity_code": code, "park_date": d, "predicted_actual": 40 + i % 20}
        for park in PARK_NAMES for code in HEADLINERS[park] for i, d in enumerate(dates)
    ])
    with duckdb.connect() as con:
        for name, frame, path in (
            ("wti", wti, "wti/wti.parquet"),
            ("forecasts", forecasts, "curves/forecast_parquet/all_forecasts.parquet"),
        ):
            con.register(name, frame)
            con.execute(f"COPY {name} TO '{base / path}' (FORMAT PARQUET)")
            con.unregister(name)
    pd.DataFrame([
        {"code": code, "short_name": f"Ride {code}", "name": f"Ride {code}"}
        for park in PARK_NAMES for code in HEADLINERS[park]
    ]).to_csv(base / "dimension_tables" / "dimentity.csv", index=False)


def test_daily_pipeline_refreshes_year_view(tmp_path, monkeypatch):
    import sys
    from pipeline import pipeline

    make_inputs(tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "pipeline.py", "--output-base", str(tmp_path), "--step", "s09b_year_view",
    ])
    assert STEP_ORDER.index("s09b_year_view") == STEP_ORDER.index("s09_wti") + 1
    assert pipeline.main() == 0

    out = tmp_path / "year-view-data"
    assert {p.name for p in out.iterdir()} == {f"{park}.json" for park in PARK_NAMES}
    today = date.today()
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    for park, name in PARK_NAMES.items():
        data = json.loads(before[f"{park}.json"])
        assert list(data) == ["park_code", "park_name", "generated", "days", "headliner_peaks"]
        assert data["park_code"] == park and data["park_name"] == name
        assert data["generated"] == today.isoformat()
        assert len(data["days"]) == 381
        assert data["days"][0] == {"date": today.isoformat(), "wti": 10.0}
        assert data["days"][-1]["date"] == (today + timedelta(days=380)).isoformat()
        assert len(data["headliner_peaks"]) == 5

    assert pipeline.main() == 0
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before

    # A partial export must retain the previous complete set.
    wti_file = tmp_path / "wti" / "wti.parquet"
    with duckdb.connect() as con:
        con.execute(f"CREATE TABLE remaining AS SELECT * FROM read_parquet('{wti_file}') WHERE park_code != 'TDS'")
        con.execute(f"COPY remaining TO '{wti_file}' (FORMAT PARQUET)")
    from pipeline.config import load_config
    from pipeline.core.logging import PipelineLogger

    cfg = load_config(output_base=tmp_path)
    log = PipelineLogger("s09b_year_view", cfg.logs_dir)
    result = s09b_year_view.run(cfg, log)
    assert result["action"] == "failed"
    assert any(e["level"] == "error" for e in log.events)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before
    assert not cfg.duckdb_path.exists()

    from scripts import export_year_view_data
    monkeypatch.setattr(sys, "argv", ["export_year_view_data.py", "--output-base", str(tmp_path)])
    assert export_year_view_data.cli() == 1
