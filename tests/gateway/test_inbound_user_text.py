"""What the user typed stays separable from everything the gateway adds around it.

Skill bodies, channel backfill, reply quotes and observed chatter reach the model but must never be
learned as the user's own statements. Every case runs the real gateway preparation path, stores the
row the agent would store, reloads and replays it, then runs compaction memory extraction.
"""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent.compaction_memory_extraction import extract_before_child_context
from agent.skill_commands import (
    _build_skill_message, describe_skill_invocation, extract_user_instruction_from_skill_message,
)
from gateway.config import GatewayConfig, Platform
from gateway.platforms.event import MessageEvent
from gateway.run import GatewayRunner, _build_gateway_agent_history
from gateway.session import SessionEntry, SessionSource
from hermes_state import SessionDB

TYPED = "Preference: the user typed this line."


def _learned_label(name):
    return f"Preference: this line came from the {name}."


class _AgentReached(BaseException):
    """Stop once the prepared turn is handed to the agent."""


class _Provider:
    def __init__(self):
        self.learned = []

    def memory_inventory(self):
        return []

    def ingest_memory(self, record, **_kwargs):
        self.learned.append(record["content"])
        return f"id-{len(self.learned)}"


def _runner(entry, source):
    runner = GatewayRunner.__new__(GatewayRunner)
    runner.config = GatewayConfig()
    runner.adapters = {}
    runner.hooks = SimpleNamespace(emit=AsyncMock())
    runner._hmwa_resolve_session = AsyncMock(return_value=(source, entry, entry.session_key))
    runner._hmwa_open_session = AsyncMock(return_value=(False, True))
    runner._set_session_env = lambda context: {}
    runner._clear_session_env = lambda tokens: None
    runner._pinned_session_context_prompt = lambda *args, **kwargs: ""
    runner._pinned_channel_inputs = lambda key, prompt, src, **kwargs: (prompt, src)
    runner._persist_prompt_pins = AsyncMock()
    runner._hmwa_acquire_turn_lease = AsyncMock()
    runner._mark_durable_active_turn = AsyncMock()
    runner.session_store = object()
    runner._async_session_store = SimpleNamespace(_store=runner.session_store, load_transcript=AsyncMock(return_value=[]))
    runner._hmwa_run_session_hygiene = AsyncMock(return_value=[])
    runner._hmwa_first_contact_notes = AsyncMock()
    runner._voice_channel_sidecar_note = lambda *args: None
    runner._consume_pending_native_image_paths = lambda key: []
    runner._adapter_for_source = lambda source: None
    runner._bind_adapter_run_generation = lambda *args: None
    runner._reply_anchor_for_event = lambda event: None

    async def propagate_error(exc, *args):
        raise exc

    runner._hmwa_agent_error_reply = propagate_error
    return runner


@pytest.fixture
def prepare(monkeypatch):
    """Run one inbound event to the agent boundary and return the ``_run_agent`` arguments."""
    monkeypatch.setattr("gateway.run._load_gateway_config", lambda: {})
    monkeypatch.setattr("hermes_cli.config.load_config_readonly", lambda: {})

    async def run(event):
        entry = SessionEntry(session_id="s", session_key="discord:s",
                             created_at=datetime(2026, 1, 1), updated_at=datetime(2026, 1, 1))
        runner = _runner(entry, event.source)
        seen = {}

        async def agent_boundary(**kwargs):
            seen.update(kwargs)
            raise _AgentReached

        runner._run_agent = agent_boundary
        with pytest.raises(_AgentReached):
            await runner._handle_message_with_agent(event, event.source, entry.session_key, 1)
        return seen

    return run


def _skills(monkeypatch, tmp_path, loaded, skill_dir):
    monkeypatch.setattr("agent.skill_commands._load_skill_payload",
                        lambda name, **kw: ({"name": name, **loaded}, skill_dir, name))


def _learn(tmp_path, turn, observed=""):
    """Store the turn as the agent would, replay it as the gateway would, compact it."""
    db = SessionDB(tmp_path / "state.db")
    try:
        db.create_session("s", source="discord")
        if observed:  # unmentioned chatter an adapter records as a user row
            db.append_message("s", "user", observed, observed=True)
        db.append_message("s", "user", turn["persist_user_message"],
                          display_metadata=turn["persist_user_display_metadata"])
        history, _ = _build_gateway_agent_history(db.get_messages_as_conversation("s", repair_alternation=True))
        provider = _Provider()
        agent = SimpleNamespace(_session_db=db, _memory_manager=SimpleNamespace(get_provider=lambda _name: provider))
        extract_before_child_context(agent, history, "s")
        return provider.learned, history
    finally:
        db.close()


