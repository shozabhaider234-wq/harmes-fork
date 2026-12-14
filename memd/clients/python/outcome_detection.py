"""Automatic outcome detection for Prime experiences (roadmap phase 2).

Replaces "a human labels every turn" with evidence-based outcomes, without a model call per turn:

1. ``tool_evidence`` compacts what the tools returned during a turn (provenance: tool call id).
2. ``detect_session`` looks at all not-yet-judged experiences of one session and decides, cheapest first:
   a. a human label is never touched;
   b. explicit verifier results (``verification``) decide with no model call when nothing came after them;
   c. a turn with no tool evidence, no verifier and no later user turn is ``unknown`` with no model call
      (there is nothing to judge, and a guess would be worse than abstaining);
   d. otherwise ONE structured model call covers the whole session window and returns, per turn, an outcome
      (success, failure, partial, unknown), the evidence it rests on, a confidence, and how later user turns
      relate to earlier attempts (acceptance, correction, changed requirement, clarification).
3. Model answers are validated: unknown ids are dropped, an outcome without evidence or below
   ``min_confidence`` becomes ``unknown``, and feedback may only point at an earlier turn of the same session.

Outcome vocabulary is richer than the store's ``objective_outcome`` bool: success -> True, failure -> False,
partial and unknown -> None (not learning evidence). The full outcome is kept in ``outcome``.
Nothing here decides *when* to learn; that is a later phase.
"""

from __future__ import annotations

import json
import time
from typing import Callable

OUTCOMES = ("success", "failure", "partial", "unknown")
FEEDBACK_KINDS = ("none", "acceptance", "correction", "requirement_change", "clarification", "unclear")
_BOOL = {"success": True, "failure": False}
_LOCKED = {"human_labeled"}

DETECTION_SCHEMA = {
    "type": "object",
    "properties": {"turns": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "experience_id": {"type": "string"},
            "objective_id": {"type": "string"},
            "outcome": {"type": "string", "enum": list(OUTCOMES)},
            "evidence": {"type": "string"},
            "confidence": {"type": "number"},
            "feedback_on": {"type": ["string", "null"]},
            "feedback_kind": {"type": "string", "enum": list(FEEDBACK_KINDS)},
        },
        "required": ["experience_id", "objective_id", "outcome", "evidence", "confidence",
                     "feedback_on", "feedback_kind"],
        "additionalProperties": False}}},
    "required": ["turns"], "additionalProperties": False,
}

INSTRUCTIONS = (
    "You judge whether each assistant attempt in one conversation achieved the user's objective. The turns are "
    "in order; each has the user's message, the assistant's final reply, and compact tool results (exit codes "
    "and output excerpts). Group turns into objectives (objective_id): a follow-up that corrects, retries or "
    "accepts an earlier attempt belongs to the same objective; a new, unrelated request starts a new one.\n"
    "For EACH turn give outcome: success (the objective, as the user stated it, was met), failure (it was not), "
    "partial (some stated requirements met, others not), unknown (the evidence does not settle it).\n"
    "Rules: (1) Judge the objective, not the tools. A successful tool call or passing test does not prove the "
    "user's requirements were met, and a tool error that is later fixed does not make the final attempt a "
    "failure. (2) What the user says afterwards is evidence about the attempt it refers to: if the user later "
    "reports a mistake in a turn, that turn is failure or partial even if it looked fine, and set feedback_on "
    "on the LATER turn to the earlier experience_id with feedback_kind correction; the corrected attempt is "
    "judged on its own evidence. Explicit acceptance of an earlier turn is feedback_kind acceptance with "
    "feedback_on set. (3) A user who changes or adds requirements is not correcting an error: the earlier "
    "attempt keeps the outcome it earned against the original requirements; use requirement_change. "
    "A turn that only reacts to an earlier attempt (thanks, acceptance, a complaint) is not itself an attempt at "
    "anything: give it outcome unknown and record the reaction through feedback_on and feedback_kind; the "
    "reaction counts as evidence for the earlier turn. (4) Abstain: if there is no tool evidence, no verification and no user reaction that bears on a turn, or "
    "the user's reaction is ambiguous, answer unknown with low confidence. Never guess success from a "
    "confident-sounding reply. (5) evidence must be one short sentence naming the concrete fact that decides it "
    "(a tool result, a verification result, or the user's reaction) and the experience_id it comes from. "
    "(6) confidence is 0 to 1. Use only the experience ids provided. Return every turn exactly once.")


def _excerpt(text: str, limit: int) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    head = limit * 2 // 5
    return text[:head] + " ... " + text[-(limit - head):]


