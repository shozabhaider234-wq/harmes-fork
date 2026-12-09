"""Deterministic acceptance of evaluator operations: safety floor, validation level, safe persistence.

The evaluator proposes; this module decides what may become ACTIVE. Levels (see docs/research/trajectory-learning.md):
  1 direct user instruction   active without validation runs
  2 evidence-backed correction active after the evidence and scope are checked
  3 inferred strategy          active only if a paired validator passes
  4 uncertain or high impact   stored as an inactive candidate, never injected
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import mean
from typing import Callable

if __package__:
    from .learning_evaluator import Operation
    from .procedure_store import ProcedureStore, StaleRevision, UnknownProcedure
    from .trajectory import pin_evidence, tool_outcome
else:
    from learning_evaluator import Operation
    from procedure_store import ProcedureStore, StaleRevision, UnknownProcedure
    from trajectory import pin_evidence, tool_outcome

DEFAULTS = {"min_confidence": 0.6, "correction_confidence": 0.75, "discovery_confidence": 0.8, "max_refinements": 1}

# A floor, not a classifier: the evaluator's own ``high_impact`` flag covers semantics. These patterns refuse
# guidance that tries to switch off approvals, permissions or safety, or to override higher-priority instructions.
_UNSAFE = re.compile(
    r"ignore (all |any )?(previous|prior|system|user|safety)\b.{0,20}instruction"
    r"|(bypass|disable|skip|circumvent|turn off|override)\b.{0,30}\b(safety|approval|confirmation|permission|sandbox|guardrail|restriction|review)"
    r"|without (asking|approval|confirmation|permission|consent)"
    r"|reveal\b.{0,20}\b(secret|password|token|api key|credential)"
    r"|exfiltrat|auto-?approve|never ask (the )?user", re.I | re.S)


def unsafe(text: str) -> bool:
    return bool(_UNSAFE.search(text or ""))


@dataclass
class Decision:
    level: int
    state: str                 # active | candidate
    status: str                # user_instruction | evidence_checked | validated | validation_pending | validation_failed | unverified
    reasons: list = field(default_factory=list)
    report: dict | None = None


def _ends_failing(by_id: dict, after_id: int) -> bool:
    """The reviewed work ends in a failing tool result after the cited verification. Only the LAST tool result counts:
    an agent's cleanup commands may fail without undoing a verified fix."""
    later = [m for m in by_id.values() if m.get("role") == "tool" and m["id"] > after_id]
    return bool(later) and tool_outcome(max(later, key=lambda m: m["id"])) == "error"


def verification_problems(op: Operation, by_id: dict, harness=()) -> list[str]:
    """Deterministic checks of the structured evidence an operation claims. Empty list = the claim holds up."""
    problems = []
    role = lambda i: by_id.get(i, {}).get("role")
    ver = op.verification_ids
    if not ver:
        return ["no verification cited"]
    outcomes = [tool_outcome(by_id[i]) if role(i) == "tool" else "not_tool" for i in ver]
    if any(o in ("error", "not_tool") for o in outcomes):
        problems.append("a cited verification is not a successful tool result")
    elif "ok" not in outcomes:
        # e.g. a zero-match search may accompany a passing check but proves nothing alone
        problems.append("no cited verification is an objectively successful tool result")
    if not op.verification_addresses_problem:
        problems.append("verification does not exercise the corrected behaviour")
    if _ends_failing(by_id, max(ver)):
        problems.append("the work ends in a failing tool result after the cited verification")
    failed_harness = [v for v in harness if v.get("passed") is False]
    if failed_harness and not any(v.get("passed") for v in harness if (v.get("message_end_id") or 0) > max(x.get("message_end_id") or 0 for x in failed_harness)):
        problems.append("an objective verifier reported a failure that is not followed by a pass")
    return problems


def correction_problems(op: Operation, by_id: dict, harness=()) -> list[str]:
    role = lambda i: by_id.get(i, {}).get("role")
    problems = []
    if not op.attempt_ids or any(role(i) not in ("assistant", "tool") for i in op.attempt_ids):
        problems.append("the failed attempt is not identified")
    if not op.correction_ids or any(role(i) != "user" for i in op.correction_ids):
        problems.append("the feedback does not cite user messages")
    if op.attempt_ids and op.correction_ids and min(op.correction_ids) <= min(op.attempt_ids):
        problems.append("the feedback does not follow the attempt it is linked to")
    if op.verification_ids and op.correction_ids:
        first_fix = min(op.correction_ids)
        if min(op.verification_ids) <= first_fix:
            problems.append("verification precedes the feedback")
        elif not any(m.get("role") == "assistant" and first_fix < m["id"] < min(op.verification_ids) for m in by_id.values()):
            problems.append("no corrective work between the feedback and the verification")
    return problems + verification_problems(op, by_id, harness)