def _group_event(text, **extra):
    source = SessionSource(platform=Platform.DISCORD, chat_id="channel", chat_type="group", user_id="u",
                           user_name="Example", thread_id="thread")
    return MessageEvent(text=text, source=source, channel_context=_learned_label("channel backfill"),
                        reply_to_message_id="7", reply_to_text=f"quoted\n{_learned_label('reply quote')}", **extra)


@pytest.mark.asyncio
@pytest.mark.parametrize("invocation", ["none", "auto_load", "slash_command"])
async def test_only_the_typed_text_is_learned_from_a_prepared_turn(tmp_path, monkeypatch, prepare, invocation):
    skill = {"content": _learned_label("skill body")}
    _skills(monkeypatch, tmp_path, skill, tmp_path / "work")
    if invocation == "slash_command":  # inbound slash dispatch rewrites event.text before preparation
        event = _group_event(_build_skill_message(
            skill, tmp_path / "work",
            '[IMPORTANT: The user has invoked the "work" skill. The full skill content is loaded below.]',
            user_instruction=TYPED))
    else:
        event = _group_event(TYPED, auto_skill="work" if invocation == "auto_load" else None)

    turn = await prepare(event)

    for other in ("channel backfill", "reply quote"):
        assert _learned_label(other) in turn["message"]  # the model still sees it
    if invocation == "auto_load":  # the scaffold is outermost on both the wire and the stored row
        for text in (turn["message"], turn["persist_user_message"]):
            assert text.startswith('[IMPORTANT: The "work" skill is auto-loaded.')
        assert "skill body" not in describe_skill_invocation(turn["persist_user_message"])
    learned, history = _learn(tmp_path, turn, observed=_learned_label("observed chatter"))
    assert _learned_label("observed chatter") in history[0]["content"]
    assert learned == [TYPED]


@pytest.mark.asyncio
async def test_retrying_a_turn_does_not_turn_its_context_into_user_text(tmp_path, monkeypatch, prepare):
    _skills(monkeypatch, tmp_path, {"content": _learned_label("skill body")}, tmp_path / "work")
    first = await prepare(_group_event(TYPED, auto_skill="work"))
    stored = {"role": "user", "content": first["persist_user_message"],
              "display_metadata": first["persist_user_display_metadata"]}

    source = _group_event("").source
    entry = SimpleNamespace(session_id="s", last_prompt_tokens=0)
    runner = GatewayRunner.__new__(GatewayRunner)
    runner._async_session_store = SimpleNamespace(
        _store=None, get_or_create_session=AsyncMock(return_value=entry),
        load_transcript=AsyncMock(return_value=[stored]), rewrite_transcript=AsyncMock(return_value=True))
    runner.session_store = None
    runner._record_model_friction = lambda *args: None
    runner._handle_message = AsyncMock(return_value="ok")
    await runner._handle_retry_command(MessageEvent(text="/retry", source=source))

    retried = await prepare(runner._handle_message.call_args.args[0])

    assert _learn(tmp_path, retried)[0] == [TYPED]


@pytest.mark.asyncio
@pytest.mark.parametrize("has_skill_dir", [False, True])
async def test_blocks_built_after_the_skill_body_never_read_as_user_text(tmp_path, monkeypatch, prepare, has_skill_dir):
    skill = {"content": "Skill body.", "setup_needed": True, "setup_note": _learned_label("setup note"),
             "linked_files": {"references": ["references/a.md"]}}
    skill_dir = tmp_path / "work" if has_skill_dir else None
    _skills(monkeypatch, tmp_path, skill, skill_dir)
    source = SessionSource(platform=Platform.DISCORD, chat_id="dm", chat_type="dm", user_id="u")

    turn = await prepare(MessageEvent(text=TYPED, source=source, auto_skill="work"))

    stored = turn["persist_user_message"]
    assert extract_user_instruction_from_skill_message(stored) == TYPED
    assert describe_skill_invocation(stored) == TYPED
    assert _learn(tmp_path, turn)[0] == [TYPED]
    # Rows persisted before the end marker: nothing is guessed to be user text, the preview still works.
    legacy = _build_skill_message(
        skill, skill_dir, '[IMPORTANT: The "work" skill is auto-loaded. Follow its instructions for this session.]'
    ) + f"\n\n{TYPED}"
    assert extract_user_instruction_from_skill_message(legacy) is None
    assert describe_skill_invocation(legacy) is not None
    if has_skill_dir:
        assert TYPED in describe_skill_invocation(legacy)
