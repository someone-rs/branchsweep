"""Tests for branchsweep — real git repos in temp directories."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from branchsweep.core import (
    BranchSweepError,
    candidates,
    delete_branches,
    format_age,
    parse_duration,
    scan_repo,
)


# ---------------------------------------------------------------- helpers

def _git(repo: Path, *args: str, env_extra: dict | None = None) -> str:
    env = dict(os.environ)
    env.update(env_extra or {})
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, env=env,
    )
    assert proc.returncode == 0, f"git {' '.join(args)} failed: {proc.stderr}"
    return proc.stdout


def _commit(repo: Path, filename: str, message: str, days_ago: int = 0) -> None:
    (repo / filename).write_text(f"{filename}\n")
    _git(repo, "add", filename)
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    stamp = when.strftime("%Y-%m-%dT%H:%M:%S")
    _git(
        repo, "commit", "-q", "-m", message,
        env_extra={"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp},
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """A repo with: main, one merged branch, one stale unmerged branch,
    one fresh unmerged branch, and one old merged branch."""
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Tester")
    _commit(tmp_path, "README.md", "initial commit", days_ago=400)

    _git(tmp_path, "checkout", "-q", "-b", "feature/merged")
    _commit(tmp_path, "merged.txt", "merged work", days_ago=120)
    _git(tmp_path, "checkout", "-q", "main")
    _git(tmp_path, "merge", "-q", "--no-ff", "feature/merged", "-m", "merge feature")

    _git(tmp_path, "checkout", "-q", "-b", "feature/stale")
    _commit(tmp_path, "stale.txt", "stale work", days_ago=200)
    _git(tmp_path, "checkout", "-q", "main")

    _git(tmp_path, "checkout", "-q", "-b", "feature/fresh")
    _commit(tmp_path, "fresh.txt", "fresh work", days_ago=1)
    _git(tmp_path, "checkout", "-q", "main")

    _git(tmp_path, "checkout", "-q", "-b", "bugfix/old-merged")
    _commit(tmp_path, "old.txt", "old merged work", days_ago=300)
    _git(tmp_path, "checkout", "-q", "main")
    _git(tmp_path, "merge", "-q", "--no-ff", "bugfix/old-merged", "-m", "merge old")

    return tmp_path


def _names(branches) -> set[str]:
    return {b.name for b in branches}


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = PROJECT_ROOT / "src"


def _run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "branchsweep", *args],
        capture_output=True, text=True, cwd=str(cwd) if cwd else None,
        env={**os.environ, "PYTHONPATH": str(SRC_DIR)},
    )


# ---------------------------------------------------------------- durations

@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("90", 90 * 86400),
        ("90d", 90 * 86400),
        ("12w", 12 * 7 * 86400),
        ("1y", 365 * 86400),
        ("2h", 7200),
        ("30m", 1800),
        ("45s", 45),
        ("1.5d", 1.5 * 86400),
    ],
)
def test_parse_duration(text, seconds):
    assert parse_duration(text) == pytest.approx(seconds)


@pytest.mark.parametrize("bad", ["", "abc", "0", "0d", "-5d", "10x", "d", "1.5.2d"])
def test_parse_duration_rejects(bad):
    with pytest.raises(ValueError):
        parse_duration(bad)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (30, "just now"),
        (120, "2m ago"),
        (7200, "2h ago"),
        (3 * 86400, "3d ago"),
        (400 * 86400, "1y 35d ago"),
        (365 * 86400, "1y ago"),
    ],
)
def test_format_age(seconds, expected):
    assert format_age(seconds) == expected


# ---------------------------------------------------------------- scanning

def test_scan_default_lists_merged_only(repo):
    branches, base = scan_repo(repo)
    assert base == "main"
    assert _names(candidates(branches)) == {"feature/merged", "bugfix/old-merged"}


def test_scan_with_stale_adds_old_unmerged(repo):
    branches, _ = scan_repo(repo, stale=parse_duration("90d"))
    found = candidates(branches)
    assert _names(found) == {
        "feature/merged", "bugfix/old-merged", "feature/stale",
    }
    stale_branch = next(b for b in found if b.name == "feature/stale")
    assert stale_branch.stale and not stale_branch.merged


def test_scan_stale_threshold_respected(repo):
    branches, _ = scan_repo(repo, stale=parse_duration("250d"))
    assert _names(candidates(branches)) == {"feature/merged", "bugfix/old-merged"}


def test_scan_never_suggests_current_or_base(repo):
    _git(repo, "checkout", "-q", "feature/fresh")
    branches, _ = scan_repo(repo, stale=parse_duration("1d"), include_unmerged=True)
    found = candidates(branches, include_unmerged=True)
    assert "feature/fresh" not in _names(found)  # current branch
    assert "main" not in _names(found)  # base branch


def test_scan_protects_default_and_custom_patterns(repo):
    branches, _ = scan_repo(repo, protect=("feature/*",))
    assert _names(candidates(branches)) == {"bugfix/old-merged"}
    merged = next(b for b in branches if b.name == "feature/merged")
    assert merged.protected


def test_scan_explicit_base(repo):
    branches, base = scan_repo(repo, base="feature/merged")
    assert base == "feature/merged"
    # feature/merged is now the base, so it is not a candidate
    assert "feature/merged" not in _names(candidates(branches))


def test_scan_unknown_base_raises(repo):
    with pytest.raises(BranchSweepError, match="does not exist"):
        scan_repo(repo, base="no-such-branch")


def test_scan_not_a_repo(tmp_path):
    with pytest.raises(BranchSweepError, match="not inside a git repository"):
        scan_repo(tmp_path)


def test_scan_include_unmerged_lists_everything(repo):
    branches, _ = scan_repo(repo, include_unmerged=True)
    found = candidates(branches, include_unmerged=True)
    assert _names(found) == {
        "feature/merged", "bugfix/old-merged", "feature/stale", "feature/fresh",
    }


# ---------------------------------------------------------------- deletion

def test_delete_branches_removes_local(repo):
    results = delete_branches(repo, ["feature/merged"])
    assert results[0].deleted_local and not results[0].error
    assert "feature/merged" not in _git(repo, "branch", "--format=%(refname:short)")


def test_delete_missing_branch_reports_error(repo):
    results = delete_branches(repo, ["no-such-branch"])
    assert not results[0].deleted_local
    assert results[0].error


def test_delete_remote_failure_keeps_local_success(repo):
    # No remote configured: local delete succeeds, remote delete fails
    # honestly and is reported on the result instead of hiding it.
    results = delete_branches(repo, ["feature/merged"], remote=True)
    assert results[0].deleted_local
    assert not results[0].deleted_remote
    assert "remote failed" in results[0].error


# ---------------------------------------------------------------- CLI

def test_cli_list_json(repo):
    proc = _run_cli("--repo", str(repo), "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert {row["branch"] for row in data} == {"feature/merged", "bugfix/old-merged"}
    row = next(r for r in data if r["branch"] == "feature/merged")
    assert row["merged"] is True and row["protected"] is False


def test_cli_list_table(repo):
    proc = _run_cli("--repo", str(repo))
    assert proc.returncode == 0, proc.stderr
    assert "feature/merged" in proc.stdout
    assert "bugfix/old-merged" in proc.stdout
    assert "feature/stale" not in proc.stdout  # not merged, no --stale
    assert "feature/fresh" not in proc.stdout


def test_cli_clean_repo_reports_clean(repo):
    _git(repo, "branch", "-D", "feature/merged", "bugfix/old-merged")
    proc = _run_cli("--repo", str(repo))
    assert proc.returncode == 0
    assert "clean" in proc.stdout


def test_cli_delete_dry_run_keeps_branches(repo):
    proc = _run_cli("--repo", str(repo), "--delete", "--dry-run", "--yes")
    assert proc.returncode == 0, proc.stderr
    assert "Dry run" in proc.stdout
    assert "feature/merged" in _git(repo, "branch", "--format=%(refname:short)")


def test_cli_delete_yes_removes_branches(repo):
    proc = _run_cli("--repo", str(repo), "--delete", "--yes")
    assert proc.returncode == 0, proc.stderr
    remaining = _git(repo, "branch", "--format=%(refname:short)")
    assert "feature/merged" not in remaining
    assert "bugfix/old-merged" not in remaining
    assert "feature/stale" in remaining  # unmerged, untouched
    assert "Deleted 2 of 2" in proc.stdout


def test_cli_delete_without_yes_noninteractive_refuses(repo):
    proc = subprocess.run(
        [sys.executable, "-m", "branchsweep", "--repo", str(repo), "--delete"],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
        env={**os.environ, "PYTHONPATH": str(SRC_DIR)},
    )
    assert proc.returncode == 1
    assert "--yes" in proc.stderr
    assert "feature/merged" in _git(repo, "branch", "--format=%(refname:short)")


def test_cli_delete_refuses_unmerged_without_force(repo):
    proc = _run_cli(
        "--repo", str(repo), "--stale", "90d", "--delete", "--yes",
    )
    assert proc.returncode == 1
    assert "unmerged" in proc.stderr
    # nothing deleted
    assert "feature/merged" in _git(repo, "branch", "--format=%(refname:short)")


def test_cli_delete_with_force_removes_stale_unmerged(repo):
    proc = _run_cli(
        "--repo", str(repo), "--stale", "90d", "--delete", "--yes", "--force",
    )
    assert proc.returncode == 0, proc.stderr
    remaining = _git(repo, "branch", "--format=%(refname:short)")
    assert "feature/stale" not in remaining
    assert "feature/fresh" in remaining


def test_cli_delete_json_output(repo):
    proc = _run_cli("--repo", str(repo), "--delete", "--yes", "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert {row["branch"] for row in data} == {"feature/merged", "bugfix/old-merged"}
    assert all(row["deleted_local"] for row in data)


def test_cli_not_a_repo(tmp_path):
    proc = _run_cli("--repo", str(tmp_path))
    assert proc.returncode == 1
    assert "not inside a git repository" in proc.stderr


def test_cli_bad_duration(repo):
    proc = _run_cli("--repo", str(repo), "--stale", "soon")
    assert proc.returncode == 2
    assert "invalid duration" in proc.stderr
