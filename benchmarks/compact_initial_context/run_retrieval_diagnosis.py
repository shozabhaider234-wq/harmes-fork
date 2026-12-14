"""Randomized live diagnosis of why the Atlas port question skips retrieval."""
from __future__ import annotations

import argparse
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).with_name("run_completion_benchmark.py")
CONDITIONS = ("baseline", "snapshot_fact", "snapshot_partial", "recall_only", "short_prompt")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--seed", type=int, default=161803)
    parser.add_argument("--question-timeout-seconds", type=int, default=300)
    parser.add_argument("--provider-smoke-timeout-seconds", type=int, default=300)
    parser.add_argument("--max-iterations", type=int, default=8)
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("repetitions must be positive")

    rng = random.Random(args.seed)
    order = []
    for _ in range(args.repetitions):
        repetition = list(CONDITIONS)
        rng.shuffle(repetition)
        order.extend(repetition)
    print("Randomized condition order: " + ", ".join(order), flush=True)
    command = [
        sys.executable, str(RUNNER),
        "--question-ids", "E-02",
        "--architectures", "B",
        "--retrieval-guidance-variant", "control",
        "--snapshot-guidance-variant", "clarified",
        "--memory-action-guidance-variant", "clarified",
        "--diagnostic-conditions", *order,
        "--capture-synthetic-model-request",
        "--question-timeout-seconds", str(args.question_timeout_seconds),
        "--provider-smoke-timeout-seconds", str(args.provider_smoke_timeout_seconds),
        "--max-iterations", str(args.max_iterations),
    ]
    return subprocess.run(command, cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
