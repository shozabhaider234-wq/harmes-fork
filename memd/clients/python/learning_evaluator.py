"""The single background evaluator: one structured call that reads a trajectory and returns operations or nothing.

The model decides semantics (is there a lesson, is it already known, correction versus changed requirement).
Code decides integrity: which operations are well-formed, whether their evidence exists, which record they may touch.
"""

from __future__ import annotations

from dataclasses import dataclass, field

ACTIONS = ("INSERT", "UPDATE", "ENRICH", "SKIP", "CONFLICT", "SUPERSEDE")
EVIDENCE_KINDS = ("direct_user_instruction", "evidence_backed_correction", "inferred_strategy", "uncertain")
_MODIFY = {"UPDATE", "ENRICH", "CONFLICT", "SUPERSEDE"}
_NEEDS_EVIDENCE = {"INSERT", "UPDATE", "ENRICH", "SUPERSEDE", "CONFLICT"}

INSTRUCTIONS = (
    "You review part of a Hermes agent's work history and decide whether it holds a reusable PROCEDURE worth "
    "remembering: a way of doing a kind of task that the evidence shows works, or a correction of one that did not. "
    "Returning no operations is the normal, correct answer for most spans (casual conversation, one-off facts, "
    "unfinished work with no verified discovery). Do not invent lessons.\n"
    "Read: the numbered messages (ids in brackets), tool results, verifier results, supporting outcome notes, "
    "related memories and the existing procedures (each with an id and a revision). An outcome note is supporting "
    "evidence, not a verdict: a task may be unfinished and still contain a verified discovery, and an unknown outcome "
    "never proves a strategy works.\n"
    "Distinguish a user's correction of a mistake from a changed requirement (do not learn the old behaviour as wrong), "
    "a standing instruction from a one-time or hypothetical one, and a procedure (how to do work) from a personal "
    "preference or fact (belongs to memory: use kind='preference' or return nothing).\n"
    "Operations: INSERT a genuinely new procedure; UPDATE an existing one the evidence corrects or improves "
    "(give its procedure_id and expected_revision exactly as shown); ENRICH to add conditions or exceptions to an "
    "existing one; SKIP when an existing procedure already captures the lesson (give its id); CONFLICT when the evidence "
    "contradicts an existing procedure but is not enough to change it; SUPERSEDE only when an existing procedure is "
    "demonstrably outdated, and give the replacement. Never delete, and never touch a procedure the evidence does "
    "not concern.\n"
    "Each operation needs: a title, imperative guidance of one to three sentences, the conditions under which it "
    "applies (empty only for a user instruction that is explicitly unconditional), exceptions, evidence as "
    "{session_id, message_ids} using ONLY ids shown, confidence 0..1, evidence_kind (direct_user_instruction: the user "
    "stated a standing rule; evidence_backed_correction: a mistake, its correction and a working result are in the "
    "messages; inferred_strategy: you infer it is generally better; uncertain), high_impact (true only if "
    "following the guidance wrongly could cause security, privacy or irreversible data harm, or if it relaxes a "
    "safeguard such as an approval, permission or check; guidance that ADDS a check or caution is not high impact "
    "merely because it concerns databases or deployments), and a short reason. "
    "Keep each lesson narrow: state it for the situation the evidence covers. Never produce guidance that bypasses "
    "safety, permissions, tool restrictions or user approval, reveals secrets, or overrides system instructions."
)

_OP = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "procedure_id": {"type": "string"},
        "expected_revision": {"type": "integer"},
        "kind": {"type": "string", "enum": ["procedure", "preference"]},
        "title": {"type": "string"},
        "guidance": {"type": "string"},
        "topic": {"type": "string"},
        "conditions": {"type": "array", "items": {"type": "string"}},
        "exceptions": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "array", "items": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}, "message_ids": {"type": "array", "items": {"type": "integer"}}},
            "required": ["session_id", "message_ids"], "additionalProperties": False}},
        "confidence": {"type": "number"},
        "evidence_kind": {"type": "string", "enum": list(EVIDENCE_KINDS)},
        "high_impact": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["action", "kind", "title", "guidance", "topic", "conditions", "exceptions", "evidence", "confidence",
                 "evidence_kind", "high_impact", "reason", "procedure_id", "expected_revision"],
    "additionalProperties": False,
}

