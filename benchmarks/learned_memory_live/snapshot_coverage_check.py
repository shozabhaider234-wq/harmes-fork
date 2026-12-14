"""Conservative, fixture-independent check of snapshot rows against scoped memd inventory.

This measures record coverage only. It does not inspect a question or decide whether a
memory/history/source action is needed; callers must keep those retrieval paths available.
"""
from __future__ import annotations

import json

_KNOWN_FACTS = "Known facts:\n"
_ELLIPSIS = ("…", "...")


def _normalize_content(value: str) -> str:
    # ContextBuilder normalizes whitespace while turning inventory content into JSON summaries.
    return " ".join(value.split())


def _duplicates(values: list[str]) -> list[str]:
    seen, duplicates = set(), set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    return sorted(duplicates)


def check_snapshot_coverage(
    snapshot_text: str,
    inventory: list[dict],
    *,
    truncated: bool = False,
    stale: bool = False,
) -> dict:
    """Return a deterministic record-coverage receipt; only ``covered`` is positive.

    ``snapshot_text`` must be the exact model-visible JSON snapshot block, normally the
    provider's compact-context string ending in ``Known facts:\n[...]``. ``inventory``
    must be a fresh, complete scoped inventory from the same profile and both namespaces.
    The only content normalization is whitespace, matching ContextBuilder's JSON renderer.

    All superseded/expired rows stay in the comparison. No history mode or other retrieval
    action is filtered or disabled. A caller should fail open (keep retrieval available) for
    every status other than ``covered``.
    """
    reasons: set[str] = set()
    snapshot_ids: list[str] = []
    inventory_ids: list[str] = []
    snapshot_content: dict[str, str] = {}
    inventory_content: dict[str, str] = {}
    if not isinstance(snapshot_text, str):
        reasons.add("unknown_snapshot_text")
    else:
        if snapshot_text.count(_KNOWN_FACTS) == 1:
            encoded = snapshot_text.partition(_KNOWN_FACTS)[2].strip()
        elif snapshot_text.lstrip().startswith("["):
            encoded = snapshot_text.strip()
        else:
            encoded = ""
            reasons.add("unknown_snapshot_format")
        try:
            parsed = json.loads(encoded)
        except (TypeError, json.JSONDecodeError):
            parsed = None
        if not isinstance(parsed, list):
            reasons.add("unknown_snapshot_records")
        else:
            for row in parsed:
                if not isinstance(row, dict):
                    reasons.add("unknown_snapshot_record")
                    continue
                memory_id, summary = row.get("id"), row.get("summary")
                if not isinstance(memory_id, str) or not memory_id.strip() or not isinstance(summary, str) or not summary.strip():
                    reasons.add("unknown_snapshot_record")
                    continue
                summary = _normalize_content(summary)
                snapshot_ids.append(memory_id)
                snapshot_content[memory_id] = summary
                if summary.endswith(_ELLIPSIS):
                    reasons.add("clipped_summary")

    if not isinstance(inventory, list):
        reasons.add("unknown_inventory")
    else:
        for row in inventory:
            if not isinstance(row, dict):
                reasons.add("unknown_inventory_record")
                continue
            memory_id, content = row.get("id"), row.get("content")
            if not isinstance(memory_id, str) or not memory_id.strip() or not isinstance(content, str) or not content.strip():
                reasons.add("unknown_inventory_record")
                continue
            inventory_ids.append(memory_id)
            inventory_content[memory_id] = _normalize_content(content)

    duplicate_snapshot_ids = _duplicates(snapshot_ids)
    duplicate_inventory_ids = _duplicates(inventory_ids)
    duplicate_snapshot_content = _duplicates(list(snapshot_content.values()))
    duplicate_inventory_content = _duplicates(list(inventory_content.values()))
    if duplicate_snapshot_ids:
        reasons.add("duplicate_snapshot_ids")
    if duplicate_inventory_ids:
        reasons.add("duplicate_inventory_ids")
    if duplicate_snapshot_content:
        reasons.add("duplicate_snapshot_content")
    if duplicate_inventory_content:
        reasons.add("duplicate_inventory_content")
    if truncated is True:
        # The builder compares selected rows with query-hit count, which can include
        # duplicate hits for the same inventory ID. Exact ID/content equality against
        # the full inventory is stronger evidence for record coverage.
        reasons.add("builder_truncated_flag")
    elif truncated is not False:
        reasons.add("unknown_truncation_state")
    if stale is True:
        reasons.add("stale_snapshot")
    elif stale is not False:
        reasons.add("unknown_freshness_state")

    snapshot_id_set, inventory_id_set = set(snapshot_ids), set(inventory_ids)
    missing_ids = sorted(inventory_id_set - snapshot_id_set)
    extra_ids = sorted(snapshot_id_set - inventory_id_set)
    mismatch_ids = sorted(
        memory_id for memory_id in snapshot_id_set & inventory_id_set
        if snapshot_content.get(memory_id) != inventory_content.get(memory_id)
    )
    if missing_ids:
        reasons.add("omitted_inventory_records")
    if extra_ids:
        reasons.add("snapshot_ids_missing_from_inventory")
    if mismatch_ids:
        reasons.add("content_mismatch")

    covered_ids = sorted(
        memory_id for memory_id in snapshot_id_set & inventory_id_set
        if snapshot_content.get(memory_id) == inventory_content.get(memory_id)
    )
    unknown_reasons = {
        "unknown_snapshot_text", "unknown_snapshot_format", "unknown_snapshot_records",
        "unknown_snapshot_record", "unknown_inventory", "unknown_inventory_record",
        "duplicate_snapshot_ids", "duplicate_inventory_ids", "duplicate_snapshot_content",
        "duplicate_inventory_content", "clipped_summary",
        "unknown_truncation_state", "stale_snapshot", "unknown_freshness_state",
        "snapshot_ids_missing_from_inventory", "content_mismatch",
    }
    if reasons & unknown_reasons:
        status = "unknown"
    elif missing_ids:
        status = "incomplete"
    else:
        status = "covered"

    return {
        "status": status,
        "covered_ids": covered_ids,
        "missing_ids": missing_ids,
        "extra_ids": extra_ids,
        "content_mismatch_ids": mismatch_ids,
        "duplicate_snapshot_ids": duplicate_snapshot_ids,
        "duplicate_inventory_ids": duplicate_inventory_ids,
        "duplicate_snapshot_content": duplicate_snapshot_content,
        "duplicate_inventory_content": duplicate_inventory_content,
        "reasons": sorted(reasons),
        "snapshot_count": len(snapshot_ids),
        "inventory_count": len(inventory_ids),
    }


