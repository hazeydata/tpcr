#!/usr/bin/env python3
"""Stage the Mac Mini's daily year-view JSON for hazeydata.ai.

Reads <PARK>.json for the 12 parks from --source (default
<pipeline output base>/year-view-data), checks them, and compares them with the
24 copies in a hazeydata.ai checkout (theme-park-crowd-report/year-view-data/
and the legacy root year-view-data/).

Default is a dry run: it prints what would be committed and changes nothing.
--commit writes the 24 files on the local branch year-view-publish of --site,
on top of origin/master, and commits only when something changed. It never
pushes. --push also pushes that branch with a plain (non-force) push, and only
when TPCR_YEAR_VIEW_PUBLISH=on. Nothing here writes master; the hazeydata.ai
workflow year-view-publish.yml checks the branch and opens a pull request.
distributions.json is never read or written.
"""

import argparse
import json
import math
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

PARKS = ("AK", "CA", "DL", "EP", "EU", "HS", "IA", "MK", "TDL", "TDS", "UF", "UH")
SITE_DIRS = ("theme-park-crowd-report/year-view-data", "year-view-data")
TARGETS = tuple(f"{d}/{p}.json" for d in SITE_DIRS for p in PARKS)
BRANCH = "year-view-publish"
DAYS = 381
TOP_KEYS = ["park_code", "park_name", "generated", "days", "headliner_peaks"]
WTI_MAX = 100.0
PEAK_MAX = 600


class Refused(Exception):
    pass


