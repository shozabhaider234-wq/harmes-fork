"""``memory.review_reconcile: llm``: one review reply states how new information relates to what is stored.

The review is given the user messages not yet processed and the stored memories retrieved for them, and answers
with one JSON list of operations. The model decides what is a repeat, a correction or something new; this module
only checks that an operation is well formed, refers to something it was shown and came from a user message, and
the store applies it. The model cannot remove anything: an update keeps the earlier text in the record's history,
and when ``memory.write_approval`` is on every write is staged through the ``memory`` tool instead.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

CANDIDATE_CHARS = 4000  # about 1,000 tokens of stored memory in the review prompt
CANDIDATE_LIMIT = 60
_MESSAGE_CHARS = 600  # the whole message is already in the replayed conversation
_SEGMENT_CHARS = 300
_QUERY_LIMIT = 16
_CONTENT_CHARS = 600  # a longer entry is not one fact
_HISTORY_LIMIT = 8
_ACTIONS = ("insert", "update", "enrich", "skip", "conflict")
_UNCONFIRMED = "Unconfirmed: "

_PROMPT = """Memory review. Do not call any tool. Reply with one JSON object and nothing else.

Read the conversation above and record what is worth remembering from the NEW user messages listed below. Use the \
rest of the conversation only to understand them (what "it", "that" or "yes" refers to, and whether something was \
accepted).

New user messages:
{messages}

Stored memories that may be related, as "ID | store | kind | text". This is not the whole memory.
{memories}

Reply format (one element per fact):
{{"operations":[
{{"action":"insert","target":"user|memory","kind":"semantic|episodic","content":"...","sources":["u1"]}},
{{"action":"update","id":"M1","content":"...","sources":["u1"],"reason":"..."}},
{{"action":"enrich","id":"M2","content":"...","sources":["u1"]}},
{{"action":"skip","id":"M3","sources":["u1"]}},
{{"action":"conflict","id":"M4","content":"...","sources":["u1"],"reason":"..."}}
]}}
Reply {{"operations":[]}} if nothing is worth keeping.

What to record: facts, preferences, decisions, constraints and past events that the user stated as true or decided. \
Not ideas still being weighed, hypotheticals, questions, passing chatter or requests for help, and not your own \
suggestions or answers unless the user accepted them. Nothing the user asked you to forget or not keep. Go through \
every new message and miss nothing.

Content: one short sentence about one subject, understandable on its own. Two things that can change separately \
are two operations.

Action, judged by meaning and not by wording:
- skip: a stored memory already says this.
- update: the user shows that what a stored memory says no longer holds: they say it changed, was dropped or was \
wrong, correct themselves, or state the new value as the settled one for the same subject and property. Content is \
what is true now.
- enrich: the same fact with more detail. Content must keep everything the memory said. If the extra detail can \
change on its own, insert it separately instead.
- conflict: it disagrees with a stored memory but nothing shows the stored one stopped being true, for example a \
different figure that is only an estimate, a quote or under consideration.
- insert: everything else, including a similar fact about a different person, project, part or situation, and a \
preference for one context that does not replace the general one.
If the new messages change the same thing more than once, give only the final value.

kind: "episodic" is something that happened at a particular time (an incident, failure, rejection, milestone), \
written with its time and cause; otherwise "semantic".
target: "user" is the person: identity, role, employer, location, schedule, habits, health, family and how they \
want answers. "memory" is their work and world: projects, systems, teams, other people, tools, decisions, deadlines.

