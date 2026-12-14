"""``memory.review_request: lean``: the reconciling memory review as one plain completion.

The default review forks the whole agent so that its request shares the parent's prompt-cache prefix: it re-sends the system
prompt and every tool schema (about 17.7k tokens with the default toolset) and replays the conversation just to read a few
new user messages and a handful of stored memories. This module asks for the same operation list with a request that
holds only the dedicated instructions, the new messages in full, the little context needed to interpret them, the candidate
memories and the reply format. Parsing, validation, provenance, approval and the atomic store writes are the existing
``agent.review_reconcile`` code, unchanged; ``memory.review_request: full`` (the default) keeps the fork.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict

logger = logging.getLogger(__name__)

SYSTEM = ("You are the memory reviewer of a personal AI assistant. You never talk to the user and never use tools. "
          "You decide what is worth remembering from the user's new messages and answer with one JSON object.")
MAX_REPLY_TOKENS = 4096


def enabled(agent: Any) -> bool:
    return getattr(agent, "_review_request", "full") == "lean"


def messages_for(batch, snapshot, session_id: str) -> list:
    from agent import review_reconcile
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": review_reconcile.prompt_lean(batch, snapshot, now=now, session=str(session_id))}]


def run(agent: Any, batch, snapshot, usage: Dict[str, Any]) -> Dict[str, Any]:
    """One completion on the parent's own model and credentials. Returns the same shape the forked review produces
    (``final_response``) and fills *usage* with the counters the fork records."""
    from agent.auxiliary_client import call_llm, extract_content_or_reasoning
    response = call_llm(
        task="background_review", messages=messages_for(batch, snapshot, agent.session_id),
        main_runtime=agent._current_main_runtime(), max_tokens=MAX_REPLY_TOKENS, temperature=None,
        reasoning_config=getattr(agent, "reasoning_config", None), timeout=180)
    raw = getattr(response, "usage", None)

    def count(*names: str) -> int:
        for name in names:
            value = raw.get(name) if isinstance(raw, dict) else getattr(raw, name, None)
            if isinstance(value, (int, float)) and value:
                return int(value)
        return 0

    details = (raw.get("prompt_tokens_details") if isinstance(raw, dict) else getattr(raw, "prompt_tokens_details", None)) \
        or (raw.get("input_tokens_details") if isinstance(raw, dict) else getattr(raw, "input_tokens_details", None))
    cached = details.get("cached_tokens", 0) if isinstance(details, dict) else getattr(details, "cached_tokens", 0) or 0
    usage.update(model=agent.model, provider=agent.provider, base_url=getattr(agent, "base_url", None),
                 input_tokens=count("prompt_tokens", "input_tokens"), output_tokens=count("completion_tokens", "output_tokens"),
                 cache_read_tokens=int(cached or 0), cache_write_tokens=0, reasoning_tokens=0, api_calls=1,
                 estimated_cost_usd=None)
    return {"final_response": extract_content_or_reasoning(response)}
