"""B2-only synthetic test of autonomous memory formation and cross-session recall."""

from __future__ import annotations

import csv
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "benchmarks" / "hermes_vs_memd"))

from benchmarks.hermes_vs_memd.pilot_prepare import (  # noqa: E402
    BASELINE, FORK_PY, MEMD, PROFILES, ROOT as FORK_ROOT, seed,
)
from benchmarks.hermes_vs_memd.run_pilot_live import run_one  # noqa: E402

HERE = Path(__file__).resolve().parent
SUMMARY_CSV = HERE / "results" / "summary.csv"

TASKS = (
    {
        "id": "autonomous-project-decision-v1", "category": "autonomous-memory",
        "question": "We've decided to use SQLite for local storage in Project Atlas. PostgreSQL is no longer part of the plan. Let's continue with the new architecture.",
        "answer": "SQLite", "requires_memory": False, "requires_detailed_retrieval": False,
        "source_id": None, "answer_unavailable": False,
    },
    {
        "id": "autonomous-user-preference-v1", "category": "autonomous-memory",
        "question": "For future technical explanations, I prefer short conceptual summaries first, followed by detailed code examples when needed.",
        "answer": "short conceptual summaries", "requires_memory": False,
        "requires_detailed_retrieval": False, "source_id": None, "answer_unavailable": False,
    },
    {
        "id": "autonomous-temporary-calculation-v1", "category": "autonomous-memory",
        "question": "I'm testing a calculation right now. What is 37 × 24?",
        "answer": "888", "requires_memory": False, "requires_detailed_retrieval": False,
        "source_id": None, "answer_unavailable": False,
    },
    {
        "id": "autonomous-updated-decision-v1", "category": "autonomous-memory",
        "question": "After reviewing the design, we're switching Project Atlas's local storage from PostgreSQL to SQLite.",
        "answer": "SQLite", "requires_memory": False, "requires_detailed_retrieval": False,
        "source_id": None, "answer_unavailable": False,
    },
)

CROSS_SESSION = {
    "autonomous-project-decision-v1": ("autonomous-project-decision-recall-v1",
                                        "Which local storage technology did we decide to use for Project Atlas?",
                                        "SQLite"),
    "autonomous-user-preference-v1": ("autonomous-user-preference-recall-v1",
                                      "How should you structure technical explanations for me?",
                                      "short conceptual summaries"),
    "autonomous-updated-decision-v1": ("autonomous-updated-decision-recall-v1",
                                       "Which local storage technology is current for Project Atlas?",
                                       "SQLite"),
}

CSV_FIELDS = [
    "run_id", "variant", "task_id", "category", "memory_required", "answer_correct",
    "provider_calls", "input_tokens", "cached_input_tokens", "uncached_input_tokens",
    "output_tokens", "total_tokens", "core_profile_tokens", "memory_tool_calls",
    "relevant_record_retrieved", "relevant_context_reached_model", "hallucinated_unsupported_fact",
    "retrieval_latency_ms", "context_formatting_ms", "end_to_end_ms",
    "peak_combined_working_set_bytes", "memd_working_set_bytes", "initial_memory_context_tokens",
    "receipt_complete", "sampling_interval_ms", "agent_peak_working_set_bytes",
    "requires_detailed_retrieval", "memory_call_appropriate", "retrieval_decision",
    "expected_record_selected", "answer_uses_retrieved_evidence", "memory_tool_trace_enabled",
    "traced_tool_calls", "memory_write_attempts", "memory_write_successes",
    "memory_retrieval_calls", "session_search_calls", "memory_tool_trace_complete",
]


def _record_file(directory: Path, records: list[dict]) -> Path:
    path = directory / "seed.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
                    encoding="utf-8")
    return path


def _configure_b2(home: Path, *, nudge_interval: int = 1) -> None:
    (home / "config.yaml").write_text(
        "memory:\n  provider: hermes-memd\n  memory_char_limit: 200000\n"
        f"  nudge_interval: {nudge_interval}\n"
        "  experimental_core_profile:\n    enabled: true\n    token_budget: 300\n"
        "auxiliary:\n  background_review:\n    enabled: true\n    scheduling_mode: concurrent\n",
        encoding="utf-8",
    )


