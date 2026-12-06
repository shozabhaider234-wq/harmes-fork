"""Session-lineage persistence for the immutable Rust-backed initial context."""
from __future__ import annotations

import hashlib
import logging
import time

from agent.degraded import report_degraded

logger = logging.getLogger(__name__)

# A ceiling, not a target. Large enough to list a store filled to the default memory limits.
DEFAULT_TOKEN_BUDGET = 1500


def load_or_create(agent, provider, create: bool = True):
    """``(text, snapshot)`` for the agent's session, or ``(unavailable notice, None)``. Never raises.

    ``provider`` is None when hermes-memd could not be loaded; a saved snapshot is still used.
    ``create`` is False for a rebuild that only checks a saved prompt.
    """
    try:
        snapshot = _load(agent, provider, create)
    except Exception as exc:
        report_degraded(agent, "Compact memory snapshot unavailable", exc)
        snapshot = None
    if snapshot is None:
        return unavailable_notice(agent), None
    logger.info(
        "Compact initial context snapshot_id=%s lineage_id=%s token_budget=%s token_count=%s "
        "token_count_method=%s selected_memory_count=%s truncated=%s budget_respected=%s generation_elapsed_ms=%s",
        snapshot["snapshot_hash"], snapshot["lineage_id"], snapshot["token_budget"], snapshot["token_count"],
        *(snapshot.get(key) for key in (
            "token_count_method", "selected_memory_count", "truncated", "budget_respected", "generation_elapsed_ms")),
    )
    return snapshot["context_text"], snapshot


def unavailable_notice(agent) -> str:
    """What the model sees in place of a snapshot. Not a snapshot, so never persisted as one."""
    recall = ""
    if "memd_memory" in (getattr(agent, "valid_tool_names", None) or ()):
        recall = ("If you need historical information that is not in this conversation, use `memd_memory.recall`. "
                  "If recall fails, say that memory is unavailable. ")
    return ("COMPACT MEMORY SNAPSHOT: unavailable.\n"
            f"This does not mean a fact was never recorded. {recall}Do not guess.")


def _load(agent, provider, create: bool):
    """The saved snapshot, else (when ``create``) a newly saved one. Existing rows are never replaced."""
    session_id = str(getattr(agent, "session_id", "") or "")
    db = getattr(agent, "_session_db", None)
    if not session_id or db is None:
        raise RuntimeError("compact initial context requires a persisted session")
    existing = db.get_initial_context_snapshot(session_id)
    if existing is not None:
        _verify(session_id, existing)
        return existing
    if not create:
        return None
    if provider is None:
        raise RuntimeError("hermes-memd could not be loaded; check this profile's memd.json")

    get_session = getattr(db, "get_session", None)
    if callable(get_session) and not get_session(session_id):
        # Prompt construction normally precedes the first session-row insert so
        # the row is born with its full prompt. Compact context also needs a row
        # for its FK; the normal turn-start persistence immediately fills prompt.
        ensure = getattr(agent, "_ensure_db_session", None)
        if not callable(ensure):
            raise RuntimeError("session row must exist before compact-context persistence")
        ensure()

    budget = max(1, int(getattr(agent, "_initial_context_token_budget", DEFAULT_TOKEN_BUDGET)))
    # Taken before reading memory, so a fact written during the build counts as newer.
    as_of = time.time()
    text, receipt = provider.build_initial_context(
        token_budget=budget,
        token_counter=getattr(agent, "_initial_context_token_counter", None),
    )
    candidate = {
        "lineage_id": session_id,
        "context_text": text,
        "snapshot_version": 1,
        "snapshot_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "created_at": as_of,
        "token_count": int(receipt["token_count"]),
        "token_budget": budget,
        "selected_memory_ids": receipt["selected_memory_ids"],
        "generation_method": receipt["generation_method"],
        "configuration_version": "compact-initial-context-v1",
    }
    _verify(session_id, candidate)
    stored = db.store_initial_context_snapshot(session_id, candidate, {
        "token_count_method": receipt.get("token_count_method", "unavailable"),
        "selected_memory_count": receipt.get("selected_count", len(receipt["selected_memory_ids"])),
        "truncated": receipt.get("truncated", False),
        "budget_respected": candidate["token_count"] <= budget,
        "generation_elapsed_ms": receipt.get("generation_elapsed_ms", 0),
    })
    # Concurrent builders all use whatever was persisted, diagnostics included.
    stored = db.get_initial_context_snapshot(session_id) or stored
    _verify(session_id, stored)
    return stored


def _verify(session_id, snapshot):
    if snapshot["lineage_id"] != session_id:
        raise RuntimeError("persisted compact initial context belongs to another lineage")
    if not snapshot["context_text"].strip():
        raise RuntimeError("compact initial context is blank")
    digest = hashlib.sha256(snapshot["context_text"].encode("utf-8")).hexdigest()
    if snapshot["snapshot_hash"] != digest:
        raise RuntimeError("persisted compact initial context failed hash verification")
    if snapshot["token_count"] > snapshot["token_budget"]:
        raise RuntimeError("persisted compact initial context exceeds its token budget")
