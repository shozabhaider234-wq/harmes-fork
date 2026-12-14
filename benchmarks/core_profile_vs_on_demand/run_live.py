"""Run a bounded live A/B1/B2 pilot using the existing Windows process sampler."""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks" / "hermes_vs_memd"))

from benchmarks.core_profile_vs_on_demand.synthetic_dataset import task_cases, write_fixture, write_task_case
from benchmarks.hermes_vs_memd.pilot_prepare import BASELINE, FORK_PY, PROFILES, UPSTREAM_PY, seed
from benchmarks.hermes_vs_memd.run_pilot_live import run_one


def _append_summary(rows: list[dict], run_id: str) -> None:
    path = HERE / "results" / "summary.csv"
    fields = [
        "run_id", "variant", "task_id", "category", "memory_required", "answer_correct",
        "requires_detailed_retrieval", "memory_call_appropriate", "retrieval_decision",
        "expected_record_selected", "answer_uses_retrieved_evidence",
        "provider_calls", "input_tokens", "cached_input_tokens", "uncached_input_tokens",
        "output_tokens", "total_tokens", "core_profile_tokens", "memory_tool_calls",
        "relevant_record_retrieved", "relevant_context_reached_model",
        "hallucinated_unsupported_fact", "retrieval_latency_ms", "context_formatting_ms",
        "initial_memory_context_tokens", "receipt_complete", "sampling_interval_ms",
        "agent_peak_working_set_bytes", "end_to_end_ms", "peak_combined_working_set_bytes",
        "memd_working_set_bytes",
        "memory_tool_trace_enabled", "traced_tool_calls", "memory_write_attempts",
        "memory_write_successes", "memory_retrieval_calls", "session_search_calls",
        "memory_tool_trace_complete",
    ]
    needs_header = not path.exists() or path.stat().st_size == 0
    if path.exists() and path.stat().st_size:
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            existing_fields = list(reader.fieldnames or [])
            existing = list(reader)
        if existing_fields != fields:
            fields = existing_fields + [name for name in fields if name not in existing_fields]
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                writer.writerows(existing)
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if needs_header:
            writer.writeheader()
        for row in rows:
            diag = row.get("diagnostic") or {}
            usage = row.get("usage") or {}
            normalized = (row.get("provider_usage_observation") or {}).get("normalized") or {}
            measurement = row.get("process_measurement") or {}
            peak = measurement.get("peak") or {}
            profile = diag.get("core_profile") or {}
            calls = diag.get("memory_tool_call_counts") or {}
            trace_events = row.get("memory_tool_trace") or []
            trace_enabled = row.get("memory_tool_trace_enabled") is True
            memory_calls = len(trace_events) if trace_enabled else sum(calls.values())
            retrieval_calls = sum(
                (event.get("tool") == "memd_memory" and
                 event.get("operation") in {"recall", "source", "history"})
                or event.get("tool") == "session_search"
                for event in trace_events
            )
            write_attempts = sum(event.get("write_attempted") is True for event in trace_events)
            write_successes = sum(event.get("write_succeeded") is True for event in trace_events)
            session_search_calls = sum(event.get("tool") == "session_search" for event in trace_events)
            context = diag.get("context_selection") or {}
            tool_result = diag.get("formatted_tool_result") or {}
            native = diag.get("native_memory_prompt") or {}
            native_blocks = diag.get("native_memory_prompt_blocks") or {}
            detailed = row.get("requires_detailed_retrieval")
            expected_selected = context.get("expected_memory_selected") is True
            expected_reached = (
                tool_result.get("contains_expected_answer") is True
                or profile.get("expected_answer_present") is True
                or native.get("expected_facts_present") is True
                or any(block.get("expected_facts_present") for block in native_blocks.values())
            )
            if row.get("memory_write_expected"):
                if not trace_enabled:
                    appropriate, decision = None, "write_outcome_untraced"
                else:
                    appropriate = write_successes > 0 and retrieval_calls == 0
                    decision = "explicit_write_committed" if write_successes else "explicit_write_missing"
            elif row.get("variant") in {"B1", "B2"}:
                if not trace_enabled and memory_calls:
                    appropriate, decision = None, "untraced_tool_calls_unclassified"
                elif detailed and not retrieval_calls:
                    appropriate, decision = False, "missed_retrieval"
                elif not detailed and retrieval_calls:
                    appropriate, decision = False, "unnecessary_retrieval"
                elif write_attempts:
                    appropriate, decision = False, "unnecessary_memory_write"
                elif detailed and row.get("answer_unavailable"):
                    appropriate, decision = True, "searched_no_matching_record"
                elif detailed and expected_reached:
                    appropriate, decision = True, "retrieved_expected_memory"
                elif detailed:
                    appropriate, decision = True, "retrieval_unverified"
                else:
                    appropriate, decision = True, "no_detailed_retrieval"
                if trace_enabled and detailed and retrieval_calls and write_attempts:
                    appropriate, decision = False, "retrieval_with_unnecessary_write"
                elif trace_enabled and detailed and not retrieval_calls:
                    decision = "missed_retrieval"
            else:
                appropriate, decision = None, "not_applicable"
            daemon_peak = next((p.get("working_set_bytes") for p in measurement.get("process_peak_working_sets", [])
                                if p.get("role") == "memd_daemon"), None)
            writer.writerow({
                "run_id": run_id, "variant": row.get("variant"), "task_id": row.get("scenario"),
                "category": row.get("category"), "memory_required": row.get("memory_required"),
                "answer_correct": row.get("answer_correct"),
                "requires_detailed_retrieval": detailed,
                "memory_call_appropriate": appropriate,
                "retrieval_decision": decision,
                "expected_record_selected": expected_selected if detailed else None,
                "answer_uses_retrieved_evidence": bool(
                    detailed and row.get("answer_correct") and expected_reached
                ),
                "provider_calls": (row.get("provider_usage_observation") or {}).get("provider_call_count")
                    or usage.get("api_calls"),
                "input_tokens": normalized.get("provider_total_input_tokens"),
                "cached_input_tokens": normalized.get("cached_input_tokens"),
                "uncached_input_tokens": normalized.get("uncached_input_tokens"),
                "output_tokens": normalized.get("output_tokens"),
                "total_tokens": normalized.get("provider_total_tokens") or normalized.get("accounted_total_tokens"),
                "core_profile_tokens": profile.get("token_count") if profile.get("injected") else None,
                "memory_tool_calls": memory_calls,
                "relevant_record_retrieved": (None if not row.get("memory_required") else bool(
                    diag.get("expected_record_retrieved") is True
                    or context.get("expected_memory_selected") is True
                    or tool_result.get("contains_expected_answer") is True
                    or profile.get("expected_answer_present") is True
                    or native.get("expected_facts_present") is True
                    or any(block.get("expected_facts_present") for block in native_blocks.values())
                )),
                "relevant_context_reached_model": expected_reached,
                # No semantic hallucination classifier is installed; leave this metric unavailable.
                "hallucinated_unsupported_fact": "",
                "retrieval_latency_ms": row.get("retrieval_latency_ms"),
                "context_formatting_ms": row.get("context_formatting_ms"),
                "initial_memory_context_tokens": (
                    profile.get("token_count") if profile.get("injected") else
                    sum((block.get("context_token_estimate") or 0) for block in native_blocks.values()) or None
                ),
                "receipt_complete": row.get("receipt_complete"),
                "sampling_interval_ms": measurement.get("sampling_interval_ms"),
                "agent_peak_working_set_bytes": peak.get("worker_working_set_bytes"),
                "end_to_end_ms": measurement.get("end_to_end_ms"),
                "peak_combined_working_set_bytes": peak.get("combined_working_set_bytes"),
                "memd_working_set_bytes": daemon_peak,
                "memory_tool_trace_enabled": trace_enabled,
                "traced_tool_calls": len(trace_events) if trace_enabled else None,
                "memory_write_attempts": write_attempts if trace_enabled else None,
                "memory_write_successes": write_successes if trace_enabled else None,
                "memory_retrieval_calls": retrieval_calls if trace_enabled else None,
                "session_search_calls": session_search_calls if trace_enabled else None,
                "memory_tool_trace_complete": row.get("memory_tool_trace_complete") if trace_enabled else None,
            })


