"""Decide what a new memory is next to the most similar one already stored: a repeat, a correction, or something new.

Embedding distance alone cannot tell them apart (a reworded fact and a changed value are both close), so the rule
adds three cheap signals: word overlap, whether the specific values (numbers, names) conflict, and whether the new
text is worded as a correction ("now", "moved from", "no longer"). It is deliberately cautious: a new memory is
added whenever the evidence is not clear, since a missed merge leaves a duplicate and a wrong merge loses a fact.
Thresholds were chosen on hand-written pairs (``similarity_eval.py``) and need re-tuning for another embedding model.
"""
import re

# Cosine distance, all-MiniLM-L6-v2.
DUPLICATE_DISTANCE = 0.35
VERY_CLOSE = 0.12
DUPLICATE_OVERLAP = 0.4
CORRECTION_CLOSE = 0.25
CORRECTION_NAMES_OLD = 0.45
CONFLICT_DISTANCE = 0.6

_STOP = set("""a an and are as at be been but by for from has have in is it its of on or our that the their them then
this to was we were with you your user users their there who which will would not also""".split())
# Words that carry the sentence's verb or manner, not its subject: swapping one for another ("written"/"implemented",
# "prefers"/"likes") leaves the fact the same, while swapping a noun ("editor"/"terminal") changes it.
_LIGHT = set("""prefers prefer likes like keep keeps over more than most wants want avoids avoid because skips skip always
books flying when based lives live written implemented runs run happens uses use too only just really""".split())
_NUMBER_WORDS = set("one two three four five six seven eight nine ten eleven twelve twenty thirty hundred".split())
_CORRECTION = re.compile(
    r"\b(now|supersed\w+|no longer(?! than)|migrat\w+|switch\w+|moved|moves?|changed|change[sd]? (to|from)|instead|replac\w+|left|actually|not strictly|"
    r"grew|used to|formerly|previously|updated?|renamed|upgraded|downgraded|from \w+ to|rather than)\b", re.I)
_EVENT_WORDS = re.compile(
    r"\b(fail\w*|timed? out|time-?outs?|cancel\w*|crash\w*|outage|broke\w*|stall\w*|blocked|rate.?limited|lost|delayed|"
    r"went wrong|incident|error\w*|expired|denied|rejected)\b", re.I)
_PAST_TIME = re.compile(
    r"\b(yesterday|last (night|week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday|january|"
    r"february|march|april|may|june|july|august|september|october|november|december)|(\d+|a|one|two|three|four|five|six|seven|eight|nine|ten) (days?|weeks?|months?|years?) ago|"
    r"earlier today|this morning|on (monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"(in|on) (january|february|march|april|may|june|july|august|september|october|november|december)\b)", re.I)
_CAP = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][A-Za-z0-9+#.-]+\b")


def words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP}


def stem(word):
    return word[:5] if len(word) > 5 else word.rstrip("s")


def core(text):
    """The content words that say what the fact is about, without verbs of manner, as rough stems."""
    return {stem(w) for w in words(text) if w not in _LIGHT}


def values(text):
    """The specific values a statement carries: numbers, number words and capitalised names."""
    found = {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w in _NUMBER_WORDS or any(c.isdigit() for c in w)}
    found |= {w.lower() for w in _CAP.findall(text)} - {"user", "the", "our", "we"}
    return found


def overlap(a, b):
    """Jaccard overlap of the content words."""
    left, right = words(a), words(b)
    return len(left & right) / len(left | right) if left | right else 0.0


def containment(a, b):
    """How much of the shorter text's content words the longer one repeats."""
    left, right = words(a), words(b)
    return len(left & right) / min(len(left), len(right)) if left and right else 0.0


def is_correction(text):
    return bool(_CORRECTION.search(text))


def decide(stored, new, distance):
    """What *new* is next to the most similar stored text: ``"duplicate"`` (do not store it), ``"correction"``
    (it replaces *stored*), ``"conflict"`` (store it, but say it disagrees with *stored*) or ``"new"``."""
    old_values, new_values = values(stored), values(new)
    if distance <= DUPLICATE_DISTANCE and is_enrichment(stored, new, old_values, new_values):
        return "enrichment"
    if is_correction(new):
        names_old = bool(old_values & (words(new) | new_values))
        if (distance <= CORRECTION_CLOSE and containment(stored, new) >= 0.5) or                 (distance <= CORRECTION_NAMES_OLD and names_old and overlap(stored, new) >= 0.25):
            return "correction"
        return "new"
    if distance > DUPLICATE_DISTANCE:
        return "conflict" if _same_slot_other_value(stored, new, old_values, new_values, distance) else "new"
    a, b = core(stored), core(new)
    shared = len(a & b) / len(a | b) if a | b else 0.0
    shorter = len(a & b) / min(len(a), len(b)) if a and b else 0.0
    left, right = a - b, b - a
    if left and right:  # each has a subject word the other lacks ("mobile app" / "backend"): a different fact
        return "conflict" if _same_slot_other_value(stored, new, old_values, new_values, distance) else "new"
    close_enough = shared >= DUPLICATE_OVERLAP or (distance <= VERY_CLOSE and shorter >= 0.5)
    if not close_enough:
        return "new"
    compatible = old_values <= new_values or new_values <= old_values
    return "duplicate" if compatible else "conflict"


_NEGATION = re.compile(r"\b(not|no|never|n't|without|none|neither|nor|cannot|can't|don't|doesn't|isn't|aren't)\b", re.I)
ENRICHMENT_EXTRA_WORDS = 2


def is_enrichment(stored, new, old_values=None, new_values=None):
    """The new text says everything the stored one says about the same thing, plus more ("Kenji is a PhD student" ->
    "Kenji is a second-year PhD student in robotics"). Conservative: every content word and every value of the stored
    text is kept, at least two new content words are added, the new text is not worded as a change, and it does not
    introduce a negation the stored text lacks. Anything else is left to the other rules."""
    old_values = values(stored) if old_values is None else old_values
    new_values = values(new) if new_values is None else new_values
    if is_correction(new) or not old_values <= new_values:
        return False
    a, b = core(stored), core(new)
    if not a or not a < b or len(b - a) < ENRICHMENT_EXTRA_WORDS or len(a) < 2:
        return False
    return bool(_NEGATION.search(new)) == bool(_NEGATION.search(stored))


def _same_slot_other_value(stored, new, old_values, new_values, distance):
    """The same sentence about the same thing with a different number or name ("Standup is at 9:30" / "at 10:00")."""
    differs = bool(old_values - new_values) and bool(new_values - old_values)
    frame_old, frame_new = core(stored) - {stem(v) for v in old_values}, core(new) - {stem(v) for v in new_values}
    return distance <= CONFLICT_DISTANCE and differs and bool(frame_old) and frame_old == frame_new


_CLASS_MARKER = re.compile(r"^\s*(fact|event)\s*:\s*", re.I)


def split_class(text):
    """``(label, text)``: the class a reviewer wrote at the start of an entry ("Event: On 2 December the deploy failed
    ...", "Fact: ..."), which is stated, not guessed, and the entry without it. ``label`` is ``None`` without a marker."""
    found = _CLASS_MARKER.match(text)
    return (found.group(1).lower(), text[found.end():]) if found else (None, text)


def is_event(text):
    """A past, dated incident ("the deploy failed yesterday"): recorded as an event, not as standing memory.
    A change of state ("switched from X to Y last month") stays a fact."""
    return bool(_PAST_TIME.search(text) and _EVENT_WORDS.search(text) and not is_correction(text))