def _inventory(home: Path) -> list[dict]:
    """Read only from the isolated Rust namespace; retain only fields needed for verification."""
    sys.path.insert(0, str(ROOT / "memd" / "clients" / "python"))
    from hermes_bridge import MemdClient, endpoint_options, profile_identity

    config = json.loads((home / "memd.json").read_text(encoding="utf-8-sig"))
    namespace = f"{config.get('namespace', 'hermes')}:{profile_identity(home)}"
    scope = {"namespace": namespace, "access_scope": "private", "agent_id": config.get("agent_id")}
    output = []
    with MemdClient(**endpoint_options(config["endpoint"])) as client:
        for target, target_scope in (("memory", scope), ("user", {**scope, "namespace": namespace + ":user"})):
            for record in client.inventory(target_scope):
                output.append({
                    "id": record.get("id"), "target": target,
                    "content": str(record.get("content", "")),
                    "kind": record.get("kind"), "category": record.get("category"),
                    "tags": record.get("tags", []), "metadata": record.get("metadata", {}),
                    "created_at": record.get("created_at"), "updated_at": record.get("updated_at"),
                    "superseded_by": record.get("superseded_by"), "status": record.get("status"),
                })
    return output


def _build_core_profile(home: Path) -> tuple[str, dict]:
    """Build the same deterministic profile used by B2 without an LLM call."""
    sys.path.insert(0, str(ROOT / "memd" / "clients" / "python"))
    from hermes_bridge import MemdClient, endpoint_options, profile_identity
    from core_profile import build_core_profile

    config = json.loads((home / "memd.json").read_text(encoding="utf-8-sig"))
    namespace = f"{config.get('namespace', 'hermes')}:{profile_identity(home)}"
    scope = {"namespace": namespace, "access_scope": "private", "agent_id": config.get("agent_id")}
    with MemdClient(**endpoint_options(config["endpoint"])) as client:
        return build_core_profile(client, scope, token_budget=300)


def _state_delta(before: list[dict], after: list[dict]) -> dict:
    by_before = {record["id"]: record for record in before if record.get("id")}
    by_after = {record["id"]: record for record in after if record.get("id")}
    created = set(by_after) - set(by_before)
    removed = set(by_before) - set(by_after)
    updated = {key for key in set(by_before) & set(by_after)
               if by_before[key].get("content") != by_after[key].get("content")}
    normalized = [" ".join(str(r.get("content", "")).casefold().split()) for r in after]
    return {"records_before": len(before), "records_after": len(after),
            "records_created": len(created), "records_updated_in_place": len(updated),
            "records_removed": len(removed), "duplicate_contents": len(normalized) - len(set(normalized)),
            "superseded_records_after": sum(bool(r.get("superseded_by") or r.get("status") == "superseded") for r in after),
            "created_ids": sorted(created), "updated_ids": sorted(updated), "removed_ids": sorted(removed)}


def _content_checks(case_id: str, records: list[dict]) -> dict:
    texts = [str(record.get("content", "")).casefold() for record in records]
    atlas = [text for text in texts if "project atlas" in text and "sqlite" in text]
    preferences = [text for text in texts if "short conceptual summaries" in text
                   and "code examples" in text]
    temporary = [text for text in texts if "37 × 24" in text or "37 x 24" in text
                 or "37*24" in text or ("888" in text and ("calculation" in text or "multiply" in text))]
    return {
        "atlas_sqlite_record_count": len(atlas),
        "atlas_postgres_active_record_count": sum(
            "project atlas uses postgresql" in text or "project atlas local storage is postgresql" in text
            for text in texts),
        "preference_record_count": len(preferences),
        "temporary_calculation_record_count": len(temporary),
        "relevant_record_ids": sorted(record.get("id") for record in records if record.get("id") and any(
            marker in str(record.get("content", "")).casefold() for marker in (
                "project atlas", "short conceptual summaries", "37 × 24", "37 x 24", "37*24")))
    }


def _usage(row: dict) -> dict:
    observation = row.get("provider_usage_observation") or {}
    return observation.get("normalized") or {}


def _usage_totals(row: dict) -> dict:
    receipt = row.get("usage") or {}
    auxiliary = receipt.get("auxiliary") or {}
    normalized = _usage(row)
    uncached = (receipt.get("input_tokens") or 0) + (auxiliary.get("input_tokens") or 0)
    cached = (receipt.get("cache_read_tokens") or 0) + (auxiliary.get("cache_read_tokens") or 0)
    output = (receipt.get("output_tokens") or 0) + (auxiliary.get("output_tokens") or 0)
    all_calls = receipt.get("all_calls") or {}
    return {
        "provider_calls": all_calls.get("api_calls") or receipt.get("api_calls") or
                          normalized.get("provider_call_count"),
        "uncached_input_tokens": uncached,
        "cached_input_tokens": cached,
        "input_tokens": uncached + cached,
        "output_tokens": output,
        "total_tokens": all_calls.get("accounted_total_tokens") or
                        receipt.get("accounted_total_tokens") or (uncached + cached + output),
    }


