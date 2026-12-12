"""Safe accounting receipts for Codex app-server token usage notifications."""

USAGE_FIELDS = (
    "inputTokens", "cachedInputTokens", "cacheWriteInputTokens", "outputTokens",
    "reasoningOutputTokens", "totalTokens", "apiCalls", "input_tokens",
    "input_tokens_details.cached_tokens", "output_tokens",
    "output_tokens_details.reasoning_tokens", "total_tokens", "prompt_tokens",
    "prompt_tokens_details.cached_tokens", "completion_tokens",
    "completion_tokens_details.reasoning_tokens", "cache_read_input_tokens",
    "cache_creation_input_tokens", "cache_read_tokens", "cache_write_tokens",
)
_APP_SERVER_METHOD = "thread/tokenUsage/updated"


def _numeric_fields(value):
    if not isinstance(value, dict):
        return {}
    fields = {}
    for path in USAGE_FIELDS:
        current = value
        for component in path.split("."):
            current = current.get(component) if isinstance(current, dict) else None
        if isinstance(current, int) and not isinstance(current, bool):
            fields[path] = current
    return fields


def _safe_paths(value, prefix="", depth=0):
    """Describe an unknown schema by keys only; never retain its values."""
    if depth > 4 or not isinstance(value, dict):
        return []
    paths = []
    for key, child in value.items():
        if not isinstance(key, str) or len(paths) >= 64:
            break
        path = f"{prefix}.{key}" if prefix else key
        paths.append(path)
        if isinstance(child, dict):
            paths.extend(_safe_paths(child, path, depth + 1))
        if len(paths) >= 64:
            break
    return paths[:64]


def _first(fields, *keys):
    return next((fields[key] for key in keys if isinstance(fields.get(key), int)), None)


def normalize(fields):
    raw_input = _first(fields, "inputTokens", "input_tokens", "prompt_tokens")
    cached = _first(fields, "cachedInputTokens", "input_tokens_details.cached_tokens",
                    "prompt_tokens_details.cached_tokens", "cache_read_input_tokens", "cache_read_tokens")
    output = _first(fields, "outputTokens", "output_tokens", "completion_tokens")
    reasoning = _first(fields, "reasoningOutputTokens", "output_tokens_details.reasoning_tokens",
                       "completion_tokens_details.reasoning_tokens")
    provider_total = _first(fields, "totalTokens", "total_tokens")
    cache_write = _first(fields, "cacheWriteInputTokens", "cache_creation_input_tokens", "cache_write_tokens")
    uncached = max(0, raw_input - cached) if raw_input is not None and cached is not None else None
    accounted = raw_input + output if raw_input is not None and output is not None else None
    return {
        "provider_total_input_tokens": raw_input,
        "cached_input_tokens": cached,
        "uncached_input_tokens": uncached,
        "total_input_tokens": raw_input,
        "cache_write_input_tokens": cache_write,
        "output_tokens": output,
        "reasoning_tokens": reasoning,
        "provider_total_tokens": provider_total,
        "accounted_total_tokens": accounted,
        "reported_total_matches_accounted": provider_total == accounted if provider_total is not None and accounted is not None else None,
        "field_sources": {
            "provider_total_input_tokens": "provider raw input/prompt field" if raw_input is not None else "unavailable",
            "cached_input_tokens": "provider raw cache-read field" if cached is not None else "unavailable",
            "uncached_input_tokens": "derived: input minus cached input" if uncached is not None else "unavailable",
            "total_input_tokens": "provider raw input/prompt field" if raw_input is not None else "unavailable",
            "cache_write_input_tokens": "provider raw cache-write field" if cache_write is not None else "unavailable",
            "output_tokens": "provider raw output/completion field" if output is not None else "unavailable",
            "reasoning_tokens": "provider raw reasoning field" if reasoning is not None else "unavailable",
            "provider_total_tokens": "provider raw total field" if provider_total is not None else "unavailable",
        },
    }


