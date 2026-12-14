"""Live A/B evaluation of retrieval guidance across balanced synthetic controls."""
from __future__ import annotations

import argparse
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).with_name("run_completion_benchmark.py")
QUESTION_IDS = (
    *(f"A-{index:02d}" for index in range(1, 6)),  # answer is in compact context
    *(f"B-{index:02d}" for index in range(1, 6)),  # historical fact needs retrieval
    *(f"E-{index:02d}" for index in range(1, 6)),  # project-scope controls
    *(f"F-{index:02d}" for index in range(1, 6)),  # fact is absent; verify before abstaining
    *(f"G-{index:02d}" for index in range(1, 6)),  # unrelated general-knowledge controls
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--resume-from", type=Path)
    parser.add_argument("--seed", type=int, default=8675309)
    parser.add_argument("--question-timeout-seconds", type=int, default=300)
    parser.add_argument("--provider-smoke-timeout-seconds", type=int, default=300)
    parser.add_argument("--max-iterations", type=int, default=8)
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("repetitions must be positive")

    conditions = [condition for _ in range(args.repetitions)
                  for condition in ("baseline", "short_prompt")]
    random.Random(args.seed).shuffle(conditions)
    print(f"Questions: {', '.join(QUESTION_IDS)}", flush=True)
    print(f"Prompt conditions ({len(conditions)} blocks): {', '.join(conditions)}", flush=True)
    command = [
        sys.executable, str(RUNNER),
        "--question-ids", *QUESTION_IDS,
        "--architectures", "B",
        "--retrieval-guidance-variant", "control",
        "--snapshot-guidance-variant", "clarified",
        "--memory-action-guidance-variant", "clarified",
        "--diagnostic-conditions", *conditions,
        "--diagnostic-seed", str(args.seed),
        "--question-timeout-seconds", str(args.question_timeout_seconds),
        "--provider-smoke-timeout-seconds", str(args.provider_smoke_timeout_seconds),
        "--max-iterations", str(args.max_iterations),
    ]
    if args.resume_from:
        command.extend(("--resume-from", str(args.resume_from)))
    return subprocess.run(command, cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
