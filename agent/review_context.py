"""What a memory review is told besides the conversation: what is already stored, and where the last review stopped.

The review fork replays the whole conversation, but its own earlier writes never reach that conversation, so a later
review would extract the same facts again. With ``memory.selective_review`` on, its prompt also lists the stored
entries and names the last message an earlier review covered.
"""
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


def addendum(agent, covered, attended=False):
    """Text appended to a memory review's prompt. *attended*: the user asked for this review, so it may edit."""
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
    return "\n\n".join(parts)


def flush_pending_review(agent, messages):
    """At session end, queue one review for the statements no review has covered since the last check.

    Without it, up to ``nudge_interval - 1`` trailing messages are never reviewed. The job is durable, so it runs
    even if the process exits first. Only with ``memory.selective_review``, like the periodic review."""
    if not (messages and getattr(agent, "_selective_review", False) and getattr(agent, "_memory_store", None)
            and "memory" in agent.valid_tool_names and not getattr(agent, "skip_background_review", False)):
        return
    from agent.review_selector import unsaved_statements
    watermark = getattr(agent, "_review_watermark", 0)
    if not unsaved_statements(messages, watermark):
        return
    agent._review_watermark = len(messages)
    agent._spawn_background_review(messages_snapshot=list(messages), review_memory=True, covered_upto=watermark)
