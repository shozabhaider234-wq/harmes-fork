"""Reconstruct an experience from the session database instead of copying it.

An experience is ``(session_id, message_start_id, message_end_id)``. Messages are read back from SessionDB's
``messages`` table, including compaction-archived rows (``compacted=1``) and excluding rewound ones (``active=0``).
Nothing here writes to the session database.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

if __package__:
    from .outcome_detection import tool_evidence
else:
    from outcome_detection import tool_evidence

_COLUMNS = "id, session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp, message_uid, tool_call_uid"


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _head_tail(text: str, limit: int) -> str:
    text = " ".join(text.split()) if len(text) <= limit else text
    if len(text) <= limit:
        return text
    half = max(1, limit // 2)
    return text[:half].rstrip() + " … " + text[-half:].lstrip()


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def read_messages(conn, session_id: str, start_id: int, end_id: int) -> list[dict]:
    """Rows of one session in ``[start_id, end_id]`` in id order. Survives compaction (archived rows are kept) and
    skips rewound rows. Follows no lineage: callers pass the session id the reference was recorded with."""
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM messages WHERE session_id=? AND id BETWEEN ? AND ? "
        "AND (COALESCE(active, 1)=1 OR COALESCE(compacted, 0)=1) ORDER BY id", (session_id, start_id, end_id)).fetchall()
    return [{key: row[key] for key in row.keys()} for row in rows]


_PASS = re.compile(r"\d+ passed", re.I)
_FAIL = re.compile(r"failed|FAILED|Traceback \(most recent|error[s]?|AssertionError|BLOCKED", re.I)


def tool_outcome(message: dict) -> str:
    """'ok', 'error' or 'unknown' for one tool result, from objective signals only: the reported exit code, an explicit
    error field, or a test summary. Prose is never read for success."""
    if message.get("role") != "tool":
        return "unknown"
    raw = message.get("content")
    text = raw if isinstance(raw, str) else json.dumps(raw, default=str)
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        data = None
    if isinstance(data, dict):
        code = data.get("exit_code", data.get("returncode"))
        if isinstance(code, int) and not isinstance(code, bool):
            if code != 0:
                return "error"
            body = str(data.get("output") or "")
            return "error" if _FAIL.search(body) and not _PASS.search(body) else "ok"
        if data.get("error"):
            return "error"
        if data.get("success") is True or data.get("verified") is True:
            return "ok"
        text = str(data.get("output") or text)
    if _PASS.search(text) and not _FAIL.search(text):
        return "ok"
    return "error" if _FAIL.search(text) else "unknown"


def last_message_id(conn, session_id: str) -> int:
    row = conn.execute("SELECT COALESCE(MAX(id), 0) FROM messages WHERE session_id=?", (session_id,)).fetchone()
    return int(row[0])


def turn_span(conn, session_id: str, previous_end: int) -> tuple[int, int] | None:
    """The message range of the turn that just finished: everything after the previous reference."""
    end = last_message_id(conn, session_id)
    start = previous_end + 1
    return (start, end) if end >= start else None


def signals_for_turn(messages: list[dict], *, status: str, previous_failed: bool, verification=None) -> dict:
    """Structural facts about a turn that cost nothing to compute: failing tool results, failed status, the
    verifier verdict. They only decide whether a review is worth scheduling; they never label an outcome."""
    calls = [{"role": "assistant", "tool_calls": _calls(m)} for m in messages if m.get("role") == "assistant"]
    tool_msgs = [{"role": "tool", "tool_call_id": m.get("tool_call_id"), "content": m.get("content"), "name": m.get("tool_name")}
                 for m in messages if m.get("role") == "tool"]
    evidence = tool_evidence([*calls, *tool_msgs])
    failures = sum(1 for item in evidence if item.get("status") == "error")
    return {
        "tool_failures": failures,
        "tool_calls": len(evidence),
        "turn_status": status,
        "previous_turn_failed": bool(previous_failed),
        "user_followup": any(m.get("role") == "user" for m in messages) and previous_failed,
        "verification_failed": any(v.get("passed") is False for v in (verification or []) if isinstance(v, dict)),
    }


def _calls(message: dict) -> list:
    raw = message.get("tool_calls")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return raw if isinstance(raw, list) else []


def render_trajectory(messages: list[dict], *, token_budget: int, user_chars: int = 1200,
                      assistant_chars: int = 700, tool_chars: int = 320) -> tuple[str, list[int]]:
    """Message-id-tagged text of the span within an estimated token budget. When it does not fit, the oldest
    assistant and tool bodies shrink first, then the oldest messages are dropped; user turns are kept longest
    because corrections live there. Returns ``(text, ids_included)``."""
    def line(m: dict, scale: float) -> str:
        role = m.get("role")
        if role == "user":
            return f"[{m['id']}] user: {_head_tail(_text(m.get('content')), int(user_chars * scale) or 80)}"
        if role == "assistant":
            calls = ", ".join(f"{(c.get('function') or {}).get('name') or c.get('name', '?')}("
                              f"{_head_tail(_text((c.get('function') or {}).get('arguments') or c.get('arguments')), 120)})"
                              for c in _calls(m) if isinstance(c, dict))
            body = _head_tail(_text(m.get("content")), int(assistant_chars * scale) or 60)
            return f"[{m['id']}] assistant: {body}" + (f" CALLS {calls}" if calls else "")
        if role == "tool":
            return f"[{m['id']}] tool {m.get('tool_name') or ''}: {_head_tail(_text(m.get('content')), int(tool_chars * scale) or 60)}"
        return f"[{m['id']}] {role}: {_head_tail(_text(m.get('content')), 120)}"

    for scale in (1.0, 0.6, 0.35, 0.2):
        lines = [(m["id"], line(m, scale)) for m in messages]
        if sum(estimate_tokens(text) for _, text in lines) <= token_budget:
            return "\n".join(text for _, text in lines), [i for i, _ in lines]
    lines = [(m["id"], line(m, 0.2)) for m in messages]
    while len(lines) > 1 and sum(estimate_tokens(text) for _, text in lines) > token_budget:
        # Drop the oldest non-user message first so the user's own words survive longest.
        drop = next((i for i, (mid, _) in enumerate(lines) if not _is_user(messages, mid)), 0)
        lines.pop(drop)
    return "\n".join(text for _, text in lines), [i for i, _ in lines]


def _is_user(messages: list[dict], message_id: int) -> bool:
    return any(m["id"] == message_id and m.get("role") == "user" for m in messages)


def pin_evidence(messages: list[dict], message_ids, session_id: str, *, excerpt: int = 200) -> dict:
    """A short quote plus a hash per cited message. The session may be pruned later (retention); procedures that
    are active must stay explainable without it."""
    wanted = {int(i) for i in message_ids}
    kept = [m for m in messages if m["id"] in wanted]
    return {"session_id": session_id, "message_ids": sorted(wanted),
            "pins": [{"id": m["id"], "role": m["role"], "excerpt": _head_tail(_text(m.get("content")), excerpt),
                      "sha256": hashlib.sha256(_text(m.get("content")).encode()).hexdigest()[:16]} for m in kept]}