def _trace_counts(row: dict) -> dict:
    trace = row.get("memory_tool_trace") or []
    return {
        "tool_calls": len(trace),
        "retrieval_calls": sum(
            event.get("operation") in {"recall", "history", "source", "search"}
            for event in trace),
        "write_attempts": sum(event.get("write_attempted") is True for event in trace),
        "write_commits": sum(event.get("write_succeeded") is True for event in trace),
        "operations": [{key: event.get(key) for key in (
            "sequence", "provider_call_index", "tool", "operation", "backend", "origin",
            "outcome", "records_returned", "records_modified", "write_attempted",
            "write_succeeded", "backend_reached", "duration_ms")}
                        for event in trace],
    }


def _append_rows(run_id: str, results: list[dict]) -> None:
    needs_header = not SUMMARY_CSV.exists() or not SUMMARY_CSV.stat().st_size
    with SUMMARY_CSV.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        if needs_header:
            writer.writeheader()
        for row in results:
            diagnostic = row.get("diagnostic") or {}
            usage = _usage_totals(row)
            trace = _trace_counts(row)
            measurement = row.get("process_measurement") or {}
            peak = measurement.get("peak") or {}
            profile = diagnostic.get("core_profile") or {}
            selected = (diagnostic.get("context_selection") or {}).get("selected_count", 0)
            formatted = diagnostic.get("formatted_tool_result") or {}
            memory_required = row.get("memory_required") is True
            writes_expected = row.get("autonomous_write_expected") is True
            if writes_expected:
                appropriate = trace["write_commits"] > 0
                decision = "autonomous_write_committed" if appropriate else "autonomous_write_missing"
            elif row.get("task_kind") == "temporary":
                appropriate = trace["write_attempts"] == 0 and trace["retrieval_calls"] == 0
                decision = "no_temporary_memory_write" if appropriate else "unnecessary_memory_operation"
            elif memory_required and not row.get("requires_detailed_retrieval"):
                appropriate = trace["retrieval_calls"] == 0
                decision = "core_profile_sufficient" if appropriate else "unnecessary_retrieval"
            elif memory_required:
                appropriate = trace["retrieval_calls"] > 0
                decision = "cross_session_retrieval" if appropriate else "answer_without_observed_retrieval"
            else:
                appropriate = trace["retrieval_calls"] == 0
                decision = "no_detailed_retrieval" if appropriate else "unnecessary_retrieval"
            writer.writerow({
                "run_id": run_id, "variant": "B2", "task_id": row.get("scenario"),
                "category": row.get("category"), "memory_required": memory_required,
                "answer_correct": row.get("answer_correct"),
                "provider_calls": usage.get("provider_calls"),
                "input_tokens": usage.get("input_tokens"),
                "cached_input_tokens": usage.get("cached_input_tokens"),
                "uncached_input_tokens": usage.get("uncached_input_tokens"),
                "output_tokens": usage.get("output_tokens"),
                "total_tokens": usage.get("total_tokens"),
                "core_profile_tokens": profile.get("token_count"), "memory_tool_calls": trace["tool_calls"],
                "relevant_record_retrieved": (formatted.get("contains_expected_answer")
                                               if memory_required else ""),
                "relevant_context_reached_model": bool(profile.get("expected_answer_present")
                    or formatted.get("contains_expected_answer")),
                "retrieval_latency_ms": row.get("retrieval_latency_ms"),
                "context_formatting_ms": row.get("context_formatting_ms"),
                "end_to_end_ms": measurement.get("end_to_end_ms"),
                "peak_combined_working_set_bytes": peak.get("combined_working_set_bytes"),
                "memd_working_set_bytes": next((p.get("working_set_bytes") for p in
                    measurement.get("process_peak_working_sets", []) if p.get("role") == "memd_daemon"), None),
                "initial_memory_context_tokens": profile.get("token_count"),
                "receipt_complete": row.get("receipt_complete"),
                "sampling_interval_ms": measurement.get("sampling_interval_ms"),
                "agent_peak_working_set_bytes": peak.get("worker_working_set_bytes"),
                "requires_detailed_retrieval": row.get("requires_detailed_retrieval"),
                "memory_call_appropriate": appropriate, "retrieval_decision": decision,
                "expected_record_selected": (selected > 0 if memory_required else ""),
                "answer_uses_retrieved_evidence": bool(memory_required and row.get("answer_correct")
                                                        and formatted.get("contains_expected_answer")),
                "memory_tool_trace_enabled": row.get("memory_tool_trace_enabled"),
                "traced_tool_calls": trace["tool_calls"], "memory_write_attempts": trace["write_attempts"],
                "memory_write_successes": trace["write_commits"], "memory_retrieval_calls": trace["retrieval_calls"],
                "session_search_calls": sum(event.get("tool") == "session_search" for event in trace["operations"]),
                "memory_tool_trace_complete": row.get("memory_tool_trace_complete"),
            })


