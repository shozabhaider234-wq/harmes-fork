"""The compression database write is the single commit point (HER-19).

Whatever fails after it, the caller gets the committed result; only a failure
before it rolls back. Drives the real ``_compress_context`` path against a real
SessionDB.
"""

from __future__ import annotations

import logging

import pytest

from hermes_state import SessionDB
from tests.agent.test_compression_rotation_state import _build_agent_with_db, _seed_bulk_head


def _boom(*_args, **_kwargs):
    raise RuntimeError("injected post-commit failure")


@pytest.fixture
def db(tmp_path):
    session_db = SessionDB(db_path=tmp_path / "state.db")
    yield session_db
    session_db.close()


@pytest.mark.parametrize("in_place", [False, True])
def test_failures_after_the_commit_keep_the_result_and_run_every_step(db, monkeypatch, caplog, in_place):
    db.create_session("parent", source="telegram")
    _seed_bulk_head(db, "parent")
    agent = _build_agent_with_db(db, "parent")
    agent.compression_in_place = in_place
    messages = db.get_messages_as_conversation("parent")
    before = [m["content"] for m in messages]
    warnings, events, rebinds = [], [], []
    agent._emit_warning = warnings.append

    def _event(name, payload):
        events.append(name)
        _boom()

    agent.event_callback = _event
    agent.context_compressor.on_session_start.side_effect = _boom
    monkeypatch.setattr(db, "update_system_prompt", _boom)
    monkeypatch.setattr("agent.conversation_compression._reset_read_dedup_caches", _boom)
    monkeypatch.setattr("agent.conversation_compression._carry_session_state_to_child", _boom)
    monkeypatch.setattr("agent.conversation_compression.set_usage_anchor", _boom)
    monkeypatch.setattr("agent.compression_facade._sync_persisted_markers", _boom)
    monkeypatch.setattr("gateway.session_context.set_current_session_id", rebinds.append)
    # The rotation path rebuilds the child prompt after publication: let that rebuild fail too.
    agent._compact_initial_context_requested = True
    agent._compact_initial_context_extract_on_compaction = False
    real_build, builds = agent._build_system_prompt, []

    def _build(system_message=None):
        builds.append(1)
        if len(builds) > 1:
            _boom()
        return real_build(system_message)

    agent._build_system_prompt = _build

    with caplog.at_level(logging.WARNING):
        compressed, prompt = agent._compress_context(messages, "sys", approx_tokens=100_000)

    assert [m["content"] for m in compressed] != before
    assert prompt and prompt == agent._cached_system_prompt
    assert (agent.session_id == "parent") is in_place
    assert [m["content"] for m in db.get_messages(agent.session_id)] == [m["content"] for m in compressed]
    agent.context_compressor.on_session_start.assert_called_once()
    agent.context_compressor._record_compression_failure_cooldown.assert_not_called()
    assert events == ["session:compress"]
    assert agent.context_compressor.awaiting_real_usage_after_compression is True
    assert agent.session_id in rebinds
    assert "NOT be indexed" not in caplog.text
    assert any(r.exc_info for r in caplog.records)
    assert len([w for w in warnings if "injected post-commit failure" in w]) == 1


@pytest.mark.parametrize("in_place", [False, True])
def test_a_failed_prompt_save_leaves_the_agent_on_the_stored_prompt(db, monkeypatch, in_place):
    """A resumed process reads the row, so the live agent must send those bytes too."""
    db.create_session("parent", source="telegram")
    _seed_bulk_head(db, "parent")
    db.update_system_prompt("parent", "previous prompt")
    agent = _build_agent_with_db(db, "parent")
    agent.compression_in_place = in_place
    agent._cached_system_prompt = "previous prompt"
    agent._compact_initial_context_requested = True
    agent._compact_initial_context_extract_on_compaction = False
    builds = []

    def _build(system_message=None):
        builds.append(1)
        return f"prompt build {len(builds)}"

    agent._build_system_prompt = _build
    monkeypatch.setattr(db, "update_system_prompt", _boom)

    _compressed, prompt = agent._compress_context(
        db.get_messages_as_conversation("parent"), "sys", approx_tokens=100_000)

    assert builds, "the prompt was never rebuilt"
    assert prompt == agent._cached_system_prompt == db.get_session(agent.session_id)["system_prompt"]


@pytest.mark.parametrize("in_place", [False, True])
def test_a_failure_before_the_commit_rolls_the_transcript_back(db, monkeypatch, in_place):
    db.create_session("parent", source="telegram")
    _seed_bulk_head(db, "parent")
    agent = _build_agent_with_db(db, "parent")
    agent.compression_in_place = in_place
    messages = db.get_messages_as_conversation("parent")
    before = [m["content"] for m in messages]
    # Fails ahead of the point where rotation used to bind its rollback key.
    agent.commit_memory_session = _boom

    compressed, _prompt = agent._compress_context(messages, "sys", approx_tokens=100_000)

    assert agent.session_id == "parent"
    assert [m["content"] for m in compressed] == before
    assert [m["content"] for m in db.get_messages("parent")] == before
