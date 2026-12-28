#!/bin/bash
# Runs the browser tests of one project in seven parts, three at a time: test.sh PROJECT [playwright options].
# Logs go to test-results/.
project=$1; shift
mkdir -p test-results
parts="sending:1/2 sending:2/2 notes:1/2 notes:2/2 safety:1/2 safety:2/2 screens:1/1"
for part in $parts; do
  spec=${part%%:*}; shard=${part#*:}; name=$project-$spec-${shard%%/*}
  while [ "$(jobs -r | wc -l)" -ge 3 ]; do sleep 1; done
  WORKERS=1 timeout "${LIMIT:-110}" npx playwright test "tests/$spec.spec.ts" --project="$project" --reporter=list --shard="$shard" \
    --output="test-results/$name" "$@" > "test-results/$name.log" 2>&1 &
done
wait
status=0
for part in $parts; do
  spec=${part%%:*}; shard=${part#*:}; name=$project-$spec-${shard%%/*}
  echo "== $name: $(grep -cE '^\s+✓' "test-results/$name.log") passed"
  grep -E '^\s+✘|[0-9]+ (failed|did not run)' "test-results/$name.log" && status=1
  grep -qE '^\s+[0-9]+ passed' "test-results/$name.log" || status=1
done
exit $status
