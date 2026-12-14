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
# Likewise for a snapshot whose session keeps ``memd_memory`` and drops the built-in ``memory`` tool.
MEMD_ONLY_MARKER = "+memd-only"


def apply_tool_surface(agent, snapshot) -> None:
    """Give the session the memory tools its saved snapshot was built for.

    Read from the saved row, not config, so a resumed or rebuilt session keeps the tools[] it started with.
    """
    method = str((snapshot or {}).get("generation_method") or "")
    hide_memd, hide_builtin = LIST_ONLY_MARKER in method, MEMD_ONLY_MARKER in method
    restore_builtin = getattr(agent, "_builtin_memory_hidden", False) is True and not hide_builtin
    restore_memd = getattr(agent, "_memd_tool_hidden", False) is True and not hide_memd
    agent._memd_tool_hidden, agent._builtin_memory_hidden = hide_memd, hide_builtin
    tools = list(getattr(agent, "tools", None) or [])
    names = getattr(agent, "valid_tool_names", None)
    if restore_builtin:
        for definition in getattr(agent, "_replaced_memory_defs", ()):
            tools = [t for t in tools if _name(t) != _name(definition)] + [definition]
            names.add(_name(definition))
    if hide_builtin:
        replaced = [t for t in tools if _name(t) in ("memory", "memd_memory")]
        if any(_name(t) == "memory" for t in replaced):
            agent._replaced_memory_defs = replaced
    if hide_memd or hide_builtin or restore_builtin:
        agent.tools = shape_memory_tools(agent, tools)
        for hidden, gone in ((hide_memd, "memd_memory"), (hide_builtin, "memory")):
            if hidden and names is not None:
                names.discard(gone)
    if restore_memd:
        from agent.memory_manager import inject_memory_provider_tools
        inject_memory_provider_tools(agent)


def shape_memory_tools(agent, tools: list) -> list:
    """``tools`` without the memory tool this session dropped; a sole ``memd_memory`` gets its editing schema."""
    if getattr(agent, "_memd_tool_hidden", False) is True:
        return [t for t in tools if _name(t) != "memd_memory"]
    if getattr(agent, "_builtin_memory_hidden", False) is not True:
        return tools
    manager = getattr(agent, "_memory_manager", None)
    provider = manager.get_provider("hermes-memd") if manager else None
    sole = getattr(provider, "sole_tool_schema", None)
    background = getattr(agent, "_save_mode", "model") == "background"
    return [{"type": "function", "function": sole(background=background)} if sole and _name(t) == "memd_memory" else t
            for t in tools if _name(t) != "memory"]


def _name(tool) -> str:
    return (tool.get("function") or {}).get("name", "")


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


def _single_tool_request(agent) -> dict:
    """The snapshot kind to ask for: opted in, a primary agent, and both memory tools on offer."""
    names = getattr(agent, "valid_tool_names", None) or ()
    if (getattr(agent, "_compact_initial_context_single_tool", False) is not True
            or getattr(agent, "platform", None) == "subagent"
            or not ("memory" in names or getattr(agent, "_builtin_memory_hidden", False) is True)
            or not ("memd_memory" in names or getattr(agent, "_memd_tool_hidden", False) is True)):
        return {}
    keep = getattr(agent, "_compact_initial_context_kept_tool", "memory")
    if keep == "memd_memory" and _reviews_write_with_memory_tool(agent):
        return {}
    return {"memd_only": True} if keep == "memd_memory" else {"list_only": True}


def _reviews_write_with_memory_tool(agent) -> bool:
    """Selective or background-only saving relies on reviews that call ``memory``; reconciliation calls no tool."""
    selective = getattr(agent, "_selective_review", False) is True
    if not (selective or getattr(agent, "_save_mode", "model") == "background"):
        return False
    from agent import review_reconcile
    return not (selective and review_reconcile.enabled(agent))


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
        **_single_tool_request(agent),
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
