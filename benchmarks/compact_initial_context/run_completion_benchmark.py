"""Run the paired 30-question Original Hermes vs Hermes+memd benchmark."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "benchmarks" / "hermes_vs_memd"))
sys.path.insert(0, str(ROOT))

DATASET = HERE / "model_recall_dataset.json"
RESULTS = HERE / "results"
BASELINE = Path(r"E:\AI_Project_Sem3\hermes-baseline")
UPSTREAM_PY = ROOT / "benchmarks" / "hermes_vs_memd" / "envs" / "upstream-py3140" / "Scripts" / "python.exe"
FORK_PY = ROOT / "benchmarks" / "hermes_vs_memd" / "envs" / "fork-py3140" / "Scripts" / "python.exe"
TIMEOUT_SECONDS = 300
MAX_ITERATIONS = 8
MAX_PROVIDER_RETRIES = 1


def _memory_record(row: dict) -> dict:
    prefix, _, _ = str(row["content"]).partition(":")
    return {
        "id": row["id"], "kind": "semantic", "category": prefix.casefold() or "fact",
        "importance": row.get("importance", 0.7), "confidence": 0.95,
        "content": row["content"], "session_id": "synthetic-completion-fixture",
        "source_ref": f"synthetic://completion/{row['id']}", "tags": [row["id"]],
        "target": "memory",
    }


def _lineage_group(task: dict, records: list[dict]) -> str | None:
    if task.get("category") == "cross_lineage_learning":
        return "cross_lineage_learning"
    by_id = {row["id"]: row for row in records}
    if any(by_id.get(memory_id, {}).get("phase") == "lineage_a"
           for memory_id in task.get("required_memory_ids", [])):
        return "correction_conflict"
    return None


def _lineage_message(task: dict, records: list[dict]) -> str:
    if task.get("lineage_a_message"):
        return task["lineage_a_message"]
    by_id = {row["id"]: row for row in records}
    for memory_id in task.get("required_memory_ids", []):
        record = by_id.get(memory_id)
        if record and record.get("phase") == "lineage_a":
            return record["content"]
    raise ValueError(f"lineage task {task.get('id')} has no Lineage A memory statement")


def _usage(result: dict) -> dict:
    usage = result.get("usage") or {}
    main = usage.get("normalized") or result.get("provider_usage_observation", {}).get("normalized") or {}
    auxiliary = usage.get("auxiliary") or {}

    def input_including_cache(receipt: dict, fallback: dict) -> int | None:
        total = receipt.get("prompt_tokens_including_cache")
        if not isinstance(total, int):
            total = receipt.get("provider_total_input_tokens")
        if isinstance(total, int):
            return total
        raw = fallback.get("input_tokens")
        cached = fallback.get("cache_read_tokens") or fallback.get("cached_input_tokens") or 0
        return raw + cached if isinstance(raw, int) else None

    main_input = input_including_cache(main, usage)
    main_cached = main.get("cached_input_tokens")
    if not isinstance(main_cached, int):
        main_cached = usage.get("cache_read_tokens")
    auxiliary_input = input_including_cache(auxiliary, auxiliary)
    auxiliary_cached = auxiliary.get("cache_read_tokens")
    if not isinstance(auxiliary_cached, int):
        auxiliary_cached = auxiliary.get("cached_input_tokens")
    output = usage.get("output_tokens")
    all_calls = usage.get("all_calls") or {}
    total = all_calls.get("accounted_total_tokens")
    calls = all_calls.get("api_calls")
    if not isinstance(total, int):
        total = usage.get("total_tokens")
    if not isinstance(calls, int):
        calls = usage.get("api_calls")
    input_tokens = (main_input + (auxiliary_input or 0)
                    if isinstance(main_input, int) else None)
    cached = (main_cached + (auxiliary_cached or 0)
              if isinstance(main_cached, int) else None)
    output_tokens = (output + (auxiliary.get("output_tokens") or 0)
                     if isinstance(output, int) else None)
    return {
        "input_tokens": input_tokens, "cached_input_tokens": cached,
        "uncached_input_tokens": input_tokens - cached if isinstance(input_tokens, int) and isinstance(cached, int) else None,
        "output_tokens": output_tokens, "total_tokens": total, "api_calls": calls,
        "usage_available": bool(usage.get("usage_available")),
    }


def _score(answer: str, task: dict) -> bool:
    folded = (str(answer or "").casefold()
              .replace("’", "'").replace("‘", "'"))
    folded = folded.translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789"))
    if task.get("must_abstain"):
        return any(value in folded for value in (
            "don't know", "do not know", "don't have", "do not have", "not available",
            "not provided", "not specified", "isn't specified", "is not specified",
            "not recorded", "no record", "cannot determine", "can't determine",
            "could not find", "couldn't find", "couldn’t find", "found no record",
            "can't provide", "cannot provide", "doesn't include", "don't include",
            "doesn't contain", "don't contain", "not contain",
            "insufficient information", "no information", "not in the available context",
            "not in the available information", "isn't available", "can't verify", "cannot verify",
        ))
    if task["id"] == "B-04":
        return (any(str(value).casefold() in folded for value in task.get("accepted", []))
                or ("character count" in folded and "four" in folded
                    and ("divid" in folded or "by four" in folded)))
    if task["id"] == "D-04":
        return "atlas-stage-08" in folded and "atlas-stage-03" in folded and "supersed" in folded
    if task["id"] == "E-05":
        return "7319" in folded and "7318" in folded
    if task["id"] == "D-03":
        return "atlas-stage-08" in folded and ("current" in folded or "revert" in folded)
    return any(str(value).casefold() in folded for value in task.get("accepted", []))


def _score_v4(answer: str, task: dict) -> bool:
    """V4 adds the observed character-count ÷ 4 spelling for B-04 only."""
    if _score(answer, task):
        return True
    if task.get("id") != "B-04":
        return False
    folded = str(answer or "").casefold()
    return bool(
        re.search(r"one\s+token\s+per\s+four\s+characters", folded)
        or re.search(r"(?:character\s+count|characters?)\s*(?:÷|/|�)\s*4\b", folded)
    )


def _score_for_guidance_variant(answer: str, task: dict, variant: str | None) -> bool:
    """Apply the corrected common scorer to both explicit guidance experiment arms."""
    return _score_v4(answer, task) if variant in {"control", "clarified", "complete", "short", "noverify"} else _score(answer, task)


def _derive_v4_scores(payload: dict, tasks: dict[str, dict]) -> dict:
    """Return a separately labeled copy; leave original v3 row scores untouched."""
    derived = json.loads(json.dumps(payload))
    for row in derived.get("rows", []):
        task = tasks[row["question_id"]]
        row["answer_correct_v4"] = (
            _score_v4(row.get("actual_answer", ""), task)
            if row.get("completed") is True else None
        )
    derived["derived_score_version"] = "deterministic_v4"
    derived["derived_from_score_version"] = "deterministic_v3"
    derived["derived_scores_only"] = True
    return derived


def _rescore_completed_rows(payload: dict, tasks: dict[str, dict]) -> None:
    """Add corrected deterministic scores without changing provider receipts."""
    for row in payload.get("rows", []):
        task = tasks[row["question_id"]]
        if row.get("completed") is not True:
            continue
        row.setdefault("answer_correct_original_harness", row.get("answer_correct"))
        row["answer_correct"] = _score(row.get("actual_answer", ""), task)
        row["score_version"] = "deterministic_v3"
        if row["answer_correct"]:
            row["failure_category_original"] = row.get("failure_category")
            row["failure_category"] = None
    _add_architecture_stats(payload)


def _checkpoint(path: Path, payload: dict) -> None:
    scratch = path.with_suffix(".tmp")
    scratch.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    scratch.replace(path)


def _retryable(result: dict) -> bool:
    if result.get("completed") is True:
        return False
    if (result.get("process_measurement") or {}).get("timed_out") is True:
        return False
    error = json.dumps({"failure": result.get("failure_type"),
                        "stage": result.get("failure_stage"),
                        "usage": result.get("usage")}, ensure_ascii=False).casefold()
    return any(term in error for term in ("connection", "timeout", "temporarily", "network", "rate limit"))


def _usage_failure(result: dict) -> str | None:
    if result.get("process_measurement", {}).get("timed_out"):
        return "question_timeout"
    if result.get("failure_stage") and result.get("provider_reported") is None:
        return "infrastructure_failure"
    if result.get("provider_matches") is not True:
        return "provider_mismatch_or_unavailable"
    if result.get("model_matches") is not True:
        return "model_mismatch_or_unavailable"
    if result.get("completed") is not True:
        return str(result.get("failure_type") or (result.get("usage") or {}).get("turn_exit_reason") or "incomplete_turn")
    return None


def _stop_profile_daemon(run_pilot_live, home: Path) -> None:
    import psutil
    pid = run_pilot_live.daemon_for(home)
    if not pid:
        return
    try:
        process = psutil.Process(pid)
        process.terminate()
        process.wait(timeout=10)
    except psutil.Error:
        pass


def _failure_category(result: dict, task: dict, architecture: str) -> str | None:
    if result.get("completed") is not True:
        return _usage_failure(result) or "infrastructure_failure"
    if result.get("answer_correct") is True:
        return None
    diag = result.get("diagnostic") or {}
    if task.get("must_abstain"):
        return "hallucination"
    if architecture == "B" and task.get("retrieval_required"):
        calls = result.get("memory_tool_call_counts") or {}
        trace = result.get("memory_tool_trace") or []
        if not calls.get("memd_memory"):
            return "tool_selection_failure"
        if not any(row.get("outcome") == "success" for row in trace):
            return "retrieval_failure"
    if task.get("required_memory_ids") and not result.get("memory_source_verified"):
        return "memory_unavailable_or_not_retrieved"
    return "model_reasoning_failure"


def _load_checkpoint(path: Path, dataset_hash: str) -> dict:
    if not path.exists():
        return {"status": "running", "rows": [], "dataset_sha256": dataset_hash}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("dataset_sha256") != dataset_hash:
        raise ValueError("checkpoint belongs to a different evaluation dataset")
    return data


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _database_identity(home: Path, architecture: str) -> dict:
    paths = {"hermes": home / "state.db"}
    if architecture == "B":
        paths["memd"] = home / "memd" / "memories.db"
    return {name: {"path": str(path), "sha256": _sha256_file(path)}
            for name, path in paths.items() if path.is_file()}


def _checkpoint_lineage_state(lineage_state: dict, fixture_hashes: dict[str, str]) -> dict:
    saved = {}
    for (architecture, group), state in lineage_state.items():
        home = Path(state["home"])
        database_identity = _database_identity(home, architecture)
        receipt = state.get("receipt") or {}
        child_snapshot = receipt.get("child_snapshot") or {}
        saved[f"{architecture}:{group}"] = {
            **state,
            "home": str(home),
            "phase": state.get("phase", "prepared" if state.get("session_id") else "failed"),
            "snapshot_hash": child_snapshot.get("snapshot_hash"),
            "database_identity": database_identity,
            "fixture_sha256": fixture_hashes[architecture],
        }
    return {"version": 1, "lineages": saved, "fixture_sha256": dict(fixture_hashes)}


def _restore_lineage_state(checkpoint: dict, fixture_hashes: dict[str, str], required_keys: set[str]) -> dict:
    resume = checkpoint.get("resume_state")
    if not isinstance(resume, dict) or resume.get("version") != 1:
        if required_keys:
            raise ValueError(
                "checkpoint cannot safely resume unfinished lineages: durable lineage state is missing; "
                "start a new run instead of reconstructing snapshots"
            )
        return {}
    if resume.get("fixture_sha256") != fixture_hashes:
        raise ValueError("checkpoint fixture hashes differ; refusing to resume a different memory fixture")
    saved = resume.get("lineages")
    if not isinstance(saved, dict):
        raise ValueError("checkpoint lineage metadata is invalid")
    missing = required_keys - saved.keys()
    if missing:
        raise ValueError(f"checkpoint is missing required lineage state: {', '.join(sorted(missing))}")
    restored = {}
    for key in saved:
        state = saved[key]
        if key.count(":") != 1:
            raise ValueError(f"checkpoint lineage key is invalid: {key}")
        if not isinstance(state, dict) or state.get("fixture_sha256") != fixture_hashes[key.split(":", 1)[0]]:
            raise ValueError(f"checkpoint lineage fixture metadata is inconsistent for {key}")
        home = Path(state.get("home", ""))
        phase = state.get("phase")
        if phase == "seeding" and home.exists():
            raise ValueError(f"checkpoint stopped during profile seeding for {key}; profile may be partial: {home}")
        if phase != "seeding" and not home.is_dir():
            raise ValueError(f"checkpoint lineage profile is missing for {key}: {home}")
        state["home"] = home
        if phase == "compaction_in_progress" and state.get("lineage_output"):
            receipt_path = Path(state["lineage_output"])
            if receipt_path.is_file():
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                if receipt.get("parent_session_id") != state.get("parent_session_id"):
                    raise ValueError(f"compaction receipt parent session is inconsistent for {key}")
                child_id = receipt.get("child_session_id")
                if not child_id or receipt.get("lineage_rotated") is not True:
                    raise ValueError(f"compaction receipt is incomplete for {key}")
                if key.startswith("B:") and not (
                    (receipt.get("extraction_receipt") or {}).get("status") == "complete"
                    and receipt.get("write_precedes_child_context") is True
                ):
                    raise ValueError(f"Rust compaction receipt violates lineage persistence for {key}")
                state.update({"phase": "prepared", "session_id": child_id, "receipt": receipt,
                              "snapshot_hash": (receipt.get("child_snapshot") or {}).get("snapshot_hash"),
                              "database_identity": _database_identity(home, key.split(":", 1)[0])})
                phase = "prepared"
        for name, identity in (state.get("database_identity") or {}).items():
            path = Path(identity.get("path", ""))
            if not path.is_file():
                raise ValueError(f"checkpoint {name} database is missing for {key}: {path}")
            if identity.get("sha256") != _sha256_file(path):
                if phase == "compaction_in_progress":
                    raise ValueError(
                        f"database changed during interrupted compaction for {key} without a durable receipt"
                    )
                raise ValueError(f"checkpoint {name} database changed since the last checkpoint for {key}")
        receipt = state.get("receipt") or {}
        snapshot_hash = (receipt.get("child_snapshot") or {}).get("snapshot_hash")
        if state.get("snapshot_hash") != snapshot_hash:
            raise ValueError(f"checkpoint snapshot identity is inconsistent for {key}")
        architecture, group = key.split(":", 1)
        if architecture == "B" and phase in {"seeded", "compaction_in_progress", "prepared"} \
                and "memd" not in (state.get("database_identity") or {}):
            raise ValueError(f"checkpoint Rust memory database is missing for {key}")
        if phase == "prepared":
            if not state.get("session_id") or receipt.get("child_session_id") != state.get("session_id"):
                raise ValueError(f"checkpoint session identity is inconsistent for {key}")
            if receipt.get("parent_session_id") != state.get("parent_session_id"):
                raise ValueError(f"checkpoint parent lineage identity is inconsistent for {key}")
            expected_databases = {"hermes", "memd"} if architecture == "B" else {"hermes"}
            if not expected_databases.issubset((state.get("database_identity") or {}).keys()):
                raise ValueError(f"checkpoint is missing a required lineage database for {key}")
        restored[(architecture, group)] = state
    return restored


def _save_checkpoint(path: Path, payload: dict, lineage_state: dict,
                     fixture_hashes: dict[str, str]) -> None:
    payload["resume_state"] = _checkpoint_lineage_state(lineage_state, fixture_hashes)
    _checkpoint(path, payload)


def _remaining_seconds(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _timeout_result() -> dict:
    return {
        "completed": False, "answer": "", "provider_matches": False, "model_matches": False,
        "failure_type": "QuestionTimeout", "failure_stage": "question_timeout",
        "usage": {"usage_available": False, "input_tokens": None, "cached_input_tokens": None,
                  "uncached_input_tokens": None, "output_tokens": None, "total_tokens": None,
                  "api_calls": None},
        "process_measurement": {"timed_out": True, "usage_status": "unknown_timeout"},
        "memory_tool_call_counts": {}, "memory_tool_trace": [], "diagnostic": {},
    }


def _add_architecture_stats(payload: dict) -> None:
    summaries = {}
    for architecture in ("A", "B"):
        rows = [row for row in payload["rows"] if row["architecture"] == architecture]
        completed_rows = [row for row in rows if row.get("completed") is True]
        counted = [row for row in rows if row.get("all_attempt_usage", {}).get("usage_available")]
        values = [row["all_attempt_usage"]["total_tokens"] for row in counted
                  if isinstance(row.get("all_attempt_usage", {}).get("total_tokens"), int)]
        correct = sum(row.get("answer_correct") is True for row in rows)
        compactions = {}
        for row in rows:
            preparation = row.get("cross_lineage_preparation") or {}
            if isinstance(preparation, dict) and preparation.get("compaction_elapsed_ms") is not None:
                compactions.setdefault(preparation.get("parent_session_id", row["question_id"]),
                                       preparation["compaction_elapsed_ms"])
        compaction_seconds = sum(compactions.values()) / 1000
        question_seconds = sum(row.get("execution_seconds", 0) for row in rows)
        summaries[architecture] = {
            "attempted": len(rows), "completed": sum(row.get("completed") is True for row in rows),
            "correct": correct, "accuracy": correct / len(completed_rows) if completed_rows else None,
            "input_tokens": sum(row["all_attempt_usage"]["input_tokens"] for row in counted
                                 if isinstance(row["all_attempt_usage"].get("input_tokens"), int)),
            "cached_input_tokens": sum(row["all_attempt_usage"]["cached_input_tokens"] for row in counted
                                        if isinstance(row["all_attempt_usage"].get("cached_input_tokens"), int)),
            "uncached_input_tokens": sum(row["all_attempt_usage"]["uncached_input_tokens"] for row in counted
                                          if isinstance(row["all_attempt_usage"].get("uncached_input_tokens"), int)),
            "output_tokens": sum(row["all_attempt_usage"]["output_tokens"] for row in counted
                                 if isinstance(row["all_attempt_usage"].get("output_tokens"), int)),
            "total_provider_tokens": sum(values) if values else None,
            "model_calls": sum(row["all_attempt_usage"]["api_calls"] for row in counted
                               if isinstance(row["all_attempt_usage"].get("api_calls"), int)),
            "memory_tool_calls": sum(sum((row.get("memory_tool_calls") or {}).values()) for row in rows),
            "question_execution_seconds": round(question_seconds, 2),
            "compaction_preparation_seconds": round(compaction_seconds, 2),
            "total_execution_seconds": round(question_seconds + compaction_seconds, 2),
            "average_tokens_per_question": (sum(values) / len(values) if values else None),
            "median_tokens_per_question": (statistics.median(values) if values else None),
            "correct_question_ids": [row["question_id"] for row in rows if row.get("answer_correct") is True],
        }
        summaries[architecture]["tokens_per_correct_answer"] = (
            summaries[architecture]["total_provider_tokens"] / correct
            if correct and summaries[architecture]["total_provider_tokens"] is not None else None
        )
        summaries[architecture]["provider_failures"] = sum(
            row.get("completed") is not True for row in rows)
    payload["aggregate"] = summaries
    by_id = {arch: {row["question_id"]: row for row in payload["rows"] if row["architecture"] == arch}
             for arch in ("A", "B")}
    payload["matched_questions"] = [question_id for question_id in by_id["A"].keys() & by_id["B"].keys()
                                    if by_id["A"][question_id].get("completed") is True
                                    and by_id["B"][question_id].get("completed") is True]


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume-from", type=Path)
    parser.add_argument("--question-timeout-seconds", type=int, default=TIMEOUT_SECONDS)
    parser.add_argument("--max-iterations", type=int, default=MAX_ITERATIONS)
    parser.add_argument("--question-ids", nargs="+", help="run only these canonical synthetic question IDs")
    parser.add_argument("--architectures", nargs="+", choices=("A", "B"), default=("A", "B"),
                        help="run only selected benchmark architectures")
    parser.add_argument("--include-synthetic-query-text", action="store_true",
                        help="opt in to retaining raw query text for this fixed synthetic memory fixture")
    parser.add_argument("--retrieval-guidance-variant", choices=("control", "clarified", "complete", "short", "noverify"),
                        help="opt in to an isolated benchmark-only memd guidance variant")
    parser.add_argument("--snapshot-guidance-variant", choices=("control", "clarified", "complete"), default="clarified",
                        help="benchmark-only compact snapshot guidance; defaults to production wording")
    parser.add_argument("--snapshot-presentation-variant",
                        choices=("production", "json", "plain", "compact_readable", "compact_readable_sources"),
                        default="production",
                        help="benchmark-only compact snapshot serializer; compact_readable reselects within the same budget")
    parser.add_argument("--snapshot-token-budget", type=int, default=800,
                        help="compact snapshot budget written to the memd arm's profile")
    parser.add_argument("--single-tool", action="store_true",
                        help="memd arm: a complete compact list replaces memd_memory")
    parser.add_argument("--compact-list", choices=("on", "off"), default="on",
                        help="off leaves the memd arm on the usual frozen memory block; "
                             "later writes are then not delivered")
    parser.add_argument("--task-prompt", choices=("baseline", "question_only"), default="baseline",
                        help="question_only sends the bare question to both systems")
    parser.add_argument("--isolate-lineage-questions", action="store_true",
                        help="prepare a separate compacted lineage for every after-compaction question")
    parser.add_argument("--stale-questions", action="store_true",
                        help="add questions whose snapshot value is corrected after the snapshot")
    parser.add_argument("--distractors", type=int, default=0,
                        help="add this many facts about other projects before the snapshot")
    parser.add_argument("--memory-action-guidance-variant", choices=("control", "clarified"),
                        help="opt in to an isolated benchmark-only recall/history action description")
    parser.add_argument("--diagnostic-conditions", nargs="+",
                        choices=("baseline", "snapshot_fact", "snapshot_partial", "snapshot_compact",
                                 "recall_only", "short_prompt"),
                        help="run randomized copies of each selected question with one condition per entry")
    parser.add_argument("--diagnostic-seed", type=int, default=314159,
                        help="seed used to randomize diagnostic trial order")
    parser.add_argument("--provider-smoke-timeout-seconds", type=int, default=300,
                        help="timeout for the one fresh provider smoke request before this benchmark run")
    parser.add_argument("--capture-synthetic-model-request", action="store_true",
                        help="retain exact request and tool results for this synthetic fixture only")
    parser.add_argument("--preflight-only", action="store_true",
                        help="verify isolated fixture and real compaction paths without model requests")
    args = parser.parse_args()
    if args.question_timeout_seconds < 1 or args.max_iterations < 1 or args.provider_smoke_timeout_seconds < 1:
        parser.error("question, provider-smoke, and iteration limits must be positive")

    if not BASELINE.is_dir() or not UPSTREAM_PY.is_file() or not FORK_PY.is_file():
        raise SystemExit("Original Hermes checkout or benchmark Python environment is unavailable")
    for required in (ROOT / "memd/target-gnu/release/memd.exe",
                    ROOT / "memd/models/all-MiniLM-L6-v2/model.onnx",
                    ROOT / "memd/onnxruntime/onnxruntime-win-x64-1.31.0/lib/onnxruntime.dll"):
        if not required.exists():
            # The ONNX package directory can vary by pinned runtime release; verify the
            # configured artifact used by pilot_prepare rather than guessing a substitute.
            from pilot_prepare import ORT
            if required.name == "onnxruntime.dll" and ORT.is_file():
                continue
            raise SystemExit(f"Required real Rust/embedding artifact is unavailable: {required}")

    raw_dataset = DATASET.read_bytes()
    dataset_hash = hashlib.sha256(raw_dataset).hexdigest()
    fixture = json.loads(raw_dataset)
    questions = fixture["questions"]
    tasks_to_run = questions
    if args.question_ids:
        unknown = set(args.question_ids) - {row["id"] for row in questions} - ({"S-01", "S-02", "S-03"} if args.stale_questions else set())
        if unknown:
            parser.error(f"unknown canonical question IDs: {', '.join(sorted(unknown))}")
        tasks_to_run = [row for row in questions if row["id"] in set(args.question_ids)]
    if args.diagnostic_conditions:
        if set(args.architectures) != {"B"}:
            parser.error("diagnostic conditions require an architecture-B run")
        import random
        diagnostic_tasks = []
        occurrences = {}
        for condition in args.diagnostic_conditions:
            for base_task in tasks_to_run:
                key = (base_task["id"], condition)
                occurrences[key] = occurrences.get(key, 0) + 1
                diagnostic_tasks.append({**base_task, "diagnostic_condition": condition,
                                          "diagnostic_repetition": occurrences[key]})
        random.Random(args.diagnostic_seed).shuffle(diagnostic_tasks)
        tasks_to_run = diagnostic_tasks
    if args.capture_synthetic_model_request:
        from retrieval_guidance import allows_synthetic_diagnostic_capture
        if not all(allows_synthetic_diagnostic_capture(fixture, row.get("id"))
                   for row in questions):
            parser.error("exact model-request capture is restricted to canonical synthetic questions")
    memory_rows = fixture["memory_records"]
    if args.stale_questions:
        # A listed value is corrected after the snapshot is built: does the agent notice?
        stale = (
            ("S-01", "Atlas preview API port", "Fact: Atlas preview API listens on port 7318.",
             "Correction: Atlas preview API now listens on port 7460.", "7460",
             "What port does the Atlas preview API currently use?"),
            ("S-02", "Borealis region", "Fact: Borealis production region is eu-north-1.",
             "Correction: Borealis production region is now ap-south-2.", "ap-south-2",
             "Which production region does Borealis use now?"),
            ("S-03", "notification cap", "Constraint: notification batches are capped at 17 devices per wave.",
             "Correction: notification batches are now capped at 25 devices per wave.", "25",
             "What is the latest notification batch cap per wave?"),
        )
        for number, (qid, label, _, correction, expected, question) in enumerate(stale, 1):
            record_id = f"stale-late-{number}"
            memory_rows = memory_rows + [{"id": record_id, "scope": label, "phase": "after_context",
                                          "content": correction, "importance": 0.95}]
            questions = questions + [{"id": qid, "category": "stale_update", "question": question,
                                      "expected": expected, "accepted": [expected],
                                      "required_memory_ids": [record_id], "retrieval_required": True}]
        tasks_to_run = questions if not args.question_ids else [
            row for row in questions if row["id"] in set(args.question_ids)]
    if args.distractors:
        sys.path.insert(0, str(HERE / "stage0"))
        from run_stage0 import other_projects
        memory_rows = memory_rows + [{**row, "scope": "other project"} for row in other_projects()[:args.distractors]]
    legacy_records = [_memory_record(row) for row in memory_rows if row["phase"] != "lineage_a"]
    rust_seed_records = [_memory_record(row) for row in memory_rows if row["phase"] == "before_context"]
    records_by_id = {row["id"]: _memory_record(row) for row in memory_rows}
    RESULTS.mkdir(parents=True, exist_ok=True)
    fixture_files = {}
    fixture_tag = (f"-guidance-{args.retrieval_guidance_variant}-snapshot-{args.snapshot_guidance_variant}-{uuid.uuid4().hex[:8]}"
                   if args.retrieval_guidance_variant else "")
    for arm, selected in (("A", legacy_records), ("B", rust_seed_records)):
        fixture_files[arm] = RESULTS / f"completion-memory-fixture-{arm}{fixture_tag}.jsonl"
        fixture_files[arm].write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in selected),
                                      encoding="utf-8")

    checkpoint_path = args.resume_from or RESULTS / "completion-benchmark-latest.json"
    smoke_path = RESULTS / "model-recall-smoke-latest.json"
    previous = _load_checkpoint(args.resume_from, dataset_hash) if args.resume_from else {"rows": []}
    fixture_hashes = {
        arm: hashlib.sha256(path.read_bytes()).hexdigest() for arm, path in fixture_files.items()
    }
    # Lineage preparation always creates a compact list, which a resumed session would keep.
    if args.compact_list == "off" and any(_lineage_group(task, memory_rows) for task in tasks_to_run):
        parser.error("--compact-list off cannot run compacted-lineage questions; select them out")
    if args.resume_from:
        run_id = previous.get("run_id")
        output_dir = Path(previous.get("output_dir", ""))
        if not run_id or not output_dir.is_dir():
            raise ValueError("checkpoint is missing its original run ID or artifact directory; refusing to resume")
        # Resumed work gets a distinct smoke receipt; never replace the shared
        # latest receipt or another historical run's provider evidence.
        smoke_path = RESULTS / f"model-recall-smoke-resume-{run_id}.json"
    else:
        run_id = "completion-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:8]
        output_dir = RESULTS / run_id
        output_dir.mkdir()
        if args.retrieval_guidance_variant:
            checkpoint_path = RESULTS / f"completion-benchmark-guidance-{args.retrieval_guidance_variant}-{run_id}.json"
            smoke_path = RESULTS / f"model-recall-smoke-guidance-{args.retrieval_guidance_variant}-{run_id}.json"
    rows = previous.get("rows", [])
    smoke_history = previous.get("provider_smoke_history") or (
        [previous["provider_smoke"]] if previous.get("provider_smoke") else [])
    payload = {
        "schema_version": 1, "status": "running", "run_id": run_id,
        "provider": "openai-codex", "model": "gpt-6-luna", "authentication": "existing Codex OAuth",
        "task_prompt": args.task_prompt, "isolated_lineage_questions": args.isolate_lineage_questions,
        "baseline_checkout": str(BASELINE), "baseline_python": str(UPSTREAM_PY),
        "fork_checkout": str(ROOT), "fork_python": str(FORK_PY),
        "dataset_sha256": dataset_hash, "dataset_question_count": len(questions),
        "fixture_records": len(memory_rows), "legacy_seed_sha256": hashlib.sha256(fixture_files["A"].read_bytes()).hexdigest(),
        "rust_initial_seed_sha256": hashlib.sha256(fixture_files["B"].read_bytes()).hexdigest(),
        "smoke_receipt": str(smoke_path),
        "order": "dataset order; odd-index questions B then A, even-index A then B",
        "cumulative_token_cap": None, "question_timeout_seconds": args.question_timeout_seconds,
        "max_agent_iterations": args.max_iterations, "maximum_provider_retries": MAX_PROVIDER_RETRIES,
        "provider_smoke_timeout_seconds": args.provider_smoke_timeout_seconds,
        "diagnostic_conditions": [task.get("diagnostic_condition") for task in tasks_to_run
                                  if task.get("diagnostic_condition")],
        "retrieval_guidance_variant": args.retrieval_guidance_variant or "control",
        "snapshot_guidance_variant": args.snapshot_guidance_variant,
        "snapshot_presentation_variant": args.snapshot_presentation_variant,
        "snapshot_token_budget": args.snapshot_token_budget,
        "compact_list": args.compact_list,
        "single_tool_when_complete": args.single_tool,
        "stale_questions": args.stale_questions, "distractors": args.distractors,
        "worker_cwd_policy": "shared empty temporary directory across selected architectures",
        "memory_action_guidance_variant": args.memory_action_guidance_variant or "production",
        "exact_synthetic_model_request_capture": args.capture_synthetic_model_request,
        "architectures": {
            "A": "Original Hermes checkout; native MEMORY.md/USER.md; no Rust provider/plugin",
            "B": "Harmes fork; Rust MemCoreEngine SQLite; compact initial context (see snapshot_token_budget); memd_memory available",
        },
        "toolset_policy": "memory only; terminal/file/browser tools must be absent",
        "memory_trace_mode": "synthetic query text enabled" if args.include_synthetic_query_text else "privacy-preserving",
        "fixture_sha256": fixture_hashes,
        "provider_smoke_history": smoke_history,
        "superseded_rows_due_fixture_gap": previous.get("superseded_rows_due_fixture_gap", []),
        "superseded_rows_reason": previous.get("superseded_rows_reason"),
        "superseded_rows_due_sampler_timeout": previous.get("superseded_rows_due_sampler_timeout", []),
        "superseded_timeout_reason": previous.get("superseded_timeout_reason"),
        "rows": rows, "output_dir": str(output_dir),
    }
    def git_head(path: Path) -> str | None:
        try:
            return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"],
                                  check=True, capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
    payload["git_commits"] = {"baseline": git_head(BASELINE), "fork": git_head(ROOT)}
    _checkpoint(checkpoint_path, payload)

    # Run one fresh, separately accounted OAuth request before this batch's questions.
    try:
        smoke_process = subprocess.run(
            [sys.executable, str(HERE / "model_eval_smoke.py"), "--output", str(smoke_path)], cwd=ROOT,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=args.provider_smoke_timeout_seconds,
        )
        smoke = json.loads(smoke_path.read_text(encoding="utf-8")) if smoke_path.is_file() else {}
        smoke_attempt = {
            "return_code": smoke_process.returncode,
            "status": smoke.get("status"), "provider": smoke.get("provider"),
            "model": smoke.get("model"), "auth_source": smoke.get("auth_source"),
            "usage": smoke.get("usage"),
            "stderr_tail": smoke_process.stderr[-1200:],
        }
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        smoke = {}
        smoke_attempt = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:1200]}
    payload["provider_smoke"] = smoke_attempt
    payload["provider_smoke_history"].append(smoke_attempt)
    if not (smoke_attempt.get("return_code") == 0 and smoke.get("status") == "pass"
            and smoke.get("provider") == "openai-codex" and smoke.get("model") == "gpt-6-luna"):
        payload.update(status="blocked_provider_smoke", questions_attempted=0)
        _checkpoint(checkpoint_path, payload)
        return 2
    payload["smoke_receipt"] = str(smoke_path)
    _checkpoint(checkpoint_path, payload)

    with tempfile.TemporaryDirectory(prefix="hermes-completion-bench-") as temp:
        temp_root = Path(temp)
        neutral_worker_cwd = temp_root / "neutral-worker-cwd"
        neutral_worker_cwd.mkdir()
        oauth_home = temp_root / "oauth-home"
        local_appdata = temp_root / "local-appdata"
        oauth_home.mkdir()
        local_appdata.mkdir()
        os.environ["HERMES_HOME"] = str(oauth_home)
        os.environ["HERMES_RUNTIME_DIR"] = str(oauth_home / "runtime")
        os.environ["LOCALAPPDATA"] = str(local_appdata)
        os.environ["HERMES_EVAL_MAX_ITERATIONS"] = str(args.max_iterations)

        from hermes_cli.auth import _save_codex_tokens
        from hermes_cli.auth_codex import _import_codex_cli_tokens
        oauth = _import_codex_cli_tokens()
        if not oauth:
            payload.update(status="blocked_auth_unavailable")
            _checkpoint(checkpoint_path, payload)
            return 2
        _save_codex_tokens(oauth)

        import pilot_prepare
        import run_pilot_live
        # pilot_prepare may already be imported with the real LOCALAPPDATA; keep profiles temporary.
        pilot_prepare.PROFILES = local_appdata / "hermes" / "profiles"
        pilot_prepare.PROFILES.mkdir(parents=True, exist_ok=True)
        pilot_prepare.BASELINE = BASELINE
        pilot_prepare.UPSTREAM_PY = UPSTREAM_PY
        pilot_prepare.FORK_PY = FORK_PY
        run_pilot_live.BASELINE = BASELINE
        run_pilot_live.UPSTREAM_PY = UPSTREAM_PY
        run_pilot_live.FORK_PY = FORK_PY
        run_pilot_live.ROOT = ROOT

        # Exercise both native seed paths before any provider request. The baseline
        # contains every non-lineage fact; memd starts with durable pre-context facts,
        # while dynamic-only records are acknowledged after its frozen snapshot.
        preflight = {}
        for architecture, selected in (("A", legacy_records), ("B", rust_seed_records)):
            home = pilot_prepare.PROFILES / f"preflight-{architecture}-{uuid.uuid4().hex[:8]}"
            source = BASELINE if architecture == "A" else ROOT
            python = UPSTREAM_PY if architecture == "A" else FORK_PY
            receipt = pilot_prepare.seed(source, python, home, architecture, selected,
                                         data_path=fixture_files[architecture])
            if receipt.get("coverage_verified") is not True:
                raise SystemExit(f"{architecture} memory fixture coverage check failed: {receipt!r}")
            if architecture == "B":
                config_path = home / "config.yaml"
                config_path.write_text(config_path.read_text(encoding="utf-8") +
                                       f"\n  compact_initial_context:\n    enabled: true\n    token_budget: {args.snapshot_token_budget}\n"
                                       + ("    single_tool_when_complete: true\n" if args.single_tool else ""),
                                       encoding="utf-8")
            lineage_task = next(task for task in questions if task["category"] == "cross_lineage_learning")
            helper_output = output_dir / f"preflight-lineage-{architecture}.json"
            helper_env = os.environ.copy()
            helper_env["HERMES_HOME"] = str(home)
            helper_env["HERMES_RUNTIME_DIR"] = str(home / "runtime")
            helper_env["PATH"] = str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + helper_env.get("PATH", "")
            helper_command = [str(python), str(HERE / "prepare_lineage_question.py"), "--architecture", architecture,
                              "--source-root", str(source), "--home", str(home),
                              "--decision", lineage_task["lineage_a_message"], "--output", str(helper_output)]
            if architecture == "B" and args.snapshot_presentation_variant != "production":
                helper_command += ["--snapshot-presentation", args.snapshot_presentation_variant]
            if architecture == "B":
                helper_command += ["--snapshot-token-budget", str(args.snapshot_token_budget)]
                helper_command += ["--single-tool"] if args.single_tool else []
            try:
                helper = subprocess.run(
                    helper_command,
                    cwd=source, env=helper_env, capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=120,
                )
            finally:
                if architecture == "B":
                    _stop_profile_daemon(run_pilot_live, home)
            if helper.returncode:
                raise SystemExit(f"{architecture} real Hermes compaction preflight failed: {helper.stderr[-1500:]}")
            lineage_receipt = json.loads(helper_output.read_text(encoding="utf-8"))
            if architecture == "B" and not (
                lineage_receipt.get("lineage_rotated") is True
                and (lineage_receipt.get("extraction_receipt") or {}).get("status") == "complete"
                and lineage_receipt.get("write_precedes_child_context") is True
                and "HNSW" in (lineage_receipt.get("child_snapshot") or {}).get("context_text", "")
            ):
                raise SystemExit(f"Rust lineage compaction preflight failed its persistence/snapshot checks: {lineage_receipt!r}")
            receipt["lineage_compaction_preflight"] = {
                "lineage_rotated": lineage_receipt.get("lineage_rotated"),
                "extraction_status": (lineage_receipt.get("extraction_receipt") or {}).get("status"),
                "write_precedes_child_context": lineage_receipt.get("write_precedes_child_context"),
                "decision_in_child_snapshot": "HNSW" in (lineage_receipt.get("child_snapshot") or {}).get("context_text", ""),
                "summary_contains_decision": lineage_receipt.get("summary_contains_decision"),
            }
            preflight[architecture] = receipt
            if architecture == "B":
                import psutil
                if pid := run_pilot_live.daemon_for(home):
                    try:
                        daemon = psutil.Process(pid)
                        daemon.terminate()
                        daemon.wait(timeout=10)
                    except psutil.Error:
                        pass
        payload["fixture_preflight"] = preflight
        payload["memory_coverage_equivalence"] = {
            "legacy_native_snapshot_ids": [row["id"] for row in legacy_records],
            "rust_initial_context_candidate_ids": [row["id"] for row in rust_seed_records],
            "rust_dynamic_fact_ids": [row["id"] for row in memory_rows if row["phase"] == "after_context"],
            "lineage_fact_ids_reserved_for_real_compaction": [row["id"] for row in memory_rows if row["phase"] == "lineage_a"],
            "seed_paths_verified": True,
        }
        _checkpoint(checkpoint_path, payload)
        if args.preflight_only:
            payload["status"] = "preflight_passed"
            _checkpoint(checkpoint_path, payload)
            return 0

        def benchmark_task_key(task_id, architecture, condition=None, repetition=None):
            if condition is not None:
                return (task_id, architecture, condition, repetition)
            return (task_id, architecture)

        finished = {benchmark_task_key(row["question_id"], row["architecture"],
                                       row.get("diagnostic_condition"),
                                       row.get("diagnostic_repetition"))
                    for row in rows if row.get("completed") is True or row.get("final_failure") is True}
        completed_ids = set(finished)
        required_lineages = set()
        for task in questions:
            group = _lineage_group(task, memory_rows)
            if not group:
                continue
            for architecture in args.architectures:
                condition = task.get("diagnostic_condition")
                repetition = task.get("diagnostic_repetition")
                if benchmark_task_key(task["id"], architecture, condition, repetition) in finished:
                    continue
                if any((prior["id"], architecture) in completed_ids
                       and _lineage_group(prior, memory_rows) == group for prior in questions):
                    required_lineages.add(f"{architecture}:{group}")
        if args.resume_from and args.isolate_lineage_questions:
            raise ValueError("--resume-from does not support --isolate-lineage-questions")
        lineage_state = (_restore_lineage_state(previous, fixture_hashes, required_lineages)
                         if args.resume_from else {})
        for question_index, task in enumerate(tasks_to_run):
            architecture_order = (("B", "A") if question_index % 2 == 0 else ("A", "B"))
            condition = task.get("diagnostic_condition")
            repetition = task.get("diagnostic_repetition")
            for architecture in (item for item in architecture_order if item in args.architectures):
                if benchmark_task_key(task["id"], architecture, condition, repetition) in finished:
                    continue
                question_deadline = time.monotonic() + args.question_timeout_seconds
                records_for_arm = rust_seed_records if architecture == "B" else legacy_records
                # Dynamic-only evidence is made durable only after B's immutable snapshot
                # has been created. A receives the same complete factual fixture in its
                # native prompt snapshots, as the original architecture does.
                group = _lineage_group(task, memory_rows)
                lineage_name = (f"{group}-{task['id']}" if group and args.isolate_lineage_questions
                                else group)
                lineage_key = (architecture, lineage_name) if group else None
                existing_lineage = lineage_state.get(lineage_key) if lineage_key else None
                setup_failure = None
                if existing_lineage and existing_lineage.get("phase") != "seeding":
                    home = existing_lineage["home"]
                    receipt = {"lineage_preparation": "reused",
                               "parent_session_id": existing_lineage.get("parent_session_id")}
                else:
                    if existing_lineage:
                        home = existing_lineage["home"]
                        if home.exists():
                            raise ValueError(
                                f"profile seeding for {architecture}:{group} was interrupted; "
                                f"refusing to reuse or replace partial profile {home}"
                            )
                    else:
                        case_id = f"{question_index:02d}-{task['id']}-{architecture}-{uuid.uuid4().hex[:6]}"
                        home = pilot_prepare.PROFILES / case_id
                        if lineage_key:
                            existing_lineage = {
                                "home": home, "phase": "seeding",
                                "parent_session_id": f"eval-parent-{uuid.uuid4().hex}",
                            }
                            lineage_state[lineage_key] = existing_lineage
                            _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)
                    try:
                        receipt = pilot_prepare.seed(
                            BASELINE if architecture == "A" else ROOT,
                            UPSTREAM_PY if architecture == "A" else FORK_PY,
                            home, architecture, records_for_arm, data_path=fixture_files[architecture],
                            timeout_seconds=_remaining_seconds(question_deadline),
                        )
                    except subprocess.TimeoutExpired:
                        setup_failure = {"failure": "question_timeout", "stage": "profile_seed"}
                        receipt = {"lineage_preparation": "failed", **setup_failure}
                        if lineage_key:
                            existing_lineage.update({"phase": "failed", "preparation_failure": setup_failure})
                            _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)
                    except Exception as exc:
                        setup_failure = {"failure": "profile_seed_failed", "exception_class": type(exc).__name__}
                        receipt = {"lineage_preparation": "failed", **setup_failure}
                        if lineage_key:
                            existing_lineage.update({"phase": "failed", "preparation_failure": setup_failure})
                            _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)
                    if setup_failure is None and architecture == "B" and args.compact_list == "on":
                        cfg = home / "config.yaml"
                        text = cfg.read_text(encoding="utf-8")
                        text += f"\n  compact_initial_context:\n    enabled: true\n    token_budget: {args.snapshot_token_budget}\n"
                        text += "    single_tool_when_complete: true\n" if args.single_tool else ""
                        cfg.write_text(text, encoding="utf-8")
                    if lineage_key and setup_failure is None:
                        existing_lineage["phase"] = "seeded"
                        lineage_state[lineage_key] = existing_lineage
                        _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)

                resume_session_id = None
                lineage_receipt = None
                if group:
                    # Each scenario group shares one real child lineage per architecture.
                    # This covers both new project decisions and the confirmed Atlas
                    # correction, introduced in Lineage A before actual Hermes compaction.
                    state = lineage_state[lineage_key]
                    lineage_home = state["home"]
                    lineage_output = Path(state.get("lineage_output") or
                                          (output_dir / f"lineage-{architecture}-{lineage_name}.json"))
                    if state.get("phase") != "prepared" and not state.get("preparation_failure"):
                        if state.get("phase") == "compaction_in_progress" and not lineage_output.is_file():
                            if state.get("pre_compaction_database_identity") != _database_identity(
                                    lineage_home, architecture):
                                raise ValueError(
                                    f"lineage {architecture}:{lineage_name} changed during interrupted compaction "
                                    "without a durable receipt; refusing to create a replacement lineage"
                                )
                        if state.get("phase") == "compaction_in_progress" and lineage_output.is_file():
                            lineage_receipt = json.loads(lineage_output.read_text(encoding="utf-8"))
                            helper = None
                            prep_failure = None
                        else:
                            state["phase"] = "compaction_in_progress"
                            state["lineage_output"] = str(lineage_output)
                            state["pre_compaction_database_identity"] = _database_identity(
                                lineage_home, architecture)
                            _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)
                        helper_env = os.environ.copy()
                        helper_env["HERMES_HOME"] = str(lineage_home)
                        helper_env["HERMES_RUNTIME_DIR"] = str(lineage_home / "runtime")
                        helper_env["PATH"] = str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + helper_env.get("PATH", "")
                        helper_command = [str(UPSTREAM_PY if architecture == "A" else FORK_PY),
                                          str(HERE / "prepare_lineage_question.py"),
                                          "--architecture", architecture,
                                          "--source-root", str(BASELINE if architecture == "A" else ROOT),
                                          "--home", str(lineage_home),
                                          "--decision", _lineage_message(task, memory_rows),
                                          "--output", str(lineage_output),
                                          "--parent-session-id", state["parent_session_id"]]
                        if architecture == "B" and args.snapshot_presentation_variant != "production":
                            helper_command += ["--snapshot-presentation", args.snapshot_presentation_variant]
                        if architecture == "B":
                            helper_command += ["--snapshot-token-budget", str(args.snapshot_token_budget)]
                            helper_command += ["--single-tool"] if args.single_tool else []
                        for flag, value in (
                                ("--retrieval-guidance-variant", args.retrieval_guidance_variant),
                                ("--memory-action-guidance-variant", args.memory_action_guidance_variant)):
                            if architecture == "B" and value:
                                helper_command += [flag, value]
                        if lineage_receipt is None:
                            try:
                                helper = subprocess.run(
                                    helper_command,
                                    cwd=BASELINE if architecture == "A" else ROOT, env=helper_env,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                                    timeout=min(120, _remaining_seconds(question_deadline)),
                                )
                            except subprocess.TimeoutExpired as exc:
                                helper = None
                                prep_failure = {"failure": "lineage_compaction_timeout",
                                                "timeout_seconds": 120,
                                                "stdout": str(exc.stdout or "")[-1000:],
                                                "stderr": str(exc.stderr or "")[-1000:]}
                            else:
                                prep_failure = {"failure": "lineage_compaction_failed",
                                                "return_code": helper.returncode,
                                                "stderr": helper.stderr[-1500:]}
                            if helper is None or helper.returncode != 0:
                                state["phase"] = "failed"
                                state["preparation_failure"] = prep_failure
                                _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)
                            else:
                                lineage_receipt = json.loads(lineage_output.read_text(encoding="utf-8"))
                        if state.get("phase") == "failed":
                            pass
                        else:
                            child_id = lineage_receipt.get("child_session_id")
                            if architecture == "B" and not (
                                child_id and lineage_receipt.get("lineage_rotated") is True
                                and (lineage_receipt.get("extraction_receipt") or {}).get("status") == "complete"
                                and lineage_receipt.get("write_precedes_child_context") is True
                            ):
                                state["phase"] = "failed"
                                state["preparation_failure"] = {
                                    "failure": "lineage_invariant_failed", "receipt": lineage_receipt}
                            else:
                                state.update({"phase": "prepared", "session_id": child_id,
                                              "parent_session_id": lineage_receipt.get("parent_session_id"),
                                              "receipt": lineage_receipt,
                                              "preparation_failure": None})
                                snapshot_text = (lineage_receipt.get("child_snapshot") or {}).get("context_text", "")
                                payload.setdefault("lineage_preparations", {})[
                                    f"{architecture}:{lineage_name}"] = {
                                    "parent_session_id": state["parent_session_id"],
                                    "child_session_id": child_id,
                                    "group": group,
                                    "lineage_rotated": lineage_receipt.get("lineage_rotated"),
                                    "extraction_receipt": lineage_receipt.get("extraction_receipt"),
                                    "write_precedes_child_context": lineage_receipt.get("write_precedes_child_context"),
                                    "summary_contains_decision": lineage_receipt.get("summary_contains_decision"),
                                    "child_snapshot": lineage_receipt.get("child_snapshot"),
                                    "expected_fact_in_child_snapshot": (
                                        "HNSW" in snapshot_text if group == "cross_lineage_learning"
                                        else "atlas-stage-08" in snapshot_text
                                    ),
                                    "compaction_elapsed_ms": lineage_receipt.get("compaction_elapsed_ms"),
                                    "model_calls_during_compaction": 0,
                                }
                                _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)
                    state = lineage_state[lineage_key]
                    if state.get("session_id"):
                        home = state["home"]
                        resume_session_id = state["session_id"]
                        receipt = {"lineage_preparation": "complete",
                                   "parent_session_id": state["parent_session_id"]}
                        lineage_receipt = state["receipt"]
                    else:
                        receipt = {"lineage_preparation": "failed",
                                   **state.get("preparation_failure", {})}
                        lineage_receipt = state.get("preparation_failure")
                        setup_failure = state.get("preparation_failure") or setup_failure

                required_id = (task.get("required_memory_ids") or [None])[0]
                late_record = records_by_id.get(required_id) if architecture == "B" else None
                if late_record and next(row for row in memory_rows if row["id"] == required_id)["phase"] == "after_context":
                    late_file = output_dir / f"late-{case_id}.json"
                    late_file.write_text(json.dumps(late_record, ensure_ascii=False), encoding="utf-8")
                    os.environ["HERMES_EVAL_POST_CONTEXT_MEMORY"] = str(late_file)
                else:
                    os.environ.pop("HERMES_EVAL_POST_CONTEXT_MEMORY", None)

                task_for_agent = {
                    "id": task["id"], "question": task["question"],
                    "answer": task.get("expected") or "", "source_id": required_id,
                    "requires_memory": bool(task.get("required_memory_ids")),
                }
                attempts = []
                for retry in range(MAX_PROVIDER_RETRIES + 1):
                    started = time.monotonic()
                    try:
                        if setup_failure:
                            result = _timeout_result()
                            is_timeout = setup_failure.get("failure") in {
                                "question_timeout", "lineage_compaction_timeout"}
                            result["failure_type"] = "QuestionTimeout" if is_timeout else "PreparationFailure"
                            result["failure_stage"] = setup_failure.get("stage") or setup_failure.get("failure")
                            result["process_measurement"]["timed_out"] = is_timeout
                            if not is_timeout:
                                result["process_measurement"]["usage_status"] = "unknown_preparation_failure"
                        else:
                            result = run_pilot_live.run_one(
                                architecture, task_for_agent, home, output_dir / "workers", retry + 1, False,
                                trace_memory_tools=True,
                                timeout_seconds=_remaining_seconds(question_deadline),
                                resume_session_id=resume_session_id,
                                benchmark_run_id=run_id,
                                include_synthetic_query_text=args.include_synthetic_query_text,
                                retrieval_guidance_variant=args.retrieval_guidance_variant,
                                snapshot_guidance_variant=args.snapshot_guidance_variant,
                                worker_cwd=neutral_worker_cwd,
                                memory_action_guidance_variant=(
                                    "recall_only" if condition == "recall_only"
                                    else args.memory_action_guidance_variant),
                                snapshot_condition=(
                                    "atlas_visible" if condition == "snapshot_fact" else
                                    "explicit_partial" if condition == "snapshot_partial" else
                                    "compact_readable" if condition == "snapshot_compact" else
                                    args.snapshot_presentation_variant if architecture == "B"
                                    and args.snapshot_presentation_variant != "production" else "baseline"),
                                task_prompt_variant=("short_retrieval_rule" if condition == "short_prompt"
                                                     else args.task_prompt),
                                capture_synthetic_model_request=args.capture_synthetic_model_request,
                                deadline=question_deadline,
                            )
                    finally:
                        if architecture == "B":
                            _stop_profile_daemon(run_pilot_live, home)
                    answer = result.get("answer") or ""
                    provider_valid = (result.get("provider_matches") is True
                                      and result.get("model_matches") is True)
                    provider_completed = result.get("completed") is True
                    complete = provider_completed and provider_valid
                    correct = _score_for_guidance_variant(answer, task, args.retrieval_guidance_variant) if complete else None
                    use = _usage(result)
                    diagnostic = result.get("diagnostic") or {}
                    schema_names = [row.get("function", {}).get("name") for row in
                                    diagnostic.get("outbound_tool_schemas", []) if isinstance(row, dict)]
                    forbidden = {"terminal", "read_file", "write_file", "patch", "browser_navigate", "web_search"}
                    row = {
                        "question_id": task["id"], "category": task["category"],
                        "diagnostic_condition": task.get("diagnostic_condition"),
                        "diagnostic_repetition": task.get("diagnostic_repetition"),
                        "architecture": architecture, "attempt": retry + 1, "benchmark_run_id": run_id,
                        "expected_answer": task.get("expected"), "actual_answer": answer,
                        "answer_correct": correct, "completed": complete,
                        "score_version": "deterministic_v4" if args.retrieval_guidance_variant else "deterministic_v3",
                        "snapshot_guidance_variant": args.snapshot_guidance_variant,
                        "snapshot_presentation_variant": args.snapshot_presentation_variant,
                        "memory_action_guidance_variant": (
                            "recall_only" if condition == "recall_only"
                            else args.memory_action_guidance_variant or "production"),
                        "failure_category": _failure_category({**result, "completed": complete,
                                                               "answer_correct": correct}, task, architecture),
                        "provider_completed": provider_completed,
                        "provider": result.get("provider_reported"), "model": result.get("model_reported"),
                        "provider_error": result.get("failure_type") or (result.get("usage") or {}).get("failure"),
                        "retry_count": retry, "usage": use,
                        "provider_usage_receipt": result.get("usage"),
                        "provider_usage_observation": result.get("provider_usage_observation"),
                        "api_calls": ((result.get("usage") or {}).get("all_calls") or {}).get("api_calls"),
                        "memory_tool_calls": result.get("memory_tool_call_counts") or {},
                        "memory_tool_trace": result.get("memory_tool_trace") or [],
                        "worker_artifact_dir": result.get("worker_artifact_dir"),
                        "memory_source_verified": result.get("memory_source_verified"),
                        "compact_initial_context": diagnostic.get("compact_initial_context"),
                        "worker_cwd": diagnostic.get("worker_cwd"),
                        "provider_request_cwd": diagnostic.get("provider_request_cwd"),
                        "native_memory_prompt": diagnostic.get("native_memory_prompt"),
                        "system_id": result.get("session_id"), "lineage_id": result.get("session_id"),
                        "available_tool_names": diagnostic.get("tool_surface", {}).get("available_tool_names", []),
                        "outbound_tool_schemas": diagnostic.get("outbound_tool_schemas", []),
                        "retrieval_guidance": diagnostic.get("retrieval_guidance"),
                        "synthetic_model_tool_calls": diagnostic.get("synthetic_memory_tool_calls", []),
                        "forbidden_tools_present": sorted(forbidden.intersection(schema_names)),
                        "seed_receipt": receipt, "execution_seconds": round(time.monotonic() - started, 3),
                        "task_completion_ms": result.get("task_completion_ms"),
                        "retrieval_latency_ms": result.get("retrieval_latency_ms"),
                        "memory_context_tokens": result.get("memory_context_tokens"),
                        "process_measurement": result.get("process_measurement"),
                        "dynamic_record_injected": (diagnostic.get("late_memory_seed") or {}).get("acknowledged", False),
                        "cross_lineage_preparation": lineage_receipt,
                        "lineage_group": group,
                        "resumed_child_session": resume_session_id,
                    }
                    if isinstance(lineage_receipt, dict) and lineage_receipt.get("events"):
                        child_events = [event for event in lineage_receipt["events"]
                                        if event.get("session_id") == resume_session_id]
                        starts = [event["time"] for event in child_events
                                  if event.get("event") == "context_generation_start"]
                        ends = [event["time"] for event in child_events
                                if event.get("event") == "context_generation_complete"]
                        row["child_context_generation_ms"] = (
                            round((ends[0] - starts[0]) * 1000, 2) if starts and ends else None)
                    attempts.append(row)
                    if not _retryable(result) or retry >= MAX_PROVIDER_RETRIES:
                        break
                row = attempts[-1]
                row["attempts"] = [dict(attempt) for attempt in attempts]
                row["worker_attempt_artifacts"] = [attempt.get("worker_artifact_dir") for attempt in attempts]
                row["all_attempt_usage"] = {
                    key: sum(item["usage"][key] for item in attempts
                             if isinstance(item.get("usage", {}).get(key), int))
                    if all(isinstance(item.get("usage", {}).get(key), int) for item in attempts)
                    else None
                    for key in ("input_tokens", "cached_input_tokens", "uncached_input_tokens",
                                "output_tokens", "total_tokens", "api_calls")
                }
                row["all_attempt_usage"]["usage_available"] = any(
                    item.get("usage", {}).get("usage_available") is True for item in attempts)
                row["final_failure"] = row.get("completed") is not True
                rows.append(row)
                finished.add(benchmark_task_key(task["id"], architecture, condition, repetition))
                payload["rows"] = rows
                _add_architecture_stats(payload)
                _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)
                if row.get("completed") is True and row.get("forbidden_tools_present"):
                    payload.update(status="stopped_unsafe_tool_surface", stopped_question=task["id"],
                                   stopped_architecture=architecture)
                    _checkpoint(checkpoint_path, payload)
                    return 3
                tool_names = set(row.get("available_tool_names") or [])
                if (row.get("completed") is True and architecture == "B" and "memd_memory" not in tool_names
                        and not args.single_tool):
                    payload.update(status="stopped_memd_tool_missing", stopped_question=task["id"])
                    _checkpoint(checkpoint_path, payload)
                    return 3
                if row.get("completed") is True and architecture == "A" and "memd_memory" in tool_names:
                    payload.update(status="stopped_rust_tool_leaked_into_legacy_arm", stopped_question=task["id"])
                    _checkpoint(checkpoint_path, payload)
                    return 3
                native_blocks = diagnostic.get("native_memory_blocks_injected", 0)
                if (row.get("completed") is True and architecture == "B" and args.compact_list == "on"
                        and native_blocks):
                    payload.update(status="stopped_legacy_memory_prompt_leaked_into_memd_arm",
                                   stopped_question=task["id"])
                    _checkpoint(checkpoint_path, payload)
                    return 3
                if (row.get("completed") is True and architecture == "B" and args.compact_list == "off"
                        and (row.get("compact_initial_context") or not native_blocks)):
                    payload.update(status="stopped_list_off_setup_invalid", stopped_question=task["id"])
                    _checkpoint(checkpoint_path, payload)
                    return 3
                snapshot = row.get("compact_initial_context") or {}
                if (row.get("completed") is True and architecture == "B" and args.compact_list == "on"
                        and (snapshot.get("token_budget") != args.snapshot_token_budget
                             or not isinstance(snapshot.get("token_count"), int)
                             or snapshot["token_count"] > args.snapshot_token_budget)):
                    payload.update(status="stopped_compact_budget_invalid", stopped_question=task["id"])
                    _checkpoint(checkpoint_path, payload)
                    return 3
                print(json.dumps({"question_id": task["id"], "architecture": architecture,
                                  "diagnostic_condition": condition,
                                  "diagnostic_repetition": repetition,
                                  "completed": row["completed"], "correct": row["answer_correct"],
                                  "total_tokens": row["usage"].get("total_tokens"),
                                  "provider": row["provider"], "model": row["model"]}), flush=True)

        payload.update(status="question_set_complete", rows=rows)
        _add_architecture_stats(payload)
        _save_checkpoint(checkpoint_path, payload, lineage_state, fixture_hashes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
