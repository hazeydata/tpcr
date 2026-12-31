import contextlib
import gzip
import json
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from scripts import export_year_view_data as exporter
from scripts import publish_year_view_data as pub

# Real WTI copied from the Mac Mini snapshot of 2026-12-30
# (sha256 07b980b2c9dfb07084c6b052e1193abe0a7150ac5e478e2a5c2708a9ceca4e79).
FIXTURE = Path(__file__).parent / "fixtures" / "year_view_wti_2027-01-05.csv.gz"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def init_repo(site):
    site.mkdir(parents=True, exist_ok=True)
    git(site, "init", "-q", "-b", "master")
    git(site, "config", "user.name", "test")
    git(site, "config", "user.email", "test@example.com")


@pytest.mark.parametrize("day", [date(2027, 1, 5), date(2027, 1, 6)])
def test_real_wti_tuesday_and_wednesday_export(tmp_path, monkeypatch, day, capsys):
    base = tmp_path / "pipeline"
    for sub in ("wti", "curves/forecast_parquet", "dimension_tables"):
        (base / sub).mkdir(parents=True)
    with gzip.open(FIXTURE, "rt") as f:
        wti = pd.read_csv(f)
    wti["park_date"] = pd.to_datetime(wti["park_date"])
    wti = wti[wti["park_date"] <= pd.Timestamp(day + timedelta(days=380))]
    wti.to_parquet(base / "wti" / "wti.parquet", index=False)

    codes = [code for park in pub.PARKS for code in exporter.HEADLINERS[park]]
    dates = [date(2027, 1, 4) + timedelta(days=i) for i in range(382)]
    pd.DataFrame(
        [{"entity_code": code, "park_date": d, "predicted_actual": 40.0} for code in codes for d in dates]
    ).to_parquet(base / "curves" / "forecast_parquet" / "all_forecasts.parquet", index=False)
    pd.DataFrame([{"code": code, "short_name": f"Ride {code}", "name": f"Ride {code}"} for code in codes]).to_csv(
        base / "dimension_tables" / "dimentity.csv", index=False
    )

    class FrozenDate(date):
        @classmethod
        def today(cls):
            return day

    monkeypatch.setattr(exporter, "date", FrozenDate)
    assert exporter.run_from_base(base) == 0
    source = base / "year-view-data"
    mk = json.loads((source / "MK.json").read_text())
    assert "2027-01-04" in mk["headliner_peaks"]

    site = tmp_path / "site"
    init_repo(site)
    for d in pub.SITE_DIRS:
        (site / d).mkdir(parents=True)
        for park in pub.PARKS:
            (site / d / f"{park}.json").write_text((source / f"{park}.json").read_text())
        (site / d / "distributions.json").write_text('{"ALL":{}}')
    git(site, "add", "-A")
    git(site, "commit", "-q", "-m", "base")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(remote))
    git(site, "remote", "add", "origin", str(remote))
    git(site, "push", "-q", "origin", "master")

    args = ["--source", str(source), "--site", str(site), "--today", day.isoformat()]
    assert pub.main(args) == 0
    assert "no change" in capsys.readouterr().out

    monday = date(2027, 1, 4)
    for bad_week in [
        (monday - timedelta(days=7)).isoformat(),  # previous week
        "2027-01-05",  # not a Monday
        "2027-W02-1",  # not the canonical date the exporter writes
        "2028-01-24",  # after the forecast window
    ]:
        data = json.loads((source / "MK.json").read_text())
        rides = next(iter(data["headliner_peaks"].values()))
        data["headliner_peaks"] = {bad_week: rides}
        with pytest.raises(pub.Refused, match="outside the forecast window"):
            pub.check_park("MK", json.dumps(data).encode(), day)

    # On Thursday the current week has only four days left, so the exporter omits it.
    thursday = date(2027, 1, 7)
    assert not pub.exporter_week("2027-01-04", monday, thursday)