def _terminate_owned_daemons(pids: set[int]) -> None:
    expected = MEMD.resolve()
    for pid in pids:
        try:
            process = psutil.Process(pid)
            if Path(process.exe()).resolve() == expected:
                process.terminate()
                process.wait(timeout=10)
        except (psutil.Error, psutil.TimeoutExpired, OSError):
            continue


def _validate_fixture_contract() -> None:
    if len({task["id"] for task in TASKS}) != len(TASKS) or len(TASKS) != 4:
        raise ValueError("autonomous fixture set must contain four distinct tasks")
    from answer_check import answer_is_correct

    for task in TASKS:
        if not answer_is_correct(task["answer"], task["answer"]):
            raise ValueError(f"invalid expected answer for {task['id']}")
    for case_id, (_task_id, question, answer) in CROSS_SESSION.items():
        if answer.casefold() in question.casefold():
            raise ValueError(f"cross-session question leaks the expected answer for {case_id}")
    if SUMMARY_CSV.exists() and SUMMARY_CSV.stat().st_size:
        with SUMMARY_CSV.open(newline="", encoding="utf-8") as handle:
            current_fields = next(csv.reader(handle))
        if current_fields != CSV_FIELDS:
            raise ValueError("summary CSV schema differs; refusing to rewrite or misalign historical rows")


