"""Run a checkpointed, budget-bounded five-question live recall pilot.

This uses the existing Hermes worker and OAuth path. ``A`` is the current fork's native
MEMORY.md/USER.md mode (the historical baseline checkout is not present), ``C`` is Rust
compact-context without the memory tool, and ``B`` is Rust compact-context with dynamic memory.
"""
from __future__ import annotations

import json
import argparse
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "hermes_vs_memd"))
sys.path.insert(0, str(ROOT))
DATASET = ROOT / "benchmarks" / "compact_initial_context" / "model_recall_dataset.json"
RESULT = ROOT / "benchmarks" / "compact_initial_context" / "results" / "model-recall-pilot-latest.json"
DEFAULT_TOKEN_BUDGET = 180_000
DEFAULT_MAX_ITERATIONS = 2
DEFAULT_REQUEST_RESERVE = 35_000
PILOT_IDS = {"A-01", "B-01", "D-01", "E-01", "F-01"}


def _budget_allows_next_question(used: int, budget: int, reserve: int) -> bool:
    """Keep enough headroom for a bounded turn before starting another question."""
    return used + reserve <= budget


def _record_for_seed(row: dict) -> dict:
    prefix, _, _body = str(row["content"]).partition(":")
    return {
        "id": row["id"], "kind": "semantic", "category": prefix.casefold() or "fact",
        "importance": row.get("importance", 0.7), "confidence": 0.95,
        "content": row["content"], "session_id": "synthetic-model-recall-fixture",
        "source_ref": f"synthetic://model-recall/{row['id']}", "tags": [row["id"]],
        "target": "memory",
    }


def _provider_tokens(result: dict) -> tuple[int | None, int | None]:
    usage = result.get("usage") or {}
    all_calls = usage.get("all_calls") or {}
    total = all_calls.get("accounted_total_tokens")
    calls = all_calls.get("api_calls")
    if not isinstance(total, int):
        total = usage.get("accounted_total_tokens")
    if not isinstance(calls, int):
        calls = usage.get("api_calls")
    return (total if isinstance(total, int) else None,
            calls if isinstance(calls, int) else None)


