# branchsweep

[![PyPI version](https://img.shields.io/pypi/v/branchsweep.svg)](https://pypi.org/project/branchsweep/)
[![Python versions](https://img.shields.io/pypi/pyversions/branchsweep.svg)](https://pypi.org/project/branchsweep/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

**Find stale and merged git branches — and delete them safely.**

Every repo accumulates branches: the feature that shipped months ago, the
experiment nobody remembers, the hotfix from last spring. `git branch`
shows them all; nothing tells you which ones are safe to remove.
`branchsweep` does: it lists branches already merged into your base branch,
or untouched for a while, and deletes them only after you confirm — never
touching `main`, `master`, your current branch, or anything you protect.

```bash
pip install branchsweep
```

## Quickstart

```console
$ branchsweep
2 branch(es) to sweep (base: main):
Branch         Last commit  Merged  Tip
-------------  -----------  ------  --------------
feature/login  180d ago     yes     add login page
hotfix/typo    5d ago       yes     fix typo

Run with --delete to remove them (add --yes to skip the prompt).
```

Add `--stale` to also catch branches that were never merged but haven't
been touched in a while:

```console
$ branchsweep --stale 90d
4 branch(es) to sweep (base: main):
Branch                  Last commit  Merged  Tip
----------------------  -----------  ------  --------------------
feature/old-experiment  320d ago     no      abandoned experiment
feature/dark-mode       220d ago     no      dark mode WIP
feature/login           180d ago     yes     add login page
hotfix/typo             5d ago       yes     fix typo
```

Delete them — dry-run first, then for real:

```console
$ branchsweep --stale 90d --delete --dry-run
4 branch(es) to delete (base: main):
...

Note: unmerged branches above would need --force to delete.
Dry run — nothing was deleted.

$ branchsweep --delete --yes
Deleted feature/login
Deleted hotfix/typo
Deleted 2 of 2 branch(es).
```

## Safety rules

`branchsweep` is deliberately conservative — deleting a branch discards
work, so the defaults refuse to do anything surprising:

- **Never deletes** `main`, `master`, `develop`, `dev`, or `trunk`,
  the base branch, or the currently checked-out branch.
- **Never deletes unmerged branches** unless you pass `--force`.
- **Asks before deleting** unless you pass `--yes` (and refuses to delete
  at all without confirmation when stdin is not a terminal).
- `--dry-run` shows exactly what would be deleted, without deleting anything.
- `--protect 'release/*'` adds extra glob patterns that are never deleted.

## Usage

```
branchsweep [--repo PATH] [--base BRANCH] [--stale DURATION]
            [--include-unmerged] [--protect GLOB]
            [--delete] [--yes] [--force] [--remote] [--dry-run]
            [--json] [--quiet]
```

| Option | What it does |
| ------ | ------------ |
| `--repo PATH` | Repository to scan (default: current directory) |
| `--base BRANCH` | Base branch to check merges against (default: `main`, else `master`, else current branch) |
| `--stale DURATION` | Also list branches whose tip commit is older than this (`90`, `90d`, `12w`, `1y`; bare number means days) |
| `--include-unmerged` | List every non-protected branch, merged or not |
| `--protect GLOB` | Extra branch pattern to never delete (repeatable) |
| `--delete` | Delete the listed branches instead of only listing them |
| `--yes`, `-y` | Delete without asking |
| `--force` | Also delete branches not merged into the base |
| `--remote` | Also delete the same-named branch on the remote (`git push origin --delete`) |
| `--dry-run` | Show what would be deleted, without deleting anything |
| `--json` | Print the branch list (or delete results) as JSON |
| `--quiet`, `-q` | Only print errors |

Exit codes: `0` ok, `1` runtime error or refused to delete, `2` usage error.

## Scripting

`--json` output is stable and machine-readable:

```console
$ branchsweep --stale 90d --json
[
  {
    "branch": "feature/dark-mode",
    "sha": "9f2c41a…",
    "last_commit": "2026-04-21T10:12:00+00:00",
    "age_days": 220.03,
    "author": "Ada Lovelace",
    "subject": "dark mode WIP",
    "merged": false,
    "stale": true,
    "current": false,
    "protected": false,
    "upstream": "origin/feature/dark-mode"
  }
]
```

Combine it with `--delete --yes --json` in CI to get a JSON report of
what was removed.

## Library use

```python
from branchsweep import scan_repo, candidates, delete_branches

branches, base = scan_repo(".", stale=90 * 86400)
for branch in candidates(branches):
    print(branch.name, branch.age_days, branch.merged)

results = delete_branches(".", ["feature/login"])
print(results[0].deleted_local)  # True
```

## Requirements

- Python 3.9+
- `git` on your `PATH`
- Zero third-party dependencies — the standard library only.

## License

MIT — see [LICENSE](LICENSE).
