"""Which semantic tier a new memory belongs to, decided without a model call.

Standing memory is the small set listed in every session's startup snapshot; retrievable memory is everything else that
is worth keeping. Both are searched the same way; only standing facts are listed, and only standing facts count against
the standing character budget. A write is standing when it states something that applies to most tasks (a preference, rule,
constraint or instruction), belongs to the user profile, or is pinned. Anything else, notably facts lifted from pasted
notes or logs, is retrievable. A write that would overflow the standing budget is stored as retrievable instead of being
refused.
"""
import re

STANDING = "standing"
RETRIEVABLE = "retrievable"

# Phrases that make a fact apply beyond the topic it names.
_DURABLE = re.compile(
    r"\b(prefer\w*|always|never|must(?: not)?|should(?: not)?|do not|don't|forbidden|prohibited|not allowed|disallowed|from now on|by default|defaults? to|"
    r"going forward|house rule|convention|policy|requires?|required|constraint|guideline|standing (?:rule|instruction)|"
    r"keep (?:it|answers|replies|responses)|call (?:me|them)|my name|timezone|time zone|working hours|language)\b", re.I)
_NEVER_STANDING = re.compile(r"\b(sensitive|secret|credential|token)\b", re.I)


def tier_for(target: str, content: str, metadata: dict | None = None, record: dict | None = None) -> str:
    """``standing`` or ``retrievable`` for a new memory; an explicit ``metadata.tier`` or ``pinned`` flag wins."""
    metadata, record = metadata or {}, record or {}
    explicit = str(metadata.get("tier") or "").lower()
    if explicit in (STANDING, RETRIEVABLE):
        return explicit
    if str(metadata.get("pinned", "")).lower() in ("true", "1") or record.get("pinned") is True:
        return STANDING
    if record.get("kind") == "episodic" or _NEVER_STANDING.search(content or ""):
        return RETRIEVABLE
    if target == "user":
        return STANDING
    try:
        importance = float(record.get("importance"))
    except (TypeError, ValueError):
        importance = None
    if importance is not None and importance >= 0.8:
        return STANDING
    return STANDING if _DURABLE.search(content or "") else RETRIEVABLE


def is_retrievable(entry: dict) -> bool:
    metadata = entry.get("metadata") if isinstance(entry.get("metadata"), dict) else {}
    return str(metadata.get("tier") or "").lower() == RETRIEVABLE
