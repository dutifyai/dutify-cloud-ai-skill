#!/usr/bin/env bash
# CI for the Dutify skill repos. This same file is in dutify-cloud-ai-skill and
# dutify-hub-ai-skill. Python standard library only; no secrets; no network
# except a read-only clone of the other (public) skill repo.
#
#   bash scripts/ci.sh                                         # clones the other skill from GitHub
#   SIBLING_SKILL=../dutify-hub-ai-skill bash scripts/ci.sh    # or uses a local checkout
#
# Fails on: a skill check problem, a unit test failure, a SIBLING_SKILL that is
# not a skill directory, or a Hub reference check that cannot run.
# Warns only (a change lands in one repo before the other, or GitHub is down):
#   - shared files that differ from the other repo's default branch;
#   - in the cloud repo, Hub references that differ from the Hub skill;
#   - the other repo could not be cloned after 3 tries (comparisons skipped).
# Tests: tests/test_ci.py runs this script on a throwaway skill tree.
set -euo pipefail
cd "$(dirname "$0")/.."

warn() { echo "::warning::$1"; }
SHARED_FILES="scripts/ci.sh scripts/check_skill.py tests/test_check_skill.py tests/test_ci.py"

python3 --version

echo "== skill check"
python3 -B scripts/check_skill.py

echo "== unit tests"
python3 -B -m unittest discover -s tests

if [ -f scripts/sync_hub_references.py ]; then
  sibling=dutify-hub-ai-skill branch=master
else
  sibling=dutify-cloud-ai-skill branch=main
fi

if [ -n "${SIBLING_SKILL:-}" ]; then
  if [ ! -f "$SIBLING_SKILL/SKILL.md" ]; then
    echo "FAIL SIBLING_SKILL=$SIBLING_SKILL is not a skill directory (no SKILL.md)"
    exit 1
  fi
else
  clone_dir="$(mktemp -d)"
  trap 'rm -rf "$clone_dir"' EXIT
  SIBLING_SKILL="$clone_dir/$sibling"
  for try in 1 2 3; do
    if git clone --quiet --depth 1 --branch "$branch" "https://github.com/dutifyai/$sibling.git" "$SIBLING_SKILL"; then
      break
    fi
    rm -rf "$SIBLING_SKILL"
    [ "$try" = 3 ] || sleep "$((try * ${CI_CLONE_BACKOFF:-5}))"
  done
  if [ ! -f "$SIBLING_SKILL/SKILL.md" ]; then
    warn "could not clone $sibling after 3 tries; shared-file and Hub reference comparisons skipped"
    echo "skill CI: OK (comparisons skipped)"
    exit 0
  fi
fi

echo "== shared files vs $sibling"
for file in $SHARED_FILES; do
  if cmp -s "$file" "$SIBLING_SKILL/$file"; then
    echo "same: $file"
  else
    warn "$file differs from $sibling $branch; land the same change there"
  fi
done

if [ -f scripts/sync_hub_references.py ]; then
  echo "== Hub references"
  # Drift is exit 1 with a "Hub reference drift:" line. A crash is also exit 1,
  # so the line, not the exit code alone, tells them apart.
  status=0
  output="$(python3 -B scripts/sync_hub_references.py --hub-skill "$SIBLING_SKILL" 2>&1)" || status=$?
  echo "$output"
  if [ "$status" = 1 ] && [[ "$output" == "Hub reference drift:"* ]]; then
    warn "Hub references differ from $sibling $branch; see scripts/sync_hub_references.py"
  elif [ "$status" != 0 ]; then
    echo "FAIL Hub reference check could not run (exit $status)"
    exit 1
  fi
fi

echo "skill CI: OK"
