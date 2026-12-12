"""Allowlisted, opt-in tracing for synthetic memory benchmark tool calls."""
from __future__ import annotations

import contextvars
import hashlib
import json
import threading
import time
from pathlib import Path


_TOOLS = {"memory", "memd_memory", "session_search"}
_OPERATIONS = {"add", "replace", "remove", "batch", "recall", "remember", "source", "history", "search", "unknown"}
_BACKENDS = {"Native Hermes", "Rust memd", "session search", "unavailable"}
_OUTCOMES = {"success", "failure", "denied", "timeout"}
_ERRORS = {"none", "validation_or_policy", "backend_error", "timeout", "tool_error", "unknown"}
_ACTIVE = contextvars.ContextVar("benchmark_memory_tool_trace_event", default=None)


def _write_origin() -> str:
    """Expose only the allowlisted caller class, never tool arguments or memory text."""
    try:
        from tools.skill_provenance import get_current_write_origin

        origin = get_current_write_origin()
    except Exception:
        origin = "unknown"
    return origin if origin in {"assistant_tool", "background_review", "foreground"} else "unknown"


class MemoryToolTrace:
    """Write privacy-preserving receipts; raw synthetic queries require explicit opt-in."""

    def __init__(self, path: str | Path, *, run_id=None, question_id=None, architecture=None,
                 include_query_text=False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._sequence = 0
        self.provider_call_index: int | None = None
        self.write_error = False
        self.run_id = run_id
        self.question_id = question_id
        self.architecture = architecture
        self.include_query_text = bool(include_query_text)

    def start(self, tool: str, operation: str, backend: str, *, args=None, request_metadata=None,
              snapshot_hash=None, expected_fact_present=None):
        tool = tool if tool in _TOOLS else "unknown"
        operation = operation if operation in _OPERATIONS else "unknown"
        backend = backend if backend in _BACKENDS else "unavailable"
        with self._lock:
            self._sequence += 1
            sequence = self._sequence
        event = {
            "sequence": sequence,
            "run_id": self.run_id,
            "question_id": self.question_id,
            "architecture": self.architecture,
            "provider_call_index": self.provider_call_index if isinstance(self.provider_call_index, int) else None,
            "tool": tool,
            "operation": operation,
            "backend": backend,
            "origin": _write_origin(),
            "started": time.perf_counter(),
            "outcome": None,
            "records_returned": None,
            "records_retrieved": None,
            "records_modified": None,
            "error_category": "none",
            "write_attempted": operation in {"add", "replace", "remove", "batch", "remember"},
            "write_succeeded": False,
            "backend_reached": None,
            "snapshot_hash": snapshot_hash if isinstance(snapshot_hash, str) else None,
            "expected_fact_present_in_snapshot": (
                expected_fact_present if isinstance(expected_fact_present, bool) else None
            ),
        }
        event.update(safe_query_metadata(args, self.run_id, include_text=self.include_query_text))
        if isinstance(request_metadata, dict):
            event["instruction_characters"] = request_metadata.get("instructions_characters")
            event["instruction_sha256"] = request_metadata.get("instructions_sha256")
        return event, _ACTIVE.set(event)

    def finish(self, event, token, *, outcome="success", error_category="none"):
        outcome = outcome if outcome in _OUTCOMES else "failure"
        error_category = error_category if error_category in _ERRORS else "unknown"
        elapsed = (time.perf_counter() - event.pop("started")) * 1000
        row = {
            "sequence": event["sequence"],
            "provider_call_index": event["provider_call_index"],
            "tool": event["tool"],
            "operation": event["operation"],
            "backend": event["backend"],
            "origin": event["origin"],
            "outcome": outcome,
            "duration_ms": round(elapsed, 3),
            "records_returned": event["records_returned"],
            "records_modified": event["records_modified"],
            "error_category": error_category,
            "write_attempted": event["write_attempted"],
            "write_succeeded": event["write_succeeded"],
            "backend_reached": event["backend_reached"],
        }
        if self.run_id is not None or self.question_id is not None or event["query_present"]:
            row.update({
                "run_id": event["run_id"],
                "question_id": event["question_id"],
                "architecture": event["architecture"],
                "records_retrieved": event["records_retrieved"],
                "query_present": event["query_present"],
                "query_characters": event["query_characters"],
                "query_fingerprint": event["query_fingerprint"],
                "retrieved_memory_ids": event.get("retrieved_memory_ids", []),
                "result_characters": event.get("result_characters"),
                "result_token_estimate": event.get("result_token_estimate"),
                "result_status": outcome,
                "snapshot_hash": event["snapshot_hash"],
                "expected_fact_present_in_snapshot": event["expected_fact_present_in_snapshot"],
                "instruction_characters": event.get("instruction_characters"),
                "instruction_sha256": event.get("instruction_sha256"),
            })
        if self.include_query_text and isinstance(event.get("query_text"), str):
            row["query_text"] = event["query_text"]
        _ACTIVE.reset(token)
        try:
            with self._lock, self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError:
            self.write_error = True

    @staticmethod
    def active_event():
        return _ACTIVE.get()

    @staticmethod
    def set_records_returned(count):
        event = _ACTIVE.get()
        if event is not None and isinstance(count, int) and count >= 0:
            event["records_returned"] = count

    @staticmethod
    def set_records_retrieved(count):
        event = _ACTIVE.get()
        if event is not None and isinstance(count, int) and count >= 0:
            event["records_retrieved"] = count

    @staticmethod
    def set_result(result, memory_ids=None):
        event = _ACTIVE.get()
        if event is None:
            return
        if isinstance(result, str):
            event["result_characters"] = len(result)
            try:
                from agent.model_metadata import estimate_tokens_rough
                event["result_token_estimate"] = estimate_tokens_rough(result)
            except Exception:
                event["result_token_estimate"] = None
        if isinstance(memory_ids, (list, tuple)):
            event["retrieved_memory_ids"] = [value for value in memory_ids
                                             if isinstance(value, str) and len(value) <= 200]

    @staticmethod
    def mark_backend_reached():
        event = _ACTIVE.get()
        if event is not None:
            event["backend_reached"] = True

    @staticmethod
    def set_write_result(*, attempted, succeeded, records_modified=None, backend_reached=None):
        event = _ACTIVE.get()
        if event is None:
            return
        event["write_attempted"] = bool(attempted)
        event["write_succeeded"] = bool(succeeded)
        if isinstance(records_modified, int) and records_modified >= 0:
            event["records_modified"] = records_modified
        if isinstance(backend_reached, bool):
            event["backend_reached"] = backend_reached

def safe_tool_operation(args: dict) -> str:
    """Map only fixed action values; never retain arbitrary argument text."""
    action = args.get("action") if isinstance(args, dict) else None
    if isinstance(action, str) and action in {"add", "replace", "remove"}:
        return action
    if isinstance(action, str) and action in {"recall", "remember", "source", "history"}:
        return action
    if isinstance(args, dict) and isinstance(args.get("operations"), list):
        actions = {item.get("action") for item in args["operations"]
                   if isinstance(item, dict) and isinstance(item.get("action"), str)}
        return "batch" if actions <= {"add", "replace", "remove"} else "unknown"
    return "search" if isinstance(args, dict) else "unknown"


def safe_query_metadata(args: dict, run_id: str | None, *, include_text=False) -> dict:
    """Keep a per-run comparable fingerprint and size, never raw args by default."""
    query = args.get("query") if isinstance(args, dict) else None
    if not isinstance(query, str) and isinstance(args, dict):
        query = args.get("source_ref")
    if not isinstance(query, str) or not query.strip():
        return {"query_present": False, "query_characters": 0, "query_fingerprint": None}
    normalized = " ".join(query.split()).casefold()
    digest = hashlib.sha256(f"{run_id or ''}\0{normalized}".encode("utf-8", errors="replace")).hexdigest()[:20]
    result = {"query_present": True, "query_characters": len(query), "query_fingerprint": digest}
    if include_text:
        result["query_text"] = query
    return result


def correlate_memory_tool_usage(events: list[dict], usage_observation: dict) -> list[dict]:
    """Attach the requesting and following provider-call receipts to each event."""
    calls = (usage_observation or {}).get("per_call_usage") or []
    by_index = {row.get("call_sequence"): row for row in calls if isinstance(row, dict)}
    for event in events:
        index = event.get("provider_call_index")
        request = by_index.get(index, {}) if isinstance(index, int) else {}
        continuation_index = index + 1 if isinstance(index, int) else None
        continuation = by_index.get(continuation_index, {}) if continuation_index else {}
        event["continuation_call_index"] = continuation_index
        event["continuation_followed"] = bool(continuation)
        for label, call in (("request", request), ("continuation", continuation)):
            normalized = call.get("normalized") or {}
            if call:
                event[f"{label}_provider_usage"] = {
                    "input_tokens": normalized.get("provider_total_input_tokens"),
                    "cached_input_tokens": normalized.get("cached_input_tokens"),
                    "output_tokens": normalized.get("output_tokens"),
                    "total_tokens": normalized.get("provider_total_tokens"),
                }
    return events


def safe_error_category(exc: BaseException) -> tuple[str, str]:
    """Return (outcome, category) without serializing exception messages."""
    if isinstance(exc, PermissionError):
        return "denied", "validation_or_policy"
    name = type(exc).__name__.casefold()
    if "timeout" in name or name in {"timeoutexception", "readtimeout", "connecttimeout"}:
        return "timeout", "timeout"
    return "failure", "backend_error"


def count_modified_records(operation: str, result: dict) -> int | None:
    """Derive counts from safe structural evidence; never copy memory entry text."""
    if operation in {"replace", "remove"}:
        key = "replaced_entry" if operation == "replace" else "removed_entry"
        return int(bool(result.get(key))) if result.get("success") is True else 0
    if operation == "add" and result.get("success") is True:
        message = result.get("message")
        if message == "Entry added.":
            return 1
        if message == "Entry already exists (no duplicate added).":
            return 0
    if operation == "remember" and result.get("success") is True and isinstance(result.get("id"), str):
        return 1
    if operation == "batch" and result.get("success") is True:
        operations = result.get("operations")
        if isinstance(operations, list) and all(item in {"replace", "remove"} for item in operations):
            return len(operations)
    return 0 if result.get("success") is False else None
