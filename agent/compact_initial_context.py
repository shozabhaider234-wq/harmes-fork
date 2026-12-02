"""Session-lineage persistence for the immutable Rust-backed initial context."""
from __future__ import annotations

import hashlib
import logging
import time

from agent.degraded import report_degraded

logger = logging.getLogger(__name__)

# A ceiling, not a target. Large enough to list a store filled to the default memory limits.
DEFAULT_TOKEN_BUDGET = 1500
# In ``generation_method`` of a snapshot that replaces ``memd_memory`` (memd's ``LIST_ONLY_MARKER``).
LIST_ONLY_MARKER = "+list-only"


def apply_tool_surface(agent, snapshot) -> None:
    """Hide ``memd_memory`` exactly when this session's saved snapshot was built to stand in for it.

    Read from the saved row, not config, so a resumed or rebuilt session keeps the tools[] it started with.
    """
    hidden = bool(snapshot) and LIST_ONLY_MARKER in str(snapshot.get("generation_method") or "")
    was_hidden = getattr(agent, "_memd_tool_hidden", False) is True
    agent._memd_tool_hidden = hidden
    if hidden:
        tools = getattr(agent, "tools", None) or []
        agent.tools = [t for t in tools if (t.get("function") or {}).get("name") != "memd_memory"]
        (getattr(agent, "valid_tool_names", None) or set()).discard("memd_memory")
    elif was_hidden:
        from agent.memory_manager import inject_memory_provider_tools
        inject_memory_provider_tools(agent)


def apply_saved_tool_surface(agent) -> None:
    """``apply_tool_surface`` for a turn that reuses the stored prompt instead of building one."""
    db = getattr(agent, "_session_db", None)
    if db is None or not getattr(agent, "_compact_initial_context_requested", False):
        return
    try:
        snapshot = db.get_initial_context_snapshot(str(agent.session_id))
    except Exception:
        logger.warning("Compact snapshot tool surface could not be read", exc_info=True)
        return
    apply_tool_surface(agent, snapshot)


def _may_replace_memd_tool(agent) -> bool:
    """Opted in, a primary agent, and the built-in memory tool remains for saving facts."""
    names = getattr(agent, "valid_tool_names", None) or ()
    return (getattr(agent, "_compact_initial_context_single_tool", False) is True
            and getattr(agent, "platform", None) != "subagent"
            and "memory" in names
            and ("memd_memory" in names or getattr(agent, "_memd_tool_hidden", False) is True))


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
        **({"list_only": True} if _may_replace_memd_tool(agent) else {}),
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
