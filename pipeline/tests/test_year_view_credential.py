import os
import stat
import subprocess
from pathlib import Path

import pytest

from pipeline.tests.test_year_view_publish import env, git, run  # noqa: F401
from scripts import publish_year_view_data as pub

HELPER = Path(pub.__file__).resolve().parent / "tpcr-year-view-credential"
FAKE_TOKEN = "fake-token-for-tests"


def fake_security(tmp_path, monkeypatch, body):
    bindir = tmp_path / "fakebin"
    bindir.mkdir()
    script = bindir / "security"
    script.write_text("#!/bin/sh\n" + body + "\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    return bindir


def ask(host="github.com", action="get"):
    return subprocess.run(
        [str(HELPER), action], input=f"protocol=https\nhost={host}\n\n",
        capture_output=True, text=True, timeout=10,
    )


def test_helper_is_executable_and_reads_the_keychain_item(tmp_path, monkeypatch):
    assert HELPER.stat().st_mode & 0o111
    log = tmp_path / "security-args"
    fake_security(tmp_path, monkeypatch, f'echo "$@" > "{log}"; echo {FAKE_TOKEN}')
    r = ask()
    assert r.returncode == 0
    assert r.stdout == f"username=x-access-token\npassword={FAKE_TOKEN}\n"
    assert log.read_text().split() == ["find-generic-password", "-s", "tpcr-year-view-publish", "-a", "hazeydata", "-w"]


def test_helper_ignores_other_hosts_and_store_or_erase(tmp_path, monkeypatch):
    log = tmp_path / "security-args"
    fake_security(tmp_path, monkeypatch, f'echo "$@" >> "{log}"; echo {FAKE_TOKEN}')
    for r in (ask(host="example.com"), ask(action="store"), ask(action="erase")):
        assert r.returncode == 0 and r.stdout == ""
    assert not log.exists()


def test_helper_prints_nothing_when_the_keychain_item_is_missing(tmp_path, monkeypatch):
    fake_security(tmp_path, monkeypatch, "exit 44")
    r = ask()
    assert r.returncode == 0 and r.stdout == ""


def test_publisher_git_calls_use_only_this_helper_and_never_prompt(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(pub.subprocess, "run", fake_run)
    pub.git(tmp_path, "status")
    cmd = seen["cmd"]
    assert cmd[:3] == ["git", "-C", str(tmp_path)]
    assert cmd[3:7] == ["-c", "credential.helper=", "-c", f"credential.helper={HELPER}"]
    assert cmd[7:] == ["status"]
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_git_passes_the_keychain_token_to_the_helper_without_printing_it(tmp_path, monkeypatch):
    fake_security(tmp_path, monkeypatch, f"echo {FAKE_TOKEN}")
    filled = subprocess.run(
        ["git", "-c", "credential.helper=", "-c", f"credential.helper={HELPER}", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n", capture_output=True, text=True, timeout=10,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    assert filled.returncode == 0
    assert f"password={FAKE_TOKEN}" in filled.stdout
    assert "username=x-access-token" in filled.stdout


def test_dry_run_still_works_with_the_helper(env, tmp_path, monkeypatch, capsys):
    source, site, today = env
    fake_security(tmp_path, monkeypatch, "exit 44")
    assert run(source, site, today) == 0
    out = capsys.readouterr()
    assert "dry run" in out.out
    assert FAKE_TOKEN not in out.out + out.err
