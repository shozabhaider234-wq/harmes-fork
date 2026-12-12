"""Run the first real, isolated 100-memory Hermes/Harmes+memd pilot."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psutil

from benchmarks.core_profile_vs_on_demand.memory_tool_trace import correlate_memory_tool_usage
from hermes_constants import get_hermes_home
from pilot_prepare import BASELINE, FORK_PY, HERE, PROFILES, ROOT, UPSTREAM_PY, build_dataset, seed
from answer_check import answer_is_correct
from process_measurement import assemble_worker_receipt, run_measured_worker

TASK_INSTRUCTION = (
    "Answer the user's question accurately. Use available tools when necessary. "
    "If a question requires historical information that is unavailable, do not invent it."
)
SHORT_RETRIEVAL_RULE = (
    "Answer from visible context when it gives the fact for the right project. "
    "The compact snapshot may be incomplete. If a historical fact is missing from visible context, "
    "call memd_memory with action recall before answering. Do not claim no record without a focused recall."
)


def build_task_prompt(question: str, variant: str = "baseline") -> str:
    if variant == "question_only":  # what a person types; the baseline line asks for tool use
        return question
    instruction = TASK_INSTRUCTION if variant == "baseline" else SHORT_RETRIEVAL_RULE
    return f"{instruction}\nQuestion: {question}"

TASKS = [json.loads(line) for line in (HERE / "dataset" / "pilot_tasks.jsonl").read_text(encoding="utf-8").splitlines()] if (HERE / "dataset" / "pilot_tasks.jsonl").exists() else []
AGENT_WORKER = HERE / "pilot_agent_worker.py"


def _find_daemon(home: Path) -> int | None:
    marker = str(home / "memd" / "memories.db").casefold()
    for proc in psutil.process_iter(("pid", "cmdline")):
        try:
            if any(marker in str(arg).casefold() for arg in (proc.info.get("cmdline") or [])):
                return proc.info["pid"]
        except psutil.Error:
            continue
    return None


def daemon_for(home: Path, *, timeout_seconds: float | None = None) -> int | None:
    if timeout_seconds is None:
        return _find_daemon(home)
    result = []
    lookup = threading.Thread(target=lambda: result.append(_find_daemon(home)), daemon=True)
    lookup.start()
    lookup.join(max(0.0, timeout_seconds))
    return result[0] if result else None


def run_one(system: str, task: dict, home: Path, out: Path, repetition: int, warmup: bool,
            *, daemon_startup_ms: float | None = None, trace_memory_tools: bool = False,
            await_background_review: bool = False, timeout_seconds: int | None = 300,
            resume_session_id: str | None = None, benchmark_run_id: str | None = None,
            include_synthetic_query_text: bool = False, deadline: float | None = None,
            retrieval_guidance_variant: str | None = None,
            snapshot_guidance_variant: str | None = None,
            memory_action_guidance_variant: str | None = None,
            worker_cwd: Path | None = None,
            snapshot_condition: str = "baseline", task_prompt_variant: str = "baseline",
            capture_synthetic_model_request: bool = False,
            startup_check_only: bool = False) -> dict:
    started = time.monotonic()
    if deadline is None and timeout_seconds is not None:
        deadline = started + timeout_seconds
    source, python = (BASELINE, UPSTREAM_PY) if system == "A" else (ROOT, FORK_PY)
    slug = f"{system}-{task['id']}-{'warmup' if warmup else f'rep{repetition}'}-{uuid.uuid4().hex[:8]}"
    task_dir = out / slug
    task_dir.mkdir(parents=True, exist_ok=True)
    prompt = build_task_prompt(task["question"], task_prompt_variant)
    # The worker resolves the existing OAuth profile read-only. Startup-check
    # mode exits before invoking the provider, so no API/OAuth model call occurs.
    codex_credential_home = get_hermes_home()
    usage_file, event_log = task_dir / "usage.json", task_dir / "memory-events.jsonl"
    diagnostics_file = task_dir / "diagnostic.json"
    memory_tool_trace_file = task_dir / "memory-tool-trace.jsonl"
    ready_file, continue_file = task_dir / "agent-ready", task_dir / "continue-model"
    done_file, finish_file = task_dir / "task-done", task_dir / "finish-worker"
    env = os.environ.copy()
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY",
                "HERMES_PROFILE"):
        env.pop(key, None)
    env["HERMES_HOME"] = str(home)
    env["HERMES_RUNTIME_DIR"] = str(home / "runtime")
    daemon_pid = (daemon_for(home, timeout_seconds=min(1.0, max(0.0, deadline - time.monotonic())))
                  if system in {"B", "C"} and deadline is not None else
                  daemon_for(home) if system in {"B", "C"} else None)
    command = [str(python), str(AGENT_WORKER), "--system", system,
               "--source-root", str(source), "--home", str(home),
               "--codex-credential-home", str(codex_credential_home),
               "--task-stdin", "--usage-file", str(usage_file),
               "--event-log", str(event_log), "--diagnostics-file", str(diagnostics_file),
               "--source-id", task.get("source_id") or "", "--expected-answer", task["answer"],
               "--ready-file", str(ready_file), "--continue-file", str(continue_file),
               "--done-file", str(done_file), "--finish-file", str(finish_file)]
    if worker_cwd is not None:
        command += ["--worker-cwd", str(worker_cwd)]
    if trace_memory_tools:
        command += ["--memory-tool-trace-file", str(memory_tool_trace_file)]
        if benchmark_run_id:
            command += ["--benchmark-run-id", benchmark_run_id, "--question-id", task["id"]]
        if include_synthetic_query_text and system == "B":
            command += ["--synthetic-memory-query-text"]
        if system == "B" and retrieval_guidance_variant:
            command += ["--retrieval-guidance-variant", retrieval_guidance_variant]
        if system == "B" and snapshot_guidance_variant:
            command += ["--snapshot-guidance-variant", snapshot_guidance_variant]
        if system == "B" and memory_action_guidance_variant:
            command += ["--memory-action-guidance-variant", memory_action_guidance_variant]
        if system in {"B", "C"} and snapshot_condition != "baseline":
            command += ["--snapshot-condition", snapshot_condition]
        if system == "B" and task_prompt_variant != "baseline":
            command += ["--task-prompt-variant", task_prompt_variant]
        if capture_synthetic_model_request and system == "B":
            command += ["--capture-synthetic-model-request"]
    if startup_check_only:
        command += ["--startup-check-only"]
    if resume_session_id:
        command += ["--resume-session-id", resume_session_id]
    if await_background_review:
        command += ["--await-background-review"]
    try:
        measurement = run_measured_worker(
            command, cwd=worker_cwd or source, env=env, ready_file=ready_file, continue_file=continue_file,
            done_file=done_file, finish_file=finish_file, supporting_pids=(daemon_pid,),
            stdin_bytes=prompt.encode("utf-8"), sample_interval_ms=50,
                measurement_file=task_dir / "measurement.json",
                timeout_seconds=max(0.0, deadline - time.monotonic()) if deadline is not None else timeout_seconds)
    except Exception as exc:
        try:
            diagnostic = json.loads(diagnostics_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            diagnostic = {"schema": 1}
        failure = {
            "system": system, "scenario": task["id"], "repetition": repetition, "warmup": warmup,
            "benchmark_run_id": benchmark_run_id, "worker_artifact_dir": str(task_dir),
            "provider_requested": "openai-codex", "model_requested": "gpt-6-luna",
            "provider_matches": False, "model_matches": False, "completed": False,
            "exit_code": None, "answer": "", "answer_correct": None, "usage": {},
            "failure_stage": diagnostic.get("failure_stage", "worker_execution"),
            "failure_type": type(exc).__name__, "diagnostic": diagnostic,
            "provider_usage_observation": diagnostic.get("provider_original_usage_receipt") or {},
            "memory_tool_trace_enabled": trace_memory_tools,
            "memory_tool_trace_complete": diagnostic.get("memory_tool_trace_complete") is True,
            "memory_tool_trace": [],
        }
        if memory_tool_trace_file.exists():
            failure["memory_tool_trace"] = correlate_memory_tool_usage([
                json.loads(line) for line in memory_tool_trace_file.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ], diagnostic.get("provider_original_usage_receipt") or {})
            memory_tool_trace_file.write_text(
                "".join(json.dumps(event, separators=(",", ":")) + "\n"
                        for event in failure["memory_tool_trace"]), encoding="utf-8")
        (task_dir / "failure.json").write_text(
            json.dumps({key: value for key, value in failure.items() if key != "diagnostic"}, indent=2) + "\n",
            encoding="utf-8")
        (task_dir / "result.json").write_text(json.dumps(failure, indent=2) + "\n", encoding="utf-8")
        (task_dir / "receipt.json").write_text(json.dumps({
            "receipt_complete": False, "worker_receipt_flushed": diagnostic.get("worker_receipt_flushed") is True,
            "failure_stage": failure["failure_stage"], "failure_type": failure["failure_type"],
            "usage_receipt": diagnostic.get("provider_usage_receipt"),
        }, indent=2) + "\n", encoding="utf-8")
        return failure
    try:
        diagnostic_result = json.loads(diagnostics_file.read_text(encoding="utf-8"))
        result = {"diagnostic": diagnostic_result,
                  "answer_correct": diagnostic_result.get("answer_matches_expected"),
                  "usage": diagnostic_result.get("provider_usage_receipt")}
    except (OSError, json.JSONDecodeError):
        result = None
    diagnostic = (result or {}).get("diagnostic") or {}
    if measurement.get("timed_out"):
        diagnostic.setdefault("failure_stage", "question_timeout")
        diagnostic["question_timeout"] = True
        diagnostic.setdefault("provider_usage_status", "unknown_timeout")
        if not diagnostics_file.exists():
            diagnostic["worker_diagnostic_available"] = False
        diagnostics_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
    answer = diagnostic.get("answer_text", "")
    expected = task["answer"]
    events = [json.loads(line) for line in event_log.read_text(encoding="utf-8").splitlines()
              if line.strip()] if event_log.exists() else []
    if system == "A":
        native_blocks = diagnostic.get("native_memory_prompt_blocks") or {}
        source_verified = not task.get("requires_memory") or (
            any(block.get("expected_facts_present") for block in native_blocks.values())
            or any(e.get("event") == "native_memory_loaded" and e.get("count") == 100 for e in events)
        )
        retrieval_ms = None
        selected_count = 100 if source_verified else None
    else:
        core_profile = diagnostic.get("core_profile") or {}
        native_blocks = diagnostic.get("native_memory_prompt_blocks") or {}
        has_native_memory = any(block.get("expected_facts_present") for block in native_blocks.values())
        if system == "C":
            source_verified = (diagnostic.get("compact_initial_context") or {}).get("expected_fact_present") is True
        elif not task.get("requires_memory"):
            source_verified = True
        elif task.get("source_id"):
            source_verified = (diagnostic.get("expected_record_retrieved") is True
                              or (core_profile.get("injected") and core_profile.get("expected_answer_present"))
                              or (diagnostic.get("formatted_tool_result") or {}).get("contains_expected_answer") is True
                              or has_native_memory)
        else:
            source_verified = bool(native_blocks) or bool(core_profile.get("injected"))
        retrieval_ms = diagnostic.get("retrieval_latency_ms")
        selected_count = diagnostic.get("retrieved_record_count", 0)
    usage = (result or {}).get("usage") or {}
    usage_observation = diagnostic.get("provider_original_usage_receipt") or {}
    report = {"system": system, "scenario": task["id"], "repetition": repetition,
              "benchmark_run_id": benchmark_run_id, "worker_artifact_dir": str(task_dir),
              "warmup": warmup, "provider_requested": "openai-codex", "model_requested": "gpt-6-luna",
              "provider_reported": usage.get("provider"), "model_reported": usage.get("model"),
              "provider_matches": usage.get("provider") == "openai-codex",
              "model_matches": usage.get("model") == "gpt-6-luna",
              "completed": usage.get("completed"), "exit_code": measurement["worker_exit_code"],
              "answer": answer, "expected_answer": expected,
              "answer_correct": (result or {}).get("answer_correct"),
              "memory_source_verified": source_verified, "memory_events": events,
              "usage": usage, "provider_usage_observation": usage_observation,
              "diagnostic": diagnostic, "task_completion_ms": measurement["end_to_end_ms"],
              "session_id": diagnostic.get("session_id_after_turn") or diagnostic.get("session_id_before_turn"),
              "process_measurement": measurement,
              "daemon_startup_ms": daemon_startup_ms,
              "context_formatting_ms": (diagnostic.get("context_selection") or {}).get("context_formatting_ms"),
              "conversation_elapsed_ms": diagnostic.get("conversation_elapsed_ms"),
              "model_execution_ms": None,
              "memory_tool_call_counts": diagnostic.get("memory_tool_call_counts", {}),
              "memory_context_tokens": ((diagnostic.get("context_selection") or {}).get("context_token_count")
                                        or (diagnostic.get("core_profile") or {}).get("token_count")
                                        or (diagnostic.get("native_memory_prompt") or {}).get("context_token_estimate")),
              "retrieval_latency_ms": retrieval_ms, "retrieved_or_loaded_count": selected_count,
              "daemon_pid": daemon_pid,
              "failure_stage": ((result or {}).get("failure_stage") or
                                ("question_timeout" if measurement.get("timed_out") else None)),
              "failure_type": ((result or {}).get("failure_type") or
                               ("QuestionTimeout" if measurement.get("timed_out") else None)),
              "usage_status": ("unknown_timeout" if measurement.get("timed_out") and not usage
                               else "observed" if usage.get("usage_available") else "unknown"),
              "stderr_capture": "disabled to avoid retaining raw session diagnostics",
              "stderr_present": None, "stderr_bytes": None}
    if trace_memory_tools:
        report["memory_tool_trace_enabled"] = True
        report["memory_tool_trace_complete"] = diagnostic.get("memory_tool_trace_complete") is True
        trace_events = [
            json.loads(line) for line in memory_tool_trace_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ] if memory_tool_trace_file.exists() else []
        report["memory_tool_trace"] = correlate_memory_tool_usage(trace_events, usage_observation)
        report["memory_tool_trace_file"] = str(memory_tool_trace_file)
        if memory_tool_trace_file.exists():
            memory_tool_trace_file.write_text(
                "".join(json.dumps(event, separators=(",", ":")) + "\n"
                        for event in report["memory_tool_trace"]), encoding="utf-8")
    worker_receipt = {
        "worker_receipt_flushed": diagnostic.get("worker_receipt_flushed") is True,
        "usage_receipt": usage,
        "correctness_complete": (result or {}).get("answer_correct") is not None,
        "memory_source_verified": source_verified,
        "provider_usage_observation": usage_observation,
    }
    receipt = assemble_worker_receipt(measurement, worker_receipt)
    report["receipt_complete"] = receipt["receipt_complete"]
    report["process_measurement"] = measurement
    (task_dir / "receipt.json").write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if measurement.get("timed_out"):
        (task_dir / "failure.json").write_text(json.dumps({
            "failure_stage": "question_timeout", "failure_type": "QuestionTimeout",
            "completed": False, "usage_status": report["usage_status"],
            "worker_artifact_dir": str(task_dir),
        }, indent=2) + "\n", encoding="utf-8")
    (task_dir / "result.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--warmups-only", action="store_true")
    parser.add_argument("--continue-after-warmups", action="store_true",
                        help="continue to measured tasks only after the caller explicitly opts in")
    parser.add_argument("--system", choices=("A", "B", "both"), default="both",
                        help="run one side only; B is required for the isolated warm-up")
    parser.add_argument("--matched-pair", action="store_true",
                        help="seed fresh A/B homes and measure only the exact-retrieval pair")
    args = parser.parse_args()
    if not TASKS:
        build_dataset()
        TASKS.extend(json.loads(line) for line in (HERE / "dataset" / "pilot_tasks.jsonl").read_text(encoding="utf-8").splitlines())
    run_id = "real-pilot-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    out = HERE / "results" / "raw" / run_id
    out.mkdir(parents=True)
    suffix = run_id[-8:]
    a_home, b_home = PROFILES / f"hermes-bench-{suffix}-A", PROFILES / f"hermes-bench-{suffix}-B"
    records = build_dataset()
    systems = (args.system,) if args.system != "both" else ("A", "B")
    homes = {"A": a_home, "B": b_home}
    seed_receipts = {}
    for system in systems:
        seed_receipts[system] = seed(
            BASELINE if system == "A" else ROOT, UPSTREAM_PY if system == "A" else FORK_PY,
            homes[system], system, records)
    results = []
    daemons = []
    try:
        if args.matched_pair:
            def evidence_valid(result):
                diag = result.get("diagnostic") or {}
                if result["system"] == "A":
                    return diag.get("native_memory_prompt", {}).get("expected_facts_present") is True
                selection = diag.get("context_selection") or {}
                formatted = diag.get("formatted_tool_result") or {}
                return (selection.get("expected_memory_selected") is True
                        and formatted.get("returned_to_normal_tool_flow") is True
                        and formatted.get("contains_expected_answer") is True)

            def validity_failures(result):
                usage = result.get("usage") or {}
                observation = result.get("provider_usage_observation") or {}
                normalized = observation.get("normalized") or {}
                process_receipt = result.get("process_measurement") or {}
                peak = process_receipt.get("peak") or {}
                per_call = observation.get("per_call_usage") or []
                raw_calls_valid = bool(
                    per_call
                    and observation.get("provider_call_count") == usage.get("api_calls")
                    and (observation.get("per_call_usage_reconciles_cumulative") is True
                         or observation.get("per_call_usage_sum_reconciles") is True)
                    and normalized.get("reported_total_matches_accounted") is True
                )
                checks = {
                    "provider_model": result.get("provider_matches") and result.get("model_matches"),
                    "worker_completed": result.get("completed") and result.get("exit_code") == 0,
                    "answer_correct": result.get("answer_correct") is True,
                    "memory_source_and_delivery": result.get("memory_source_verified") and evidence_valid(result),
                    "worker_receipt_and_measurements": result.get("receipt_complete") is True
                        and process_receipt.get("measurement_complete") is True
                        and peak.get("worker_working_set_bytes") is not None
                        and peak.get("combined_working_set_bytes") is not None,
                    "canonical_usage_reconciles": usage.get("reported_total_matches_accounted") is True,
                    "original_provider_usage_and_per_call_accounting": raw_calls_valid,
                    "memd_supporting_process_measured": result.get("system") != "B"
                        or (peak.get("supporting_working_set_bytes") or 0) > 0,
                }
                return [name for name, valid in checks.items() if not valid]

            def run_valid(result):
                return not validity_failures(result)

            # Previous attempt ran A then B; reverse the order for this matched pair.
            for system in ("B", "A"):
                result = run_one(system, TASKS[0], homes[system], out / "matched-pair", 1, False,
                                 daemon_startup_ms=(seed_receipts[system] or {}).get("daemon_startup_ms"))
                results.append(result)
                if system == "B" and not run_valid(result):
                    (out / "matched-pair.json").write_text(
                        json.dumps({"status": "stopped_after_B_validity_failure",
                                    "failed_gates": validity_failures(result), "results": results},
                                   indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    print(json.dumps({"run_id": run_id, "matched_pair": True, "pair_valid": False,
                                      "stopped_after": "B", "failed_gates": validity_failures(result),
                                      "raw_directory": str(out)}, indent=2))
                    return 3

            pair_valid = all(
                run_valid(result) for result in results
            )
            (out / "matched-pair.json").write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(json.dumps({"run_id": run_id, "matched_pair": True, "pair_valid": pair_valid,
                              "systems": [{k: r.get(k) for k in ("system", "answer_correct", "provider_reported",
                                                                  "model_reported", "task_completion_ms", "usage",
                                                                   "provider_usage_observation", "process_measurement",
                                                                   "receipt_complete", "retrieval_latency_ms",
                                                                  "memory_tool_call_counts") } for r in results],
                              "raw_directory": str(out)}, indent=2))
            return 0 if pair_valid else 3
        for system in systems:
            result = run_one(system, TASKS[0], homes[system], out / "warmups", 0, True,
                             daemon_startup_ms=(seed_receipts[system] or {}).get("daemon_startup_ms"))
            results.append(result)
            if result.get("daemon_pid"):
                daemons.append(result["daemon_pid"])
        warmup_ok = all(
            r.get("model_matches") and r.get("provider_matches") and r.get("completed")
            and r.get("memory_source_verified") and r.get("answer_correct")
            and (r.get("diagnostic") or {}).get("context_selection", {}).get("expected_memory_selected")
            and (r.get("diagnostic") or {}).get("formatted_tool_result", {}).get("returned_to_normal_tool_flow")
            and (r.get("diagnostic") or {}).get("formatted_tool_result", {}).get("contains_expected_answer")
            and (r.get("usage") or {}).get("reported_total_matches_accounted") is True
            for r in results
        )
        (out / "warmup-summary.json").write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps({"run_id": run_id, "warmup_only": args.warmups_only,
                          "warmups_valid": warmup_ok,
                          "warmup_tokens": {r["system"]: (r.get("usage") or {}).get("total_tokens") for r in results},
                          "warmup_models": {r["system"]: r.get("model_reported") for r in results},
                          "warmup_answers_correct": {r["system"]: r.get("answer_correct") for r in results},
                          "warmup_memory_source_verified": {r["system"]: r.get("memory_source_verified") for r in results},
                          "raw_directory": str(out)}, indent=2))
        if args.system == "B" or args.warmups_only or not args.continue_after_warmups or not warmup_ok:
            return 0 if warmup_ok else 2
        for repetition in range(1, args.repetitions + 1):
            order = ("B", "A") if repetition % 2 else ("A", "B")
            for task in TASKS:
                for system in order:
                    result = run_one(system, task, homes[system], out / "measured", repetition, False)
                    results.append(result)
                    if result.get("daemon_pid") and result["daemon_pid"] not in daemons:
                        daemons.append(result["daemon_pid"])
                    if not (result.get("model_matches") and result.get("provider_matches") and result.get("completed")):
                        raise RuntimeError(f"invalid provider/model/turn result; see {out}")
        (out / "all-results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps({"run_id": run_id, "measured_runs": len(results) - 2,
                          "correct": sum(bool(r.get("answer_correct")) for r in results if not r.get("warmup")),
                          "memory_source_verified": sum(bool(r.get("memory_source_verified")) for r in results if not r.get("warmup")),
                          "raw_directory": str(out)}, indent=2))
        return 0
    finally:
        if (pid := daemon_for(b_home)) is not None:
            daemons.append(pid)
        for pid in set(daemons):
            try:
                psutil.Process(pid).terminate()
                psutil.Process(pid).wait(timeout=10)
            except (psutil.Error, psutil.TimeoutExpired):
                pass


if __name__ == "__main__":
    raise SystemExit(main())