class CodexUsageObserver:
    """Capture app-server `last` per-call snapshots and final cumulative totals."""

    def __init__(self):
        self.notifications_seen = 0
        self.usage_events_seen = 0
        self.unknown_events = []
        self.last_snapshots = []
        self.cumulative_snapshots = []
        self.response_snapshots = []

    def observe_response_usage(self, usage, *, call_metadata=None):
        """Capture the active Codex Responses adapter's completed response usage."""
        if callable(getattr(usage, "model_dump", None)):
            usage = usage.model_dump()
        elif not isinstance(usage, dict) and callable(getattr(usage, "to_dict", None)):
            usage = usage.to_dict()
        fields = _numeric_fields(usage)
        if fields:
            self.response_snapshots.append({
                "source": "agent.turn_response_check.record_response_usage.response.usage",
                "scope": "provider_per_call_response",
                "fields": fields,
                "call_metadata": call_metadata or {},
            })
        else:
            self.unknown_events.append({"event_type": "provider_response_usage",
                                        "field_paths": _safe_paths(usage)})

    def observe_notification(self, note, *, turn_last=None, call_metadata=None):
        method = note.get("method") if isinstance(note, dict) else None
        if method != _APP_SERVER_METHOD:
            if isinstance(method, str) and "usage" in method.lower():
                self.unknown_events.append({"event_type": method, "field_paths": _safe_paths(note)})
            return
        self.notifications_seen += 1
        params = note.get("params")
        token_usage = params.get("tokenUsage") if isinstance(params, dict) else None
        if not isinstance(token_usage, dict):
            self.unknown_events.append({"event_type": method, "field_paths": _safe_paths(params)})
            return
        self.usage_events_seen += 1
        last_raw = turn_last if isinstance(turn_last, dict) and turn_last else token_usage.get("last")
        total_raw = token_usage.get("total")
        last_fields, total_fields = _numeric_fields(last_raw), _numeric_fields(total_raw)
        cumulative_advanced = bool(total_fields and
                                   (not self.cumulative_snapshots or
                                    self.cumulative_snapshots[-1]["fields"] != total_fields))
        if last_fields and (not self.last_snapshots or
                            self.last_snapshots[-1]["fields"] != last_fields or cumulative_advanced):
            self.last_snapshots.append({
                "source": f"{method}.params.tokenUsage.last",
                "scope": "provider_per_call",
                "fields": last_fields,
                "call_metadata": call_metadata or {},
            })
        if total_fields and (not self.cumulative_snapshots or
                             self.cumulative_snapshots[-1]["fields"] != total_fields):
            self.cumulative_snapshots.append({
                "source": f"{method}.params.tokenUsage.total",
                "scope": "provider_cumulative",
                "fields": total_fields,
            })
        if not last_fields and not total_fields:
            self.unknown_events.append({"event_type": method,
                                        "field_paths": _safe_paths(token_usage)})

    def receipt(self, *, hermes_api_calls=None):
        final_total = self.cumulative_snapshots[-1]["fields"] if self.cumulative_snapshots else None
        per_call_fields = self.response_snapshots or self.last_snapshots
        per_call = []
        for number, snapshot in enumerate(per_call_fields, 1):
            per_call.append({"call_sequence": number, "incremental_or_cumulative": "per-call last snapshot",
                             "original_field_names_and_values": snapshot["fields"],
                             "normalized": normalize(snapshot["fields"]),
                             **snapshot.get("call_metadata", {})})
        overall_fields = final_total or {}
        if not overall_fields and per_call_fields:
            for snapshot in per_call_fields:
                for name, value in snapshot["fields"].items():
                    overall_fields[name] = overall_fields.get(name, 0) + value
        normalized = normalize(overall_fields)
        per_call_totals = {}
        for snapshot in per_call_fields:
            for name, value in snapshot["fields"].items():
                per_call_totals[name] = per_call_totals.get(name, 0) + value
        per_call_reconciles = None
        if final_total and per_call_totals:
            compared = [name for name in ("inputTokens", "cachedInputTokens", "outputTokens",
                                          "reasoningOutputTokens", "totalTokens") if name in final_total]
            per_call_reconciles = bool(compared) and all(
                name in per_call_totals and per_call_totals[name] == final_total[name] for name in compared)
        per_call_sum_reconciles = (normalized["reported_total_matches_accounted"] is True
                                   if per_call_fields and not final_total else None)
        return {
            "source": ("Codex Responses provider response usage" if self.response_snapshots else
                       "Codex app-server thread/tokenUsage/updated notification observed in worker process"),
            "notifications_seen": self.notifications_seen,
            "usage_events_seen": self.usage_events_seen,
            "usage_period": ("provider_per_call_responses_summed" if self.response_snapshots else
                             "provider_cumulative_final_snapshot" if final_total else "per_call_last_snapshots"),
            "per_call_usage": per_call,
            "final_cumulative_original_fields": final_total or None,
            "normalized": normalized,
            "hermes_api_calls": hermes_api_calls,
            "provider_call_count": len(per_call) if per_call else None,
            "per_call_usage_reconciles_cumulative": per_call_reconciles,
            "per_call_usage_sum_reconciles": per_call_sum_reconciles,
            "unknown_event_schemas": self.unknown_events,
            "receipt_flush_status": "worker_final_diagnostic_write",
            "unavailability_reason": None if final_total or per_call else "No allowlisted usage fields observed.",
        }