reason: only for update and conflict, at most 12 words."""


class MalformedReply(ValueError):
    """The review did not answer with the operation list it was asked for."""


@dataclass
class Batch:
    """What one review was shown: the unprocessed messages and the stored memories, each under a short ID."""

    messages: dict = field(default_factory=dict)  # "u3" -> (key, text)
    memories: dict = field(default_factory=dict)  # "M1" -> record from the store
    earlier: set = field(default_factory=set)  # IDs of user messages an earlier review processed

    @property
    def keys(self):
        return [key for key, _ in self.messages.values()]


def enabled(agent) -> bool:
    return (getattr(agent, "_review_reconcile", "heuristic") == "llm"
            and hasattr(getattr(agent, "_memory_store", None), "reconcile_candidates"))


def _text(message) -> str:
    content = message.get("content")
    if isinstance(content, list):
        content = " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content.strip() if isinstance(content, str) else ""


def user_messages(messages):
    """``(id, key, text)`` for every user message. The key identifies it across resumes and compression, where
    positions change: the message and the reply it answered."""
    found, reply, number = [], "", 0
    for message in messages:
        role = message.get("role")
        if role == "assistant":
            reply = _text(message)[:200] or reply
        elif role == "user" and (text := _text(message)):
            number += 1
            key = hashlib.sha1(f"{reply}\0{text}".encode("utf-8", "surrogatepass")).hexdigest()[:20]
            found.append((f"u{number}", key, text))
    return found


def segments(text):
    """Bounded pieces of a message to search with, so one long message does not search as one blurred embedding."""
    pieces, current = [], ""
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text):
        if current and len(current) + len(sentence) >= _SEGMENT_CHARS:
            pieces.append(current)
            current = ""
        current = f"{current} {sentence}".strip()
        while len(current) > _SEGMENT_CHARS:
            pieces.append(current[:_SEGMENT_CHARS])
            current = current[_SEGMENT_CHARS:]
    return [piece for piece in [*pieces, current] if len(piece) >= 8]


def _queries(texts):
    """The newest messages' pieces, at most ``_QUERY_LIMIT``, every message getting its first piece before any
    gets a second."""
    split = [segments(text) for text in reversed(texts)]
    ordered = [pieces[depth] for depth in range(max(map(len, split), default=0))
               for pieces in split if depth < len(pieces)]
    return ordered[:_QUERY_LIMIT]


def prepare(store, messages, processed=()) -> Batch:
    """The batch for one review: messages whose key is not in *processed*, and stored memories related to them."""
    batch = Batch()
    for ident, key, text in user_messages(messages):
        if key in processed:
            batch.earlier.add(ident)
        else:
            batch.messages[ident] = (key, text)
    if not batch.messages:
        return batch
    used = 0
    for record in store.reconcile_candidates(_queries([text for _, text in batch.messages.values()])):
        used += len(record["content"])
        if used > CANDIDATE_CHARS or len(batch.memories) >= CANDIDATE_LIMIT:
            break
        batch.memories[f"M{len(batch.memories) + 1}"] = record
    return batch


def _line(text, limit):
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[:limit] + " …"


def prompt(batch: Batch) -> str:
    messages = "\n".join(f"[{ident}] {_line(text, _MESSAGE_CHARS)}" for ident, (_, text) in batch.messages.items())
    memories = "\n".join(f"{ident} | {r['target']} | {r['kind']} | {_line(r['content'], _CONTENT_CHARS)}"
                         for ident, r in batch.memories.items()) or "(none)"
    return _PROMPT.format(messages=messages, memories=memories)


# Everything from the reply format on is shared by the full-prefix and the lean request, so both ask for the same operations.
_TAIL = _PROMPT.split("Reply format (one element per fact):", 1)[1].format()
LEAN_MESSAGE_CHARS = 8000  # the lean request carries each new message itself, not a replay of the conversation
_LEAN_REPLY_CHARS = 500
_LEAN_EARLIER_CHARS = 300

_LEAN_HEAD = """Memory review. Do not call any tool. Reply with one JSON object and nothing else.

Record what is worth remembering from the NEW user messages listed below. The context lines only help you \
understand them (what "it", "that" or "yes" refers to, and whether something was accepted); never record from them.
Now: {now}. Session: {session}.
{context}
New user messages:
{messages}

Stored memories that may be related, as "ID | store | kind | text". This is not the whole memory.
{memories}

