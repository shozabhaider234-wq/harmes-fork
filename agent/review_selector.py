"""Pick the turns worth a background memory review: user statements the main agent has not already saved.

A review replays the whole conversation, so most of its cost is paid whether it finds one fact or none. When
``memory.selective_review`` is on, the periodic review only runs if the messages since the last one hold a
statement of the kind a memory is made from, and the model did not save in that very turn.
"""
import re

_QUESTION = re.compile(r"\?\s*$|^(what|how|why|when|where|who|which|can|could|would|should|is|are|do|does|did)\b", re.I)
_REQUEST = re.compile(r"^(please|write|make|create|add|show|give|tell|find|fix|run|list|explain|summari[sz]e|"
                      r"translate|compute|calculate|convert|open|check|draft|generate|help)\b", re.I)
# First-person or team cues: "I", "my", "we", "our", "us".
_ABOUT_USER = re.compile(r"\b(i|i'm|i've|i'd|i'll|my|we|we're|we've|our|us|me)\b", re.I)


def is_statement(text):
    """A declarative sentence about the user, their team or their project, not a question or an instruction."""
    text = (text or "").strip()
    if len(text) < 12 or _QUESTION.search(text) or _REQUEST.match(text):
        return False
    return bool(_ABOUT_USER.search(text))


def _text(message):
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content if isinstance(content, str) else ""


def unsaved_statements(messages, since=0):
    """User statements after index *since* whose own turn made no ``memory``/``memd_memory`` call."""
    found, user, saved = [], None, False
    for message in list(messages)[since:] + [{"role": "user", "content": ""}]:
        role = message.get("role")
        if role == "user":
            if user is not None and not saved and is_statement(user):
                found.append(user)
            user, saved = _text(message), False
        elif role == "assistant":
            saved = saved or any((call.get("function") or {}).get("name") in ("memory", "memd_memory")
                                 for call in message.get("tool_calls") or [])
    return found
