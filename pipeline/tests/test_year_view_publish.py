import json
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from pipeline.tests.test_s09b_year_view import make_inputs
from scripts import publish_year_view_data as pub
from scripts.export_year_view_data import PARK_NAMES

REPO = Path(__file__).resolve().parents[2]


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", "-C", str(cwd), *args],
        check=True, capture_output=True, text=True,
    ).stdout


def park_json(park, today, **changes):
    data = {
        "park_code": park,
        "park_name": PARK_NAMES[park],
        "generated": today.isoformat(),
        "days": [{"date": (today + timedelta(days=i)).isoformat(), "wti": 10.0 + i % 20} for i in range(381)],
        "headliner_peaks": {
            (today + timedelta(days=7 * (w + 1) - today.weekday())).isoformat(): [
                {"ride": "A", "code": "X1", "peak": 50},
                {"ride": "B", "code": "X2", "peak": 40},
                {"ride": "C", "code": "X3", "peak": 30},
            ] for w in range(5)
        },
    }
    data.update(changes)
    return json.dumps(data, separators=(",", ":")).encode()


@pytest.fixture
def env(tmp_path):
    today = date.today()
    source = tmp_path / "source"
    source.mkdir()
    for park in pub.PARKS:
        (source / f"{park}.json").write_bytes(park_json(park, today))
    site = tmp_path / "site"
    for d in pub.SITE_DIRS:
        (site / d).mkdir(parents=True)
        (site / d / "distributions.json").write_text('{"ALL":{}}')
        for park in pub.PARKS:
            (site / d / f"{park}.json").write_bytes(park_json(park, today - timedelta(days=1), generated=today.isoformat()))
    (site / "index.html").write_text("home")
    git(site, "init", "-q", "-b", "master")
    git(site, "config", "user.name", "test")
    git(site, "config", "user.email", "test@example.com")
    git(site, "add", "-A")
    git(site, "commit", "-q", "-m", "base")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(remote))
    git(site, "remote", "add", "origin", str(remote))
    git(site, "push", "-q", "origin", "master")
    return source, site, today


def run(source, site, today, *extra):
    return pub.main(["--source", str(source), "--site", str(site), "--today", today.isoformat(), *extra])


def test_dry_run_lists_the_24_files_and_writes_nothing(env, capsys):
    source, site, today = env
    before = git(site, "status", "--porcelain"), git(site, "rev-parse", "HEAD")
    assert run(source, site, today) == 0
    out = capsys.readouterr().out
    assert "would commit 24 files" in out
    assert (git(site, "status", "--porcelain"), git(site, "rev-parse", "HEAD")) == before


def test_commit_changes_only_the_24_files_and_is_idempotent(env):
    source, site, today = env
    dist = {d: (site / d / "distributions.json").read_bytes() for d in pub.SITE_DIRS}
    assert run(source, site, today, "--commit") == 0
    assert git(site, "branch", "--show-current").strip() == pub.BRANCH
    changed = set(git(site, "diff", "--name-only", "master", "HEAD").split())
    assert changed == set(pub.TARGETS)
    assert {d: (site / d / "distributions.json").read_bytes() for d in pub.SITE_DIRS} == dist
    head = git(site, "rev-parse", "HEAD")
    assert run(source, site, today, "--commit") == 0
    assert git(site, "rev-parse", "HEAD") == head
    assert git(site, "rev-list", "--count", "master..HEAD").strip() == "1"


