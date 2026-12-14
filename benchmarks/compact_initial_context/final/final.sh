#!/usr/bin/env bash
# Old (JSON, 800) against the final change, same code, paired in the same time window.
S="$(cd "$(dirname "$0")" && pwd)"
run() {  # run <label> <old|new> <distractors>
  label="$1"; arm="$2"; extra="$3"
  if [ "$arm" = old ]; then fmt="--snapshot-presentation-variant json --snapshot-token-budget 800"
  else fmt="--snapshot-presentation-variant plain --snapshot-token-budget 1500"; fi
  bash "$S/bench.sh" --architectures B --stale-questions --distractors "$extra" $fmt > "$S/final-$label-$arm.log" 2>&1
  echo "$label $arm exit $?"
}
pair() { run "$1" old "$2" & run "$1" new "$2" & }
pair small1 0;  pair medium1 35; wait
pair small2 0;  pair large1 120; wait
pair small3 0;  pair medium2 35; wait
pair large2 120; wait
