"""memory.background_save_guard: with background saving a model write the user did not ask for is not performed."""
import json
from types import SimpleNamespace

import pytest

from memd.clients.python.hermes_bridge import MemdMemoryProvider


@pytest.fixture
def provider(monkeypatch, tmp_path):
    home = tmp_path / ".hermes"
    home.mkdir()
    p = MemdMemoryProvider({"endpoint": "tcp:127.0.0.1:9"})
    monkeypatch.setattr(p, "_ensure_daemon", lambda *_a: None)
    monkeypatch.setattr(p, "_move_records_once", lambda *_a: None)
    p.initialize("s", hermes_home=str(home))
    p.written = []
    monkeypatch.setattr(p, "ingest_memory", lambda record, **kw: p.written.append(record) or {"id": "m1", "success": True})
    monkeypatch.setattr(p, "_edit_memory", lambda action, args: p.written.append((action, args)) or {"success": True})
    return p


def call(p, action, **kw):
    args = {"action": action, "record": {"content": "x"}, "old_text": "y"}
    return json.loads(p.handle_tool_call("memd_memory", args, **kw))


@pytest.mark.parametrize("action", ["remember", "replace", "remove"])
def test_unrequested_writes_are_answered_without_writing(provider, action):
    out = call(provider, action, background_save_guard=True, user_message="From now on, EU customers get 14 days of retention.")
    assert out["saved"] is False and "background review" in out["message"] and provider.written == []


def test_an_explicit_request_still_writes(provider):
    call(provider, "remember", background_save_guard=True, user_message="Please remember that the orders client calls /v3/orders.")
    assert len(provider.written) == 1


def test_without_the_guard_nothing_changes(provider):
    call(provider, "remember", user_message="From now on ...")
    assert len(provider.written) == 1


def test_reads_are_never_guarded(provider, monkeypatch):
    monkeypatch.setattr(provider, "history_page", lambda *a, **k: {"results": []})
    out = json.loads(provider.handle_tool_call("memd_memory", {"action": "history", "query": "q"}, background_save_guard=True, user_message="x"))
    assert out == {"results": []}


def test_the_agent_passes_the_turn_message_only_when_the_guard_is_on():
    from agent.memory_context_budget import memory_provider_call_kwargs
    messages = [{"role": "user", "content": "old"}, {"role": "assistant", "content": "a"}, {"role": "user", "content": [{"type": "text", "text": "new one"}]}]
    on = memory_provider_call_kwargs(SimpleNamespace(_background_save_guard=True), messages)
    assert on["background_save_guard"] is True and on["user_message"] == "new one"
    assert "background_save_guard" not in memory_provider_call_kwargs(SimpleNamespace(_background_save_guard=False), messages)


def test_capacity_mode_attempts_the_write_but_ends_the_consolidate_and_retry_loop(provider, monkeypatch):
    full = {"error": "Memory at 2,190/2,200 chars. Adding this entry (140 chars) would exceed the limit. Consolidate now: use 'replace' ... all in this turn."}
    monkeypatch.setattr(provider, "ingest_memory", lambda record, **kw: provider.written.append(record) or full)
    out = call(provider, "remember", background_save_guard="capacity", user_message="From now on, EU customers get 14 days of retention.")
    assert len(provider.written) == 1 and out["saved"] is False and "Do not consolidate or retry" in out["message"]
    # a request the user made keeps the full capacity guidance, and a write that fits is untouched
    explicit = call(provider, "remember", background_save_guard="capacity", user_message="Please remember the new rule.")
    assert "Consolidate now" in json.dumps(explicit)
    monkeypatch.setattr(provider, "ingest_memory", lambda record, **kw: {"id": "m1", "success": True})
    assert call(provider, "remember", background_save_guard="capacity", user_message="x")["success"] is True


def test_capacity_mode_also_catches_the_error_a_full_store_raises(provider, monkeypatch):
    def full(record, **kw):
        raise ValueError("Memory at 2,190/2,200 chars. Adding this entry (140 chars) would exceed the limit. Consolidate now: use 'replace' ...")
    monkeypatch.setattr(provider, "ingest_memory", full)
    out = call(provider, "remember", background_save_guard="capacity", user_message="From now on, EU customers get 14 days of retention.")
    assert out["saved"] is False and "Do not consolidate or retry" in out["message"]
    with pytest.raises(ValueError):          # an unrelated failure is not swallowed
        monkeypatch.setattr(provider, "ingest_memory", lambda record, **kw: (_ for _ in ()).throw(ValueError("daemon down")))
        call(provider, "remember", background_save_guard="capacity", user_message="x")