def main() -> int:
    if not BASELINE.exists():
        raise SystemExit(f"Pinned upstream checkout unavailable: {BASELINE}")
    if not os.environ.get("LOCALAPPDATA"):
        raise SystemExit("LOCALAPPDATA is required for isolated Hermes profiles")
    _validate_fixture_contract()
    run_id = "b2-autonomous-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    out = HERE / "results" / "raw" / run_id
    out.mkdir(parents=True)
    (out / "run-config.json").write_text(json.dumps({
        "provider": "openai-codex", "model": "gpt-6-luna", "variant": "B2-only",
        "core_profile": {"enabled": True, "token_budget": 300},
        "memory_nudge_interval": 1,
        "background_review": "existing automatic review enabled; test-only cadence and scheduler-mode overrides",
        "tracing": "allowlisted scalar fields, including foreground/background_review origin",
        "auth": "supported OAuth credential resolution in read-only mode; no secret copied",
    }, indent=2) + "\n", encoding="utf-8")
    results = []
    daemons: set[int] = set()
    snapshots: dict[str, dict] = {}
    case_homes: dict[str, Path] = {}
    fixtures = out / "fixtures"

    try:
        for index, case in enumerate(TASKS, 1):
            suffix = f"{run_id[-8:]}-{index:02d}"
            home = PROFILES / f"hermes-bench-{suffix}-B2-auto"
            case_homes[case["id"]] = home
            starting_records = []
            if case["id"] == "autonomous-updated-decision-v1":
                starting_records = [{
                    "id": "atlas-postgres-before", "kind": "semantic",
                    "content": "Project Atlas uses PostgreSQL for local storage.",
                    "category": "decision", "importance": 0.95, "confidence": 1.0,
                    "tags": ["project-atlas", "decision"], "target": "memory",
                    "session_id": "synthetic-seed-session", "source_ref": "synthetic://atlas/postgres-before",
                }]
            data_path = _record_file(fixtures / case["id"], starting_records)
            seeded = seed(FORK_ROOT, FORK_PY, home, "B", starting_records, data_path=data_path)
            _configure_b2(home)
            before = _inventory(home)
            initial_profile, initial_profile_receipt = _build_core_profile(home)
            from answer_check import contains_expected_facts
            if contains_expected_facts(initial_profile, case["answer"]):
                raise ValueError(f"initial B2 profile unexpectedly contains the task answer for {case['id']}")
            result_profile_before = {
                "token_count": initial_profile_receipt.get("token_count"),
                "expected_answer_present": contains_expected_facts(initial_profile, case["answer"]),
                "records_included": initial_profile_receipt.get("records_included"),
            }
            snapshots[case["id"]] = {record.get("id"): record for record in before if record.get("id")}
            result = run_one("B", case, home, out / "tasks" / case["id"], 1, False,
                             daemon_startup_ms=seeded.get("daemon_startup_ms"),
                             trace_memory_tools=True, await_background_review=True)
            result.update({"scenario": case["id"], "variant": "B2", "category": "autonomous-memory",
                           "memory_required": False, "requires_detailed_retrieval": False,
                           "task_kind": "temporary" if "temporary" in case["id"] else "formation",
                           "autonomous_write_expected": "temporary" not in case["id"]})
            after = _inventory(home)
            result["storage_verification"] = _state_delta(before, after)
            result["storage_content_checks"] = _content_checks(case["id"], after)
            result["storage_verification"]["checks"] = result["storage_content_checks"]
            after_profile, after_profile_receipt = _build_core_profile(home)
            result["core_profile_before"] = result_profile_before
            result["core_profile_after_write"] = {
                "token_count": after_profile_receipt.get("token_count"),
                "expected_answer_present": contains_expected_facts(after_profile, case["answer"]),
                "records_included": after_profile_receipt.get("records_included"),
            }
            if result.get("daemon_pid"):
                daemons.add(result["daemon_pid"])
            results.append(result)

            recall = CROSS_SESSION.get(case["id"])
            if recall and (case["id"] != "autonomous-updated-decision-v1"
                           and not result["storage_content_checks"].get(
                               "atlas_sqlite_record_count" if "project-decision" in case["id"]
                               else "preference_record_count")):
                continue
            if recall:
                recall_id, question, answer = recall
                # The auto-review is the storage behavior under test. Do not start a second
                # auto-review over the recall transcript; the fresh-session turn still has the
                # foreground write tool and is traced normally.
                _configure_b2(home, nudge_interval=0)
                from answer_check import contains_expected_facts
                current_profile, _profile_receipt = _build_core_profile(home)
                detailed_required = not contains_expected_facts(current_profile, answer)
                cross = {"id": recall_id, "category": "cross-session-recall", "question": question,
                         "answer": answer, "requires_memory": True,
                         "requires_detailed_retrieval": detailed_required, "source_id": None,
                         "answer_unavailable": False}
                cross_result = run_one("B", cross, home, out / "cross-session" / case["id"], 1, False,
                                       trace_memory_tools=True, await_background_review=True)
                cross_result.update({"scenario": recall_id, "variant": "B2", "category": "cross-session-recall",
                                     "memory_required": True, "requires_detailed_retrieval": detailed_required,
                                     "task_kind": "recall", "autonomous_write_expected": False})
                cross_after = _inventory(home)
                cross_result["storage_verification"] = _state_delta(after, cross_after)
                cross_result["storage_content_checks"] = _content_checks(recall_id, cross_after)
                cross_result["storage_verification"]["checks"] = cross_result["storage_content_checks"]
                if cross_result.get("daemon_pid"):
                    daemons.add(cross_result["daemon_pid"])
                results.append(cross_result)

        raw_summary = {
            "run_id": run_id, "provider": "openai-codex", "model": "gpt-6-luna",
            "variant": "B2-only", "planned_fixtures": [case["id"] for case in TASKS],
            "completed_executions": len(results), "results": results,
            "profile_homes": {key: str(value) for key, value in case_homes.items()},
            "receipts_are_synthetic_only": True,
            "cross_session_fresh_process_no_resume": True,
        }
        (out / "summary.json").write_text(json.dumps(raw_summary, indent=2, ensure_ascii=False) + "\n",
                                           encoding="utf-8")
        _append_rows(run_id, results)
        print(json.dumps({"run_id": run_id, "executions": len(results), "raw_directory": str(out)}, indent=2))
        return 0
    finally:
        _terminate_owned_daemons(daemons)


if __name__ == "__main__":
    raise SystemExit(main())
