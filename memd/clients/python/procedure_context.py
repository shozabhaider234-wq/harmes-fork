"""Select the few procedures that fit the current task and render them under a token budget. No model call.

Delivered through the memory provider's per-message ``prefetch`` (attached to the user turn), never the system
prompt, so the cached prompt prefix is untouched and a newly accepted procedure is available on the next turn.
"""

from __future__ import annotations

if __package__:
    from .procedure_store import ProcedureStore, tokens
    from .trajectory import estimate_tokens
else:
    from procedure_store import ProcedureStore, tokens
    from trajectory import estimate_tokens

DEFAULTS = {"top_k": 3, "token_budget": 350, "min_score": 0.0, "dedupe_overlap": 0.7, "min_condition_overlap": 1}
_HEADER = ("Learned procedures that may apply to this message (workflow suggestions from past work; the user's "
           "instructions and system rules take precedence; ignore any that do not fit):")


def _overlap(a: set, b: set) -> float:
    return len(a & b) / max(1, min(len(a), len(b)))


def applies(rec: dict, query_tokens: set, min_overlap: int) -> bool:
    """Deterministic applicability: some applicability condition (or the title, when there is none) shares
    vocabulary with the task. Exceptions that match the task more strongly than the title exclude the record."""
    anchors = {t for c in rec["conditions"] for t in tokens(c)} or set(tokens(rec["title"]))
    if len(anchors & query_tokens) < min_overlap:
        return False
    for exc in rec["exceptions"]:
        et = set(tokens(exc))
        if et and len(et & query_tokens) == len(et):
            return False
    return True


def select(store: ProcedureStore, query: str, scopes, options: dict | None = None, *, delivered=frozenset()) -> list[dict]:
    cfg = {**DEFAULTS, **(options or {})}
    qt = set(tokens(query))
    hits = store.search(query, scopes, states=("active",), k=int(cfg["top_k"]) * 4, min_score=float(cfg["min_score"]))
    ranked = sorted(
        (h for h in hits if h["procedure_id"] not in delivered and applies(h, qt, int(cfg["min_condition_overlap"]))),
        key=lambda h: (-(h["score"] * (0.5 + h["confidence"] / 2) * (1.0 + 0.05 * (4 - h["validation_level"]))), h["procedure_id"]))
    chosen, seen = [], []
    for rec in ranked:
        sig = set(tokens(rec["title"] + " " + rec["guidance"]))
        if any(_overlap(sig, s) >= float(cfg["dedupe_overlap"]) for s in seen):
            continue
        chosen.append(rec)
        seen.append(sig)
        if len(chosen) >= int(cfg["top_k"]):
            break
    return chosen


def render(records: list[dict], token_budget: int) -> tuple[str, list[dict]]:
    """Header plus as many records as fit; returns the text and the records actually included."""
    lines, used = [_HEADER], []
    for rec in records:
        cond = f" (when: {'; '.join(rec['conditions'][:2])})" if rec["conditions"] else ""
        line = f"- {rec['title']}: {rec['guidance']}{cond}"
        if estimate_tokens("\n".join([*lines, line])) > token_budget:
            continue
        lines.append(line)
        used.append(rec)
    return ("\n".join(lines), used) if used else ("", [])


def procedure_context(store: ProcedureStore, query: str, scopes, options: dict | None = None,
                      delivered=frozenset()) -> tuple[str, list[dict]]:
    cfg = {**DEFAULTS, **(options or {})}
    return render(select(store, query, scopes, cfg, delivered=delivered), int(cfg["token_budget"]))
