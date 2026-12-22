#!/usr/bin/env bash
# The whole suite, in 4 processes side by side (about 20 s instead of 45): bash tests/run.sh
cd "$(dirname "$0")/.." || exit 1
PY=.venv/Scripts/python.exe; N=4; OUT=$(mktemp -d)
mapfile -t C < <("$PY" -c "
import unittest, tests.test_core as t
print('\n'.join(sorted({type(c).__name__ for s in unittest.defaultTestLoader.loadTestsFromModule(t) for c in s})))" | tr -d '\r')
pids=()
for i in $(seq 0 $((N-1))); do
  L=(); for j in "${!C[@]}"; do [ $((j % N)) = "$i" ] && L+=("tests.test_core.${C[$j]}"); done
  "$PY" -m unittest "${L[@]}" > "$OUT/$i" 2>&1 & pids+=($!)
done
bad=0; for p in "${pids[@]}"; do wait "$p" || bad=1; done
[ $bad = 1 ] && cat "$OUT"/*
grep -h "^Ran" "$OUT"/* | awk '{n+=$2} END {print n " tests"}'
rm -r "$OUT"; [ $bad = 0 ] && echo OK || { echo FAILED; exit 1; }
