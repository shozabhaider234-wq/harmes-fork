"""Run one B-only warm-up with allowlisted diagnostics and suppressed process streams."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psutil

from pilot_prepare import FORK_PY, HERE, PROFILES, ROOT


def daemon_for(home: Path) -> int | None:
    marker = str(home / "memd" / "memories.db").casefold()
    for proc in psutil.process_iter(("pid", "cmdline")):
        try:
            if any(marker in str(arg).casefold() for arg in (proc.info.get("cmdline") or [])):
                return proc.info["pid"]
        except psutil.Error:
            continue
    return None


def main() -> int:
    profile_id = "a7a68ac0"
    home = PROFILES / f"hermes-bench-{profile_id}-B"
    data_path = HERE / "dataset" / "pilot_tasks.jsonl"
    tasks = [json.loads(line) for line in data_path.read_text(encoding="utf-8").splitlines()]
    task = tasks[0]
    run_id = "diagnostic-b-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    out = HERE / "results" / "raw" / run_id
    out.mkdir(parents=True)
    diagnostic_file = out / "diagnostic.json"
    prompt_file = out / "synthetic-task.txt"
    prompt_file.write_text(
        "Use only the available stored memory. Retrieve the relevant information through the "
        "normal memory path if one is available. Do not guess or infer missing details. "
        "Return only the requested answer.\nQuestion: " + task["question"], encoding="utf-8")
    usage_file = out / "usage.json"
    event_file = out / "memory-events.jsonl"
    diagnostic = {"schema": 1, "system": "B", "run_id": run_id,
                  "worker_exit_status": None, "windows_exit_hex": None,
                  "failure_stage": "process_startup", "stages_reached": ["process_startup"],
                  "process_created": False, "raw_stdout_stderr_retained": False}
    diagnostic_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
    if not home.is_dir() or not (home / "memd" / "memories.db").is_file():
        diagnostic.update({"exception_class": "ExistingSyntheticProfileUnavailable",
                           "sanitized_error_message": "expected isolated B profile or database missing"})
        diagnostic_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"run_id": run_id, "status": "blocked", "failure_stage": "configuration_loading"}))
        return 2

    env = os.environ.copy()
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "HERMES_PROFILE"):
        env.pop(key, None)
    env["HERMES_HOME"] = str(home)
    env["HERMES_RUNTIME_DIR"] = str(home / "runtime")
    env["PATH"] = str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + env.get("PATH", "")
    worker = HERE / "pilot_agent_worker.py"
    cmd = [str(FORK_PY), str(worker), "--system", "B", "--source-root", str(ROOT),
           "--home", str(home), "--task", str(prompt_file), "--usage-file", str(usage_file),
           "--event-log", str(event_file), "--diagnostics-file", str(diagnostic_file),
           "--source-id", task["source_id"], "--expected-answer", task["answer"]]
    started = time.perf_counter()
    try:
        process = subprocess.Popen(cmd, cwd=ROOT, env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        diagnostic["process_created"] = True
        diagnostic["worker_pid"] = process.pid
        diagnostic_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
        exit_code = process.wait()
        diagnostic["worker_exit_status"] = exit_code
        diagnostic["windows_exit_hex"] = f"0x{exit_code & 0xffffffff:08X}"
    except OSError as exc:
        diagnostic["exception_class"] = type(exc).__name__
        diagnostic["windows_or_errno_code"] = exc.winerror if exc.winerror is not None else exc.errno
        diagnostic["sanitized_error_message"] = "worker process could not be created"
        diagnostic["worker_exit_status"] = None
        exit_code = 127

    try:
        child = json.loads(diagnostic_file.read_text(encoding="utf-8"))
        # Worker writes only an allowlisted diagnostic object. Keep parent-owned process fields.
        for key in ("failure_stage", "stages_reached", "exception_class", "sanitized_error_message",
                    "missing_dependency", "missing_dlls", "windows_or_errno_code", "traceback_frames",
                    "memd_memory_tool_called", "memd_retrieval_completed", "retrieved_record_count",
                    "expected_record_retrieved", "retrieval_latency_ms", "retrieval_bindings",
                    "retrieval_rpc_count", "worker_exit_status",
                    "provider_usage_receipt", "answer_matches_expected", "answer_text_retained"):
            if key in child:
                diagnostic[key] = child[key]
        if "provider_original_usage_fields" in child:
            diagnostic["provider_original_usage_fields"] = child["provider_original_usage_fields"]
    except (OSError, json.JSONDecodeError):
        diagnostic.setdefault("exception_class", "DiagnosticFileUnavailable")
        diagnostic.setdefault("sanitized_error_message", "worker did not write a readable diagnostic")

    diagnostic["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
    diagnostic["daemon_connected_process_observed"] = daemon_for(home) is not None
    receipt = diagnostic.get("provider_usage_receipt") or {}
    diagnostic["provider_model_receipt_valid"] = (
        receipt.get("provider") == "openai-codex" and receipt.get("model") == "gpt-6-luna"
        and receipt.get("completed") is True)
    diagnostic["warmup_success"] = bool(
        exit_code == 0 and diagnostic.get("memd_memory_tool_called")
        and diagnostic.get("memd_retrieval_completed") and diagnostic.get("expected_record_retrieved")
        and diagnostic["provider_model_receipt_valid"])
    usage_file.unlink(missing_ok=True)
    diagnostic_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")

    if pid := daemon_for(home):
        try:
            psutil.Process(pid).terminate()
            psutil.Process(pid).wait(timeout=10)
        except (psutil.Error, psutil.TimeoutExpired):
            pass

    safe = {key: diagnostic.get(key) for key in
            ("run_id", "worker_exit_status", "windows_exit_hex", "failure_stage", "exception_class",
             "sanitized_error_message", "missing_dependency", "missing_dlls", "windows_or_errno_code",
             "traceback_frames", "stages_reached", "memd_memory_tool_called", "memd_retrieval_completed",
             "retrieved_record_count", "expected_record_retrieved", "retrieval_latency_ms",
             "retrieval_bindings", "retrieval_rpc_count",
             "provider_usage_receipt", "provider_original_usage_fields", "answer_matches_expected",
             "provider_model_receipt_valid", "warmup_success", "elapsed_ms")}
    print(json.dumps(safe, indent=2))
    return 0 if diagnostic["warmup_success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
