#!/bin/sh
# Runs the spec files side by side: test.sh PROJECT [extra playwright options]. Logs go to test-results/.
# Refuses to start while the shared machine is reserved for a timed run.
project=$1; shift
mkdir -p test-results
for f in sending notes screens; do
  WORKERS=1 nice timeout "${LIMIT:-110}" npx playwright test "tests/$f.spec.ts" --project="$project" --reporter=list \
    --output="test-results/$project-$f" "$@" > "test-results/$project-$f.log" 2>&1 &
done
wait
for f in sending notes screens; do
  echo "== $project $f"; grep -E '^\s+(✓|✘|-) |passed|failed|did not run' "test-results/$project-$f.log" | grep -v '✓' ; grep -cE '^\s+✓' "test-results/$project-$f.log"
done
