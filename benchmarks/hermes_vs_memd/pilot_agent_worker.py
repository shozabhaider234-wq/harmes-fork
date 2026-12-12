"""Run one real isolated Hermes turn with read-only OAuth resolution."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path


def _event(path: Path, event: dict) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def compact_snapshot_metadata(session_db, session_id: str, expected_answer: str | None,
                              *, include_synthetic_content=False) -> dict | None:
    """Read snapshot identity and fact-presence; text is retained only for explicit synthetic diagnostics."""
    try:
        snapshot = session_db.get_initial_context_snapshot(session_id)
    except Exception:
        return None
    if not snapshot:
        return None
    from answer_check import contains_expected_facts

    return {
        "snapshot_hash": snapshot.get("snapshot_hash"),
        "lineage_id": snapshot.get("lineage_id"),
        "token_count": snapshot.get("token_count"),
        "token_budget": snapshot.get("token_budget"),
        "selected_memory_ids": snapshot.get("selected_memory_ids", []),
        "expected_fact_present": contains_expected_facts(
            str(snapshot.get("context_text", "")), expected_answer or ""),
        **({"context_text": str(snapshot.get("context_text", ""))}
           if include_synthetic_content else {}),
    }


def _usage_receipt(report: dict) -> dict:
    """Keep provider/session counters only and make cached-input accounting explicit."""
    fields = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens",
              "reasoning_tokens", "total_tokens", "api_calls")

    def counters(source):
        if not isinstance(source, dict):
            return None
        return {key: source.get(key) if isinstance(source.get(key), int) else None for key in fields}

    main = counters(report)
    if main is None:
        return {"provider": report.get("provider"), "model": report.get("model"),
                "completed": report.get("completed") is True, "usage_available": False}
    main["prompt_tokens_including_cache"] = (main["input_tokens"] or 0) + (main["cache_read_tokens"] or 0)
    main["accounted_total_tokens"] = main["prompt_tokens_including_cache"] + (main["output_tokens"] or 0)
    main["reported_total_matches_accounted"] = (
        main["total_tokens"] == main["accounted_total_tokens"] if main["total_tokens"] is not None else None
    )
    auxiliary = counters(report.get("auxiliary"))
    if auxiliary is not None:
        auxiliary["prompt_tokens_including_cache"] = (
            (auxiliary["input_tokens"] or 0) + (auxiliary["cache_read_tokens"] or 0)
        )
        auxiliary["accounted_total_tokens"] = (
            auxiliary["prompt_tokens_including_cache"] + (auxiliary["output_tokens"] or 0)
        )
        auxiliary["reported_total_matches_accounted"] = (
            auxiliary["total_tokens"] == auxiliary["accounted_total_tokens"]
            if auxiliary["total_tokens"] is not None else None
        )
    grand = report.get("total_including_auxiliary")
    all_calls = None
    if isinstance(grand, dict):
        all_calls = {
            "api_calls": grand.get("api_calls") if isinstance(grand.get("api_calls"), int) else None,
            "accounted_total_tokens": main["accounted_total_tokens"] +
                (auxiliary["accounted_total_tokens"] if auxiliary else 0),
        }
    return {"provider": report.get("provider"), "model": report.get("model"),
            "completed": report.get("completed") is True, "usage_available": True,
            **main, "auxiliary": auxiliary, "all_calls": all_calls}


def _safe_failure(exc: BaseException, stage: str) -> dict:
    name = getattr(exc, "name", None)
    missing = name if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", name) else None
    code = getattr(exc, "winerror", None)
    if not isinstance(code, int):
        code = getattr(exc, "errno", None)
    dlls = sorted({match.casefold() for arg in exc.args if isinstance(arg, str)
                   for match in re.findall(r"(?i)\b[A-Za-z0-9_.-]+\.dll\b", arg)})
    frames = [{"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
              for frame in traceback.extract_tb(exc.__traceback__)]
    return {"failure_stage": stage, "exception_class": type(exc).__name__,
            "sanitized_error_message": "dependency missing" if missing else None,
            "missing_dependency": missing, "missing_dlls": dlls,
            "windows_or_errno_code": code if isinstance(code, int) else None,
            "traceback_frames": frames}


def memory_call_succeeded(operation: str, result) -> bool:
    """Did a memd_memory call work? Finding nothing is a result, not a failure.

    ``history`` answers with a list and ``source`` with a row or null; the rest answer
    with an object.
    """
    try:
        data = json.loads(result)
    except (TypeError, json.JSONDecodeError):
        return False
    if operation == "history":
        return isinstance(data, list)
    if operation == "source" and data is None:
        return True
    if not isinstance(data, dict):
        return False
    return isinstance(data.get("id"), str) if operation == "remember" else "error" not in data


class _StartupCheckComplete(SystemExit):
    """Internal control flow for the no-provider ready-handshake check."""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--system", choices=("A", "B", "C"), required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--worker-cwd", type=Path,
                        help="shared benchmark working directory; defaults to the source checkout")
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--codex-credential-home", type=Path,
                        help="profile to read Codex OAuth from without changing the isolated test home")
    parser.add_argument("--task", type=Path)
    parser.add_argument("--task-text")
    parser.add_argument("--task-stdin", action="store_true")
    parser.add_argument("--usage-file", type=Path, required=True)
    parser.add_argument("--event-log", type=Path, required=True)
    parser.add_argument("--diagnostics-file", type=Path)
    parser.add_argument("--memory-tool-trace-file", type=Path)
    parser.add_argument("--benchmark-run-id")
    parser.add_argument("--question-id")
    parser.add_argument("--synthetic-memory-query-text", action="store_true",
                        help="retain raw queries only for the fixed synthetic completion fixture")
    parser.add_argument("--retrieval-guidance-variant", choices=("control", "clarified", "complete", "short", "noverify"), default="control",
                        help="benchmark-only memd_memory description override")
    parser.add_argument("--snapshot-guidance-variant", choices=("control", "clarified", "complete"), default="clarified",
                        help="benchmark-only compact snapshot instruction override")
    parser.add_argument("--memory-action-guidance-variant", choices=("control", "clarified", "recall_only"),
                        help="benchmark-only memd_memory action selector description")
    parser.add_argument("--snapshot-condition", choices=("baseline", "atlas_visible", "explicit_partial",
                                                         "compact_readable", "compact_readable_sources", "json", "plain"),
                        default="baseline", help="synthetic snapshot condition for a retrieval diagnosis")
    parser.add_argument("--task-prompt-variant", choices=("baseline", "short_retrieval_rule", "question_only"),
                        default="baseline", help="synthetic user-prompt condition for a retrieval diagnosis")
    parser.add_argument("--capture-synthetic-model-request", action="store_true",
                        help="retain exact model-visible request and tool results for synthetic fixture")
    parser.add_argument("--await-background-review", action="store_true",
                        help="benchmark-only: wait for the existing automatic memory review before closing")
    parser.add_argument("--coverage-treatment", choices=("none", "advisory", "strict"), default="none",
                        help="benchmark-only request-local coverage hint or recall schema restriction")
    parser.add_argument("--source-id")
    parser.add_argument("--expected-answer")
    parser.add_argument("--resume-session-id")
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--continue-file", type=Path)
    parser.add_argument("--done-file", type=Path)
    parser.add_argument("--finish-file", type=Path)
    parser.add_argument("--startup-check-only", action="store_true",
                        help="stop after agent readiness without invoking a model/provider")
    args = parser.parse_args()
    if args.synthetic_memory_query_text and (args.system != "B" or not args.benchmark_run_id or not args.question_id):
        parser.error("synthetic query text requires a memd benchmark run and question ID")
    if args.capture_synthetic_model_request and (
        args.system != "B" or not args.benchmark_run_id or not args.question_id
        or not args.memory_tool_trace_file
    ):
        parser.error("exact request capture requires a memd benchmark run and question ID")
    if args.startup_check_only and not all((args.ready_file, args.continue_file,
                                            args.done_file, args.finish_file)):
        parser.error("startup check requires the complete ready/done handshake")
    stage = "python_initialization"
    diagnostic = {"schema": 1, "system": args.system, "failure_stage": stage, "stages_reached": [stage]}
    if args.coverage_treatment != "none" and args.system != "B":
        parser.error("coverage treatments require system B")

    def mark(value: str) -> None:
        nonlocal stage
        stage = value
        if value not in diagnostic["stages_reached"]:
            diagnostic["stages_reached"].append(value)
        diagnostic["failure_stage"] = value
        if args.diagnostics_file:
            args.diagnostics_file.parent.mkdir(parents=True, exist_ok=True)
            args.diagnostics_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")

    def fail(exc: BaseException) -> int:
        diagnostic.update(_safe_failure(exc, stage))
        if args.diagnostics_file:
            args.diagnostics_file.parent.mkdir(parents=True, exist_ok=True)
            args.diagnostics_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
        return 2

    try:
        if args.capture_synthetic_model_request:
            # Script execution sets sys.path[0] to this worker's directory. Add
            # the repository root before importing benchmark packages in preflight.
            sys.path.insert(0, str(args.source_root.resolve()))
            mark("synthetic_capture_validation")
            fixture_path = args.source_root / "benchmarks" / "compact_initial_context" / "model_recall_dataset.json"
            try:
                fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError("canonical synthetic fixture unavailable") from exc
            from benchmarks.compact_initial_context.retrieval_guidance import allows_synthetic_diagnostic_capture
            if not allows_synthetic_diagnostic_capture(fixture, args.question_id):
                raise ValueError("synthetic diagnostic capture is not allowlisted")
        return _run(args, mark, diagnostic)
    except _StartupCheckComplete:
        diagnostic.update({"failure_stage": None, "startup_check_completed": True,
                           "ready_handshake_reached": True, "provider_call_started": False})
        if args.diagnostics_file:
            args.diagnostics_file.parent.mkdir(parents=True, exist_ok=True)
            args.diagnostics_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
        return 0
    except BaseException as exc:
        return fail(exc)


def _run(args, mark, diagnostic) -> int:
    diagnostic["memory_tool_call_counts"] = {"native_memory": 0, "memd_memory": 0}
    tracer = None
    if args.memory_tool_trace_file:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from benchmarks.core_profile_vs_on_demand.memory_tool_trace import (
            MemoryToolTrace, count_modified_records, safe_error_category, safe_tool_operation,
        )
        tracer = MemoryToolTrace(
            args.memory_tool_trace_file, run_id=args.benchmark_run_id, question_id=args.question_id,
            architecture=args.system, include_query_text=args.synthetic_memory_query_text,
        )
        diagnostic["memory_tool_trace_enabled"] = True
    else:
        diagnostic["memory_tool_trace_enabled"] = False
    diagnostic["native_memory_blocks_injected"] = 0
    diagnostic["synthetic_model_request_capture_enabled"] = bool(args.capture_synthetic_model_request)
    mark("configuration_loading")
    # Each benchmark profile uses the already-built isolated venv. Do not let
    # PM resolve a possibly stale shared-user selection before agent imports.
    from pm import environments as pm_environments
    pm_environments.dependency_home_root = lambda: args.home / ".benchmark-pm-state"
    diagnostic["pm_install_state_isolated"] = True
    os.environ["HERMES_HOME"] = str(args.home)
    os.environ["HERMES_RUNTIME_DIR"] = str(args.home / "runtime")
    os.environ["MEMD_BENCH_EVENT_LOG"] = str(args.event_log)
    sys.path.insert(0, str(args.source_root))
    os.chdir(args.worker_cwd or args.source_root)
    diagnostic["worker_cwd"] = str(Path.cwd().resolve())
    event_path = args.event_log

    from hermes_cli import auth_codex
    resolver = auth_codex.resolve_codex_runtime_credentials

    def read_only_resolver(*a, **kw):
        kw["read_only"] = True
        kw.pop("force_refresh", None)
        if args.codex_credential_home is None:
            return resolver(*a, **kw)
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override
        token = set_hermes_home_override(args.codex_credential_home)
        try:
            return resolver(*a, **kw)
        finally:
            reset_hermes_home_override(token)

    auth_codex.resolve_codex_runtime_credentials = read_only_resolver
    try:
        import hermes_cli.auth as auth
        auth.resolve_codex_runtime_credentials = read_only_resolver
    except ImportError:
        pass

    from hermes_cli.config import load_config_readonly
    load_config_readonly()
    mark("configuration_loaded")

    from tools.memory_tool_store import MemoryStore
    original_load = MemoryStore.load_from_disk

    def observed_load(self, *a, **kw):
        result = original_load(self, *a, **kw)
        _event(event_path, {"event": "native_memory_loaded", "count": len(self.memory_entries),
                            "home_scope": args.system})
        return result

    MemoryStore.load_from_disk = observed_load
    original_format_memory = MemoryStore.format_for_system_prompt
    from answer_check import contains_expected_facts

    def observed_format_memory(self, target):
        formatted = original_format_memory(self, target)
        if formatted:
            diagnostic["native_memory_blocks_injected"] += 1
            from agent.model_metadata import estimate_tokens_rough
            diagnostic.setdefault("native_memory_prompt_blocks", {})[target] = {
                "expected_facts_present": contains_expected_facts(formatted, args.expected_answer or ""),
                "character_count": len(formatted),
                "context_token_estimate": estimate_tokens_rough(formatted),
                "token_estimate_method": "hermes_rough_estimate",
            }
        if target == "memory":
            value = formatted or ""
            from agent.model_metadata import estimate_tokens_rough
            diagnostic["native_memory_prompt"] = {
                "expected_facts_present": contains_expected_facts(value, args.expected_answer or ""),
                "character_count": len(value),
                "context_token_estimate": estimate_tokens_rough(value),
                "token_estimate_method": "hermes_rough_estimate",
            }
        return formatted

    MemoryStore.format_for_system_prompt = observed_format_memory
    from agent.transports import codex_app_server_session
    from usage_observer import CodexUsageObserver
    codex_usage_observer = CodexUsageObserver()
    original_apply_usage = codex_app_server_session._apply_accounting_notification

    def observed_apply_usage(turn, note):
        result = original_apply_usage(turn, note)
        params = note.get("params") if isinstance(note, dict) else None
        token_usage = params.get("tokenUsage") if isinstance(params, dict) else None
        has_last = isinstance(token_usage, dict) and isinstance(token_usage.get("last"), dict)
        codex_usage_observer.observe_notification(
            note, turn_last=getattr(turn, "token_usage_last", None) if has_last else None,
            call_metadata={
                "memory_tool_calls_seen": sum(diagnostic["memory_tool_call_counts"].values()),
                "memory_tool_response_seen": bool(diagnostic.get("formatted_tool_result", {}).get("returned_to_normal_tool_flow")),
                "before_or_after_memory_retrieval": (
                    "after" if diagnostic.get("formatted_tool_result", {}).get("returned_to_normal_tool_flow")
                    else "before_or_without_tool_retrieval"),
                "memory_context_source": (
                    "native_system_prompt" if args.system == "A" and diagnostic.get("native_memory_prompt", {}).get("expected_facts_present")
                    else "memd_tool_result" if diagnostic.get("formatted_tool_result", {}).get("returned_to_normal_tool_flow")
                    else "not_yet_observed"),
            },
        )
        return result

    codex_app_server_session._apply_accounting_notification = observed_apply_usage
    from agent import turn_response_check
    original_record_usage = turn_response_check.record_response_usage

    def observed_record_usage(agent, response, *a, **kw):
        codex_usage_observer.observe_response_usage(
            getattr(response, "usage", None),
            call_metadata={
                "call_sequence": int(getattr(agent, "session_api_calls", 0)) + 1,
                "call_duration_ms": round(float(kw.get("api_duration", 0) or 0) * 1000, 3),
                "provider": getattr(agent, "provider", None),
                "model": getattr(agent, "model", None),
                "memory_tool_calls_seen": sum(diagnostic["memory_tool_call_counts"].values()),
                "memory_tool_response_seen": bool(diagnostic.get("formatted_tool_result", {}).get("returned_to_normal_tool_flow")),
                "before_or_after_memory_retrieval": (
                    "after" if diagnostic.get("formatted_tool_result", {}).get("returned_to_normal_tool_flow")
                    else "before_or_without_tool_retrieval"),
                "memory_context_source": (
                    "native_system_prompt" if args.system == "A" and diagnostic.get("native_memory_prompt", {}).get("expected_facts_present")
                    else "memd_tool_result" if diagnostic.get("formatted_tool_result", {}).get("returned_to_normal_tool_flow")
                    else "not_yet_observed"),
            },
        )
        return original_record_usage(agent, response, *a, **kw)

    turn_response_check.record_response_usage = observed_record_usage
    intended_memd_schemas: list = []
    if args.system in {"B", "C"}:
        from plugins.memory import import_provider_module
        bridge = import_provider_module("hermes-memd", "hermes_bridge")
        provider_cls = bridge.MemdMemoryProvider
        from benchmarks.compact_initial_context.retrieval_guidance import (
            benchmark_memd_schemas, exact_request_receipt, guidance_receipt, snapshot_prefix_variant,
            variant_snapshot_condition,
        )
        original_build_initial_context = provider_cls.build_initial_context
        def benchmark_build_initial_context(self, **kwargs):
            if args.snapshot_condition in {"compact_readable", "compact_readable_sources", "json", "plain"}:
                kwargs["presentation"] = args.snapshot_condition
            text, receipt = original_build_initial_context(self, **kwargs)
            if "+list-only" not in receipt["generation_method"]:  # its header is not a guidance variant
                text = snapshot_prefix_variant(text, args.snapshot_guidance_variant)
            from memd.clients.python.context_builder import ContextBuilder
            receipt = dict(receipt)
            receipt["diagnostic_token_counter"] = ContextBuilder(
                token_counter=kwargs.get("token_counter"))._count
            text, receipt = variant_snapshot_condition(
                text, receipt, "baseline" if args.snapshot_condition in {
                    "compact_readable", "compact_readable_sources", "json", "plain"}
                else args.snapshot_condition)
            receipt["token_count"] = ContextBuilder(token_counter=kwargs.get("token_counter"))._count(text)
            receipt["budget_respected"] = receipt["token_count"] <= receipt["token_budget"]
            if not receipt["budget_respected"]:
                raise ValueError("benchmark snapshot guidance exceeds the compact context budget")
            return text, receipt
        provider_cls.build_initial_context = benchmark_build_initial_context
        diagnostic["snapshot_guidance_variant"] = args.snapshot_guidance_variant
        diagnostic["snapshot_condition"] = args.snapshot_condition
        diagnostic["task_prompt_variant"] = args.task_prompt_variant
        diagnostic["memory_action_guidance_variant"] = args.memory_action_guidance_variant or "production"
        original_get_tool_schemas = provider_cls.get_tool_schemas
        def benchmark_get_tool_schemas(self):
            original = original_get_tool_schemas(self)
            diagnostic["retrieval_guidance"] = guidance_receipt(
                original, args.retrieval_guidance_variant)
            schemas = benchmark_memd_schemas(
                original, args.retrieval_guidance_variant, args.memory_action_guidance_variant)
            intended_memd_schemas[:] = schemas
            action_schema = next(row for row in schemas if row.get("name") == "memd_memory")
            action_property = action_schema["parameters"]["properties"]["action"]
            action_description = action_property.get("description", "")
            diagnostic["memory_action_guidance"] = {
                "variant": diagnostic["memory_action_guidance_variant"],
                "description": action_description,
                "available_actions": list(action_property.get("enum") or []),
            }
            return schemas
        provider_cls.get_tool_schemas = benchmark_get_tool_schemas
        if args.capture_synthetic_model_request:
            diagnostic["synthetic_memory_tool_calls"] = []
        if tracer:
            for method_name in ("inventory", "compare_exchange", "retrieve"):
                original_client_method = getattr(bridge.MemdClient, method_name)

                def observed_memd_request(self, *a, _original=original_client_method, **kw):
                    result = _original(self, *a, **kw)
                    tracer.mark_backend_reached()
                    return result

                setattr(bridge.MemdClient, method_name, observed_memd_request)
        from retrieval_receipt import aggregate_retrieval
        handle_call = provider_cls.handle_tool_call
        def observed_tool_call(self, tool_name, tool_args, **kw):
            trace = None
            if tool_name == "memd_memory":
                diagnostic["memory_tool_call_counts"]["memd_memory"] += 1
                if tracer:
                    operation = safe_tool_operation(tool_args)
                    trace = tracer.start(
                        "memd_memory", operation,
                        "Rust memd" if operation in {"recall", "remember"} else "session search",
                        args=tool_args,
                        request_metadata=(diagnostic.get("responses_requests") or [{}])[-1],
                        snapshot_hash=(diagnostic.get("compact_initial_context") or {}).get("snapshot_hash"),
                        expected_fact_present=(diagnostic.get("compact_initial_context") or {}).get(
                            "expected_fact_present"),
                    )
            forbidden = (args.coverage_treatment == "strict"
                         and (diagnostic.get("coverage_decision") or {}).get("status") == "covered"
                         and tool_name == "memd_memory" and tool_args.get("action") == "recall")
            if forbidden:
                diagnostic.setdefault("coverage_recall_attempts_blocked", 0)
                diagnostic["coverage_recall_attempts_blocked"] += 1
                if trace:
                    event, token = trace
                    event["backend_reached"] = False
                    tracer.finish(event, token, outcome="blocked_before_backend",
                                  error_category="coverage_gate")
                return json.dumps({"error": "recall was unavailable under the benchmark coverage gate"})
            if tool_name == "memd_memory" and tool_args.get("action") == "recall":
                mark("memd_memory_tool")
                diagnostic["memd_memory_tool_called"] = True
                if args.diagnostics_file:
                    args.diagnostics_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
            try:
                result = handle_call(self, tool_name, tool_args, **kw)
            except BaseException as exc:
                if trace:
                    event, token = trace
                    outcome, category = safe_error_category(exc)
                    event["backend_reached"] = None
                    tracer.finish(event, token, outcome=outcome, error_category=category)
                raise
            if tool_name == "memd_memory" and tool_args.get("action") == "recall":
                try:
                    formatted = str(json.loads(result).get("context", ""))
                except (TypeError, json.JSONDecodeError):
                    formatted = ""
                diagnostic["formatted_tool_result"] = {
                    "returned_to_normal_tool_flow": True,
                    "contains_expected_answer": contains_expected_facts(formatted, expected_answer),
                    "character_count": len(formatted),
                }
            if trace:
                event, token = trace
                tracer.set_result(result)
                if args.capture_synthetic_model_request:
                    diagnostic["synthetic_memory_tool_calls"].append({
                        "tool": tool_name,
                        "arguments": json.loads(json.dumps(tool_args, ensure_ascii=False)),
                        "result": result,
                        "retrieved_memory_ids": list(event.get("retrieved_memory_ids", [])),
                    })
                succeeded = memory_call_succeeded(event["operation"], result)
                if succeeded:
                    event["backend_reached"] = True
                if event["operation"] == "remember":
                    event["write_succeeded"] = succeeded
                    event["records_modified"] = 1 if succeeded else 0
                outcome = "success" if succeeded else "failure"
                tracer.finish(event, token, outcome=outcome,
                              error_category="none" if succeeded else "tool_error")
            return result

        provider_cls.handle_tool_call = observed_tool_call
        retrieve = bridge.MemdClient.retrieve
        source_id = args.source_id
        from answer_check import contains_expected_facts
        expected_answer = args.expected_answer or ""
        original_recall = provider_cls.recall
        diagnostic["memory_id_to_benchmark_id"] = {}

        original_core_profile = provider_cls.build_core_profile

        def observed_core_profile(self, *a, **kw):
            block, receipt = original_core_profile(self, *a, **kw)
            diagnostic["core_profile_build"] = {
                "expected_answer_present": contains_expected_facts(block, expected_answer),
                "token_count": int(receipt.get("token_count", 0)),
                "records_included": int(receipt.get("records_included", 0)),
                "inventory_complete": bool(receipt.get("inventory_complete", False)),
                "categories": receipt.get("categories", []),
            }
            return block, receipt

        provider_cls.build_core_profile = observed_core_profile

        def observed_recall(self, *a, **kw):
            recall_started = time.perf_counter()
            retrieval_before = diagnostic.get("retrieval_latency_ms", 0.0)
            package = original_recall(self, *a, **kw)
            recall_elapsed_ms = (time.perf_counter() - recall_started) * 1000
            retrieval_elapsed_ms = diagnostic.get("retrieval_latency_ms", 0.0) - retrieval_before
            selected = list(package.selected_memory_ids)
            if tracer:
                tracer.set_records_returned(package.selected_count)
                tracer.set_records_retrieved(package.retrieved_count)
                tracer.set_result("", selected)
            diagnostic["context_selection"] = {
                "retrieved_count": package.retrieved_count,
                "selected_count": package.selected_count,
                "selected_memory_ids": selected,
                "selected_benchmark_ids": sorted({
                    diagnostic["memory_id_to_benchmark_id"].get(memory_id)
                    for memory_id in selected
                    if diagnostic["memory_id_to_benchmark_id"].get(memory_id)
                }),
                "expected_memory_selected": any(
                    diagnostic["memory_id_to_benchmark_id"].get(memory_id) == source_id
                    for memory_id in selected
                ) if source_id else None,
                "context_token_count": package.token_count,
                "token_count_method": package.token_count_method,
                "context_formatting_ms": max(0.0, recall_elapsed_ms - retrieval_elapsed_ms),
            }
            return package

        provider_cls.recall = observed_recall

        def observed_retrieve(self, query, *a, **kw):
            started = time.perf_counter()
            mark("memd_daemon_connection")
            config = json.loads((args.home / "memd.json").read_text(encoding="utf-8-sig"))
            request_scope = kw.get("scope") or {}
            expected_namespace = str(config.get("namespace", "hermes")) + ":" + bridge.profile_identity(args.home)
            namespace = request_scope.get("namespace")
            if namespace == expected_namespace:
                scope_kind = "memory"
                namespace_matches_profile = True
            elif namespace == expected_namespace + ":user":
                scope_kind = "user_memory"
                namespace_matches_profile = True
            else:
                scope_kind = "other"
                namespace_matches_profile = False
            binding = {
                "configured_store_matches_profile_database": Path(config.get("store_path", "")).resolve()
                    == (args.home / "memd" / "memories.db").resolve(),
                "namespace_matches_profile": namespace_matches_profile,
                "scope_kind": scope_kind,
                "private_scope": request_scope.get("access_scope") == "private",
                "unscoped_agent_id": not request_scope.get("agent_id"),
                "mode": kw.get("mode"), "top_k": kw.get("k", 5),
            }
            diagnostic.setdefault("retrieval_bindings", []).append(binding)
            hits = retrieve(self, query, *a, **kw)
            mark("memory_retrieval")
            aggregate_retrieval(diagnostic, scope_kind, hits, source_id)
            diagnostic["retrieval_latency_ms"] = diagnostic.get("retrieval_latency_ms", 0.0) + (
                time.perf_counter() - started
            ) * 1000
            if args.diagnostics_file:
                args.diagnostics_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
            return hits

        bridge.MemdClient.retrieve = observed_retrieve

    mark("provider_initialization")
    from hermes_cli.oneshot import run_oneshot
    from run_agent import AIAgent
    from openai.resources.responses.responses import Responses

    queued_review_jobs = []
    native_review_invocations = []
    native_review_threads = []
    if args.await_background_review:
        try:
            from agent.review_scheduler import SCHEDULER
        except ModuleNotFoundError:
            # Original Hermes runs its automatic review in a native background thread.
            # Join only threads actually created by that path; do not synthesize a review.
            import run_agent as run_agent_module
            original_spawn = AIAgent._spawn_background_review
            original_spawn_now = AIAgent._spawn_background_review_now

            def observed_native_review(agent, *a, **kw):
                native_review_invocations.append({
                    "review_memory": bool(kw.get("review_memory", a[1] if len(a) > 1 else False)),
                    "review_skills": bool(kw.get("review_skills", a[2] if len(a) > 2 else False)),
                })
                return original_spawn(agent, *a, **kw)

            def observed_native_spawn(agent, *a, **kw):
                thread_type = run_agent_module.threading.Thread

                def capture_thread(*thread_args, **thread_kwargs):
                    thread = thread_type(*thread_args, **thread_kwargs)
                    if thread_kwargs.get("name") == "bg-review":
                        native_review_threads.append(thread)
                    return thread

                run_agent_module.threading.Thread = capture_thread
                try:
                    return original_spawn_now(agent, *a, **kw)
                finally:
                    run_agent_module.threading.Thread = thread_type

            AIAgent._spawn_background_review = observed_native_review
            AIAgent._spawn_background_review_now = observed_native_spawn
        else:
            original_enqueue = SCHEDULER.enqueue

            def observed_review_enqueue(agent, *a, **kw):
                job_id = original_enqueue(agent, *a, **kw)
                review_memory = kw.get("review_memory", a[1] if len(a) > 1 else False)
                if review_memory is True:
                    queued_review_jobs.append(job_id)
                    diagnostic["background_review_triggered"] = True
                    diagnostic["background_review_job_id"] = job_id
                return job_id

            SCHEDULER.enqueue = observed_review_enqueue

    # Observe only safe request metadata at the SDK boundary. Prompt text, tool schemas,
    # credentials, and headers are never written to the benchmark receipt.
    original_responses_create = Responses.create

    def _request_text(value, role="other", by_role=None):
        by_role = by_role if by_role is not None else {}
        if isinstance(value, str):
            by_role[role] = by_role.get(role, 0) + len(value)
        elif isinstance(value, dict):
            next_role = value.get("role", role)
            for key, child in value.items():
                if key not in {"role", "type", "name", "call_id", "id"}:
                    _request_text(child, next_role, by_role)
        elif isinstance(value, (list, tuple)):
            for child in value:
                _request_text(child, role, by_role)
        return by_role

    def observed_responses_create(self, *a, **kw):
        current_cwd = Path.cwd().resolve()
        if args.worker_cwd and current_cwd != args.worker_cwd.resolve():
            raise RuntimeError("benchmark worker changed its shared cwd before a provider request")
        diagnostic["provider_request_cwd"] = str(current_cwd)
        instructions = kw.get("instructions")
        snapshot_placement = os.environ.get("HERMES_EVAL_SNAPSHOT_POSITION", "native")
        snapshot_placement_applied = False
        if snapshot_placement == "tail" and args.capture_synthetic_model_request:
            start = instructions.find("COMPACT MEMORY SNAPSHOT") if isinstance(instructions, str) else -1
            closing = instructions.find("]\n\n", start) if start >= 0 else -1
            if closing >= 0:
                snapshot_text = instructions[start:closing + 1]
                instructions = (instructions[:start] + instructions[closing + 3:]).rstrip() + "\n\n" + snapshot_text
                kw["instructions"] = instructions
                snapshot_placement_applied = True
        # Codex route moves these wire-format fields into extra_body to bypass the
        # OpenAI SDK's recursive TypedDict transform. Observe the effective body,
        # not only the SDK's typed top-level kwargs.
        extra_body = kw.get("extra_body")
        extra_body = extra_body if isinstance(extra_body, dict) else {}
        request_input = kw.get("input", extra_body.get("input"))
        input_chars = _request_text(request_input)
        instructions_text = instructions if isinstance(instructions, str) else ""
        input_strings = json.dumps(request_input, ensure_ascii=False, default=str) if request_input is not None else ""
        expected_parts = [part.strip().casefold() for part in re.split(r"[;\n]", args.expected_answer or "") if part.strip()]
        tools = kw.get("tools", extra_body.get("tools"))
        tool_names = sorted({str(item.get("name")) for item in tools or ()
                             if isinstance(item, dict) and item.get("name")})
        headings = [match.group(1).strip()[:80] for match in re.finditer(r"(?m)^#{1,4}\s+([^\n]+)", instructions_text)]
        next_call = len(diagnostic.get("responses_requests", [])) + 1
        if tracer:
            tracer.provider_call_index = next_call
        diagnostic.setdefault("responses_requests", []).append({
            "call_index": next_call,
            "instructions_characters": len(instructions_text),
            "instructions_sha256": hashlib.sha256(instructions_text.encode("utf-8")).hexdigest(),
            "instructions_rough_tokens_chars_div_4": (len(instructions_text) + 3) // 4,
            "input_text_characters_by_role": input_chars,
            "input_rough_tokens_chars_div_4": (sum(input_chars.values()) + 3) // 4,
            "expected_fact_present_in_instructions": all(part in instructions_text.casefold() for part in expected_parts),
            "expected_fact_present_in_input": all(part in input_strings.casefold() for part in expected_parts),
            "tool_names": tool_names,
            "tool_count": len(tool_names),
            "snapshot_placement": snapshot_placement,
            "snapshot_placement_applied": snapshot_placement_applied,
            "instruction_section_headings": headings,
            "streaming": kw.get("stream") is True,
            "model": kw.get("model") if isinstance(kw.get("model"), str) else None,
            **({"exact_model_visible_request": exact_request_receipt(instructions, request_input, tools)}
               if args.capture_synthetic_model_request else {}),
        })
        # The strict coverage treatment edits the tool on purpose.
        if intended_memd_schemas and args.coverage_treatment != "strict":
            from benchmarks.compact_initial_context.retrieval_guidance import sent_memd_schema_mismatch
            if sent_memd_schema_mismatch(intended_memd_schemas, tools):
                # Refuse before sending: a trial of the wrong text costs tokens and proves nothing.
                diagnostic["memd_schema_mismatch"] = True
                raise RuntimeError("benchmark request carries a different memd_memory tool than this trial's")
        return original_responses_create(self, *a, **kw)

    Responses.create = observed_responses_create
    from tools import memory_tool as native_memory_module
    original_native_memory_tool = native_memory_module.memory_tool
    if tracer:
        original_memory_impl = native_memory_module._memory_tool

        def observed_memory_impl(action, target, content, old_text, new_text, operations, store):
            try:
                outcome, body = original_memory_impl(action, target, content, old_text, new_text, operations, store)
            except BaseException:
                event = tracer.active_event()
                if event is not None and event["tool"] == "memory":
                    event["backend_reached"] = None
                raise
            event = tracer.active_event()
            if event is not None and event["tool"] == "memory":
                event["_native_impl_called"] = True
                try:
                    data = json.loads(body)
                except (TypeError, json.JSONDecodeError):
                    data = {}
                backend_reached = (
                    False if outcome == "rejected" else
                    True if event["backend"] == "Native Hermes" else event["backend_reached"]
                )
                modified = count_modified_records(event["operation"], data)
                succeeded = (
                    outcome == "success" and data.get("success") is True and data.get("staged") is not True
                    and modified != 0
                )
                event["backend_reached"] = backend_reached
                event["write_succeeded"] = succeeded
                if event["write_attempted"] and outcome == "rejected":
                    event["error_category"] = "validation_or_policy"
                event["records_modified"] = modified
            return outcome, body

        native_memory_module._memory_tool = observed_memory_impl

    def observed_native_memory_tool(*a, **kw):
        diagnostic["memory_tool_call_counts"]["native_memory"] += 1
        if not tracer:
            return original_native_memory_tool(*a, **kw)
        action = kw.get("action", a[0] if a else None)
        operations = kw.get("operations", None)
        args_for_trace = {"action": action, "operations": operations}
        operation = safe_tool_operation(args_for_trace)
        store = kw.get("store", None)
        if store is None and len(a) > 6:
            store = a[6]
        store_type = type(store).__name__
        backend = ("Rust memd" if store_type == "RustMemoryStore" else
                   "Native Hermes" if store_type == "MemoryStore" else "unavailable")
        event, token = tracer.start("memory", operation, backend)
        event["_native_impl_called"] = False
        try:
            result = original_native_memory_tool(*a, **kw)
            try:
                data = json.loads(result) if isinstance(result, str) else {}
            except (TypeError, json.JSONDecodeError):
                data = {}
            success = event["write_succeeded"] is True
            if not event["_native_impl_called"]:
                event["backend_reached"] = False
            outcome = "success" if success else (
                "denied" if event["error_category"] == "validation_or_policy" else
                "failure" if data.get("success") is False else "success"
            )
            category = event["error_category"] if outcome == "denied" else (
                "tool_error" if outcome == "failure" else "none"
            )
            if event["backend_reached"] is None and outcome in {"denied"}:
                event["backend_reached"] = False
            tracer.finish(event, token, outcome=outcome, error_category=category)
            return result
        except BaseException as exc:
            event["backend_reached"] = event["backend_reached"] if isinstance(event["backend_reached"], bool) else None
            outcome, category = safe_error_category(exc)
            tracer.finish(event, token, outcome=outcome, error_category=category)
            raise

    native_memory_module.memory_tool = observed_native_memory_tool
    if tracer:
        from tools import session_search_tool
        original_session_search = session_search_tool.session_search

        def observed_session_search(*a, **kw):
            event, token = tracer.start("session_search", "search", "session search")
            try:
                result = original_session_search(*a, **kw)
                try:
                    data = json.loads(result) if isinstance(result, str) else {}
                except (TypeError, json.JSONDecodeError):
                    data = {}
                success = isinstance(data, dict) and data.get("success") is True
                event["backend_reached"] = success if isinstance(data, dict) else None
                for key in ("sessions", "results", "messages"):
                    if isinstance(data.get(key), list):
                        event["records_returned"] = len(data[key])
                        break
                tracer.finish(event, token, outcome="success" if success else "failure",
                              error_category="none" if success else "tool_error")
                return result
            except BaseException as exc:
                outcome, category = safe_error_category(exc)
                tracer.finish(event, token, outcome=outcome, error_category=category)
                raise

        session_search_tool.session_search = observed_session_search
    original_run_conversation = AIAgent.run_conversation

    def observed_conversation(self, *a, **kw):
        mark("agent_ready_handshake" if args.startup_check_only else "model_invocation")
        diagnostic["active_model_route"] = {
            "provider": getattr(self, "provider", None),
            "model": getattr(self, "model", None),
            "api_mode": getattr(self, "api_mode", None),
        }
        diagnostic["tool_surface"] = {
            "enabled_toolsets": list(getattr(self, "enabled_toolsets", None) or []),
            "disabled_toolsets": list(getattr(self, "disabled_toolsets", None) or []),
            "available_tool_names": sorted(getattr(self, "valid_tool_names", set()) or []),
            "memory_tool_available": bool({"memory", "memd_memory"} & set(getattr(self, "valid_tool_names", set()) or [])),
        }
        diagnostic["session_id_before_turn"] = getattr(self, "session_id", None)
        diagnostic["compact_initial_context"] = compact_snapshot_metadata(
            self._session_db, self.session_id, args.expected_answer,
            include_synthetic_content=args.capture_synthetic_model_request)
        diagnostic["outbound_tool_schemas"] = json.loads(json.dumps(
            getattr(self, "tools", None) or [], ensure_ascii=False, default=str))
        if args.coverage_treatment != "none":
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "learned_memory_live"))
            from snapshot_coverage_check import check_snapshot_coverage
            # Read the full profile inventory before context retrieval, then compare it
            # with the frozen snapshot immediately after normal prompt construction.
            provider = self._memory_manager.get_provider("hermes-memd")
            mark("coverage_inventory")
            inventory = provider.memory_inventory()
            inventory_json = json.dumps(inventory, sort_keys=True, ensure_ascii=False, default=str)
            inventory_hash = hashlib.sha256(inventory_json.encode("utf-8")).hexdigest()
            marker = args.home / "runtime" / ("coverage-inventory-" + hashlib.sha256(
                str(self.session_id).encode("utf-8")).hexdigest()[:20] + ".json")
            marker.parent.mkdir(parents=True, exist_ok=True)
            if marker.exists():
                previous_hash = json.loads(marker.read_text(encoding="utf-8")).get("inventory_sha256")
                stale = previous_hash != inventory_hash
            else:
                stale = False
            if not stale:
                marker.write_text(json.dumps({"inventory_sha256": inventory_hash}), encoding="utf-8")
            mark("memory_retrieval")
            prompt = self._build_system_prompt("")
            self._cached_system_prompt = prompt
            snapshot = self._session_db.get_initial_context_snapshot(self.session_id) or {}
            decision = check_snapshot_coverage(
                str(snapshot.get("context_text", "")), inventory,
                truncated=bool(snapshot.get("truncated", False)),
                stale=stale)
            decision.update({"inventory_rows": len(inventory), "inventory_sha256": inventory_hash,
                             "snapshot_hash": snapshot.get("snapshot_hash"),
                             "snapshot_token_count": snapshot.get("token_count"),
                             "snapshot_token_budget": snapshot.get("token_budget"),
                             "status_source": "live snapshot text compared with full memory_inventory; fail-open"})
            diagnostic["coverage_decision"] = decision
            complete = decision.get("status") == "covered"
            diagnostic["coverage_treatment"] = {
                "treatment": args.coverage_treatment,
                "status": decision.get("status"),
                "status_source": decision["status_source"],
                "recall_restricted": args.coverage_treatment == "strict" and complete,
            }
            if args.coverage_treatment == "strict" and complete:
                import copy
                restricted = copy.deepcopy(getattr(self, "tools", None) or [])
                for tool in restricted:
                    function = tool.get("function", tool)
                    if function.get("name") == "memd_memory":
                        action = function.get("parameters", {}).get("properties", {}).get("action", {})
                        if isinstance(action.get("enum"), list):
                            action["enum"] = [value for value in action["enum"] if value != "recall"]
                self.tools = restricted
                diagnostic["outbound_tool_schemas_after_coverage"] = json.loads(json.dumps(
                    restricted, ensure_ascii=False, default=str))
                diagnostic["coverage_treatment"]["available_actions"] = next((
                    (item.get("function", item).get("parameters", {}).get("properties", {})
                     .get("action", {}).get("enum")) for item in restricted
                    if item.get("function", item).get("name") == "memd_memory"), None)
            elif args.coverage_treatment == "advisory":
                hint = ("\n\nCoverage receipt: the frozen snapshot is complete and current. "
                        "Use it directly for covered facts; recall remains available for other questions."
                        if complete else
                        "\n\nCoverage receipt: the frozen snapshot is incomplete, partial, stale, or unknown. "
                        "Use ordinary recall for gaps or updates; history and source remain available.")
                if a and isinstance(a[0], str):
                    a = (a[0] + hint, *a[1:])
                elif isinstance(kw.get("user_message"), str):
                    kw["user_message"] += hint
        try:
            iteration_limit = int(os.environ.get("HERMES_EVAL_MAX_ITERATIONS", "0"))
        except ValueError:
            iteration_limit = 0
        if iteration_limit > 0:
            from agent.iteration_budget import IterationBudget

            self.max_iterations = min(int(getattr(self, "max_iterations", iteration_limit)), iteration_limit)
            self.iteration_budget = IterationBudget(self.max_iterations)
            diagnostic["evaluation_iteration_limit"] = self.max_iterations

        late_memory_path = os.environ.get("HERMES_EVAL_POST_CONTEXT_MEMORY")
        if late_memory_path and not getattr(self, "_eval_late_memory_seeded", False):
            # Freeze the initial prompt first, then add a fixture-only fact. This makes the
            # dynamic-retrieval case prove that the fact was absent from the snapshot.
            frozen_prompt = self._build_system_prompt("")
            self._cached_system_prompt = frozen_prompt
            record = json.loads(Path(late_memory_path).read_text(encoding="utf-8"))
            provider = self._memory_manager.get_provider("hermes-memd")
            benchmark_id = record.pop("id", None)
            memory_id = provider.ingest_memory(record, session_id=self.session_id, target="memory")
            if memory_id and benchmark_id:
                diagnostic["memory_id_to_benchmark_id"][str(memory_id)] = str(benchmark_id)
            diagnostic["late_memory_seed"] = {"acknowledged": bool(memory_id), "memory_id": memory_id,
                                               "benchmark_id": benchmark_id}
            self._eval_late_memory_seeded = True
        if args.ready_file and args.continue_file:
            args.ready_file.parent.mkdir(parents=True, exist_ok=True)
            args.ready_file.touch()
            while not args.continue_file.exists():
                time.sleep(0.01)
        if args.startup_check_only:
            diagnostic.update({"ready_handshake_reached": True, "provider_call_started": False})
            if args.done_file and args.finish_file:
                args.done_file.touch()
                while not args.finish_file.exists():
                    time.sleep(0.01)
            raise _StartupCheckComplete()
        started = time.perf_counter()
        result = original_run_conversation(self, *a, **kw)
        diagnostic["compact_initial_context"] = compact_snapshot_metadata(
            self._session_db, self.session_id, args.expected_answer,
            include_synthetic_content=args.capture_synthetic_model_request)
        if args.await_background_review and getattr(self, "_turn_origin", None) != "background_review":
            if queued_review_jobs:
                from agent.review_jobs import ReviewJobs, TERMINAL

                jobs = ReviewJobs(args.home)
                completed = []
                for job_id in queued_review_jobs:
                    while True:
                        job = jobs.get(job_id)
                        if job and job.get("status") in TERMINAL:
                            completed.append({
                                "status": job["status"], "attempts": job.get("attempts"),
                                "error": job.get("error"),
                                "usage": {key: (job.get("usage") or {}).get(key)
                                          for key in ("provider", "model", "input_tokens", "output_tokens",
                                                      "cache_read_tokens", "cache_write_tokens",
                                                      "reasoning_tokens", "api_calls")},
                            })
                            break
                        time.sleep(0.1)
                diagnostic["background_review_waited"] = True
                diagnostic["background_review_completed"] = all(
                    item["status"] == "completed" for item in completed)
                diagnostic["background_review_jobs"] = completed
            else:
                diagnostic["background_review_triggered"] = False
                diagnostic["background_review_waited"] = False
                diagnostic["background_review_completed"] = True
                diagnostic["background_review_jobs"] = []
            if native_review_invocations:
                review_deadline = time.monotonic() + 300
                for thread in native_review_threads:
                    thread.join(max(0.0, review_deadline - time.monotonic()))
                diagnostic["background_review_triggered"] = bool(native_review_invocations)
                diagnostic["background_review_waited"] = bool(native_review_threads)
                diagnostic["background_review_completed"] = (
                    len(native_review_invocations) == len(native_review_threads)
                    and all(not thread.is_alive() for thread in native_review_threads)
                )
                diagnostic["background_review_jobs"] = [{
                    **invocation, "status": "completed" if index < len(native_review_threads)
                    and not native_review_threads[index].is_alive() else "unknown",
                    "usage_source": "provider per-call observer in this worker",
                } for index, invocation in enumerate(native_review_invocations)]
            elif not queued_review_jobs:
                diagnostic["background_review_triggered"] = False
                diagnostic["background_review_waited"] = False
                diagnostic["background_review_completed"] = True
                diagnostic["background_review_jobs"] = []
        diagnostic["conversation_elapsed_ms"] = (time.perf_counter() - started) * 1000
        diagnostic["session_id_after_turn"] = getattr(self, "session_id", None)
        diagnostic["core_profile"] = {
            "requested": bool(getattr(self, "_experimental_core_profile_requested", False)),
            "injected": bool(getattr(self, "_core_profile_injected", False)),
            "token_count": int(getattr(self, "_core_profile_token_count", 0) or 0),
            "expected_answer_present": bool((diagnostic.get("core_profile_build") or {}).get("expected_answer_present")),
            "native_memory_blocks_injected": diagnostic["native_memory_blocks_injected"],
            "memd_memory_available": any(
                (tool.get("function", {}).get("name") if isinstance(tool, dict) else None) == "memd_memory"
                for tool in (getattr(self, "tools", None) or [])
            ),
        }
        return result

    AIAgent.run_conversation = observed_conversation
    task_sources = sum((args.task is not None, args.task_text is not None, args.task_stdin))
    if task_sources != 1:
        parser.error("provide exactly one task source")
    prompt = (args.task.read_text(encoding="utf-8") if args.task is not None else
              args.task_text if args.task_text is not None else sys.stdin.read())
    expected = args.expected_answer
    args.usage_file.parent.mkdir(parents=True, exist_ok=True)
    from io import StringIO
    output = StringIO()
    with contextlib.redirect_stdout(output):
        # C is a context-only arm. Its per-profile config disables the memory
        # toolset; enabling terminal here would let it inspect fixture files.
        enabled_toolsets = ["memory"]
        exit_code = run_oneshot(prompt, model="gpt-6-luna", provider="openai-codex",
                                toolsets=enabled_toolsets, usage_file=str(args.usage_file),
                                resume=args.resume_session_id)
    answer = output.getvalue().strip()
    raw_usage = json.loads(args.usage_file.read_text(encoding="utf-8")) if args.usage_file.exists() else {}
    usage = _usage_receipt(raw_usage)
    from answer_check import answer_is_correct
    correct = answer_is_correct(answer, expected) if expected else None
    diagnostic.update({"worker_exit_status": exit_code, "provider_usage_receipt": usage,
                       "answer_matches_expected": correct,
                       "answer_text": answer,
                       "memory_tool_call_counts": diagnostic["memory_tool_call_counts"],
                       "answer_text_retained": True})
    if tracer:
        diagnostic["memory_tool_trace_complete"] = not tracer.write_error
    diagnostic["provider_original_usage_receipt"] = codex_usage_observer.receipt(
        hermes_api_calls=usage.get("api_calls") if isinstance(usage, dict) else None
    )
    diagnostic["worker_receipt_flushed"] = True
    if args.diagnostics_file:
        args.diagnostics_file.write_text(json.dumps(diagnostic, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"answer_correct": correct, "usage": usage, "diagnostic": diagnostic}, ensure_ascii=False))
    if args.done_file and args.finish_file:
        args.done_file.touch()
        while not args.finish_file.exists():
            time.sleep(0.01)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
