"""Run exactly one fresh, synthetic-memory A/B task without measurement gates."""

from __future__ import annotations

import json
import subprocess
import uuid
from datetime import datetime, timezone

import psutil

from pilot_prepare import BASELINE, FORK_PY, HERE, PROFILES, ROOT, UPSTREAM_PY, build_dataset, seed
from run_pilot_live import TASKS, run_one


def source_state(source: Path) -> dict:
    safe = f"safe.directory={source.resolve()}"
    revision = subprocess.run(["git", "-c", safe, "-C", str(source), "rev-parse", "HEAD"],
                              capture_output=True, text=True, check=False)
    status = subprocess.run(["git", "-c", safe, "-C", str(source), "status", "--porcelain"],
                            capture_output=True, text=True, check=False)
    if revision.returncode or status.returncode:
        return {"available": False, "revision": None, "working_tree_clean": None}
    dirty_lines = [line for line in status.stdout.splitlines() if line.strip()]
    return {"available": True, "revision": revision.stdout.strip(),
            "working_tree_clean": not dirty_lines, "dirty_path_count": len(dirty_lines)}


def recover_worker_result(system: str, out: Path, error: Exception) -> dict:
    task_dir = out / "pair" / f"{system}-exact-rep1"
    try:
        diagnostic = json.loads((task_dir / "diagnostic.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        diagnostic = {}
    try:
        measurement = json.loads((task_dir / "measurement.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        measurement = None
    result = {
        "system": system,
        "post_task_assembly_failure_type": type(error).__name__,
        "process_started": "model_invocation" in diagnostic.get("stages_reached", []),
        "worker_exit_status": diagnostic.get("worker_exit_status"),
        "answer": diagnostic.get("answer_text"),
        "answer_correct": diagnostic.get("answer_matches_expected"),
        "provider_usage": diagnostic.get("provider_usage_receipt"),
        "provider_usage_observation": diagnostic.get("provider_original_usage_receipt"),
        "diagnostic": diagnostic,
        "process_measurement": measurement,
    }
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "partial-result.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def main() -> int:
    run_id = "ab-single-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    out = HERE / "results" / "raw" / run_id
    out.mkdir(parents=True)
    suffix = run_id[-8:]
    homes = {
        "A": PROFILES / f"hermes-bench-{suffix}-A",
        "B": PROFILES / f"hermes-bench-{suffix}-B",
    }
    records = build_dataset()
    task = next(item for item in TASKS if item["id"] == "exact")
    source_states = {"A": source_state(BASELINE), "B": source_state(ROOT)}
    seed_results = {}
    for system, source, python in (("A", BASELINE, UPSTREAM_PY), ("B", ROOT, FORK_PY)):
        try:
            seed_results[system] = seed(source, python, homes[system], system, records)
        except Exception as exc:
            seed_results[system] = {"seeded": False, "failure_type": type(exc).__name__}

    results = []
    for system in ("A", "B"):
        if not isinstance(seed_results[system], dict) or seed_results[system].get("seeded") is False:
            results.append({"system": system, "seed_succeeded": False,
                            "failure_type": seed_results[system].get("failure_type")})
            continue
        try:
            result = run_one(system, task, homes[system], out / "pair", 1, False,
                             daemon_startup_ms=seed_results[system].get("daemon_startup_ms"))
            result["seed_succeeded"] = True
        except Exception as exc:
            result = recover_worker_result(system, out, exc)
            result["seed_succeeded"] = True
        results.append(result)

    daemon_pid = None
    try:
        from run_pilot_live import daemon_for
        daemon_pid = daemon_for(homes["B"])
        if daemon_pid:
            proc = psutil.Process(daemon_pid)
            proc.terminate()
            proc.wait(timeout=10)
    except (psutil.Error, psutil.TimeoutExpired):
        pass

    summary = {
        "run_id": run_id,
        "dataset": "pilot_100 synthetic records",
        "question_id": task["id"],
        "provider": "openai-codex",
        "model": "gpt-6-luna",
        "execution_order": ["A", "B"],
        "source_states": source_states,
        "usage_budget_status": "not available to benchmark process; limited to one matched pair per task instruction",
        "prior_pair_estimate_total_provider_tokens": 52631,
        "max_live_pairs": 1,
        "fresh_isolated_homes": {key: str(value) for key, value in homes.items()},
        "seed_results": seed_results,
        "results": results,
        "limitations": ["This run executes one task per implementation; optional receipt failures do not gate either side."],
    }
    summary_path = out / "ab-result.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(summary_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