def select_task_cases(cases: list[dict], *, categories=(), task_ids=(), all_remaining=False) -> list[dict]:
    if task_ids:
        selected = [case for case in cases if case["id"] in task_ids]
    elif categories:
        selected = [next(case for case in cases if case["category"] == category and case["id"].endswith("-v1"))
                    for category in dict.fromkeys(categories)]
    elif all_remaining:
        selected = [case for case in cases if case["id"].endswith("-v1")
                    and case["category"] not in {"arithmetic", "explicit-write"}]
    else:
        selected = [case for case in cases if case["id"] == "arithmetic-v1"]
    if len(selected) > 6 or len({case["category"] for case in selected}) != len(selected):
        raise ValueError("the bounded run supports at most six tasks with distinct categories")
    return selected


def select_variants(task_index: int, *, b2_only: bool = False) -> tuple[str, ...]:
    """Preserve the default rotated order while allowing isolated B2 runs."""
    order = ("A", "B1", "B2")
    if b2_only:
        return ("B2",)
    return tuple(order[(task_index + offset) % len(order)] for offset in range(len(order)))


def main() -> int:
    fixtures = [*task_cases(), write_task_case()]
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--all", action="store_true", help="run the first variant from each remaining answer category (15 executions)")
    selection.add_argument("--task", choices=sorted({row["category"] for row in fixtures}), action="append",
                           help="run one variant from a selected category")
    selection.add_argument("--task-id", choices=[row["id"] for row in fixtures], action="append",
                           help="run exact fixtures; at most one task per category and six tasks total")
    parser.add_argument("--b2-only", action="store_true",
                        help="run only the experimental B2 configuration for each selected task")
    parser.add_argument("--trace-memory-tools", action="store_true",
                        help="enable allowlisted per-invocation memory tool receipts")
    args = parser.parse_args()
    if not BASELINE.exists():
        parser.error(f"pinned upstream Hermes checkout is unavailable: {BASELINE}")
    if not os.environ.get("LOCALAPPDATA"):
        parser.error("LOCALAPPDATA is required for isolated Hermes profiles")

    run_id = "core-profile-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    out = HERE / "results" / "raw" / run_id
    out.mkdir(parents=True)
    memories_path, _ = write_fixture(out / "fixtures")
    records = [json.loads(line) for line in memories_path.read_text(encoding="utf-8").splitlines()]
    try:
        cases = select_task_cases(fixtures, categories=args.task or (), task_ids=args.task_id or (),
                                  all_remaining=args.all)
    except ValueError as exc:
        parser.error(str(exc))

    results, daemon_pids = [], set()
    failure = None
    try:
        for task_index, task in enumerate(cases):
            for variant in select_variants(task_index, b2_only=args.b2_only):
                suffix = f"{run_id[-8:]}-{task_index:02d}-{variant.lower()}"
                home = PROFILES / f"hermes-core-bench-{suffix}"
                upstream = variant == "A"
                source, python = (BASELINE, UPSTREAM_PY) if upstream else (ROOT, FORK_PY)
                seeded = seed(source, python, home, "A" if upstream else "B", records,
                              data_path=memories_path)
                if variant == "B2":
                    (home / "config.yaml").write_text(
                        "memory:\n  provider: hermes-memd\n  memory_char_limit: 200000\n"
                        "  experimental_core_profile:\n    enabled: true\n    token_budget: 300\n",
                        encoding="utf-8",
                    )
                system = "A" if upstream else "B"
                result = run_one(system, task, home, out / "tasks" / task["id"] / variant,
                                 1, False, daemon_startup_ms=seeded.get("daemon_startup_ms"),
                                 trace_memory_tools=args.trace_memory_tools)
                result["variant"] = variant
                result["category"] = task["category"]
                result["memory_required"] = task["requires_memory"]
                result["requires_detailed_retrieval"] = task["requires_detailed_retrieval"]
                result["answer_unavailable"] = task["answer_unavailable"]
                result["memory_write_expected"] = task.get("memory_write_expected", False)
                result["question"] = task["question"]
                result["expected_source_id"] = task.get("source_id")
                if variant == "B2":
                    core = result.get("diagnostic", {}).get("core_profile") or {}
                    result["memory_source_verified"] = (
                        not task["requires_memory"]
                        or (bool(task.get("source_id")) and core.get("injected") and core.get("expected_answer_present"))
                        or result.get("diagnostic", {}).get("expected_record_retrieved") is True
                        or (not task.get("source_id") and core.get("injected"))
                    )
                if result.get("daemon_pid"):
                    daemon_pids.add(result["daemon_pid"])
                results.append(result)
    except Exception as exc:
        failure = {"type": type(exc).__name__, "message": str(exc)}
    finally:
        import psutil
        for pid in daemon_pids:
            try:
                process = psutil.Process(pid)
                if Path(process.exe()).resolve() == Path(r"E:\AI_Project_Sem3\harmes-fork\memd\target-gnu\release\memd.exe").resolve():
                    process.terminate()
                    process.wait(timeout=10)
            except (psutil.Error, psutil.TimeoutExpired, OSError):
                pass

    summary = {
        "run_id": run_id, "dataset_records": len(records),
        "provider": "openai-codex", "model": "gpt-6-luna",
        "variants": (
            ["B2-core-profile"] if args.b2_only else
            ["A-original", "B1-current", "B2-core-profile"]
        ),
        "tasks_requested": [case["id"] for case in cases],
        "task_count": len(results), "results": results, "failure": failure,
        "usage_budget": "not queryable by runner; live tasks are opt-in and capped at six fixtures",
        "raw_directory": str(out),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _append_summary(results, run_id)
    print(json.dumps({key: summary[key] for key in ("run_id", "task_count", "tasks_requested", "failure", "raw_directory")}, indent=2))
    return 1 if failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
