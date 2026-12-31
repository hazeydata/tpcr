import shutil
from pathlib import Path

import pytest

from pipeline.tests.test_year_view_publish import env, git, run  # noqa: F401
from scripts import publish_year_view_data as pub


def damage(path, kind):
    if kind == "oversize":
        path.write_bytes(path.read_bytes() + b" " * (5 * 1024 * 1024))
    elif kind == "executable":
        path.chmod(0o755)
    elif kind == "symlink":
        path.unlink()
        path.symlink_to("../../year-view-data/MK.json")
    else:
        raise AssertionError(kind)


@pytest.mark.parametrize("kind", ["oversize", "executable", "symlink"])
def test_publisher_refuses_bad_committed_files_before_push(env, monkeypatch, kind):
    source, site, today = env
    remote = site.parent / "remote.git"
    assert run(source, site, today, "--commit") == 0
    path = site / "theme-park-crowd-report/year-view-data/MK.json"
    damage(path, kind)
    git(site, "add", "-A")
    git(site, "commit", "-qm", f"bad {kind}")
    monkeypatch.setenv("TPCR_YEAR_VIEW_PUBLISH", "on")
    with pytest.raises(pub.Refused):
        pub.push_branch(site)
    assert git(remote, "for-each-ref", "--format=%(refname)", "refs/heads/year-view-publish") == ""


@pytest.mark.parametrize("kind", ["oversize", "executable", "symlink"])
def test_pre_push_refuses_bad_files_even_if_already_on_master(env, monkeypatch, kind):
    source, site, today = env
    remote = site.parent / "remote.git"
    damage(site / "theme-park-crowd-report/year-view-data/MK.json", kind)
    git(site, "add", "-A")
    git(site, "commit", "-qm", f"master has {kind}")
    git(site, "push", "-q", "origin", "master")
    git(site, "switch", "-q", "-c", pub.BRANCH, "origin/master")
    monkeypatch.setenv("TPCR_YEAR_VIEW_PUBLISH", "on")
    with pytest.raises(pub.Refused):
        pub.push_branch(site)
    assert git(remote, "for-each-ref", "--format=%(refname)", "refs/heads/year-view-publish") == ""


@pytest.mark.parametrize("kind", ["oversize", "executable", "symlink"])
def test_publisher_refuses_bad_source_files(env, kind):
    source, site, today = env
    path = source / "MK.json"
    if kind == "symlink":
        copy = site.parent / "source-copy.json"
        shutil.copyfile(path, copy)
        path.unlink()
        path.symlink_to(copy)
    else:
        damage(path, kind)
    head = git(site, "rev-parse", "HEAD")
    assert run(source, site, today, "--commit") == 2
    assert git(site, "rev-parse", "HEAD") == head


def test_fetches_before_run_and_fast_forwards_publish_branch(env, monkeypatch):
    source, site, today = env
    remote = site.parent / "remote.git"
    monkeypatch.setenv("TPCR_YEAR_VIEW_PUBLISH", "on")
    assert run(source, site, today, "--push") == 0

    other = site.parent / "other"
    git(site.parent, "clone", "-q", str(remote), str(other))
    git(other, "config", "user.name", "test")
    git(other, "config", "user.email", "test@example.com")

    # Another clone advances the remote publish branch with a year-view-only change.
    git(other, "switch", "-q", pub.BRANCH)
    for d in pub.SITE_DIRS:
        p = other / d / "MK.json"
        p.write_bytes(p.read_bytes() + b"\n")
    git(other, "commit", "-qam", "remote publish update")
    git(other, "push", "-q", "origin", pub.BRANCH)
    advanced = git(other, "rev-parse", "HEAD").strip()

    # Master also advances while the dedicated clone is stale.
    git(other, "switch", "-q", "master")
    (other / "index.html").write_text("new master content")
    git(other, "commit", "-qam", "master update")
    git(other, "push", "-q", "origin", "master")
    master = git(other, "rev-parse", "HEAD").strip()

    assert git(site, "rev-parse", "HEAD").strip() != advanced
    assert run(source, site, today, "--push") == 0
    git(site, "merge-base", "--is-ancestor", advanced, "HEAD")
    git(site, "merge-base", "--is-ancestor", master, "HEAD")
    assert (site / "index.html").read_text() == "new master content"
    assert git(remote, "rev-parse", pub.BRANCH).strip() == git(site, "rev-parse", "HEAD").strip()


def test_master_change_just_before_push_refuses(env, monkeypatch):
    source, site, today = env
    remote = site.parent / "remote.git"
    assert run(source, site, today, "--commit") == 0
    other = site.parent / "other"
    git(site.parent, "clone", "-q", str(remote), str(other))
    git(other, "config", "user.name", "test")
    git(other, "config", "user.email", "test@example.com")
    (other / "index.html").write_text("concurrent master update")
    git(other, "commit", "-qam", "concurrent update")
    git(other, "push", "-q", "origin", "master")

    monkeypatch.setenv("TPCR_YEAR_VIEW_PUBLISH", "on")
    with pytest.raises(pub.Refused, match="origin/master changed"):
        pub.push_branch(site)
    assert git(remote, "for-each-ref", "--format=%(refname)", "refs/heads/year-view-publish") == ""


def test_diverged_or_unreachable_remote_refuses(env, monkeypatch):
    source, site, today = env
    remote = site.parent / "remote.git"
    monkeypatch.setenv("TPCR_YEAR_VIEW_PUBLISH", "on")
    assert run(source, site, today, "--push") == 0
    other = site.parent / "other"
    git(site.parent, "clone", "-q", "-b", pub.BRANCH, str(remote), str(other))
    git(other, "config", "user.name", "test")
    git(other, "config", "user.email", "test@example.com")

    for repo, suffix in ((site, b"\n"), (other, b"\n\n")):
        p = repo / "year-view-data/MK.json"
        p.write_bytes(p.read_bytes() + suffix)
        git(repo, "commit", "-qam", "diverge")
    git(other, "push", "-q", "origin", pub.BRANCH)
    remote_head = git(remote, "rev-parse", pub.BRANCH).strip()
    local_head = git(site, "rev-parse", "HEAD").strip()
    assert run(source, site, today, "--push") == 2
    assert git(remote, "rev-parse", pub.BRANCH).strip() == remote_head

    git(site, "remote", "set-url", "origin", str(site.parent / "missing.git"))
    assert run(source, site, today, "--push") == 2
    assert git(site, "rev-parse", "HEAD").strip() == local_head


def test_fresh_clone_starts_from_remote_publish_branch(env, monkeypatch):
    source, site, today = env
    remote = site.parent / "remote.git"
    monkeypatch.setenv("TPCR_YEAR_VIEW_PUBLISH", "on")
    assert run(source, site, today, "--push") == 0
    fresh = site.parent / "fresh"
    git(site.parent, "clone", "-q", str(remote), str(fresh))
    git(fresh, "config", "user.name", "test")
    git(fresh, "config", "user.email", "test@example.com")
    assert run(source, fresh, today) == 0
    assert git(fresh, "branch", "--show-current").strip() == pub.BRANCH
    assert git(fresh, "rev-parse", "HEAD") == git(remote, "rev-parse", pub.BRANCH)
