"""Isolated wrapper for the existing completion harness and prefetch treatment."""

from __future__ import annotations

import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
COMPACT = HERE.parent
ARTIFACTS = HERE / "runtime-artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)
for variable in ("LOCALAPPDATA", "TEMP", "TMP"):
    os.environ[variable] = str(ARTIFACTS / variable.lower())
    Path(os.environ[variable]).mkdir(parents=True, exist_ok=True)
os.environ["HERMES_LUNA_PREFETCH"] = "1"
os.environ["PYTHONPATH"] = str(HERE) + os.pathsep + os.environ.get("PYTHONPATH", "")

sys.path.insert(0, str(COMPACT))
import run_completion_benchmark as runner  # noqa: E402

runner.RESULTS = HERE / "results"
runner.RESULTS.mkdir(parents=True, exist_ok=True)

if __name__ == "__main__":
    raise SystemExit(runner.main())