def _self_check() -> None:
    inventory = [
        {"id": "one", "content": "Atlas port: 7318", "kind": "semantic"},
        {"id": "old", "content": "Atlas port: 7316", "superseded_by": "one"},
    ]
    def snapshot(rows: list[dict]) -> str:
        return "COMPACT MEMORY SNAPSHOT\nKnown facts:\n" + json.dumps(rows, ensure_ascii=False)

    visible = [
        {"id": "one", "summary": "Atlas port: 7318", "score": 1},
        {"id": "old", "summary": "Atlas port: 7316", "score": 0.2, "superseded_by": "one"},
    ]
    assert check_snapshot_coverage(snapshot(visible), inventory)["status"] == "covered"
    assert check_snapshot_coverage(snapshot(visible[:1]), inventory)["missing_ids"] == ["old"]
    assert check_snapshot_coverage(snapshot([visible[0], visible[0]]), inventory)["status"] == "unknown"
    clipped = [{"id": "one", "summary": "Atlas port: 73…"}, visible[1]]
    assert "clipped_summary" in check_snapshot_coverage(snapshot(clipped), inventory)["reasons"]
    duplicate_content = [{"id": "one", "content": "Atlas port: 7318"},
                         {"id": "copy", "content": "Atlas port: 7318"}]
    assert check_snapshot_coverage(snapshot(visible), duplicate_content)["status"] == "unknown"
    changed = [{"id": "one", "content": "Atlas port: 7319"}, inventory[1]]
    assert "content_mismatch" in check_snapshot_coverage(snapshot(visible), changed)["reasons"]
    assert check_snapshot_coverage(snapshot(visible), inventory, stale=True)["status"] == "unknown"
    assert check_snapshot_coverage("Known facts:\n[]", [])["status"] == "covered"
    assert check_snapshot_coverage("Known facts:\n- [one] Atlas port: 7318", inventory)["status"] == "unknown"


if __name__ == "__main__":
    _self_check()
    print("snapshot coverage checks passed")
