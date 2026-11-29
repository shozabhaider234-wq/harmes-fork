"""Compaction memory extraction contracts, against a real SessionDB and a fake memory provider."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent.compaction_memory_extraction import extract_before_child_context
from hermes_state import SessionDB
from tests.agent.test_compression_rotation_state import _build_agent_with_db, _seed_bulk_head

_SKILL_DIR = Path("skills") / "work"


class _Provider:
    def __init__(self, *stored: str):
        self.records = [{"id": f"seed-{i}", "content": text, "category": "decision"} for i, text in enumerate(stored)]
        self.seeded = len(self.records)
        self.refuse = ""

    def memory_inventory(self):
        return list(self.records)

    def ingest_memory(self, record, **_kwargs):
        if self.refuse and self.refuse in record["content"]:
            raise RuntimeError("memory is full")
        self.records.append({"id": f"id-{len(self.records)}", **record})
        return self.records[-1]["id"]

    @property
    def learned(self):
        return [row["content"] for row in self.records[self.seeded:]]


@pytest.fixture
def db(tmp_path):
    session_db = SessionDB(db_path=tmp_path / "state.db")
    session_db.create_session("s", source="cli")
    yield session_db
    session_db.close()


def _extract(db, provider, messages):
    agent = SimpleNamespace(_session_db=db, _memory_manager=SimpleNamespace(get_provider=lambda _name: provider))
    return extract_before_child_context(agent, messages, "s")


def _user(content, **extra):
    return {"role": "user", "content": content, **extra}


def test_every_in_place_compaction_learns_under_its_own_record(db):
    _seed_bulk_head(db, "s")
    agent = _build_agent_with_db(db, "s")
    agent.compression_in_place = True
    provider = _Provider()
    agent._memory_manager = MagicMock()
    agent._memory_manager.get_provider.return_value = provider
    agent._memory_manager.on_pre_compress.return_value = ""
    agent._compact_initial_context_requested = True
    agent._compact_initial_context_extract_on_compaction = True
    agent._build_system_prompt = lambda *_args: "sys"

    keys = []
    for body in ("use SQLite for the job queue.", "use HNSW for vector retrieval."):
        db.append_message("s", "user", f"Decision: {body}")
        db.append_message("s", "assistant", "Noted.")
        _seed_bulk_head(db, "s")
        keys.append(f"compression:s:{db.get_active_message_watermark('s')}")
        before = db.get_active_message_watermark("s")
        agent._compress_context(db.get_messages_as_conversation("s"), "sys", approx_tokens=100_000, force=True)
        assert agent.session_id == "s" and db.get_active_message_watermark("s") > before

    assert provider.learned == ["Decision: use SQLite for the job queue.", "Decision: use HNSW for vector retrieval."]
    assert keys[0] != keys[1]
    assert [db.get_compaction_memory_extraction(key)["status"] for key in keys] == ["complete", "complete"]


def test_one_refused_candidate_is_skipped_and_the_rerun_writes_it_once(db):
    db.append_message("s", "user", "hello")
    provider = _Provider()
    provider.refuse = "refused"
    messages = [
        _user("Decision: keep the oldest labelled statement."),
        _user("filler line without a label\n" * 20_000),
        *[_user(f"Decision: numbered statement {i} is durable.") for i in range(30)],
        _user("Decision: the refused statement stays out.\nDecision: newest statement uses SQLite."),
    ]

    first = _extract(db, provider, messages)

    assert provider.learned[0] == "Decision: newest statement uses SQLite."
    assert len(provider.learned) == 32 and "Decision: keep the oldest labelled statement." in provider.learned
    assert first["status"] == "incomplete"
    assert first["skipped"] == [{"category": "decision", "error": "memory is full"}]
    assert db.get_compaction_memory_extraction(first["compaction_id"])["status"] == "incomplete"

    provider.refuse = ""
    second = _extract(db, provider, messages)
    third = _extract(db, provider, messages)

    assert second["compaction_id"] == first["compaction_id"]
    assert second["status"] == "complete" and second["stored"] == 1 and not second.get("reused")
    assert third["reused"] is True
    assert len(provider.learned) == len(set(provider.learned)) == 33


def test_only_an_exact_normalized_match_is_a_duplicate(db):
    provider = _Provider("Decision: use tabs", "", "always run the linter")

    result = _extract(db, provider, [_user(
        "Decision: never use tabs\nDecision: use SQLite\ndecision:  USE tabs\nDecision: always run the linter")])

    assert sorted(provider.learned) == ["Decision: never use tabs", "Decision: use SQLite"]
    assert result["duplicates"] == 2


def test_only_text_the_user_typed_is_extracted(db):
    from agent.context_compressor import (
        _SUMMARY_END_MARKER, COMPRESSED_SUMMARY_METADATA_KEY, COMPRESSION_CONTINUATION_USER_CONTENT,
        SUMMARY_PREFIX,
    )
    from agent.skill_commands import (
        _SKILL_INVOCATION_PREFIX, _build_skill_message, extract_user_instruction_from_skill_message,
        wrap_auto_loaded_skills,
    )

    def _label(name):
        return f"Decision: statement from the {name} row."

    skill = {"content": _label("skill body")}
    auto_note = '[IMPORTANT: The "work" skill is auto-loaded. Follow its instructions for this session.]'
    auto_payload = _build_skill_message(skill, _SKILL_DIR, auto_note)
    command = _build_skill_message(
        skill, _SKILL_DIR, f'{_SKILL_INVOCATION_PREFIX}"work" skill. The full skill content is loaded below.]',
        user_instruction=_label("skill command"))
    summary = f"{SUMMARY_PREFIX}\n{_label('summary')}"
    typed_after_auto_load = f"{_label('auto-load typed')}\n{_label('second typed line')}"

    provider = _Provider()
    _extract(db, provider, [
        _user(_label("metadata summary"), **{COMPRESSED_SUMMARY_METADATA_KEY: True}),
        _user(summary),
        _user(COMPRESSION_CONTINUATION_USER_CONTENT),
        _user(_label("notification"), display_kind="internal_notification"),
        _user(_label("hidden"), display_kind="hidden"),
        _user(wrap_auto_loaded_skills([auto_payload], "")),
        _user(_label("plain")),
        _user(_label("steer"), display_kind="steer"),
        _user(f"{summary}\n\n{_SUMMARY_END_MARKER}\n\n{_label('carrier')}"),
        _user([{"type": "text", "text": command}]),
        _user(wrap_auto_loaded_skills([auto_payload], typed_after_auto_load)),
    ])

    assert sorted(provider.learned) == sorted(_label(name) for name in (
        "plain", "steer", "carrier", "skill command", "auto-load typed", "second typed line"))
    # The same owner serves memory prefetch.
    assert extract_user_instruction_from_skill_message(
        wrap_auto_loaded_skills([auto_payload], typed_after_auto_load)) == typed_after_auto_load
    assert extract_user_instruction_from_skill_message(wrap_auto_loaded_skills([auto_payload], "")) is None