Reply format (one element per fact):"""


def prompt_lean(batch: Batch, messages, *, now: str, session: str) -> str:
    """The same task as :func:`prompt` for a request that carries no agent prompt, tools or replayed conversation:
    each new message in full with the assistant reply it answered, the last already-reviewed messages as context,
    the candidate memories and the same reply format and rules."""
    said, answered = "", {}
    for message in messages:
        role = message.get("role")
        if role == "assistant":
            said = _text(message) or said
        elif role == "user" and (text := _text(message)):
            answered.setdefault(text, said)
            said = ""
    earlier = []
    for ident, _, text in user_messages(messages):
        if ident in batch.messages:
            break
        if ident in batch.earlier:
            earlier.append(_line(text, _LEAN_EARLIER_CHARS))
    rendered = []
    for ident, (_, text) in batch.messages.items():
        before = answered.get(text, "")
        context = f' (the assistant had just said: "{_line(before, _LEAN_REPLY_CHARS)}")' if before else ""
        rendered.append(f"[{ident}]{context} {_line(text, LEAN_MESSAGE_CHARS)}")
    context_block = ("\nEarlier messages from the user, already reviewed (context only):\n"
                     + "\n".join(f"- {line}" for line in earlier[-2:]) + "\n") if earlier else ""
    memories = "\n".join(f"{ident} | {r['target']} | {r['kind']} | {_line(r['content'], _CONTENT_CHARS)}"
                         for ident, r in batch.memories.items()) or "(none)"
    return _LEAN_HEAD.format(now=now, session=session, context=context_block, messages="\n".join(rendered),
                             memories=memories) + _TAIL


def parse(reply) -> list:
    text = str(reply or "")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise MalformedReply("no JSON object in the reply")
    try:
        data = json.loads(text[start:end + 1])
    except ValueError as error:
        raise MalformedReply(f"invalid JSON: {error}") from error
    operations = data.get("operations") if isinstance(data, dict) else None
    if not isinstance(operations, list) or not all(isinstance(op, dict) for op in operations):
        raise MalformedReply("'operations' must be a list of objects")
    return operations


def _normal(text):
    return " ".join(text.split()).lower().rstrip(".")


def _numbers(text):
    return set(re.findall(r"\d+(?:[.,:]\d+)*", text))


def _history(record, sources):
    """The record's earlier texts with the one being replaced added, newest last."""
    try:
        past = json.loads(record.get("metadata", {}).get("history") or "[]")
    except ValueError:
        past = []
    past.append({"content": record["content"], "replaced_at": datetime.now(timezone.utc).isoformat(),
                 "sources": sources})
    return json.dumps(past[-_HISTORY_LIMIT:], ensure_ascii=False)


@dataclass
class Plan:
    writes: list = field(default_factory=list)
    skipped: list = field(default_factory=list)  # (operation, why): nothing to write
    invalid: list = field(default_factory=list)  # (operation, why): the review must be repeated

    def as_dict(self):
        return {"writes": self.writes, "skipped": self.skipped, "invalid": self.invalid}


def plan(operations, batch: Batch) -> Plan:
    """Turn a reply's operations into store writes. Structural checks only: whether an operation is true to the
    conversation is the model's judgement, and every downgrade here is towards keeping what is stored."""
    result = Plan()
    known = set(batch.messages) | batch.earlier
    seen = {_normal(record["content"]) for record in batch.memories.values()}
    # Two changes to one record in one reply: the later statement is the current one.
    last_change = {op.get("id"): index for index, op in enumerate(operations)
                   if op.get("action") in ("update", "enrich")}
    for index, op in enumerate(operations):
        action = str(op.get("action", "")).lower()
        if action not in _ACTIONS:
            result.invalid.append((op, "unknown action"))
            continue
        sources = [s for s in op.get("sources") or [] if isinstance(s, str) and s in known]
        if action == "skip":
            result.skipped.append((op, "already stored"))
            continue
        content = op.get("content")
        content = " ".join(content.split()) if isinstance(content, str) else ""
        if not content or len(content) > _CONTENT_CHARS:
            result.invalid.append((op, "content missing or longer than one fact"))
            continue
        if not any(s in batch.messages for s in sources):
            result.invalid.append((op, "no new user message as its source"))
            continue
        ident = op.get("id")
        record = batch.memories.get(ident) if isinstance(ident, str) else None
        if action != "insert" and record is None:
            action = "insert"  # an ID it was not shown names nothing that may be changed
        if action in ("update", "enrich") and last_change.get(ident) != index:
            result.skipped.append((op, "a later operation changes the same memory"))
            continue
        if action == "enrich" and not _numbers(record["content"]) <= _numbers(content):
            action = "insert"  # a value would disappear, so keep both
        if action == "conflict" and not content.startswith(_UNCONFIRMED):
            content = _UNCONFIRMED + content
        if _normal(content) in seen:
            result.skipped.append((op, "same text already stored"))
            continue
        seen.add(_normal(content))
        metadata = {"review_sources": ",".join(batch.messages[s][0] for s in sources if s in batch.messages)}
        reason = op.get("reason")
        if isinstance(reason, str) and reason.strip():
            metadata["review_reason"] = _line(reason, 200)
        if action in ("update", "enrich"):
            metadata["history"] = _history(record, metadata["review_sources"])
            result.writes.append({"action": "replace", "operation": action, "target": record["target"],
                                  "kind": record["kind"], "content": content, "matched_entry": record["content"],
                                  "memory_id": record["id"], "metadata": metadata})
            continue
        if action == "conflict":
            metadata["conflicts_with"] = record["id"]
            target, kind = record["target"], record["kind"]
        else:
            target = op.get("target") if op.get("target") in ("user", "memory") else "memory"
            kind = "episodic" if op.get("kind") == "episodic" else "semantic"
        result.writes.append({"action": "add", "operation": action, "target": target, "kind": kind,
                              "content": content, "metadata": metadata})
    return result


