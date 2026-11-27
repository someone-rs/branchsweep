#!/usr/bin/env bash
# Demo: build a messy repo with stale/merged branches, then sweep it.
# Usage: ./demo.sh   (run from the branchsweep project root)
set -euo pipefail

DEMO_DIR="$(mktemp -d)"
BS="${BRANCHSWEEP:-branchsweep}"
echo "Demo repo: $DEMO_DIR"
cd "$DEMO_DIR"

git init -q -b main
git config user.email demo@example.com
git config user.name "Demo"

commit_ago() {  # commit_ago <file> <msg> <days-ago>
  echo "$1" > "$1"
  git add "$1"
  local stamp
  stamp="$(date -d "$3 days ago" +%Y-%m-%dT%H:%M:%S)"
  GIT_AUTHOR_DATE="$stamp" GIT_COMMITTER_DATE="$stamp" \
    git commit -q -m "$2"
}

commit_ago README.md "initial commit" 400

git checkout -q -b feature/login
commit_ago login.py "add login page" 180
git checkout -q main
git merge -q --no-ff feature/login -m "merge login"

git checkout -q -b feature/dark-mode
commit_ago dark.py "dark mode WIP" 220
git checkout -q main

git checkout -q -b hotfix/typo
commit_ago typo.txt "fix typo" 5
git checkout -q main
git merge -q --no-ff hotfix/typo -m "merge typo fix"

git checkout -q -b feature/old-experiment
commit_ago exp.py "abandoned experiment" 320
git checkout -q main

echo
echo "=== branchsweep (merged only) ==="
"$BS" --repo "$DEMO_DIR"
echo
echo "=== branchsweep --stale 90d ==="
"$BS" --repo "$DEMO_DIR" --stale 90d
echo
echo "=== branchsweep --stale 90d --delete --dry-run ==="
"$BS" --repo "$DEMO_DIR" --stale 90d --delete --dry-run
echo
echo "Demo repo kept at: $DEMO_DIR"