def tool_evidence(turn_messages, *, excerpt: int = 280, max_tools: int = 12) -> list[dict]:
    """Compact, provenance-carrying summary of the tool results in one turn.

    ``status`` is only what the tool itself reported (a non-zero exit code or an ``error`` field); it is
    evidence for the evaluator, never an outcome.
    """
    calls: dict[str, tuple[str, str]] = {}
    for message in turn_messages or ():
        if isinstance(message, dict):
            for call in message.get("tool_calls") or ():
                if isinstance(call, dict) and isinstance(call.get("id"), str):
                    fn = call.get("function") or {}
                    calls[call["id"]] = (str(fn.get("name") or ""), str(fn.get("arguments") or ""))
    items = []
    for message in turn_messages or ():
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        call_id = str(message.get("tool_call_id") or "")
        name, args = calls.get(call_id, (str(message.get("name") or ""), ""))
        content = message.get("content")
        content = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
        status, exit_code = "unknown", None
        try:
            parsed = json.loads(content)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            for key in ("exit_code", "returncode", "exit_status"):
                if isinstance(parsed.get(key), int) and not isinstance(parsed.get(key), bool):
                    exit_code = parsed[key]
                    break
            if exit_code is not None:
                status = "ok" if exit_code == 0 else "error"
            elif parsed.get("error"):
                status = "error"
            elif parsed.get("success") is True:
                status = "ok"
            text = parsed.get("output") if isinstance(parsed.get("output"), str) else content
        else:
            text = content
        items.append({"tool_call_id": call_id, "tool": name, "args": _excerpt(args, 160),
                      "status": status, "exit_code": exit_code, "result": _excerpt(text, excerpt)})
    return items[-max_tools:]


def _turn_payload(item: dict, *, reply: int = 700, tool_excerpt: int = 280) -> dict:
    evidence = item.get("evidence") or {}
    tools = [{k: v for k, v in tool.items() if v not in (None, "")} | {"result": _excerpt(tool.get("result", ""), tool_excerpt)}
             for tool in evidence.get("tools", ())]
    row = {"experience_id": item["experience_id"], "user": _excerpt(item.get("task_instructions"), reply),
           "assistant": _excerpt(item.get("final_response"), reply), "run": item.get("execution_status")}
    if tools:
        row["tools"] = tools
    if item.get("verification"):
        row["verification"] = item["verification"]
    return row


def _pending(session: list[dict], *, redo_unknown: bool = True) -> list[dict]:
    """Experiences needing a judgement: never judged, or judged before later turns arrived."""
    total = len(session)
    result = []
    for position, item in enumerate(session, 1):
        if item.get("evaluation_status") in _LOCKED:
            continue
        if item.get("outcome_source") and item.get("detected_through", 0) >= total:
            continue
        result.append(item)
    return result


def _deterministic(item: dict, later_turns: bool) -> dict | None:
    """A decision that needs no model: only explicit verifier results with nothing said after them."""
    verification = item.get("verification")
    if later_turns or not isinstance(verification, list) or not verification:
        return None
    flags = [bool(check.get("passed")) for check in verification if isinstance(check, dict) and "passed" in check]
    if not flags:
        return None
    outcome = "success" if all(flags) else "failure" if not any(flags) else "partial"
    names = ", ".join(f"{check.get('name', 'check')}={'pass' if check.get('passed') else 'fail'}"
                      for check in verification if isinstance(check, dict))
    return {"outcome": outcome, "evidence": f"verifier results: {names}", "confidence": 1.0,
            "source": "deterministic"}


def _has_signal(item: dict, later_turns: bool) -> bool:
    return later_turns or bool((item.get("evidence") or {}).get("tools")) or bool(item.get("verification"))


def validate_response(parsed: dict, window_ids: list[str], *, min_confidence: float) -> dict[str, dict]:
    """Per-experience verdicts. Anything unsupported is downgraded to ``unknown`` rather than trusted."""
    allowed = set(window_ids)
    verdicts: dict[str, dict] = {}
    rows = parsed.get("turns") if isinstance(parsed, dict) else None
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or row.get("experience_id") not in allowed or row["experience_id"] in verdicts:
            continue
        outcome = row.get("outcome") if row.get("outcome") in OUTCOMES else "unknown"
        evidence = str(row.get("evidence") or "").strip()
        try:
            confidence = max(0.0, min(1.0, float(row.get("confidence"))))
        except (TypeError, ValueError):
            confidence = 0.0
        downgraded = None
        if outcome != "unknown" and not evidence:
            outcome, downgraded = "unknown", "no_evidence"
        elif outcome != "unknown" and confidence < min_confidence:
            outcome, downgraded = "unknown", "below_confidence"
        target = row.get("feedback_on")
        earlier = target in allowed and window_ids.index(target) < window_ids.index(row["experience_id"])
        feedback_on = target if earlier else None
        kind = row.get("feedback_kind") if row.get("feedback_kind") in FEEDBACK_KINDS else "unclear"
        verdicts[row["experience_id"]] = {
            "outcome": outcome, "evidence": evidence[:300], "confidence": confidence, "source": "llm",
            "objective_id": str(row.get("objective_id") or "")[:64], "feedback_on": feedback_on,
            "feedback_kind": kind if feedback_on or kind == "none" else "none",
            **({"downgraded": downgraded} if downgraded else {})}
    return verdicts