def git(site, *args, check=True):
    r = subprocess.run(["git", "-C", str(site), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise Refused(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def exporter_week(week, start, today):
    # The exporter keys weeks by Monday and keeps only weeks with at least
    # five days inside the 381-day forecast window. On Tuesday and Wednesday
    # this includes the current week, whose Monday is before today.
    if week != start.isoformat() or start.weekday() != 0:
        return False
    last = today + timedelta(days=DAYS - 1)
    first_day = max(start, today)
    last_day = min(start + timedelta(days=6), last)
    return (last_day - first_day).days + 1 >= 5


def check_park(park, raw, today):
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise Refused(f"{park}: not valid JSON ({e})")
    if not isinstance(data, dict) or list(data) != TOP_KEYS:
        raise Refused(f"{park}: schema changed; keys {list(data) if isinstance(data, dict) else type(data).__name__}")
    if data["park_code"] != park or not isinstance(data["park_name"], str):
        raise Refused(f"{park}: park_code/park_name mismatch")
    if data["generated"] != today.isoformat():
        raise Refused(f"{park}: generated {data['generated']!r}, expected {today.isoformat()}")
    days = data["days"]
    if not isinstance(days, list) or len(days) != DAYS:
        raise Refused(f"{park}: expected {DAYS} days, got {len(days) if isinstance(days, list) else 'none'}")
    for i, day in enumerate(days):
        if not isinstance(day, dict) or list(day) != ["date", "wti"]:
            raise Refused(f"{park}: day {i} schema changed")
        want = (today + timedelta(days=i)).isoformat()
        if day["date"] != want:
            raise Refused(f"{park}: day {i} is {day['date']!r}, expected {want}")
        if not number(day["wti"]) or not 0 <= day["wti"] <= WTI_MAX:
            raise Refused(f"{park}: day {i} wti {day['wti']!r} out of range")
    peaks = data["headliner_peaks"]
    if not isinstance(peaks, dict) or not peaks:
        raise Refused(f"{park}: headliner_peaks missing or empty")
    if len(peaks) > 5:
        raise Refused(f"{park}: expected at most 5 headliner weeks, got {len(peaks)}")
    for week, rides in peaks.items():
        try:
            start = date.fromisoformat(week)
        except (TypeError, ValueError):
            raise Refused(f"{park}: headliner week {week!r} is not a date")
        if not exporter_week(week, start, today):
            raise Refused(f"{park}: headliner week {week} outside the forecast window")
        if not isinstance(rides, list) or len(rides) != 3:
            raise Refused(f"{park}: headliner week {week} does not list 3 rides")
        for ride in rides:
            if not isinstance(ride, dict) or list(ride) != ["ride", "code", "peak"]:
                raise Refused(f"{park}: headliner ride schema changed in week {week}")
            if not isinstance(ride["ride"], str) or not isinstance(ride["code"], str):
                raise Refused(f"{park}: headliner ride name/code not text in week {week}")
            if not number(ride["peak"]) or not 0 <= ride["peak"] <= PEAK_MAX:
                raise Refused(f"{park}: headliner peak {ride['peak']!r} out of range in week {week}")
    return data


def check_source(source, today):
    source = Path(source)
    if not source.is_dir():
        raise Refused(f"source directory not found: {source}")
    present = {p.stem for p in source.glob("*.json")}
    missing = [p for p in PARKS if p not in present]
    if missing:
        raise Refused(f"missing parks: {', '.join(missing)}")
    files = {}
    for park in PARKS:
        raw = (source / f"{park}.json").read_bytes()
        data = check_park(park, raw, today)
        files[park] = (raw, data)
    return files


def check_schema_against_site(site, files):
    for park, (_, data) in files.items():
        path = Path(site) / SITE_DIRS[0] / f"{park}.json"
        if not path.is_file():
            raise Refused(f"site copy missing: {path}")
        live = json.loads(path.read_text())
        if list(live) != list(data):
            raise Refused(f"{park}: top-level keys differ from the published file")
        if live.get("park_name") != data["park_name"]:
            raise Refused(f"{park}: park_name differs from the published file")
        live_day = {k: type(v).__name__ for k, v in live["days"][0].items()}
        new_day = {k: type(v).__name__ for k, v in data["days"][0].items()}
        if live_day != new_day:
            raise Refused(f"{park}: day fields differ from the published file")
        live_rides = [r for v in live.get("headliner_peaks", {}).values() for r in v]
        new_rides = [r for v in data["headliner_peaks"].values() for r in v]
        if live_rides and {tuple(r) for r in live_rides} != {tuple(r) for r in new_rides}:
            raise Refused(f"{park}: headliner ride fields differ from the published file")


def plan(site, files):
    changes = []
    for d in SITE_DIRS:
        for park, (raw, _) in files.items():
            path = Path(site) / d / f"{park}.json"
            if not path.is_file() or path.read_bytes() != raw:
                changes.append(f"{d}/{park}.json")
    return changes


def outside_targets(site, base, head):
    parts = git(site, "diff", "--raw", "--no-renames", "--no-abbrev", "-z", base, head).stdout.split("\0")
    bad = set()
    for i in range(0, len(parts) - 1, 2):
        meta, path = parts[i].split(), parts[i + 1]
        if path not in TARGETS or meta[:2] != [":100644", "100644"] or meta[-1] != "M":
            bad.add(path)
    return bad


def entry(site, rev, path):
    return git(site, "ls-tree", rev, "--", path).stdout.strip()


def check_branch_history(site):
    ref = f"refs/heads/{BRANCH}"
    base = git(site, "merge-base", "origin/master", ref).stdout.strip()
    bad = outside_targets(site, base, ref)
    for line in git(site, "rev-list", "--parents", ref, "^origin/master").stdout.splitlines():
        commit, *parents = line.split()
        if not parents:
            raise Refused(f"{BRANCH} contains an unexpected root commit {commit[:12]}")
        changed = outside_targets(site, parents[0], commit)
        if len(parents) > 1:
            # A merge may bring in changes from master, but nothing else.
            for path in list(changed):
                current = entry(site, commit, path)
                if any(entry(site, parent, path) == current and
                       git(site, "merge-base", "--is-ancestor", parent, "origin/master", check=False).returncode == 0
                       for parent in parents[1:]):
                    changed.remove(path)
        bad |= changed
    if bad:
        raise Refused(f"{BRANCH} contains earlier commits outside the 24 year-view files: {', '.join(sorted(bad))}")


def commit_local(site, files, today):
    site = Path(site)
    branch = git(site, "branch", "--show-current").stdout.strip()
    if git(site, "status", "--porcelain").stdout.strip():
        raise Refused("--site checkout has uncommitted changes")
    if branch != BRANCH:
        exists = git(site, "rev-parse", "--verify", "-q", f"refs/heads/{BRANCH}", check=False).returncode == 0
        if exists:
            raise Refused(f"local branch {BRANCH} exists; check it out first")
        git(site, "switch", "-c", BRANCH, "origin/master")
    else:
        check_branch_history(site)
        if git(site, "merge-base", "--is-ancestor", "origin/master", "HEAD", check=False).returncode != 0:
            git(site, "merge", "--no-edit", "origin/master")
    check_schema_against_site(site, files)
    changes = plan(site, files)
    if not changes:
        return []
    for d in SITE_DIRS:
        for park, (raw, _) in files.items():
            (site / d / f"{park}.json").write_bytes(raw)
    git(site, "add", "--", *TARGETS)
    staged = git(site, "diff", "--cached", "--name-only").stdout.split()
    extra = sorted(set(staged) - set(TARGETS))
    if extra:
        git(site, "reset", "-q")
        raise Refused(f"refusing to commit files outside the 24 year-view files: {', '.join(extra)}")
    git(site, "commit", "-q", "-m", f"data(tpcr): year-view refresh {today.isoformat()}")
    return changes


def push_branch(site):
    if os.environ.get("TPCR_YEAR_VIEW_PUBLISH") != "on":
        raise Refused("--push needs TPCR_YEAR_VIEW_PUBLISH=on")
    check_branch_history(site)
    git(site, "push", "origin", f"refs/heads/{BRANCH}:refs/heads/{BRANCH}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", type=Path, default=Path.home() / "hazeydata/pipeline/year-view-data")
    ap.add_argument("--site", type=Path, required=True, help="hazeydata.ai checkout")
    ap.add_argument("--today", type=date.fromisoformat, default=date.today())
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--commit", action="store_true", help="commit locally on year-view-publish; never push")
    mode.add_argument("--push", action="store_true", help="commit locally and push year-view-publish (needs TPCR_YEAR_VIEW_PUBLISH=on)")
    args = ap.parse_args(argv)

    try:
        if args.push and os.environ.get("TPCR_YEAR_VIEW_PUBLISH") != "on":
            raise Refused("--push needs TPCR_YEAR_VIEW_PUBLISH=on")
        files = check_source(args.source, args.today)
        print(f"source OK: {len(files)} parks, generated {args.today.isoformat()}")
        if not (args.commit or args.push):
            check_schema_against_site(args.site, files)
            changes = plan(args.site, files)
            print("dry run: nothing written")
            if changes:
                print(f"would commit {len(changes)} files to {BRANCH}:")
                for c in changes:
                    print(f"  {c}")
            else:
                print("no change: the 24 site files already match; nothing would be committed")
            return 0
        changes = commit_local(args.site, files, args.today)
        if changes:
            print(f"committed {len(changes)} files on {BRANCH}:")
            for c in changes:
                print(f"  {c}")
        else:
            print(f"no change: nothing committed on {BRANCH}")
        if args.push:
            push_branch(args.site)
            print(f"pushed {BRANCH}")
        return 0
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
