#!/usr/bin/env bash
# CI for the Dutify skill repos. This same file is in dutify-cloud-ai-skill and
# dutify-hub-ai-skill. Python standard library only; no secrets; no network
# except a read-only clone of the other (public) skill repo.
#
#   bash scripts/ci.sh                                         # clones the other skill from GitHub
#   SIBLING_SKILL=../dutify-hub-ai-skill bash scripts/ci.sh    # or uses a local checkout
#
# Fails on: a skill check problem or a unit test failure.
# Warns only (a change lands in one repo before the other):
#   - shared files that differ from the other repo's default branch;
#   - in the cloud repo, Hub references that differ from the Hub skill.
set -euo pipefail
cd "$(dirname "$0")/.."

warn() { echo "::warning::$1"; }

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
if [ -z "${SIBLING_SKILL:-}" ]; then
  SIBLING_SKILL="$(mktemp -d)/$sibling"
  git clone --quiet --depth 1 --branch "$branch" "https://github.com/dutifyai/$sibling.git" "$SIBLING_SKILL"
fi

echo "== shared files vs $sibling"
for file in scripts/ci.sh scripts/check_skill.py tests/test_check_skill.py; do
  if cmp -s "$file" "$SIBLING_SKILL/$file"; then
    echo "same: $file"
  else
    warn "$file differs from $sibling $branch; land the same change there"
  fi
done

if [ -f scripts/sync_hub_references.py ]; then
  echo "== Hub references"
  python3 -B scripts/sync_hub_references.py --hub-skill "$SIBLING_SKILL" ||
    warn "Hub references differ from $sibling $branch; see scripts/sync_hub_references.py"
fi

echo "skill CI: OK"
