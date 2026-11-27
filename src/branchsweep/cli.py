"""Command-line interface for branchsweep.

Usage:
    branchsweep [--repo PATH] [--base main] [--stale 90d] [--json]
    branchsweep --delete [--yes] [--force] [--remote] [--dry-run]

Exit codes: 0 ok, 1 runtime error / refused to delete, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import (
    BranchInfo,
    BranchSweepError,
    candidates,
    delete_branches,
    format_age,
    parse_duration,
    scan_repo,
)

__all__ = ["build_parser", "main"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="branchsweep",
        description=(
            "Find stale and merged git branches — and delete them safely. "
            "By default it only lists branches already merged into the base "
            "branch; pass --stale to also catch branches untouched for a while."
        ),
    )
    parser.add_argument(
        "--repo", default=".", metavar="PATH",
        help="repository to scan (default: current directory)",
    )
    parser.add_argument(
        "--base", default=None, metavar="BRANCH",
        help="base branch to check merges against "
        "(default: main, else master, else current branch)",
    )
    parser.add_argument(
        "--stale", default=None, metavar="DURATION",
        help="also list branches whose tip commit is older than this "
        "(e.g. 90, 90d, 12w, 1y; bare number means days)",
    )
    parser.add_argument(
        "--include-unmerged", action="store_true",
        help="list every non-protected branch, merged or not "
        "(deleting those still needs --force)",
    )
    parser.add_argument(
        "--protect", action="append", default=[], metavar="GLOB",
        help="extra branch pattern to never delete (glob, repeatable); "
        "main/master/develop/dev/trunk are always protected",
    )
    parser.add_argument(
        "--delete", action="store_true",
        help="delete the listed branches instead of only listing them",
    )
    parser.add_argument(
        "--yes", "-y", action="store_true",
        help="delete without asking (required when stdin is not a terminal)",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="also delete branches that are not merged into the base",
    )
    parser.add_argument(
        "--remote", action="store_true",
        help="also delete the same-named branch on the remote "
        "(git push origin --delete); use with --delete",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="show what would be deleted, without deleting anything",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="print the branch list as JSON instead of a table",
    )
    parser.add_argument(
        "--quiet", "-q", action="store_true",
        help="only print errors (and JSON, when --json is given)",
    )
    return parser


def _print_table(branches: list[BranchInfo]) -> None:
    """A small aligned table: branch, age, merged?, tip subject."""
    rows = [
        (
            b.name + (" *" if b.is_current else ""),
            format_age(b.age_seconds),
            "yes" if b.merged else "no",
            b.subject,
        )
        for b in branches
    ]
    headers = ("Branch", "Last commit", "Merged", "Tip")
    widths = [
        max(len(headers[i]), max((len(r[i]) for r in rows), default=0))
        for i in range(4)
    ]
    print(
        "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)),
        file=sys.stdout,
    )
    print(
        "  ".join("-" * widths[i] for i in range(4)),
        file=sys.stdout,
    )
    for row in rows:
        print("  ".join(c.ljust(widths[i]) for i, c in enumerate(row)))


def _confirm(prompt: str) -> bool:
    try:
        answer = input(f"{prompt} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ("y", "yes")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        stale_seconds = parse_duration(args.stale) if args.stale else None
    except ValueError as exc:
        print(f"branchsweep: {exc}", file=sys.stderr)
        return 2

    try:
        branches, base = scan_repo(
            args.repo,
            base=args.base,
            stale=stale_seconds,
            include_unmerged=args.include_unmerged,
            protect=tuple(args.protect),
        )
    except BranchSweepError as exc:
        print(f"branchsweep: {exc}", file=sys.stderr)
        return 1

    found = candidates(branches, include_unmerged=args.include_unmerged)
    # Oldest first: the branches you most want gone are at the top.
    found.sort(key=lambda b: b.last_commit)

    if args.json and not args.delete:
        print(json.dumps([b.to_dict() for b in found], indent=2))
        return 0

    if not args.delete:
        if not found:
            if not args.quiet:
                print("No branches to sweep — the repo is clean.")
            return 0
        if not args.json and not args.quiet:
            print(f"{len(found)} branch(es) to sweep (base: {base}):")
            _print_table(found)
            print("\nRun with --delete to remove them (add --yes to skip the prompt).")
        return 0

    # ---- delete path ----
    if not found:
        if not args.quiet and not args.json:
            print("No branches to delete.")
        return 0

    unmerged = [b for b in found if not b.merged]
    if unmerged and not args.force and not args.dry_run:
        print(
            "branchsweep: refusing to delete unmerged branches:\n"
            + "\n".join(f"  {b.name} (last commit {format_age(b.age_seconds)})" for b in unmerged)
            + "\nRe-run with --force if you really want to discard that work.",
            file=sys.stderr,
        )
        return 1

    if not args.json and not args.quiet:
        print(f"{len(found)} branch(es) to delete (base: {base}):")
        _print_table(found)

    if args.dry_run:
        if not args.quiet and not args.json:
            if unmerged and not args.force:
                print(
                    "\nNote: unmerged branches above would need --force to delete."
                )
            print("Dry run — nothing was deleted.")
        return 0

    if not args.yes:
        if not sys.stdin.isatty():
            print(
                "branchsweep: refusing to delete without confirmation; "
                "re-run with --yes (or run interactively).",
                file=sys.stderr,
            )
            return 1
        if not _confirm(f"Delete {len(found)} branch(es)?"):
            print("Aborted — nothing was deleted.")
            return 0

    results = delete_branches(
        args.repo, [b.name for b in found], remote=args.remote
    )
    deleted = [r for r in results if r.deleted_local]
    failed = [r for r in results if not r.deleted_local]

    if args.json:
        print(json.dumps(
            [
                {
                    "branch": r.branch,
                    "deleted_local": r.deleted_local,
                    "deleted_remote": r.deleted_remote,
                    "error": r.error,
                }
                for r in results
            ],
            indent=2,
        ))
    elif not args.quiet:
        for r in deleted:
            extra = " (+ remote)" if r.deleted_remote else ""
            note = f" — {r.error}" if r.error else ""
            print(f"Deleted {r.branch}{extra}{note}")
        for r in failed:
            print(f"Failed to delete {r.branch}: {r.error}", file=sys.stderr)
        print(
            f"Deleted {len(deleted)} of {len(results)} branch(es)."
            + (f" {len(failed)} failed." if failed else "")
        )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
