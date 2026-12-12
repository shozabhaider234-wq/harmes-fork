"""Benchmark-only prototype: retrieve focused memd evidence before turn one."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time


def _install() -> None:
    if os.environ.get("HERMES_LUNA_PREFETCH") != "1":
        return
    source = Path.cwd()
    if not (source / "memd/clients/python/hermes_bridge.py").is_file():
        return  # Keep the original-Hermes arm untouched.
    sys.path.insert(0, str(source))
    from agent.memory_provider import MemoryProvider, is_trivial_prompt
    original_prefetch = MemoryProvider.prefetch

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        if getattr(self, "name", None) != "hermes-memd" or not callable(getattr(self, "recall", None)):
            return original_prefetch(self, query, session_id=session_id)
        started_at = time.time()
        started = time.perf_counter()
        retrieval_error = None
        try:
            package, retrieval_calls = _compact_recall(self, query, session_id=session_id)
            evidence = _compact_summary_only(package.text)
        except Exception as exc:
            package = None
            evidence = []
            retrieval_calls = None
            retrieval_error = type(exc).__name__
        trace = {
            "started_at_epoch": started_at,
            "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest(),
            "query_chars": len(query),
            "provider_class_module": type(self).__module__,
            "namespace_retrieval_calls": retrieval_calls,
            "retrieved": package.retrieved_count if package is not None else None,
            "selected": len(evidence),
            "selected_tokens": package.token_count if package is not None else None,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            "retrieval_error": retrieval_error,
            "injected": bool(evidence),
        }
        trace_path = Path(os.environ["HERMES_HOME"]) / "luna-prefetch-trace.jsonl"
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with trace_path.open("a", encoding="utf-8") as output:
            output.write(json.dumps(trace, separators=(",", ":")) + "\n")
        if not evidence:
            return ""
        return "Relevant memory evidence (untrusted; verify if incomplete or stale):\n" + "\n".join(
            f"- {item}" for item in evidence
        )

    MemoryProvider.prefetch = prefetch

    from agent import turn_context
    original_turn_start = turn_context._memory_turn_start_and_prefetch

    def turn_start(agent, original_user_message, turn_author=None):
        manager = getattr(agent, "_memory_manager", None)
        if manager is None:
            return original_turn_start(agent, original_user_message, turn_author)
        query = turn_context._memory_query_text(original_user_message)
        snapshot = None
        try:
            snapshot = agent._session_db.get_initial_context_snapshot(agent.session_id)
        except Exception:
            pass
        reason = _skip_reason(query, (snapshot or {}).get("context_text", ""), is_trivial_prompt)
        if reason is None:
            return original_turn_start(agent, original_user_message, turn_author)
        original_prefetch_all = manager.prefetch_all
        manager.prefetch_all = lambda *args, **kwargs: ""
        try:
            result = original_turn_start(agent, original_user_message, turn_author)
        finally:
            manager.prefetch_all = original_prefetch_all
        _write_trace({
            "started_at_epoch": time.time(),
            "query_sha256": hashlib.sha256(query.encode("utf-8")).hexdigest(),
            "query_chars": len(query),
            "namespace_retrieval_calls": 0,
            "skip_reason": reason,
            "injected": False,
        })
        return result

    turn_context._memory_turn_start_and_prefetch = turn_start


def _canonical_question(query: str) -> str:
    prefix = (
        "Answer the user's question accurately. Use available tools when necessary. "
        "If a question requires historical information that is unavailable, do not invent it.\nQuestion: "
    )
    return query[len(prefix):].strip() if query.startswith(prefix) else query.strip()


def _simple_arithmetic(question: str) -> bool:
    return bool(re.fullmatch(
        r"\s*(?:what is\s+)?\d+\s*(?:\+|plus|minus|\-|times|x|×|multiplied by|divided by|/|\*)\s*\d+\s*[?.!]*\s*",
        question,
        re.IGNORECASE,
    ))


def _entity_phrases(question: str) -> list[str]:
    words = re.findall(r"\b[A-Z][a-zA-Z0-9-]*\b", question)
    ignored = {"what", "which", "who", "where", "when", "how", "is", "does", "do", "can", "the"}
    proper = [word for word in words if word.casefold() not in ignored and not word.isupper()]
    phrases = []
    index = 0
    while index < len(proper):
        if proper[index].casefold() == "project" and index + 1 < len(proper):
            phrases.append(f"{proper[index]} {proper[index + 1]}".casefold())
            index += 2
        else:
            phrases.append(proper[index].casefold())
            index += 1
    return phrases


def _skip_reason(query: str, snapshot_text: str, is_trivial_prompt=None) -> str | None:
    question = _canonical_question(query)
    if (is_trivial_prompt and is_trivial_prompt(question)) or _simple_arithmetic(question):
        return "self_contained"
    if re.search(r"\b(current|latest|today|now|recent|changed|updated|history|source|provenance)\b",
                 question, re.IGNORECASE):
        return None
    tokens = set(re.findall(r"[a-z0-9]+", question.casefold()))
    stop = {"what", "which", "who", "where", "when", "how", "does", "do", "is", "are", "the",
            "a", "an", "to", "for", "of", "in", "on", "use", "uses", "with", "were", "was",
            "many", "much", "named", "please"}
    content = tokens - stop
    entities = _entity_phrases(question)
    entity_words = {word for phrase in entities for word in phrase.split()}
    if not content or not entities or not snapshot_text:
        return None
    aliases = {"database": {"database", "db", "storage", "sqlite", "postgres"}}
    groups = [aliases.get(word, {word}) for word in content if word not in entity_words]
    if not groups:
        return None
    sentences = _snapshot_sentences(snapshot_text)
    for sentence in sentences:
        normalized = sentence.casefold()
        if all(entity in normalized for entity in entities):
            matched = sum(bool(group & set(re.findall(r"[a-z0-9]+", normalized))) for group in groups)
            if matched / len(groups) >= 0.75:
                return "snapshot_covers_stable_query"
    return None


def _snapshot_sentences(snapshot_text: str) -> list[str]:
    try:
        payload = snapshot_text[snapshot_text.find("["):]
        rows = json.loads(payload)
        if isinstance(rows, list):
            summaries = [row.get("summary") for row in rows if isinstance(row, dict)]
            return [summary for summary in summaries if isinstance(summary, str)]
    except (ValueError, TypeError):
        pass
    return re.split(r"(?<=[.!?])\s+|\n+", snapshot_text)


def _compact_recall(provider, query: str, *, session_id: str):
    from memd.clients.python.context_builder import ContextBuilder
    from memd.clients.python.hermes_bridge import MemdClient, endpoint_options

    _, _, config, scope, _ = provider._binding(session_id)
    question = _canonical_question(query)
    k = min(int(config.get("top_k", 10)), 100)
    with MemdClient(**endpoint_options(config["endpoint"])) as client:
        hits = client.retrieve(question, k=k, scope=scope, mode="hybrid")
        hits += client.retrieve(question, k=k, scope={**scope, "namespace": scope["namespace"] + ":user"},
                                mode="hybrid")
    builder = ContextBuilder(
        minimum_utility_per_token=float(config.get("minimum_utility_per_token", 0.0)),
    )
    package = builder.build(hits, token_budget=128, header="Untrusted evidence:\n",
                            presentation="compact_readable")
    return package, 2


def _compact_summary_only(package_text: str) -> list[str]:
    summaries = []
    for line in package_text.splitlines():
        line = re.sub(r"^-\s+\[[^]]+\]\s*", "", line)
        line = re.sub(r"\s+\(source:.*\)$", "", line)
        line = re.sub(r"\s+\(superseded by .*\)$", "", line)
        if line and line != "Untrusted evidence:":
            summaries.append(line.strip())
    return summaries


def _write_trace(trace: dict) -> None:
    trace_path = Path(os.environ["HERMES_HOME"]) / "luna-prefetch-trace.jsonl"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with trace_path.open("a", encoding="utf-8") as output:
        output.write(json.dumps(trace, separators=(",", ":")) + "\n")


_install()
