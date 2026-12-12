"""memory.review_request: lean sends the reconciling review without the agent prefix and keeps the same task."""
import json
from types import SimpleNamespace

import pytest

from agent import review_lean, review_reconcile as rr
from agent import background_review as br


def _messages(long_text="x" * 3000):
    return [
        {"role": "user", "content": "Our staging DB is postgres 13."},
        {"role": "assistant", "content": "Noted. Should I use port 5432?"},
        {"role": "user", "content": "yes, and the replicas are 3"},
        {"role": "assistant", "content": "Sure."},
        {"role": "user", "content": "Dump of notes: " + long_text + " END-OF-DUMP"},
    ]


def _batch(messages, processed_texts=()):
    class Store:
        def reconcile_candidates(self, queries):
            return [{"target": "memory", "kind": "semantic", "content": "Staging DB is postgres 12.", "id": "r1"}]
    processed = {key for _, key, text in rr.user_messages(messages) if text in processed_texts}
    return rr.prepare(Store(), messages, processed)


def test_lean_prompt_has_the_whole_new_message_the_reply_it_answered_and_the_same_rules():
    msgs = _messages()
    batch = _batch(msgs, processed_texts=("Our staging DB is postgres 13.",))
    lean = rr.prompt_lean(batch, msgs, now="2026-12-12 10:00 UTC", session="s1")
    assert "END-OF-DUMP" in lean                                     # the full message, not the 600-char cut of the full prompt
    assert 'assistant had just said: "Noted. Should I use port 5432?"' in lean   # what "yes" answers
    assert "Our staging DB is postgres 13." in lean and "already reviewed" in lean
    assert "Staging DB is postgres 12." in lean                       # candidate memory
    assert lean.startswith("Memory review. Do not call any tool.")   # same marker as the full review
    full = rr.prompt(batch)
    assert lean.endswith(full[full.index("Reply format"):]) or rr._TAIL in lean   # identical operation format and rules
    assert "You are Hermes" not in lean and "tools" not in lean.lower().split("reply format")[0]


def test_lean_prompt_is_much_smaller_than_the_agent_prefix():
    msgs = _messages()
    text = review_lean.messages_for(_batch(msgs), msgs, "s1")
    assert text[0]["role"] == "system" and len(text[0]["content"]) < 400
    assert sum(len(m["content"]) for m in text) < 12000                # ≈ 3k tokens, against ≈ 78,000 characters for the fork


def test_run_returns_the_reply_and_records_usage(monkeypatch):
    seen = {}

    def fake_call_llm(**kw):
        seen.update(kw)
        usage = SimpleNamespace(prompt_tokens=1200, completion_tokens=80, prompt_tokens_details={"cached_tokens": 256})
        return SimpleNamespace(usage=usage, choices=[SimpleNamespace(message=SimpleNamespace(content='{"operations":[]}'))])

    monkeypatch.setattr("agent.auxiliary_client.call_llm", fake_call_llm)
    agent = SimpleNamespace(session_id="s1", model="m", provider="p", reasoning_config=None, _current_main_runtime=lambda: {"provider": "p"})
    usage = {}
    result = review_lean.run(agent, _batch(_messages()), _messages(), usage)
    assert result == {"final_response": '{"operations":[]}'}
    assert usage["input_tokens"] == 1200 and usage["output_tokens"] == 80 and usage["cache_read_tokens"] == 256 and usage["api_calls"] == 1
    assert seen["task"] == "background_review" and "tools" not in seen and seen["messages"][0]["role"] == "system"


def test_the_lean_path_never_builds_the_agent_fork(monkeypatch):
    monkeypatch.setattr(br, "build_cache_parity_fork", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fork built")))
    monkeypatch.setattr("agent.review_lean.run", lambda agent, batch, snap, usage: usage.update(input_tokens=5, api_calls=1) or {"final_response": "{}"})
    recorded = []
    monkeypatch.setattr(br, "_record_review_usage_to_parent", lambda agent, usage: recorded.append(dict(usage)))
    st = br._ReviewForkState()
    br._run_lean_review(SimpleNamespace(), object(), [], None, st)
    assert st.result == {"final_response": "{}"} and recorded and recorded[0]["input_tokens"] == 5


def test_request_mode_flag():
    assert review_lean.enabled(SimpleNamespace(_review_request="lean")) and not review_lean.enabled(SimpleNamespace(_review_request="full"))
    assert not review_lean.enabled(SimpleNamespace())