def _stage(store, write):
    """With write approval on, the same tool a model would call decides: it stages the write for the user."""
    from tools.memory_tool import memory_tool
    from tools.skill_provenance import (reset_current_write_origin, reset_review_attended,
                                        set_current_write_origin, set_review_attended)

    content = write["content"]
    if write["action"] == "add" and write["kind"] == "episodic":
        content = "Event: " + content
    origin, attended = set_current_write_origin("background_review"), set_review_attended(False)
    try:
        return json.loads(memory_tool(action=write["action"], target=write["target"], content=content,
                                      old_text=write.get("matched_entry"), store=store))
    finally:
        reset_review_attended(attended)
        reset_current_write_origin(origin)


def _defer(store, write):
    """A write the store has no room for is kept as a pending proposal instead of being dropped."""
    from tools import write_approval as wa

    payload = {"action": write["action"], "target": write["target"], "content": write["content"],
               "old_text": write.get("matched_entry"), "matched_entry": write.get("matched_entry")}
    wa.stage_write(wa.MEMORY, payload, summary=f"memory full: {write['content'][:160]}", origin="background_review")


def apply(agent, batch: Batch, reply) -> dict:
    """Check the reply and write what it allows. ``retry`` in the result means part of it could not be used and
    the same messages should be reviewed again. Raises ``MalformedReply`` before anything is written."""
    from agent.background_review import build_memory_write_metadata
    from tools.memory_tool_store import _scan_memory_content
    from tools.write_approval import MEMORY, write_approval_enabled

    store = agent._memory_store
    result = plan(parse(reply), batch)
    job = getattr(agent, "_scheduled_review_job", None)
    if job and not job[0].owned(job[1], job[2]):
        raise RuntimeError("Background review lease expired")
    writes = []
    for write in result.writes:
        if not store.target_enabled(write["target"]):
            result.skipped.append((write, "this memory target is disabled"))
        elif _scan_memory_content(write["content"]):
            result.skipped.append((write, "content refused by the memory threat scan"))
        else:
            writes.append(write)
    outcomes = []
    if writes and write_approval_enabled(MEMORY):
        for write in writes:
            staged = _stage(store, write)
            outcomes.append({**write, "status": "staged" if staged.get("success") else "refused"})
    elif writes:
        metadata = build_memory_write_metadata(agent, write_origin="background_review",
                                               execution_context="background_review")
        job_id = job[1] if job else ""
        if job_id:
            metadata["review_job_id"] = job_id
        for target in dict.fromkeys(write["target"] for write in writes):
            group = [write for write in writes if write["target"] == target]
            receipt = hashlib.sha256(json.dumps(
                [job_id or agent.session_id, target,
                 [(w["action"], w["content"], w.get("matched_entry")) for w in group]]).encode()).hexdigest()
            with store.write_context(metadata):
                statuses = store.reconcile_apply(target, group, receipt)
            for write, status in zip(group, statuses):
                outcomes.append({**write, "status": status})
                if status == "full":
                    _defer(store, write)
    stale = [o for o in outcomes if o["status"] == "stale"]
    return {"plan": result.as_dict(), "outcomes": outcomes, "retry": bool(result.invalid or stale)}


def summary(outcome) -> list:
    """The lines shown to the user for what a review changed."""
    labels = {"committed": "saved", "staged": "staged for approval", "full": "memory full, kept as pending"}
    return [f"Memory {labels[o['status']]} ({o['operation']}): {_line(o['content'], 80)}"
            for o in outcome["outcomes"] if o["status"] in labels]
