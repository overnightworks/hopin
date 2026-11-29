#!/usr/bin/env bash
# The task `live:journeys` of mise.toml runs this: hopin's live journeys against a deployed origin, as the person whose
# sign-in cookies the storage state holds. Platform's live-check command calls it (platform docs/app.md, "Live journeys"),
# with no output kept, and reads the exit code alone: 0 every journey passed, 1 any other result.
#
# The storage state is a live session credential. It is read in place, never copied; every trace, screenshot and log the
# run makes stays in the git-ignored REPORT_DIRECTORY, and the output is one line of codes and counts.
set -euo pipefail

REPORT_DIRECTORY=test-results/live-journeys

red() {
  echo "live:journeys red reason=$1"
  exit 1
}

# suite_count <attribute>: the JUnit report's count of that attribute, 0 when the report holds none.
suite_count() {
  local count
  count=$(sed -n 's/.*<testsuite [^>]*\b'"$1"'="\([0-9]*\)".*/\1/p' "$REPORT_DIRECTORY/junit.xml" | head -n 1)
  echo "${count:-0}"
}

origin=""
storage_state=""
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || red usage
  case "$1" in
    --origin) origin=$2 ;;
    --storage-state) storage_state=$2 ;;
    *) red usage ;;
  esac
  shift 2
done

[[ $origin =~ ^https?://[^/[:space:]]+$ ]] || red origin
# Absolute before the cd below, so the path checked is the path pytest opens.
storage_state=$(realpath -e -- "$storage_state" 2>/dev/null) || red storage-state
[ -f "$storage_state" ] && [ -r "$storage_state" ] && [ -s "$storage_state" ] || red storage-state

cd "$(dirname "${BASH_SOURCE[0]}")/.."
rm -rf "$REPORT_DIRECTORY"
mkdir -p "$REPORT_DIRECTORY"

# The environment CI installs: the repository's lockfile, wheels only, hopin itself left out, since pyproject's
# pythonpath puts the source on the import path, which the conftests' imports of hopin need.
uv sync --locked --no-install-project --no-build >"$REPORT_DIRECTORY/setup.log" 2>&1 || red setup
uv_run=(uv run --no-sync)
"${uv_run[@]}" playwright install chromium >>"$REPORT_DIRECTORY/setup.log" 2>&1 || red setup

pytest_status=0
"${uv_run[@]}" pytest tests/e2e/live -m live -p no:randomly -p no:cacheprovider --no-cov -q --tb=short \
  --junitxml="$REPORT_DIRECTORY/junit.xml" --output="$REPORT_DIRECTORY/artifacts" \
  --origin "$origin" --storage-state "$storage_state" >"$REPORT_DIRECTORY/pytest.log" 2>&1 || pytest_status=$?

[ -f "$REPORT_DIRECTORY/junit.xml" ] || red "no-report pytest=$pytest_status"
tests=$(suite_count tests)
failures=$(( $(suite_count failures) + $(suite_count errors) ))
skipped=$(suite_count skipped)
counts="pytest=$pytest_status tests=$tests failures=$failures skipped=$skipped"

# pytest ends 5 when nothing is collected, which is no pass; a skipped journey proved nothing either.
if [ "$pytest_status" = 0 ] && [ "$tests" -gt 0 ] && [ "$skipped" = 0 ]; then
  echo "live:journeys passed $counts"
else
  red "journeys $counts"
fi