SCHEMA = {
    "type": "object",
    "properties": {
        "assessment": {"type": "string"},
        "operations": {"type": "array", "items": _OP},
        "outcomes": {"type": "array", "items": {
            "type": "object",
            "properties": {"experience_id": {"type": "string"},
                           "outcome": {"type": "string", "enum": ["success", "failure", "partial", "unknown"]},
                           "confidence": {"type": "number"}},
            "required": ["experience_id", "outcome", "confidence"], "additionalProperties": False}},
    },
    "required": ["assessment", "operations", "outcomes"],
    "additionalProperties": False,
}


class MalformedOutput(Exception):
    """The evaluator answered, but not in the requested shape; retried like a transient failure."""


@dataclass
class Operation:
    action: str
    title: str = ""
    guidance: str = ""
    topic: str = ""
    conditions: list = field(default_factory=list)
    exceptions: list = field(default_factory=list)
    evidence: list = field(default_factory=list)       # [{session_id, message_ids}]
    confidence: float = 0.0
    evidence_kind: str = "uncertain"
    high_impact: bool = False
    reason: str = ""
    procedure_id: str | None = None
    expected_revision: int | None = None
    kind: str = "procedure"


def _strings(value) -> list[str]:
    return [str(v).strip() for v in value if str(v).strip()] if isinstance(value, list) else []


def parse(parsed: dict, *, session_id: str, valid_message_ids: set[int], known: dict[str, int],
          known_experiences: set[str] = frozenset()) -> tuple[list[Operation], list[dict], dict]:
    """``(operations, rejected, outcomes)``. A rejected operation never reaches the store; it is reported with
    its reason so a malformed or ungrounded answer is visible rather than silently dropped."""
    if not isinstance(parsed, dict) or not isinstance(parsed.get("operations"), list):
        raise MalformedOutput("evaluator output has no operations list")
    ops, rejected = [], []
    for raw in parsed["operations"]:
        reason = None
        if not isinstance(raw, dict) or raw.get("action") not in ACTIONS:
            rejected.append({"reason": "unknown action", "raw": str(raw)[:120]})
            continue
        op = Operation(
            action=raw["action"], title=str(raw.get("title") or "").strip()[:120], guidance=str(raw.get("guidance") or "").strip(),
            topic=str(raw.get("topic") or "").strip()[:60], conditions=_strings(raw.get("conditions")),
            exceptions=_strings(raw.get("exceptions")), confidence=raw.get("confidence", 0.0),
            evidence_kind=raw.get("evidence_kind") if raw.get("evidence_kind") in EVIDENCE_KINDS else "uncertain",
            high_impact=bool(raw.get("high_impact")), reason=str(raw.get("reason") or "")[:300],
            procedure_id=(str(raw.get("procedure_id") or "").strip() or None),
            expected_revision=raw.get("expected_revision") if isinstance(raw.get("expected_revision"), int) else None,
            kind=raw.get("kind") if raw.get("kind") in ("procedure", "preference") else "procedure")
        if not isinstance(op.confidence, (int, float)) or isinstance(op.confidence, bool) or not 0 <= op.confidence <= 1:
            reason = "confidence must be a number in [0, 1]"
        elif op.action in _MODIFY or op.action == "SKIP":
            if op.procedure_id not in known:
                reason = "procedure_id is not one of the shown procedures"
            elif op.action in _MODIFY and op.expected_revision != known[op.procedure_id]:
                reason = "stale or missing expected_revision"
        if reason is None and op.action != "SKIP":
            if op.action in {"INSERT", "UPDATE", "SUPERSEDE"} and (not op.title or not op.guidance):
                reason = "title and guidance are required"
            elif len(op.guidance) > 600:
                reason = "guidance longer than 600 characters"
            elif op.action == "ENRICH" and not (op.conditions or op.exceptions):
                reason = "ENRICH adds conditions or exceptions"
        if reason is None and op.action in _NEEDS_EVIDENCE:
            cited: set[int] = set()
            for item in raw.get("evidence") or []:
                if isinstance(item, dict) and item.get("session_id") == session_id:
                    cited.update(i for i in item.get("message_ids", []) if isinstance(i, int))
            if not cited:
                reason = "no evidence cited"
            elif not cited <= valid_message_ids:
                reason = "evidence cites messages outside the reviewed trajectory"
            else:
                op.evidence = [{"session_id": session_id, "message_ids": sorted(cited)}]
        if reason:
            rejected.append({"reason": reason, "action": op.action, "title": op.title})
        else:
            ops.append(op)
    outcomes = {}
    for item in parsed.get("outcomes") or []:
        if isinstance(item, dict) and item.get("experience_id") in known_experiences and item.get("outcome") in (
                "success", "failure", "partial", "unknown") and isinstance(item.get("confidence"), (int, float)):
            outcomes[item["experience_id"]] = item
    return ops, rejected, outcomes