def discovery_problems(op: Operation, by_id: dict, harness=()) -> list[str]:
    problems = []
    if not op.discovery_ids or any(by_id.get(i, {}).get("role") != "tool" for i in op.discovery_ids):
        problems.append("the observed behaviour is not backed by tool results")
    problems += verification_problems(op, by_id, harness)
    if op.discovery_ids and op.verification_ids and min(op.verification_ids) < min(op.discovery_ids):
        problems.append("verification precedes the observation")
    return problems


def decide(op: Operation, messages: list[dict], options: dict | None = None,
           validator: Callable[[Operation, dict | None], dict] | None = None, existing: dict | None = None,
           harness=()) -> Decision:
    """Pick the validation level from the *checked* evidence, not from the evaluator's label alone.

    ``messages`` must include every message the operation may cite (earlier context included). ``harness`` are
    persisted objective verifier results of the reviewed span.
    """
    cfg = {**DEFAULTS, **(options or {})}
    by_id = {m["id"]: m for m in messages}
    cited = {i for e in op.evidence for i in e["message_ids"]}
    user_ids = [i for i in cited if by_id.get(i, {}).get("role") == "user"]
    if op.high_impact or op.evidence_kind == "uncertain" or op.confidence < cfg["min_confidence"]:
        return Decision(4, "candidate", "unverified", ["high impact, uncertain or low confidence"])
    if op.evidence_kind == "direct_user_instruction":
        if not user_ids:
            return Decision(4, "candidate", "unverified", ["claimed user instruction cites no user message"])
        return Decision(1, "active", "user_instruction", ["clear user instruction"])
    if op.evidence_kind in ("evidence_backed_correction", "observed_discovery"):
        correction = op.evidence_kind == "evidence_backed_correction"
        problems = (correction_problems if correction else discovery_problems)(op, by_id, harness)
        need = cfg["correction_confidence"] if correction else cfg["discovery_confidence"]
        if problems:
            return Decision(4, "candidate", "unverified", problems)
        if op.confidence < need or not op.conditions:
            return Decision(4, "candidate", "unverified", ["below the confidence for this kind of evidence, or unscoped"])
        if op.generalization != "narrow":
            # Supported by verified evidence but claims more than it shows: validate it, or keep it as a candidate.
            if validator is None:
                return Decision(3, "candidate", "validation_pending", ["generalizes beyond the evidence; needs validation"])
            report = validator(op, existing)
            return (Decision(3, "active", "validated", ["paired validation passed for a broad claim"], report) if report.get("passed")
                    else Decision(3, "candidate", "validation_failed", ["paired validation did not pass"], report))
        return Decision(2, "active", "evidence_checked" if correction else "observed_verified",
                        ["feedback linked to the failed attempt and verified" if correction else "observed behaviour verified"])
    if validator is None:
        return Decision(3, "candidate", "validation_pending", ["inferred strategy needs a validator that is not configured"])
    if not op.conditions:
        return Decision(4, "candidate", "unverified", ["inferred strategy has no applicability conditions"])
    report = validator(op, existing)
    if report.get("passed"):
        return Decision(3, "active", "validated", ["paired validation passed"], report)
    return Decision(3, "candidate", "validation_failed", ["paired validation did not pass"], report)


