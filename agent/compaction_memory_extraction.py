"""Extraction of explicitly marked durable facts at a compression commit."""
from __future__ import annotations

import json
import logging
import re
import time

logger = logging.getLogger(__name__)

_CANDIDATE = re.compile(r"^\s*(decision|preference|constraint|goal|correction|project progress|lesson)\s*:\s*(.*?)\s*$", re.I)
_SENSITIVE = re.compile(r"(?i)\b(password|passphrase|api[_ -]?key|secret|bearer|access[_ -]?token|refresh[_ -]?token|private key)\b")
_UNCERTAIN = re.compile(r"(?i)\b(maybe|possibly|perhaps|guess|not sure|might be|could be)\b")
_WORDS = {"a", "an", "and", "for", "in", "is", "of", "on", "or", "the", "to", "use", "with"}


def _user_text(message: dict) -> str:
    """The text the user typed in this row; empty for generated rows and skill bodies."""
    from agent.context_compressor import user_originated_turn_view
    from agent.message_metadata import recorded_user_text, user_authored_text
    view = user_originated_turn_view(message)
    if view is None:
        return ""
    # The view drops display_metadata, so the record is read from the stored row.
    recorded = recorded_user_text(message)
    return user_authored_text(view) if recorded is None else recorded


def _candidates(texts: list[str]) -> tuple[list[tuple[str, str]], int]:
    """Only accept explicitly categorized statements, newest first, so a filling memory keeps the latest."""
    found, seen, rejected = [], set(), 0
    for text in reversed(texts):
        for line in reversed(text.splitlines()):
            match = _CANDIDATE.match(line)
            if not match:
                continue
            category, body = match.group(1).casefold(), " ".join(match.group(2).split())
            normalized = body.casefold()
            if len(body) < 8 or len(body) > 1200 or _SENSITIVE.search(body) or _UNCERTAIN.search(body):
                rejected += 1
                continue
            if normalized in seen:
                continue
            from tools.threat_patterns import scan_for_threats
            if scan_for_threats(body, scope="strict"):
                rejected += 1
                continue
            seen.add(normalized)
            found.append((category, body))
    return found, rejected


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def extract_before_child_context(agent, messages: list[dict], parent_session_id: str) -> dict:
    """Persist the explicit durable candidates of one compaction, in place or ahead of a child.

    The deterministic extractor intentionally favors precision over recall. It never raises:
    failures are recorded, and an incomplete record is run again if the same compaction is retried.
    """
    db = getattr(agent, "_session_db", None)
    if db is None:
        return {"status": "incomplete", "reason": "session database unavailable", "stored": 0}

    try:
        # The watermark names this compaction: a commit adds newer rows, a failed one leaves it unchanged.
        compaction_id = f"compression:{parent_session_id}:{db.get_active_message_watermark(parent_session_id)}"
        claimed = db.begin_compaction_memory_extraction(compaction_id, parent_session_id)
    except Exception as exc:
        logger.warning("Compaction extraction claim failed session_id=%s error=%s", parent_session_id, exc)
        return {"status": "incomplete", "reason": "extraction status persistence failed", "stored": 0}
    if not claimed:
        try:
            receipt = db.get_compaction_memory_extraction(compaction_id) or {}
        except Exception as exc:
            logger.warning("Compaction extraction receipt lookup failed compaction_id=%s error=%s", compaction_id, exc)
            return {"status": "incomplete", "reason": "extraction receipt unavailable", "stored": 0, "reused": True,
                    "compaction_id": compaction_id}
        return {"status": receipt.get("status", "running"), **(receipt.get("result") or {}), "reused": True,
                "compaction_id": compaction_id}

    stored, skipped, duplicate, conflict, rejected, staged = [], [], 0, 0, 0, 0
    started = time.monotonic()
    try:
        manager = getattr(agent, "_memory_manager", None)
        provider = manager.get_provider("hermes-memd") if manager else None
        if provider is None or not callable(getattr(provider, "ingest_memory", None)):
            result = {"status": "incomplete", "reason": "Rust memory provider unavailable", "stored": 0,
                      "compaction_id": compaction_id,
                      "model_calls": 0, "output_tokens": 0, "elapsed_ms": round((time.monotonic() - started) * 1000, 2)}
            db.finish_compaction_memory_extraction(compaction_id, "incomplete", result)
            logger.warning("Compaction memory extraction incomplete compaction_id=%s reason=%s", compaction_id, result["reason"])
            return result
        texts = [_user_text(message) for message in messages]
        candidates, rejected = _candidates(texts)
        input_characters = sum(map(len, texts))
        inventory = provider.memory_inventory()
        known = {_normalize(str(row.get("content", ""))) for row in inventory} - {""}
        for category, body in candidates:
            memory_text = f"{category.title()}: {body}"
            normalized = _normalize(memory_text)
            # The bare body also matches records stored without a category prefix.
            if normalized in known or _normalize(body) in known:
                duplicate += 1
                continue
            kind = "preference" if category == "preference" else "decision" if category in {"decision", "correction"} else category.replace(" ", "_")
            candidate_words = {word for word in re.findall(r"[a-z0-9]+", body.casefold()) if word not in _WORDS}
            conflicts = []
            for row in inventory:
                if category != "correction" and str(row.get("category", "")).casefold() != kind:
                    continue
                prior_words = {word for word in re.findall(r"[a-z0-9]+", str(row.get("content", "")).casefold()) if word not in _WORDS}
                overlap = len(candidate_words & prior_words) / max(1, len(candidate_words | prior_words))
                if overlap >= 0.5 and row.get("id"):
                    conflicts.append(str(row["id"]))
            record = {
                "content": memory_text, "category": kind,
                "kind": "semantic", "importance": 0.9, "confidence": 0.95,
                "tags": ["compaction_extracted"],
                "metadata": {"compaction_id": compaction_id, "source_session_id": parent_session_id,
                             "source_role": "user", "provenance": "explicit_user_statement",
                             # memcore stores metadata as a string map. Keep the complete conflict
                             # provenance while honoring that wire/storage contract.
                             "conflicts_with": json.dumps(conflicts, separators=(",", ":"))},
            }
            try:
                memory_id = provider.ingest_memory(record, session_id=parent_session_id, target="user" if kind == "preference" else "memory")
                if isinstance(memory_id, dict) and not memory_id.get("success"):
                    raise RuntimeError(memory_id.get("error", "memory write refused"))
            except Exception as exc:
                # One refused write (full or disabled store, conflict, outage) must not drop the rest.
                logger.warning("Compaction extraction skipped a candidate compaction_id=%s error=%s", compaction_id, exc)
                skipped.append({"category": category, "error": str(exc)[:300]})
                continue
            if isinstance(memory_id, dict) and memory_id.get("staged"):
                staged += 1  # write approval: the user decides
                continue
            stored.append(str(memory_id))
            known.add(normalized)
            if conflicts:
                conflict += 1
        status = "incomplete" if skipped else "complete"
        result = {"status": status, "compaction_id": compaction_id, "stored": len(stored), "memory_ids": stored,
                  "staged": staged,
                  "skipped": skipped, "skipped_count": len(skipped),
                  "duplicates": duplicate, "conflicts_retained": conflict, "rejected": rejected,
                  "candidate_count": len(candidates), "input_characters": input_characters,
                  "model_calls": 0, "output_tokens": 0, "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
                  "method": "explicit_user_statement_rules_v1"}
        try:
            db.finish_compaction_memory_extraction(compaction_id, status, result)
        except Exception as exc:
            logger.warning("Compaction extraction receipt failed compaction_id=%s error=%s", compaction_id, exc)
            return {**result, "status": "incomplete", "reason": "extraction status persistence failed"}
        logger.info("Compaction memory extraction finished compaction_id=%s result=%s", compaction_id, json.dumps(result))
        return result
    except Exception as exc:
        result = {"status": "incomplete", "compaction_id": compaction_id, "stored": len(stored), "memory_ids": stored,
                  "error": str(exc)[:300], "model_calls": 0, "output_tokens": 0,
                  "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
                  "method": "explicit_user_statement_rules_v1"}
        try:
            db.finish_compaction_memory_extraction(compaction_id, "incomplete", result)
        except Exception as receipt_error:
            logger.warning("Compaction extraction failure receipt failed compaction_id=%s error=%s", compaction_id, receipt_error)
        logger.warning("Compaction memory extraction incomplete compaction_id=%s error=%s", compaction_id, exc)
        return result
