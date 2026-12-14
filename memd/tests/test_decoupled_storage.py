"""Decoupled storage: what is stored is independent of what the startup snapshot lists.

Standing facts (small, budgeted) are listed at startup; retrievable facts are stored and searchable, never listed.
"""
import json

import pytest

from memd.tests.test_native_review import runtime  # noqa: F401  (fixture)

NOTES = [f"The ops notes record that service svc{i:03d} runs on port {7000 + i} in region r{i % 5}." for i in range(120)]


def _enable(home, **extra):
    config = json.loads((home / "memd.json").read_text(encoding="utf-8"))
    config.update({"decoupled_storage": True, "semantic_storage_chars": 20_000, "user_storage_chars": 10_000, **extra})
    (home / "memd.json").write_text(json.dumps(config), encoding="utf-8")


def _provider(home):
    from plugins.memory import load_memory_provider
    provider = load_memory_provider("hermes-memd")
    provider.initialize("s1", hermes_home=home)
    return provider


def _records(server, store, target="memory"):
    with server.client() as client:
        return client.inventory(store._scope(target))


def _tiers(records):
    return [(r.get("metadata") or {}).get("tier", "standing") for r in records]


def test_overflow_is_stored_searchable_and_not_listed(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    results = [store.add("memory", note) for note in NOTES]
    assert all(r["success"] for r in results), [r for r in results if not r["success"]]
    records = _records(server, store)
    assert len(records) == len(NOTES)
    assert sum(len(r["content"]) for r in records) > 2200 * 3
    # none of the notes sounds like a standing rule, so none counts against the 2,200 characters
    assert set(_tiers(records)) == {"retrievable"}
    standing = store.add("memory", "From now on, answer in British English.")
    assert standing["success"] and "stored_as" not in standing
    assert _tiers(_records(server, store)).count("standing") == 1
    with server.client() as client:
        hits = client.retrieve("svc017 port", k=5, scope=store._scope("memory"), mode="hybrid")
    assert any("svc017" in (hit.get("entry") or {}).get("content", "") for hit in hits)


def test_standing_budget_overflow_becomes_retrievable_instead_of_refused(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    store = _provider(home).create_native_store(memory_char_limit=300, user_char_limit=1375)
    rules = [f"Always use rule number {i} when writing release notes for team {i}." for i in range(12)]
    results = [store.add("memory", rule) for rule in rules]
    assert all(r["success"] for r in results)
    tiers = _tiers(_records(server, store))
    assert 0 < tiers.count("standing") < len(rules) and tiers.count("retrievable") > 0
    assert [r.get("stored_as") for r in results].count("retrievable") == tiers.count("retrievable")
    standing_chars = sum(len(r["content"]) for r in _records(server, store) if (r.get("metadata") or {}).get("tier") != "retrievable")
    assert standing_chars <= 300


def test_snapshot_lists_standing_only_stays_within_budget_and_keeps_single_tool(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    store.add("user", "The user prefers concise answers.")
    store.add("memory", "Never deploy on Fridays.")
    for note in NOTES:
        store.add("memory", note)
    text, receipt = provider.build_initial_context(token_budget=1500, memd_only=True)
    assert "svc005" not in text and "Never deploy on Fridays" in text and "concise answers" in text
    assert receipt["token_count"] <= 1500 and receipt["complete"] is True
    assert receipt["retrievable_count"] == len(NOTES)
    assert "memd-only" in receipt["generation_method"]            # the unified tool surface is kept
    assert f"{len(NOTES)} more saved facts are not listed" in text  # a complete standing list is not the whole store
    again, _ = provider.build_initial_context(token_budget=1500, memd_only=True)
    assert again == text                                           # deterministic: prompt-cache stable
    # more storage does not grow the startup context beyond the extra "N more" digits
    for i in range(120, 220):
        store.add("memory", f"The ops notes record that service svc{i:03d} runs on port {7000 + i}.")
    bigger, receipt2 = provider.build_initial_context(token_budget=1500, memd_only=True)
    assert abs(receipt2["token_count"] - receipt["token_count"]) <= 3


def test_correct_and_dedupe_across_tiers(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    store = _provider(home).create_native_store(memory_char_limit=2200, user_char_limit=1375)
    old = "The ops notes record that billing-api runs on port 7311 in region eu1."
    assert store.add("memory", old)["success"]
    assert _tiers(_records(server, store)) == ["retrievable"]
    before = _records(server, store)[0]["id"]
    again = store.add("memory", old)
    assert again["success"] and len(_records(server, store)) == 1
    new = "The ops notes record that billing-api runs on port 7411 in region eu1."
    assert store.replace("memory", "port 7311", new)["success"]
    records = _records(server, store)
    assert [r["content"] for r in records] == [new] and records[0]["id"] == before  # same record, same ID
    assert store.remove("memory", "port 7411")["success"] and _records(server, store) == []


def test_tier_change_is_a_metadata_operation_and_keeps_the_record(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    store = _provider(home).create_native_store(memory_char_limit=2200, user_char_limit=1375)
    text = "The staging cluster is called orion."
    store.add("memory", text)
    before = _records(server, store)[0]
    assert _tiers([before]) == ["retrievable"]
    from memd.clients.python import tier_policy
    token = store._tier_override.set(tier_policy.STANDING)
    try:
        assert store.replace("memory", "orion", text)["success"]
    finally:
        store._tier_override.reset(token)
    after = _records(server, store)[0]
    assert after["id"] == before["id"] and after["created_at"] == before["created_at"]
    assert _tiers([after]) == ["standing"] and after["content"] == text


def test_total_storage_limit_still_applies(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home, semantic_storage_chars=400)
    store = _provider(home).create_native_store(memory_char_limit=2200, user_char_limit=1375)
    results = [store.add("memory", NOTES[i]) for i in range(10)]
    assert results[0]["success"] and not results[-1]["success"]
    assert sum(len(r["content"]) for r in _records(server, store)) <= 400 + 3 * 10


def test_default_configuration_keeps_the_frozen_behaviour(runtime):  # noqa: F811
    home, server, _ = runtime
    store = _provider(home).create_native_store(memory_char_limit=600, user_char_limit=1375)
    results = [store.add("memory", NOTES[i]) for i in range(10)]
    assert results[0]["success"] and not results[-1]["success"]
    assert set(_tiers(_records(server, store))) == {"standing"}


def test_reconcile_overflow_is_stored_retrievable_not_parked(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    store = _provider(home).create_native_store(memory_char_limit=200, user_char_limit=1375)
    writes = [{"action": "add", "target": "memory", "kind": "semantic", "content": f"Always follow convention {i}: tag every build with team {i}.",
               "metadata": {"write_origin": "background_review"}} for i in range(8)]
    statuses = store.reconcile_apply("memory", writes, "receipt-1")
    assert statuses == ["committed"] * 8, statuses
    tiers = _tiers(_records(server, store))
    assert tiers.count("retrievable") > 0 and tiers.count("standing") > 0
    assert all((r.get("metadata") or {}).get("write_origin") == "background_review" for r in _records(server, store))


def test_isolation_between_user_and_memory_targets_and_profiles(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    store = _provider(home).create_native_store(memory_char_limit=2200, user_char_limit=1375)
    store.add("memory", "Project falcon uses port 9001.")
    store.add("user", "The user prefers tabs.")
    assert [r["content"] for r in _records(server, store, "memory")] == ["Project falcon uses port 9001."]
    assert [r["content"] for r in _records(server, store, "user")] == ["The user prefers tabs."]
    with server.client() as client:
        other = {**store._scope("memory"), "namespace": "hermes:someone-else"}
        assert client.inventory(other) == []


def test_migration_moves_only_capacity_overflow_and_rolls_back(runtime, monkeypatch):  # noqa: F811
    import importlib.util, sys
    home, server, _ = runtime
    _enable(home)
    pending = home / "pending" / "memory"
    pending.mkdir(parents=True)

    def proposal(name, summary, action="add", origin="background_review", content="x"):
        (pending / f"{name}.json").write_text(json.dumps({"id": name, "subsystem": "memory", "action": action, "summary": summary, "origin": origin,
            "created_at": 1.0, "payload": {"action": action, "target": "memory", "content": content, "old_text": None, "matched_entry": None}}), encoding="utf-8")

    proposal("a1", "memory full: media-store runs on port 7399", content="media-store runs on port 7399 in ca-central-1.")
    proposal("a2", "memory full: ledger-api owner is Maya", content="ledger-api owner is Maya Idris.")
    proposal("g1", "approval needed: add a note", origin="user_request", content="The user wants this stored only after approval.")
    proposal("r1", "memory full: replace", action="replace", content="replacement text")
    spec = importlib.util.spec_from_file_location("migrate_overflow", home.parents[1].parent / "memd" / "scripts" / "migrate_overflow.py") \
        if False else importlib.util.spec_from_file_location("migrate_overflow", __import__("pathlib").Path(__file__).resolve().parents[1] / "scripts" / "migrate_overflow.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(sys, "argv", ["migrate_overflow.py"])
    module.main()                                                      # dry run changes nothing
    assert len(list(pending.glob("*.json"))) == 4
    monkeypatch.setattr(sys, "argv", ["migrate_overflow.py", "--apply"])
    module.main()
    left = sorted(p.stem for p in pending.glob("*.json"))
    assert left == ["g1", "r1"]                                       # approvals and non-add proposals were not touched
    store = _provider(home).create_native_store(memory_char_limit=2200, user_char_limit=1375)
    records = _records(server, store)
    assert sorted(r["content"] for r in records) == ["ledger-api owner is Maya Idris.", "media-store runs on port 7399 in ca-central-1."]
    assert _tiers(records) == ["retrievable", "retrievable"]
    ledger = next(home.glob("migrate-ledger-*.json"))
    monkeypatch.setattr(sys, "argv", ["migrate_overflow.py", "--rollback", str(ledger)])
    module.main()
    assert _records(server, store) == [] and sorted(p.stem for p in pending.glob("*.json")) == ["a1", "a2", "g1", "r1"]
