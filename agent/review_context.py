"""What a memory review is told besides the conversation: what is already stored, and where the last review stopped.

The review fork replays the whole conversation, but its own earlier writes never reach that conversation, so a later
review would extract the same facts again. With ``memory.selective_review`` on, its prompt also lists the stored
entries and names the last message an earlier review covered.
"""
import json

_PER_TARGET = 30
_ENTRY_CHARS = 220

# Bundles ("the budget is X, the contractor is Y") cannot be corrected or recalled one fact at a time.
_ONE_FACT = (
    "Save one fact per entry: one short sentence about one subject, understandable on its own. A budget and a "
    "contractor are two entries, as are two preferences. When one message or several give more than one fact, send "
    "them as several 'add' operations in a single call. Never extend or merge a stored entry to hold a new fact. "
    "Save only what the user stated as true or decided: not an idea they are still weighing, not passing chatter, and "
    "not your own suggestions, lists or summaries."
)

_CLASSES = (
    "Start every entry you save with its class. 'Fact:' is standing knowledge that stays true until changed (a "
    "preference, a convention, a configuration, a person's role). 'Event:' is something that happened on a particular "
    "day (an incident, a failure, a decision taken, a rejection), written as one sentence with its time and cause, for "
    "example 'Event: On 2 December the deploy failed because of an expired certificate.' Never turn an event into a "
    "standing rule or a rule into an event. "
    "Placement: the user's own role, employer, location, schedule, habits, health, family and how they like you to "
    "answer go to target='user'. Other people, projects, systems, teams, tools and decisions go to target='memory', "
    "even when the user mentioned them about themselves in passing (for example 'my team uses Postgres')."
)


def reviewed_through(messages, watermark):
    """Text of the last user message an earlier review already covered, or ``""``."""
    for message in reversed(list(messages)[:watermark]):
        if message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, list):
                content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
            return " ".join(str(content or "").split())[:100]
    return ""


def stored_entries(agent):
    """``{target: [text, ...]}`` for the stores the review may write; empty when the store cannot list itself."""
    store = getattr(agent, "_memory_store", None)
    export = getattr(store, "export_entries", None)
    if export is None:
        return {}
    found = {}
    for target, enabled in (("memory", getattr(agent, "_memory_enabled", True)),
                            ("user", getattr(agent, "_user_profile_enabled", True))):
        if not enabled:
            continue
        try:
            entries = export(target)
        except Exception:
            continue
        if entries:
            found[target] = [" ".join(str(e).split())[:_ENTRY_CHARS] for e in entries[-_PER_TARGET:]]
    return found


# An unattended review's replace/remove is only staged for approval (tools/memory_tool.py), so a correction asked for
# that way is never applied. The store merges a corrected value that arrives as an add.
_UNATTENDED_CHANGE = (
    "if a message changes one of them, 'add' the new value as its own entry, worded 'now <new>, changed from <old>' "
    "(for example 'Fact: Standup is now at 10:00, changed from 9:30.'); naming the old value is what lets the store "
    "drop the outdated entry. Do not call replace or remove: in this review they are not applied.")
_ATTENDED_CHANGE = "if a message changes one of them, replace that entry instead of adding a second one."


# A review costs one request per reply, so "single" asks for completeness up front instead of in later turns.
_ONE_REPLY = (
    "You have exactly one reply for this review: nothing left out of it will be saved. First go through every user "
    "message not yet covered and collect every unsaved fact, event and changed value. Then save them all now, in one "
    "'memory' call whose 'operations' list has one 'add' per item; never send only the first. Only if some items "
    "belong to 'user' and others to 'memory', make one such call per target, both in this same reply.")


def one_reply_only(agent):
    """True in a review fork that gets one model reply, whatever that reply does."""
    return getattr(agent, "_review_fork_stop", None) == "single"


def _batch_size(call):
    try:
        return len(json.loads(call.function.arguments).get("operations") or [])
    except (AttributeError, TypeError, ValueError):
        return 0


def writes_finished(agent, tool_calls, messages):
    """True when a memory review gets no further reply after this tool round. Under "single" always. Under "batch"
    when every call was a batch of memory writes that was applied: a single write keeps the next turn, because a model
    saving one fact at a time sends the next one there; so does a failed or staged write, or any other tool."""
    if one_reply_only(agent):
        return True
    if getattr(agent, "_review_fork_stop", None) != "batch" or not tool_calls:
        return False
    if not all(call.function.name == "memory" and _batch_size(call) > 1 for call in tool_calls):
        return False
    checked = 0
    for message in reversed(messages):
        if message.get("role") != "tool":
            break
        try:
            result = json.loads(message.get("content"))
        except (TypeError, ValueError):
            return False
        if not isinstance(result, dict) or not result.get("success") or result.get("staged"):
            return False
        checked += 1
    return checked >= len(tool_calls)


def addendum(agent, covered, attended=False, stop="reply"):
    """Text appended to a memory review's prompt. *attended*: the user asked for this review, so it may edit.
    *stop*: ``memory.review_stop`` for this review."""
    parts = []
    entries = stored_entries(agent)
    if entries:
        listing = "\n".join(f"  [{target}] {text}" for target, texts in entries.items() for text in texts)
        change = _ATTENDED_CHANGE if attended else _UNATTENDED_CHANGE
        parts.append(f"Already stored (do not save these again; {change})\n" + listing)
    if covered:
        parts.append("An earlier review already covered the conversation up to the user message beginning "
                     f"\"{covered}\". Look for facts after it; touch earlier ones only if they are clearly not stored.")
    parts += [_ONE_FACT, _CLASSES]
    if stop != "reply" and "memd_memory" in agent.valid_tool_names:
        # The fork advertises the parent's tools for the prompt cache but has no memory provider behind them.
        parts.append("Write with the 'memory' tool only: memd_memory is not available in this review.")
    if stop == "single":
        parts.append(_ONE_REPLY)
    return "\n\n".join(parts)


def can_review_memory(agent):
    """A memory review has a way to write: the ``memory`` tool, or reconciliation, which needs none (the session may
    keep ``memd_memory`` as its only memory tool)."""
    if "memory" in agent.valid_tool_names:
        return True
    from agent import review_reconcile
    return (getattr(agent, "_builtin_memory_hidden", False) is True and getattr(agent, "_selective_review", False)
            and review_reconcile.enabled(agent))


def flush_pending_review(agent, messages):
    """At session end, queue one review for the statements no review has covered since the last check.

    Without it, up to ``nudge_interval - 1`` trailing messages are never reviewed. The job is durable, so it runs
    even if the process exits first. Only with ``memory.selective_review``, like the periodic review."""
    if not (messages and getattr(agent, "_selective_review", False) and getattr(agent, "_memory_store", None)
            and can_review_memory(agent) and not getattr(agent, "skip_background_review", False)):
        return
    from agent import review_reconcile
    from agent.review_selector import is_statement, unsaved_statements
    watermark = getattr(agent, "_review_watermark", 0)
    broad = getattr(agent, "_review_statements", "first_person") == "broad"
    if review_reconcile.enabled(agent):
        # Progress is what was persisted, not what was queued: a review that failed is picked up here.
        from agent.review_scheduler import SCHEDULER
        done = SCHEDULER.processed(agent)
        pending = [text for _, key, text in review_reconcile.user_messages(messages)
                   if key not in done and is_statement(text, broad)]
    else:
        pending = unsaved_statements(messages, watermark, broad)
    if not pending:
        return
    agent._review_watermark = len(messages)
    agent._spawn_background_review(messages_snapshot=list(messages), review_memory=True, covered_upto=watermark)