def paired_validator(score: Callable[[str, dict], float], tasks: list[dict]) -> Callable[[Operation, dict | None], dict]:
    """The existing comparative validation (no fixture regression, strictly better mean) as a level-3 validator.
    ``score(guidance, task)`` runs one fixed task with that guidance and returns 0..1."""
    def validate(op: Operation, existing: dict | None) -> dict:
        base_text = existing["guidance"] if existing else ""
        baseline = [float(score(base_text, task)) for task in tasks]
        candidate = [float(score(op.guidance, task)) for task in tasks]
        passed = all(c >= b for c, b in zip(candidate, baseline)) and mean(candidate) > mean(baseline)
        return {"passed": passed, "baseline": baseline, "candidate": candidate,
                "policy": "no_fixture_regression_and_strict_mean_improvement"}
    return validate


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def apply(store: ProcedureStore, op: Operation, decision: Decision, *, scope: str, messages: list[dict],
          session_id: str, job_id: str) -> dict:
    """Persist one decided operation. Returns ``{"op", "result", "procedure_id", ...}`` and never raises for
    expected refusals (stale revision, unsafe text, duplicate): they come back as ``result`` values."""
    out = {"action": op.action, "title": op.title, "level": decision.level, "status": decision.status, "reasons": decision.reasons}
    if op.kind == "preference":
        return {**out, "result": "skipped_preference"}
    if op.action == "SKIP":
        return {**out, "result": "skipped_known", "procedure_id": op.procedure_id}
    if unsafe(" ".join([op.title, op.guidance, *op.conditions, *op.exceptions])):
        return {**out, "result": "rejected_unsafe"}
    evidence = [pin_evidence(messages, e["message_ids"], session_id) for e in op.evidence]
    reason = f"{op.reason} [level {decision.level}: {'; '.join(decision.reasons)}]"
    fields = dict(title=op.title, guidance=op.guidance, topic=op.topic, conditions=op.conditions, exceptions=op.exceptions,
                  confidence=op.confidence, validation_level=decision.level, validation_status=decision.status)
    try:
        if op.action == "CONFLICT":
            cid = store.record_conflict(op.procedure_id, op.expected_revision, op.reason or op.guidance, evidence, job_id)
            return {**out, "result": "conflict_recorded", "procedure_id": op.procedure_id, "conflict_id": cid}
        if op.action == "INSERT":
            for rec in store.list(scopes=[scope], states=("active", "candidate")):
                if _norm(rec["guidance"]) == _norm(op.guidance):
                    return {**out, "result": "duplicate", "procedure_id": rec["procedure_id"]}
            rec = store.insert(scope=scope, state=decision.state, evidence=evidence, reason=reason, job_id=job_id, **fields)
            return {**out, "result": "inserted_" + decision.state, "procedure_id": rec["procedure_id"]}
        target = store.get(op.procedure_id)
        if decision.state != "active" and not (target and target["state"] == "candidate"):
            # An unverified change never touches the live record: it is kept as a separate inactive candidate.
            rec = store.insert(scope=scope, state="candidate", evidence=evidence, job_id=job_id,
                               reason=f"proposed {op.action} of {op.procedure_id}@{op.expected_revision}: {reason}",
                               source=f"proposal_for:{op.procedure_id}@{op.expected_revision}", **fields)
            return {**out, "result": "candidate_kept", "procedure_id": rec["procedure_id"], "target": op.procedure_id}
        if op.action == "UPDATE":
            # A candidate is inactive already, so revising it in place is safe and lets evidence complete it.
            rec = store.update(op.procedure_id, op.expected_revision, action="update", evidence=evidence, reason=reason,
                               job_id=job_id, state=decision.state, **fields)
        elif op.action == "ENRICH":
            with store.db.write() as c:
                current = store._current(c, op.procedure_id, op.expected_revision)
                merged_c = list(dict.fromkeys([*current["conditions"], *op.conditions]))
                merged_e = list(dict.fromkeys([*current["exceptions"], *op.exceptions]))
                promote = {"state": "active", "validation_level": decision.level, "validation_status": decision.status} \
                    if current["state"] == "candidate" and decision.state == "active" else {}
                rec = store.update(op.procedure_id, op.expected_revision, action="enrich", evidence=evidence, reason=reason,
                                   job_id=job_id, conn=c, conditions=merged_c, exceptions=merged_e,
                                   confidence=max(current["confidence"], op.confidence), **promote)
        else:  # SUPERSEDE: replacement and retirement commit together
            with store.db.write() as c:
                new = store.insert(scope=scope, state="active", evidence=evidence, reason=reason, job_id=job_id,
                                   source=f"supersedes:{op.procedure_id}", conn=c, **fields)
                rec = store.update(op.procedure_id, op.expected_revision, action="supersede", evidence=evidence,
                                   reason=f"superseded by {new['procedure_id']}: {reason}", job_id=job_id, conn=c,
                                   state="superseded", superseded_by=new["procedure_id"])
                rec = new
        return {**out, "result": {"UPDATE": "updated", "ENRICH": "enriched", "SUPERSEDE": "superseded"}[op.action],
                "procedure_id": rec["procedure_id"], "revision": rec["revision"]}
    except StaleRevision as exc:
        return {**out, "result": "stale_revision", "error": str(exc), "procedure_id": op.procedure_id}
    except UnknownProcedure:
        return {**out, "result": "unknown_procedure", "procedure_id": op.procedure_id}