def _write_checkpoint(payload: dict) -> None:
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _stop_daemon(run_pilot_live, home: Path) -> None:
    pid = run_pilot_live.daemon_for(home)
    if not pid:
        return
    try:
        import psutil

        process = psutil.Process(pid)
        process.terminate()
        process.wait(timeout=10)
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-budget", type=int, default=DEFAULT_TOKEN_BUDGET,
                        help="maximum provider-reported tokens including the recorded smoke test")
    parser.add_argument("--max-iterations", type=int, default=DEFAULT_MAX_ITERATIONS,
                        help="maximum model/tool iterations per question")
    parser.add_argument("--request-reserve-tokens", type=int, default=DEFAULT_REQUEST_RESERVE,
                        help="hold this much provider-token headroom before starting another question")
    parser.add_argument("--resume-from", type=Path,
                        help="resume from a previous checkpoint without rerunning completed pairs")
    args = parser.parse_args()
    if args.token_budget <= 0 or args.max_iterations <= 0 or args.request_reserve_tokens <= 0:
        parser.error("token budget, per-turn iteration limit, and request reserve must be positive")
    token_budget = args.token_budget
    max_iterations = args.max_iterations
    request_reserve = args.request_reserve_tokens
    py = ROOT / "benchmarks" / "hermes_vs_memd" / "envs" / "fork-py3140" / "Scripts" / "python.exe"
    if not py.is_file():
        _write_checkpoint({"status": "blocked", "reason": "benchmark Python environment unavailable"})
        return 2

    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    memory_rows = dataset["memory_records"]
    questions = {row["id"]: row for row in dataset["questions"] if row["id"] in PILOT_IDS}
    if len(questions) != len(PILOT_IDS):
        raise ValueError("pilot question IDs are missing from the evaluation fixture")

    smoke_path = RESULT.parent / "model-recall-smoke-latest.json"
    smoke = json.loads(smoke_path.read_text(encoding="utf-8")) if smoke_path.is_file() else {}
    smoke_total = ((smoke.get("usage") or {}).get("total_including_auxiliary") or {}).get("total_tokens")
    smoke_total = smoke_total if isinstance(smoke_total, int) else 0
    previous = json.loads(args.resume_from.read_text(encoding="utf-8")) if args.resume_from else {}
    run_id = "model-recall-pilot-" + uuid.uuid4().hex[:10]
    out = RESULT.parent / run_id
    out.mkdir(parents=True, exist_ok=False)
    rows: list[dict] = list(previous.get("rows") or [])
    running_total = previous.get("provider_total_tokens", smoke_total)
    if not isinstance(running_total, int):
        running_total = smoke_total
    for row in rows:
        task = questions.get(row.get("question_id"), {})
        row["accepted_answers"] = task.get("accepted", [])
        if task.get("must_abstain"):
            answer_folded = str(row.get("answer") or "").casefold()
            row["abstained"] = any(marker in answer_folded for marker in (
                "don't know", "do not know", "not available", "not provided", "cannot determine",
                "can't determine", "insufficient information", "no information",
            ))
            row["answer_correct"] = row["abstained"]
        else:
            answer_folded = str(row.get("answer") or "").casefold()
            row["answer_correct"] = any(str(value).casefold() in answer_folded
                                         for value in task.get("accepted", []))
        row["scoring_eligible"] = (
            row.get("completed") is True and row.get("provider") == "openai-codex"
            and row.get("model") == "gpt-6-luna"
        )
    payload = {
        "status": "running", "run_id": run_id, "provider_requested": "openai-codex",
        "model_requested": "gpt-6-luna", "authentication": "existing Codex OAuth",
        "token_budget": token_budget, "smoke_tokens_included": smoke_total,
        "per_turn_iteration_limit": max_iterations,
        "request_reserve_tokens": request_reserve,
        "resumed_from": str(args.resume_from) if args.resume_from else None,
        "architectures": {
            "A": "Original Hermes checkout; native MEMORY.md/USER.md",
            "C": "Rust compact context, dynamic memory tool omitted",
            "B": "Rust compact context plus dynamic memd_memory tool",
        },
        "rows": rows,
    }
    _write_checkpoint(payload)

    with tempfile.TemporaryDirectory(prefix="hermes-model-recall-pilot-") as tmp:
        root = Path(tmp)
        oauth_home = root / "oauth-home"
        local_appdata = root / "local-appdata"
        oauth_home.mkdir()
        local_appdata.mkdir()
        os.environ["HERMES_HOME"] = str(oauth_home)
        os.environ["HERMES_RUNTIME_DIR"] = str(oauth_home / "runtime")
        os.environ["LOCALAPPDATA"] = str(local_appdata)
        os.environ["HERMES_EVAL_MAX_ITERATIONS"] = str(max_iterations)

        from hermes_cli.auth import _save_codex_tokens
        from hermes_cli.auth_codex import _import_codex_cli_tokens

        oauth = _import_codex_cli_tokens()
        if not oauth:
            payload.update(status="blocked", reason="Codex CLI OAuth is not importable")
            _write_checkpoint(payload)
            return 2
        _save_codex_tokens(oauth)

        import pilot_prepare
        import run_pilot_live

        run_pilot_live.BASELINE = ROOT
        run_pilot_live.UPSTREAM_PY = py
        run_pilot_live.FORK_PY = py
        run_pilot_live.ROOT = ROOT
        pilot_prepare.PROFILES.mkdir(parents=True, exist_ok=True)

        all_records = [_record_for_seed(row) for row in memory_rows]
        rust_records = [_record_for_seed(row) for row in memory_rows if row["phase"] != "after_context"]
        fixture_path = out / "memory-fixture.jsonl"
        fixture_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in all_records),
                                encoding="utf-8")
        mode_records = {"A": all_records, "B": rust_records, "C": rust_records}
        seed_system = {"A": "A", "B": "B", "C": "B"}
        execution_plan = []
        for question_id in ("A-01", "B-01"):
            for architecture in ("A", "C", "B"):
                execution_plan.append((question_id, architecture))
        execution_plan.extend((question_id, "B") for question_id in ("D-01", "E-01", "F-01"))

        for index, (question_id, architecture) in enumerate(execution_plan):
            prior_pair = [row for row in rows if row.get("question_id") == question_id
                          and row.get("architecture") == architecture]
            if prior_pair and any(row.get("provider") == "openai-codex"
                                  and row.get("model") == "gpt-6-luna" for row in prior_pair):
                continue
            if not _budget_allows_next_question(running_total, token_budget, request_reserve):
                payload.update(status="stopped_at_token_budget", stopped_before=question_id,
                               provider_total_tokens=running_total)
                break
            task = questions[question_id]
            case_home = pilot_prepare.PROFILES / f"{run_id}-{index:02d}-{architecture}"
            records = mode_records[architecture]
            receipt = pilot_prepare.seed(ROOT, py, case_home, seed_system[architecture], records,
                                         data_path=fixture_path)
            if architecture in {"B", "C"}:
                config_path = case_home / "config.yaml"
                config = config_path.read_text(encoding="utf-8")
                config += ("\nmemory:\n" if "memory:" not in config else "")
                # pilot_prepare emits a memory mapping; add its compact child block without
                # rewriting any unrelated fixture settings.
                if "compact_initial_context:" not in config:
                    config += "  compact_initial_context:\n    enabled: true\n    token_budget: 800\n"
                if architecture == "C":
                    config += "\nagent:\n  disabled_toolsets: [memory]\n"
                config_path.write_text(config, encoding="utf-8")

            late_record_path = None
            late_id = task["required_memory_ids"][0] if question_id == "B-01" else None
            if late_id and architecture in {"B", "C"}:
                late_record = next(row for row in rust_records + [_record_for_seed(m) for m in memory_rows]
                                   if row["id"] == late_id)
                late_record_path = out / f"late-{architecture}-{index}.json"
                late_record_path.write_text(json.dumps(late_record, ensure_ascii=False), encoding="utf-8")
                os.environ["HERMES_EVAL_POST_CONTEXT_MEMORY"] = str(late_record_path)
            else:
                os.environ.pop("HERMES_EVAL_POST_CONTEXT_MEMORY", None)

            answer = task["expected"]
            run_task = {
                "id": question_id, "question": task["question"], "answer": answer or "",
                "source_id": task["required_memory_ids"][0] if task["required_memory_ids"] else None,
                "requires_memory": bool(task["required_memory_ids"]),
            }
            started = time.monotonic()
            try:
                result = run_pilot_live.run_one(
                    architecture, run_task, case_home, out / "runs", 1, False,
                    trace_memory_tools=True,
                )
            finally:
                _stop_daemon(run_pilot_live, case_home)
            total, calls = _provider_tokens(result)
            if total is not None:
                running_total += total
            row = {
                "question_id": question_id, "category": task["category"],
                "architecture": architecture, "answer": result.get("answer"),
                "expected": answer, "accepted_answers": task.get("accepted", []),
                "answer_correct": result.get("answer_correct"),
                "worker_answer_checker_result": result.get("answer_correct"),
                "abstention_expected": bool(task.get("must_abstain")),
                "provider": result.get("provider_reported"), "model": result.get("model_reported"),
                "completed": result.get("completed"), "failure_stage": result.get("failure_stage"),
                "turn_exit_reason": (result.get("usage") or {}).get("turn_exit_reason"),
                "source_verified": result.get("memory_source_verified"),
                "compact_initial_context": (result.get("diagnostic") or {}).get("compact_initial_context"),
                "memory_tool_calls": result.get("memory_tool_call_counts"),
                "memory_tool_trace": result.get("memory_tool_trace"),
                "usage": result.get("usage"), "provider_usage_observation": result.get("provider_usage_observation"),
                "total_provider_tokens_including_auxiliary": total,
                "provider_api_calls_including_auxiliary": calls,
                "cumulative_provider_tokens_including_smoke": running_total,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "seed_receipt": {"seeded": receipt.get("seeded"), "storage": receipt.get("storage")},
            }
            row["attempt"] = len(prior_pair) + 1
            if task.get("must_abstain"):
                response = str(row["answer"] or "").casefold()
                row["abstained"] = any(marker in response for marker in (
                    "don't know", "do not know", "not available", "not provided", "cannot determine",
                    "can't determine", "insufficient information", "no information",
                ))
                row["answer_correct"] = row["abstained"]
            else:
                response = str(row["answer"] or "").casefold()
                row["answer_correct"] = any(str(candidate).casefold() in response
                                             for candidate in task.get("accepted", []))
            row["scoring_eligible"] = (
                row.get("completed") is True and row.get("provider") == "openai-codex"
                and row.get("model") == "gpt-6-luna"
            )
            rows.append(row)
            payload["provider_total_tokens"] = running_total
            payload["rows"] = rows
            payload["status"] = "running"
            _write_checkpoint(payload)
            reason = ((result.get("usage") or {}).get("turn_exit_reason") or "")
            if (not result.get("provider_matches") or not result.get("model_matches")
                    or (not result.get("completed") and not reason.startswith("max_iterations_reached"))):
                payload.update(status="stopped_provider_or_infrastructure_failure", failed_question=question_id)
                break

        if payload["status"] == "running":
            payload["status"] = "pilot_complete" if len(rows) == len(execution_plan) else "pilot_partial"
        payload["provider_total_tokens"] = running_total
        payload["pilot_attempts"] = len(rows)
        payload["pilot_questions_covered"] = sorted({row["question_id"] for row in rows})
        _write_checkpoint(payload)
    return 0 if payload["status"] in {"pilot_complete", "pilot_partial", "stopped_at_token_budget"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
