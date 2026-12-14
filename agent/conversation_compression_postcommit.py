"""Follow-ups to a committed compression. The database write already happened, so nothing here may
raise, undo it or report it as failed: fallible steps go through ``run_best_effort``.
"""
from __future__ import annotations

from typing import Any, Optional

from agent.degraded import run_best_effort


def _stamp_published_markers(agent: Any, messages: list, compressed: list, compressed_user_turn_outcome: str) -> None:
    """Mark what the child publication made durable, so no later flush re-inserts it."""
    from agent.context_compressor import _DB_PERSISTED_MARKER
    from agent.conversation_compression import _is_real_user_message, _stamp_scoped_twins
    # `already_present` stamping is done by run_agent's _sync_persisted_markers;
    # this branch covers inserted/merged only; direct callers must use that wrapper.
    if compressed_user_turn_outcome in {"inserted", "merged"}:
        # Stamp the anchor source row itself, not the (drifted, possibly out-of-range)
        # persist index; don't match the HANDOFF row — for `merged` it is a superset.
        _compressed_anchor_source = next((m for m in reversed(messages) if _is_real_user_message(m)), None)
        if isinstance(_compressed_anchor_source, dict):
            _compressed_anchor_source[_DB_PERSISTED_MARKER] = True
            _session_messages = getattr(agent, "_session_messages", None)
            if isinstance(_session_messages, list) and _session_messages is not messages:
                # Adoption may leave _session_messages on the pre-adoption list with an out-of-range idx; stamp every
                # scoped twin against the ANCHOR SOURCE, as the wrapper. An already-stamped exact twin still
                # suppresses the broad pass here, or a content-equal old duplicate would get stamped.
                _stamp_scoped_twins(_session_messages, _compressed_anchor_source, exact_counts_stamped=True)
    for _handoff_message in compressed:
        if isinstance(_handoff_message, dict):
            _handoff_message[_DB_PERSISTED_MARKER] = True


def _save_prompt(agent: Any, step: str, prompt: str) -> bool:
    def _save() -> bool:
        agent._session_db.update_system_prompt(agent.session_id, prompt)
        return True

    return bool(run_best_effort(agent, step, _save))


def _adopt_stored_prompt(agent: Any, system_message: str, stored_prompt: str) -> None:
    """Send the bytes the row holds: a resumed process restores exactly those."""
    from agent.system_prompt import reconstruct_static_prefix
    agent._cached_system_prompt = stored_prompt
    run_best_effort(
        agent, "restoring the stable prompt prefix", reconstruct_static_prefix, agent,
        system_message=system_message, log_label="compression unsaved-prompt")


def _snapshot_child_prompt(agent: Any, system_message: str, published_prompt: str) -> None:
    """Rebuild under the child id (it gets its own compact memory snapshot) and adopt the result only
    once it is saved; otherwise keep the published prompt, which the child row already holds."""
    def _rebuild() -> str:
        agent._invalidate_system_prompt()
        return agent._build_system_prompt(system_message)

    rebuilt = run_best_effort(agent, "rebuilding the new session's system prompt", _rebuild)
    if rebuilt and _save_prompt(agent, "saving the new session's system prompt", rebuilt):
        agent._cached_system_prompt = rebuilt
    else:
        _adopt_stored_prompt(agent, system_message, published_prompt)


def adopt_published_child(
    agent: Any, messages: list, compressed: list, *, new_session_id: str, old_session_id: str, old_title: Any,
    new_system_prompt: str, compressed_user_turn_outcome: str, system_message: str,
) -> None:
    """Re-point the agent at the published child. Nothing here may undo or fail the commit."""
    from agent.conversation_compression import _carry_session_state_to_child, _rebind_session_context
    agent.session_id = new_session_id
    agent._db_flush_scan_prefix = None
    agent._session_db_created = True
    agent._last_flushed_db_idx = len(compressed)
    agent._flushed_db_message_session_id = new_session_id
    run_best_effort(
        agent, "marking the saved messages", _stamp_published_markers, agent, messages, compressed,
        compressed_user_turn_outcome)
    run_best_effort(agent, "rebinding the session context", _rebind_session_context, new_session_id)
    run_best_effort(agent, "carrying session state over", _carry_session_state_to_child, agent, old_session_id, old_title)
    # A detached (seeded-prompt) agent must not replace the live session's prompt with its reduced build.
    if (getattr(agent, "_compact_initial_context_requested", False)
            and getattr(agent, "_retain_seeded_system_prompt", False) is not True):
        _snapshot_child_prompt(agent, system_message, new_system_prompt)


def settle_in_place_commit(
    agent: Any, compressed: list, verbatim_tail: Optional[list], new_system_prompt: str, system_message: str,
) -> None:
    """Follow-up to a durable ``archive_and_compact``. Nothing here may undo or fail the commit."""
    from agent.context_compressor import stamp_db_persisted_markers
    # Reset the flush identity set so next turn diffs against the COMPACTED transcript.
    agent._flushed_db_message_ids = set()
    agent._last_flushed_db_idx = 0
    # compress() returned marker-swept copies; stamp them as persisted or the next flush re-INSERTs the whole
    # compacted transcript, doubling the live set. The verbatim tail is stamped as well: a seam fold drops its
    # first row from `compressed`, and the stamps tell the caller the tail is already in the list.
    run_best_effort(
        agent, "marking the saved messages", stamp_db_persisted_markers, [*compressed, *(verbatim_tail or ())])
    # In-place still updates the current row's prompt; rotation publishes it atomically.
    if _save_prompt(agent, "saving the system prompt", new_system_prompt):
        return
    stored = run_best_effort(
        agent, "reading the saved system prompt",
        lambda: (agent._session_db.get_session(agent.session_id) or {}).get("system_prompt"))
    if stored:  # with nothing stored, a resume rebuilds anyway
        _adopt_stored_prompt(agent, system_message, stored)


def clear_archived_labels(agent: Any, old_session_id: str) -> None:
    labels_db = getattr(agent, "_session_db", None)
    if callable(clear_labels := getattr(type(labels_db), "clear_session_activity_labels", None)):
        clear_labels(labels_db, old_session_id)


def warn_repeated_compression(agent: Any) -> None:
    """Route via _emit_status so the warning reaches gateway platforms; store it on
    _compression_warning so a late-bound status_callback can replay it."""
    count = agent.context_compressor.compression_count
    if count >= 2:
        message = (
            f"{agent.log_prefix}⚠️  Session compressed {count} times — accuracy may degrade. Consider /new to start fresh."
        )
        agent._compression_warning = message
        agent._emit_diagnostic_status(message)


def record_completed_compaction(compressor: Any, *, used_fallback: bool, feasibility_skip: bool) -> None:
    record_boundary = getattr(type(compressor), "record_completed_compaction", None)
    if callable(record_boundary):
        record_boundary(compressor, used_fallback=used_fallback, feasibility_skip=feasibility_skip)
    else:
        compressor._verify_compaction_cleared_threshold = True
