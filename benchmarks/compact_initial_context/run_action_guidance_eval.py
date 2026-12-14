"""Randomized live comparison of memd_memory recall/history action guidance."""
from __future__ import annotations

import argparse
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).with_name("run_completion_benchmark.py")
DEFAULT_QUESTIONS = ("E-02", "E-05")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=4)
    parser.add_argument("--seed", type=int, default=314159)
    parser.add_argument("--question-ids", nargs="+", default=DEFAULT_QUESTIONS)
    parser.add_argument("--question-timeout-seconds", type=int, default=300)
    parser.add_argument("--max-iterations", type=int, default=8)
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("repetitions must be positive")

    rng = random.Random(args.seed)
    run_index = 0
    total = args.repetitions * 2
    for repetition in range(1, args.repetitions + 1):
        order = ["control", "clarified"]
        rng.shuffle(order)
        for action_guidance in order:
            run_index += 1
            print(f"\n[{run_index}/{total}] repetition={repetition} action={action_guidance}", flush=True)
            command = [
                sys.executable, str(RUNNER), "--question-ids", *args.question_ids,
                "--architectures", "B",
                "--retrieval-guidance-variant", "control",
                "--snapshot-guidance-variant", "clarified",
                "--memory-action-guidance-variant", action_guidance,
                "--capture-synthetic-model-request",
                "--question-timeout-seconds", str(args.question_timeout_seconds),
                "--max-iterations", str(args.max_iterations),
            ]
            result = subprocess.run(command, cwd=ROOT, check=False)
            if result.returncode:
                print(f"Benchmark arm failed with exit code {result.returncode}", flush=True)
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
