#!/usr/bin/env python3
"""Stage the Mac Mini's daily year-view JSON for hazeydata.ai.

Reads <PARK>.json for the 12 parks from --source (default
<pipeline output base>/year-view-data), checks them, and compares them with the
24 copies in a hazeydata.ai checkout (theme-park-crowd-report/year-view-data/
and the legacy root year-view-data/).

Every run first checks the source files, then fetches origin and synchronizes
the dedicated site clone.
Default is a dry run: it prints what would be committed and writes no publish data.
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
import stat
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


CREDENTIAL_HELPER = Path(__file__).resolve().parent / "tpcr-year-view-credential"


def git(site, *args, check=True):
    credentials = ["-c", "credential.helper=", "-c", f"credential.helper={CREDENTIAL_HELPER}"]
    r = subprocess.run(
        ["git", "-C", str(site), *credentials, *args],
        capture_output=True, text=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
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


MAX_FILE_BYTES = 64 * 1024  # Real files are about 13.5 KB; leaves nearly 5x headroom.


def local_file_error(root, rel):
    root = Path(root)
    path = root / rel
    current = root
    for part in Path(rel).parts:
        current = current / part
        if current.is_symlink():
            return f"{rel}: symlink not allowed"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return f"missing {rel}"
    if not stat.S_ISREG(info.st_mode):
        return f"{rel}: not a regular file"
    if info.st_mode & 0o111:
        return f"{rel}: executable file not allowed"
    if info.st_size > MAX_FILE_BYTES:
        return f"{rel}: {info.st_size} bytes exceeds limit of {MAX_FILE_BYTES}"
    return None

def git_file_errors(root, rev):
    out = subprocess.run(
        ["git", "-C", str(root), "ls-tree", "-r", "-l", "-z", rev, "--", *sorted(TARGETS)],
        capture_output=True, text=True, check=True,
    ).stdout
    found = {}
    for item in out.split("\0"):
        if item:
            meta, path = item.split("\t", 1)
            found[path] = meta.split()
    errors = []
    for path in sorted(TARGETS):
        if path not in found:
            errors.append(f"missing {path} in {rev}")
            continue
        mode, kind, _, size = found[path]
        if mode == "120000":
            errors.append(f"{path}: symlink not allowed")
        elif mode != "100644" or kind != "blob":
            errors.append(f"{path}: file mode {mode} not allowed; expected 100644")
        elif int(size) > MAX_FILE_BYTES:
            errors.append(f"{path}: {size} bytes exceeds limit of {MAX_FILE_BYTES}")
    return errors

def check_park(park, raw, today):
    if len(raw) > MAX_FILE_BYTES:
        raise Refused(f"{park}: {len(raw)} bytes exceeds limit of {MAX_FILE_BYTES}")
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
        error = local_file_error(source, f"{park}.json")
        if error:
            raise Refused(error)
        raw = (source / f"{park}.json").read_bytes()
        data = check_park(park, raw, today)
        files[park] = (raw, data)
    return files


def check_schema_against_site(site, files):
    check_site_files(site)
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


def is_ancestor(site, a, b):
    return git(site, "merge-base", "--is-ancestor", a, b, check=False).returncode == 0


def ref_exists(site, ref):
    return git(site, "rev-parse", "--verify", "-q", ref, check=False).returncode == 0


def fetch_remote(site):
    remote = f"refs/remotes/origin/{BRANCH}"
    listing = git(site, "ls-remote", "--heads", "origin", "refs/heads/master", f"refs/heads/{BRANCH}").stdout
    names = {line.split("\t", 1)[1] for line in listing.splitlines() if "\t" in line}
    if "refs/heads/master" not in names:
        raise Refused("origin has no master branch")
    specs = ["refs/heads/master:refs/remotes/origin/master"]
    if f"refs/heads/{BRANCH}" in names:
        specs.append(f"refs/heads/{BRANCH}:{remote}")
    git(site, "fetch", "--no-tags", "origin", *specs)
    if f"refs/heads/{BRANCH}" not in names and ref_exists(site, remote):
        git(site, "update-ref", "-d", remote)
    return f"refs/heads/{BRANCH}" in names


def check_git_files(site, rev):
    errors = git_file_errors(site, rev)
    if errors:
        raise Refused("; ".join(errors))


def check_site_files(site):
    errors = [local_file_error(site, path) for path in TARGETS]
    errors = [e for e in errors if e]
    if errors:
        raise Refused("; ".join(errors))


def sync_site(site):
    site = Path(site)
    if git(site, "status", "--porcelain").stdout.strip():
        raise Refused("--site checkout has uncommitted changes")
    remote_exists = fetch_remote(site)
    local = f"refs/heads/{BRANCH}"
    remote = f"refs/remotes/origin/{BRANCH}"
    branch = git(site, "branch", "--show-current").stdout.strip()
    if branch != BRANCH:
        if ref_exists(site, local):
            raise Refused(f"local branch {BRANCH} exists; check it out first")
        start = remote if remote_exists else "refs/remotes/origin/master"
        check_git_files(site, start)
        git(site, "switch", "-c", BRANCH, start)
    check_branch_history(site)
    if remote_exists:
        if is_ancestor(site, local, remote):
            git(site, "merge", "--ff-only", remote)
        elif not is_ancestor(site, remote, local):
            raise Refused(f"local {BRANCH} has diverged from origin/{BRANCH}; refusing to publish")
    if not is_ancestor(site, "refs/remotes/origin/master", "HEAD"):
        git(site, "merge", "--no-edit", "refs/remotes/origin/master")
    check_branch_history(site)
    check_git_files(site, local)
    check_site_files(site)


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
    remote_exists = fetch_remote(site)
    local = f"refs/heads/{BRANCH}"
    if not is_ancestor(site, "refs/remotes/origin/master", local):
        raise Refused("origin/master changed since this run started; rerun to synchronize")
    if remote_exists and not is_ancestor(site, f"refs/remotes/origin/{BRANCH}", local):
        raise Refused(f"origin/{BRANCH} changed since this run started; refusing to publish")
    check_branch_history(site)
    check_git_files(site, local)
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
        sync_site(args.site)
        if not (args.commit or args.push):
            check_schema_against_site(args.site, files)
            changes = plan(args.site, files)
            print("dry run: dedicated clone synchronized with origin; no publish data written or pushed")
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
