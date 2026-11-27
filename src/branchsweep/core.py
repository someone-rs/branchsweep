"""Core logic for branchsweep: scan a git repo for sweepable branches.

Everything here is pure Python + ``git`` subprocess calls; there are no
third-party dependencies. The CLI in :mod:`branchsweep.cli` is a thin
wrapper around :func:`scan_repo` and :func:`delete_branches`.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

__all__ = [
    "BranchInfo",
    "BranchSweepError",
    "DEFAULT_PROTECTED",
    "delete_branches",
    "format_age",
    "parse_duration",
    "scan_repo",
]

#: Branches that are never candidates, even if merged or ancient.
DEFAULT_PROTECTED = ("main", "master", "develop", "dev", "trunk")

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhdwy]?)\s*$", re.IGNORECASE)
_DURATION_UNITS = {
    "": 86400,  # bare number means days — the unit that matters for branches
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 7 * 86400,
    "y": 365 * 86400,
}


class BranchSweepError(Exception):
    """A user-facing error: bad repo, bad option, or a failed git call."""


@dataclass
class BranchInfo:
    """One local branch and everything branchsweep knows about it."""

    name: str
    sha: str
    last_commit: datetime
    author: str
    subject: str
    merged: bool = False
    is_current: bool = False
    is_base: bool = False
    protected: bool = False
    upstream: str = ""
    stale: bool = False

    @property
    def age_seconds(self) -> float:
        return (datetime.now(timezone.utc) - self.last_commit).total_seconds()

    @property
    def age_days(self) -> float:
        return self.age_seconds / 86400

    @property
    def is_candidate(self) -> bool:
        """True when this branch is safe to sweep (merged or stale)."""
        if self.protected or self.is_current or self.is_base:
            return False
        return self.merged or self.stale

    def to_dict(self) -> dict:
        return {
            "branch": self.name,
            "sha": self.sha,
            "last_commit": self.last_commit.isoformat(),
            "age_days": round(self.age_days, 2),
            "author": self.author,
            "subject": self.subject,
            "merged": self.merged,
            "stale": self.stale,
            "current": self.is_current,
            "protected": self.protected,
            "upstream": self.upstream,
        }


def parse_duration(text: str) -> float:
    """Parse a human duration into seconds.

    ``90`` means 90 days; suffixes ``s``/``m``/``h``/``d``/``w``/``y``
    select seconds/minutes/hours/days/weeks/years. Raises ValueError on
    anything else.
    """
    match = _DURATION_RE.match(text)
    if not match:
        raise ValueError(
            f"invalid duration {text!r}: expected e.g. '90', '90d', '12w', '1y'"
        )
    amount, unit = match.groups()
    seconds = float(amount) * _DURATION_UNITS[unit.lower()]
    if seconds <= 0:
        raise ValueError(f"invalid duration {text!r}: must be greater than zero")
    return seconds


def format_age(seconds: float) -> str:
    """Format an age in seconds as a short human string (``142d ago``)."""
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    days = int(seconds // 86400)
    if days < 365:
        return f"{days}d ago"
    years, rest = divmod(days, 365)
    return f"{years}y {rest}d ago" if rest else f"{years}y ago"


def _run_git(repo: Path, *args: str, env: dict | None = None) -> str:
    """Run git in *repo*, returning stdout. Raises BranchSweepError."""
    cmd = ["git", "-C", str(repo), *args]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, env=env, timeout=120
        )
    except FileNotFoundError as exc:  # git binary missing
        raise BranchSweepError("git is not installed or not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise BranchSweepError(f"git timed out: {' '.join(cmd)}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise BranchSweepError(
            f"git {' '.join(args)} failed: {detail or 'unknown error'}"
        )
    return proc.stdout


def _find_root(path: Path) -> Path:
    """Return the repo root for *path*, or raise if it is not a git repo."""
    try:
        out = _run_git(path, "rev-parse", "--show-toplevel")
    except BranchSweepError as exc:
        raise BranchSweepError(
            f"{path} is not inside a git repository ({exc})"
        ) from exc
    return Path(out.strip())


def _detect_base(repo: Path) -> str:
    """Pick the base branch: ``main``, then ``master``, then HEAD."""
    branches = _run_git(repo, "branch", "--format=%(refname:short)").splitlines()
    for candidate in ("main", "master"):
        if candidate in branches:
            return candidate
    current = _current_branch(repo)
    if current:
        return current
    raise BranchSweepError(
        "could not detect a base branch (no main/master and no HEAD); "
        "pass --base explicitly"
    )


def _current_branch(repo: Path) -> str:
    """Short name of the checked-out branch, or '' on a detached HEAD."""
    try:
        return _run_git(repo, "symbolic-ref", "--quiet", "--short", "HEAD").strip()
    except BranchSweepError:
        return ""


def _is_protected(name: str, patterns: tuple[str, ...]) -> bool:
    return any(
        fnmatch.fnmatchcase(name, pattern) for pattern in patterns
    )


def _list_local_branches(repo: Path) -> list[dict]:
    """Raw per-branch rows from ``git for-each-ref`` (unit-separated)."""
    fmt = "%(refname:short)%1f%(objectname)%1f%(committerdate:unix)%1f%(authorname)%1f%(subject)%1f%(upstream:short)"
    out = _run_git(repo, "for-each-ref", f"--format={fmt}", "refs/heads/")
    rows = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("\x1f")
        if len(parts) != 6:
            continue
        name, sha, ts, author, subject, upstream = parts
        rows.append(
            {
                "name": name,
                "sha": sha,
                "last_commit": datetime.fromtimestamp(int(ts), tz=timezone.utc),
                "author": author,
                "subject": subject,
                "upstream": upstream,
            }
        )
    return rows


def _merged_branches(repo: Path, base: str) -> set[str]:
    out = _run_git(repo, "branch", "--merged", base, "--format=%(refname:short)")
    return {line.strip() for line in out.splitlines() if line.strip()}


def scan_repo(
    path: str | Path = ".",
    *,
    base: str | None = None,
    stale: float | None = None,
    include_unmerged: bool = False,
    protect: tuple[str, ...] = (),
) -> tuple[list[BranchInfo], str]:
    """Scan *path* for branches worth sweeping.

    Returns ``(branches, base)`` where ``branches`` holds every local
    branch (each with ``merged``/``stale``/``protected`` flags set) and
    ``base`` is the resolved base branch name.

    A branch is a *candidate* (``BranchInfo.is_candidate``) when it is
    merged into *base* or — when ``stale`` is given — its tip commit is
    older than ``stale`` seconds, and it is not protected, current, or
    the base itself. ``include_unmerged`` lists every non-protected
    branch as well (deletion still needs ``--force``); it exists for
    people auditing a repo, not for routine sweeps.
    """
    repo = _find_root(Path(path))
    resolved_base = base or _detect_base(repo)
    # ``git branch --merged`` needs the base to resolve; verify explicitly.
    try:
        _run_git(repo, "rev-parse", "--verify", "--quiet", f"{resolved_base}^{{commit}}")
    except BranchSweepError as exc:
        raise BranchSweepError(f"base branch {resolved_base!r} does not exist") from exc

    merged = _merged_branches(repo, resolved_base)
    current = _current_branch(repo)
    patterns = tuple(DEFAULT_PROTECTED) + tuple(protect)
    now = datetime.now(timezone.utc)

    branches: list[BranchInfo] = []
    for row in _list_local_branches(repo):
        name = row["name"]
        info = BranchInfo(
            name=name,
            sha=row["sha"],
            last_commit=row["last_commit"],
            author=row["author"],
            subject=row["subject"],
            merged=name in merged,
            is_current=name == current,
            is_base=name == resolved_base,
            protected=_is_protected(name, patterns),
            upstream=row["upstream"],
        )
        info.stale = bool(
            stale is not None
            and (now - info.last_commit).total_seconds() > stale
        )
        branches.append(info)

    if include_unmerged:
        # Every non-protected, non-current branch is shown; the caller
        # decides what to do with unmerged ones.
        return branches, resolved_base
    return branches, resolved_base


def candidates(
    branches: list[BranchInfo], *, include_unmerged: bool = False
) -> list[BranchInfo]:
    """Filter a scanned list down to the branches to sweep."""
    if include_unmerged:
        return [
            b
            for b in branches
            if not b.protected and not b.is_current and not b.is_base
        ]
    return [b for b in branches if b.is_candidate]


@dataclass
class DeleteResult:
    branch: str
    deleted_local: bool = False
    deleted_remote: bool = False
    error: str = ""


def delete_branches(
    path: str | Path = ".",
    names: list[str] | None = None,
    *,
    remote: bool = False,
    remote_name: str = "origin",
) -> list[DeleteResult]:
    """Delete local branches by name; with ``remote=True`` also delete
    the same-named branch on *remote_name* (``git push --delete``).

    Local deletion uses ``-D`` (unmerged work is discarded), so callers
    must have confirmed first. A branch with no remote counterpart is
    still reported as a local success when ``remote=True``.
    """
    repo = _find_root(Path(path))
    results: list[DeleteResult] = []
    for name in names or []:
        result = DeleteResult(branch=name)
        try:
            _run_git(repo, "branch", "-D", name)
            result.deleted_local = True
        except BranchSweepError as exc:
            result.error = str(exc)
            results.append(result)
            continue
        if remote:
            try:
                _run_git(repo, "push", remote_name, "--delete", name)
                result.deleted_remote = True
            except BranchSweepError as exc:
                # Remote deletion failing must not hide the local success.
                result.error = f"local deleted; remote failed: {exc}"
        results.append(result)
    return results


def remote_branch_exists(
    path: str | Path, branch: str, remote_name: str = "origin"
) -> bool:
    """True when ``remote_name/branch`` exists in the local remote refs."""
    repo = _find_root(Path(path))
    try:
        out = _run_git(
            repo, "for-each-ref", "--format=%(refname:short)",
            f"refs/remotes/{remote_name}/{branch}",
        )
    except BranchSweepError:
        return False
    return bool(out.strip())