def detect_session(learner, session_id: str, complete: Callable[[str, dict, dict], tuple[dict, dict]], *,
                   min_confidence: float = 0.6, use_gate: bool = True, use_deterministic: bool = True,
                   max_chars: int = 14000) -> dict:
    """Judge every pending experience of one session; at most one model call. Returns a report.

    ``complete(instructions, payload, schema) -> (parsed_dict, usage_dict)`` is supplied by the caller so
    the detector has no dependency on a particular model route.
    """
    session = learner.session_experiences(session_id)
    report = {"session_id": session_id, "llm_calls": 0, "judged": 0, "deterministic": 0, "gated": 0,
              "unknown": 0, "usage": None}
    pending = _pending(session)
    if not pending:
        return report
    total = len(session)
    updates: dict[str, dict] = {}
    position = {item["experience_id"]: index for index, item in enumerate(session)}
    llm_window = []
    for item in pending:
        later = position[item["experience_id"]] < total - 1
        decided = _deterministic(item, later) if use_deterministic else None
        if decided:
            updates[item["experience_id"]] = decided
            report["deterministic"] += 1
        elif use_gate and not _has_signal(item, later):
            updates[item["experience_id"]] = {"outcome": "unknown", "confidence": 0.0, "source": "gate",
                                              "evidence": "no tool evidence, verifier or user reaction"}
            report["gated"] += 1
        else:
            llm_window.append(item)
    if llm_window:
        first = position[llm_window[0]["experience_id"]]
        # Turns after the first judged one are already in the model's input: a gated reaction ("thanks, exact") is
        # exactly the feedback whose link to the earlier attempt must be recorded, and costs no extra call.
        for experience_id, verdict in list(updates.items()):
            if verdict.get("source") == "gate" and position[experience_id] > first:
                llm_window.append(next(i for i in pending if i["experience_id"] == experience_id))
                del updates[experience_id]
                report["gated"] -= 1
        llm_window.sort(key=lambda item: position[item["experience_id"]])
        window = session[max(0, first - 1):]  # one earlier turn of context: feedback may refer back to it
        rows = [_turn_payload(item) for item in window]
        while len(json.dumps(rows, ensure_ascii=False)) > max_chars and any(len(r.get("tools", ())) for r in rows):
            fattest = max(rows, key=lambda r: len(json.dumps(r.get("tools", ()), ensure_ascii=False)))
            fattest["tools"] = [{**tool, "result": _excerpt(tool["result"], max(40, len(tool["result"]) // 2))}
                                for tool in fattest["tools"]][-3:]
        payload = {"turns": rows, "judge_only": [item["experience_id"] for item in llm_window]}
        started = time.perf_counter()
        parsed, usage = complete(INSTRUCTIONS, payload, DETECTION_SCHEMA)
        latency = time.perf_counter() - started
        report["llm_calls"], report["usage"] = 1, dict(usage or {}, latency_s=round(latency, 3))
        verdicts = validate_response(parsed, [item["experience_id"] for item in window], min_confidence=min_confidence)
        for item in llm_window:
            updates[item["experience_id"]] = verdicts.get(item["experience_id"]) or {
                "outcome": "unknown", "confidence": 0.0, "source": "llm", "evidence": "", "downgraded": "missing"}
        # An earlier turn the user later corrected is revised even if it was judged before (delayed feedback).
        by_id = {item["experience_id"]: item for item in session}
        for experience_id, verdict in list(updates.items()):
            target = verdict.get("feedback_on")
            if target and position.get(target, 10**9) < position[experience_id]:
                if verdict.get("feedback_kind") == "correction" and by_id[target].get("evaluation_status") not in _LOCKED:
                    prior = updates.get(target) or {"outcome": by_id[target].get("outcome") or "unknown"}
                    if prior.get("outcome") in ("success", "unknown"):
                        updates[target] = {**prior, "outcome": "failure",
                                           "evidence": f"user correction in {experience_id}: {verdict['evidence']}"[:300],
                                           "confidence": verdict["confidence"], "source": "llm",
                                           "revised_by": experience_id}
    report["judged"] = len(pending)
    learner.record_detection(session_id, updates, total)
    report["unknown"] = sum(1 for v in updates.values() if v["outcome"] == "unknown")
    report["outcomes"] = {experience_id: v["outcome"] for experience_id, v in updates.items()}
    if report["llm_calls"]:
        learner.record_detection_run({"session_id": session_id, "experience_ids": list(updates),
                                      "usage": report["usage"], "mode": "session_window"})
    return report


def to_objective_outcome(outcome: str) -> bool | None:
    return _BOOL.get(outcome)