def test_unchanged_data_makes_no_commit(env, capsys):
    source, site, today = env
    for d in pub.SITE_DIRS:
        for park in pub.PARKS:
            shutil.copyfile(source / f"{park}.json", site / d / f"{park}.json")
    git(site, "commit", "-qam", "published")
    git(site, "push", "-q", "origin", "master")
    head = git(site, "rev-parse", "HEAD")
    assert run(source, site, today) == 0
    assert "nothing would be committed" in capsys.readouterr().out
    assert run(source, site, today, "--commit") == 0
    assert git(site, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("bad", ["stale", "missing", "gap", "range", "schema", "nan"])
def test_bad_data_is_refused(env, bad):
    source, site, today = env
    path = source / "MK.json"
    data = json.loads(path.read_text())
    if bad == "stale":
        data["generated"] = (today - timedelta(days=1)).isoformat()
    elif bad == "missing":
        path.unlink()
    elif bad == "gap":
        del data["days"][10]
        data["days"].append({"date": (today + timedelta(days=381)).isoformat(), "wti": 12.0})
    elif bad == "range":
        data["days"][3]["wti"] = 250.0
    elif bad == "schema":
        data["crowd"] = []
    elif bad == "nan":
        data["days"][3]["wti"] = None
    if bad != "missing":
        path.write_text(json.dumps(data))
    head = git(site, "rev-parse", "HEAD")
    assert run(source, site, today) == 2
    assert run(source, site, today, "--commit") == 2
    assert git(site, "rev-parse", "HEAD") == head
    assert git(site, "branch", "--show-current").strip() == "master"


def test_push_needs_the_enable_flag(env, monkeypatch):
    source, site, today = env
    monkeypatch.delenv("TPCR_YEAR_VIEW_PUBLISH", raising=False)
    assert run(source, site, today, "--push") == 2


def test_failed_year_view_export_is_recorded_as_failed(tmp_path, monkeypatch):
    import sys
    from pipeline import pipeline

    make_inputs(tmp_path)
    (tmp_path / "wti" / "wti.parquet").unlink()
    monkeypatch.setattr(sys, "argv", ["pipeline.py", "--output-base", str(tmp_path), "--step", "s09b_year_view"])
    pipeline.main()
    metrics = json.loads((tmp_path / "logs" / f"pipeline_metrics_{date.today().isoformat()}_s09b_year_view.json").read_text())
    assert metrics["steps"]["s09b_year_view"]["status"] == "failed"


def test_successful_year_view_export_is_recorded_as_done(tmp_path, monkeypatch):
    import sys
    from pipeline import pipeline

    make_inputs(tmp_path)
    monkeypatch.setattr(sys, "argv", ["pipeline.py", "--output-base", str(tmp_path), "--step", "s09b_year_view"])
    assert pipeline.main() == 0
    metrics = json.loads((tmp_path / "logs" / f"pipeline_metrics_{date.today().isoformat()}_s09b_year_view.json").read_text())
    assert metrics["steps"]["s09b_year_view"]["status"] == "done"


def test_distributions_paths_and_both_site_copies(tmp_path):
    import duckdb
    import pandas as pd

    base = tmp_path / "pipeline"
    (base / "wti").mkdir(parents=True)
    frame = pd.DataFrame([
        {"park_code": park, "wti": 5.0 + (i % 30), "source": "historical"}
        for park in pub.PARKS for i in range(40)
    ])
    with duckdb.connect() as con:
        con.register("w", frame)
        con.execute(f"COPY w TO '{base / 'wti' / 'wti.parquet'}' (FORMAT PARQUET)")
    from scripts import compute_park_wti_distributions as dist

    site = tmp_path / "site"
    site.mkdir()
    assert dist.main(["--output-base", str(base)]) == 0
    assert (base / "state" / "park_wti_distributions.json").is_file()
    assert not (site / "year-view-data").exists()
    assert dist.main(["--output-base", str(base), "--site-dir", str(site)]) == 0
    a = (site / "theme-park-crowd-report/year-view-data/distributions.json").read_bytes()
    b = (site / "year-view-data/distributions.json").read_bytes()
    assert a == b
    assert list(json.loads(a))[0] == "ALL"

    import sys
    from pipeline import pipeline
    from pipeline.steps import OPTIONAL_STEPS, STEP_ORDER

    assert "s09c_distributions" in OPTIONAL_STEPS and "s09c_distributions" not in STEP_ORDER
    (base / "state" / "park_wti_distributions.json").unlink()
    monkeypatch_argv = ["pipeline.py", "--output-base", str(base), "--step", "s09c_distributions"]
    import unittest.mock
    with unittest.mock.patch.object(sys, "argv", monkeypatch_argv):
        assert pipeline.main() == 0
    assert (base / "state" / "park_wti_distributions.json").is_file()


@pytest.mark.parametrize("mode", ["--commit", "--push"])
@pytest.mark.parametrize("revert", [False, True])
def test_refuses_earlier_unrelated_local_commits(env, monkeypatch, capsys, mode, revert):
    source, site, today = env
    assert run(source, site, today, "--commit") == 0
    (site / "index.html").write_text("unrelated")
    git(site, "commit", "-qam", "unrelated commit")
    if revert:
        (site / "index.html").write_text("home")
        git(site, "commit", "-qam", "revert unrelated commit")
    head = git(site, "rev-parse", "HEAD")
    monkeypatch.setenv("TPCR_YEAR_VIEW_PUBLISH", "on")
    capsys.readouterr()
    assert run(source, site, today, mode) == 2
    assert "earlier commits outside the 24 year-view files: index.html" in capsys.readouterr().err
    assert git(site, "rev-parse", "HEAD") == head
    with pytest.raises(pub.Refused, match="index.html"):
        pub.push_branch(site)


def test_allows_merging_unrelated_changes_from_master(env):
    source, site, today = env
    assert run(source, site, today, "--commit") == 0
    git(site, "switch", "-q", "master")
    (site / "index.html").write_text("changed on master")
    git(site, "commit", "-qam", "master change")
    git(site, "push", "-q", "origin", "master")
    git(site, "switch", "-q", pub.BRANCH)
    assert run(source, site, today, "--commit") == 0
    assert (site / "index.html").read_text() == "changed on master"
    pub.check_branch_history(site)
