"""Decoupled storage: regression tests for the reliability checks (profile handling, paging, ID stability, approvals, frozen compatibility).

Complements test_decoupled_storage.py. Tests that need a real profile daemon reuse the helpers of test_profile_identity_daemon.py,
writing records that carry ``metadata.tier = "retrievable"`` so the same guarantees are proven for the tier that is never listed at startup.
"""
import json
import shutil
import threading

import pytest

from memd.clients.python import hermes_bridge, profile_storage
from memd.clients.python.hermes_bridge import profile_identity
from memd.tests.test_decoupled_storage import NOTES, _enable, _provider, _records, _tiers
from memd.tests.test_native_review import runtime  # noqa: F401  (fixture)
from memd.tests.test_profile_identity_daemon import _home, _provider as _daemon_provider, _recall, _scope, daemon_for  # noqa: F401  (fixture)
from memd.tests.test_profile_storage import _record


def _retrievable(scope, memory_id, content):
    return _record(scope, memory_id, content, metadata={"tier": "retrievable"})


def _seed_retrievable(home, texts, address):
    from memd.tests.test_profile_storage import _Daemon
    daemon = _Daemon.__new__(_Daemon)
    daemon.address = address
    with daemon.client() as client:
        scope = _scope(home)
        assert client.compare_exchange(scope, [], [_retrievable(scope, f"{home.name}-r{i}", text) for i, text in enumerate(texts)])


# ---- profile relocation, cloning, backup/restore, shared daemon -------------------------------------------------------------

def test_relocated_and_restored_profile_keeps_retrievable_memories(tmp_path, monkeypatch, daemon_for):  # noqa: F811
    old = _home(tmp_path, "old")
    first = daemon_for(old)
    _seed_retrievable(old, ["The on-call bridge for platform incidents is 5550142."], first.address)
    assert "5550142" in _recall(_daemon_provider(monkeypatch, old, first.address), "incident bridge number")
    first.stop()
    backup = tmp_path / "backup"
    shutil.copytree(old, backup)                       # backup
    shutil.rmtree(old)                                 # lost
    for target in ("restored", "elsewhere/profiles/x"):    # restore in place and relocate
        home = tmp_path / target
        shutil.copytree(backup, home)
        daemon = daemon_for(home)
        assert "5550142" in _recall(_daemon_provider(monkeypatch, home, daemon.address), "incident bridge number"), target
        daemon.stop()
        shutil.rmtree(home)


def test_clone_inherits_retrievable_memories_and_writes_stay_isolated(tmp_path, monkeypatch, daemon_for):  # noqa: F811
    base = _home(tmp_path, "base")
    d0 = daemon_for(base)
    _seed_retrievable(base, ["The staging cluster is named orion and lives in ap-south-1."], d0.address)
    d0.stop()
    clone = tmp_path / "clone"
    shutil.copytree(base, clone)
    assert profile_identity(clone) == profile_identity(base)           # a clone of a profile that already has an identity keeps it
    d1, d2 = daemon_for(base), daemon_for(clone)
    assert "orion" in _recall(_daemon_provider(monkeypatch, clone, d2.address), "staging cluster")
    with d2.client() as client:
        scope = _scope(clone)
        existing = client.inventory(scope)
        assert client.compare_exchange(scope, existing, existing + [_retrievable(scope, "clone-only", "Clone-only fact: canary zebra.")])
    assert "zebra" in _recall(_daemon_provider(monkeypatch, clone, d2.address), "canary zebra")
    assert "zebra" not in _recall(_daemon_provider(monkeypatch, base, d1.address), "canary zebra")


def test_profiles_sharing_one_daemon_never_see_each_others_retrievable_memories(tmp_path, monkeypatch, daemon_for):  # noqa: F811
    a, b = _home(tmp_path, "a"), _home(tmp_path, "b")
    daemon = daemon_for(a)
    _seed_retrievable(a, ["Profile A note: the vault code is 4417."], daemon.address)
    _seed_retrievable(b, ["Profile B note: the gate code is 9902."], daemon.address)
    assert profile_identity(a) != profile_identity(b)
    pa, pb = _daemon_provider(monkeypatch, a, daemon.address), _daemon_provider(monkeypatch, b, daemon.address)
    assert "4417" in _recall(pa, "vault code", a) and "9902" not in _recall(pa, "gate code", a)
    assert "9902" in _recall(pb, "gate code", b) and "4417" not in _recall(pb, "vault code", b)


def test_concurrent_writers_on_one_shared_daemon_keep_their_retrievable_records(tmp_path, monkeypatch, daemon_for):  # noqa: F811
    homes = [_home(tmp_path, f"p{i}") for i in range(6)]
    daemon = daemon_for(homes[0])
    errors = []

    def work(i):
        try:
            _seed_retrievable(homes[i], [f"Profile {i} unique token tk{i}{i}{i}."], daemon.address)
        except Exception as error:  # pragma: no cover
            errors.append(error)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    for i, home in enumerate(homes):
        text = _recall(_daemon_provider(monkeypatch, home, daemon.address), f"unique token tk{i}{i}{i}", home)
        assert f"tk{i}{i}{i}" in text and all(f"tk{j}{j}{j}" not in text for j in range(6) if j != i)


# ---- paging, updates, stable IDs ----------------------------------------------------------------------------------------------

def test_list_pages_cover_both_tiers_without_repeats_or_gaps(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    rules = [f"Always label deployment ticket {i} with the word gatekeeper." for i in range(5)]
    notes = [f"Deployment ticket {i + 100} was filed by the gatekeeper team." for i in range(40)]
    assert all(store.add("memory", text)["success"] for text in rules + notes)
    tiers = _tiers(_records(server, store))
    assert tiers.count("standing") == 5 and tiers.count("retrievable") == 40       # both tiers are in play
    seen, cursor, pages = [], None, 0
    while True:
        args = {"action": "list", "query": "gatekeeper", "limit": 7, **({"cursor": cursor} if cursor else {})}
        page = json.loads(provider.handle_tool_call("memd_memory", args))
        seen += [item["text"] for item in page["records"]]
        pages += 1
        cursor = page.get("next_cursor")
        if not cursor:
            break
    assert pages == 7 and len(seen) == 45 and len(set(seen)) == 45 and set(seen) == set(rules + notes)
    counted = json.loads(provider.handle_tool_call("memd_memory", {"action": "list", "query": "gatekeeper", "count_only": True}))
    assert counted["total"] == 45


def test_update_of_a_retrievable_memory_keeps_its_id_and_tier(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    for note in NOTES[:30]:
        assert store.add("memory", note)["success"]
    target = next(r for r in _records(server, store) if "svc007 " in r["content"])
    updated = json.loads(provider.handle_tool_call("memd_memory", {"action": "replace", "old_text": "svc007 runs on port 7007",
                                                                   "record": {"content": "The ops notes record that service svc007 runs on port 7999 in region r2."}}))
    assert updated["success"], updated
    after = {r["id"]: r for r in _records(server, store)}
    assert len(after) == 30 and after[target["id"]]["content"].endswith("port 7999 in region r2.")
    assert _tiers([after[target["id"]]]) == ["retrievable"]
    assert sum("port 7007" in r["content"] for r in after.values()) == 0


def test_deleting_a_retrievable_memory_leaves_every_other_id_untouched(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    store.add("memory", "Always answer in British English.")           # standing
    for note in NOTES[:20]:
        store.add("memory", note)                                       # retrievable
    before = {r["id"]: r["content"] for r in _records(server, store)}
    victim = next(i for i, c in before.items() if "svc011 " in c)
    removed = json.loads(provider.handle_tool_call("memd_memory", {"action": "remove", "old_text": "svc011 runs on port 7011"}))
    assert removed["success"], removed
    after = {r["id"]: r["content"] for r in _records(server, store)}
    assert victim not in after and {k: v for k, v in before.items() if k != victim} == after
    gone = json.loads(provider.handle_tool_call("memd_memory", {"action": "list", "query": "svc011", "count_only": True}))
    assert gone["total"] == 0


# ---- startup context ----------------------------------------------------------------------------------------------------------

def test_unrelated_task_gets_no_prefetch_context_even_with_a_large_retrievable_store(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    config = json.loads((home / "memd.json").read_text(encoding="utf-8"))
    config["task_prefetch"] = True
    (home / "memd.json").write_text(json.dumps(config), encoding="utf-8")
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    for note in NOTES:
        assert store.add("memory", note)["success"]
    related = provider.prefetch("What port does service svc042 run on?", session_id="s1")
    unrelated = provider.prefetch("What is 17 times 23?", session_id="s2")
    assert "svc042" in related
    assert unrelated == "" or "svc" not in unrelated


@pytest.mark.parametrize("retrievable_count", [0, 3, 150])
def test_snapshot_is_complete_for_the_standing_set_at_any_store_size_and_keeps_the_unified_tool(runtime, retrievable_count):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=2200, user_char_limit=1375)
    store.add("user", "The user prefers short answers.")
    store.add("memory", "Never deploy on Fridays.")
    for i in range(retrievable_count):
        store.add("memory", f"The ops notes record that service svc{i:03d} runs on port {7000 + i}.")
    text, receipt = provider.build_initial_context(token_budget=1500, memd_only=True)
    assert receipt["complete"] is True and receipt["token_count"] <= 1500
    assert "memd-only" in receipt["generation_method"]
    assert receipt["retrievable_count"] == retrievable_count
    assert ("more saved facts are not listed" in text) == (retrievable_count > 0)
    assert "Never deploy on Fridays" in text and "svc0" not in text and "Complete: all 2 eligible durable facts" in text


def test_a_partial_standing_snapshot_is_never_called_complete(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home, semantic_storage_chars=100_000)
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=20_000, user_char_limit=1375)   # standing budget far above what 1,500 tokens can list
    for i in range(300):
        assert store.add("memory", f"Always follow house rule number {i}: label release {i} with the team colour, then notify channel {i}.")["success"]
    text, receipt = provider.build_initial_context(token_budget=400, memd_only=True)
    assert receipt["complete"] is False and receipt["token_count"] <= 400
    assert "Partial:" in text and "Complete:" not in text


# ---- approvals, migration, frozen compatibility -------------------------------------------------------------------------------

def test_invalid_or_conflicting_review_writes_are_never_stored_as_retrievable(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    store = _provider(home).create_native_store(memory_char_limit=2200, user_char_limit=1375)
    assert store.add("memory", "The release owner is Maya Idris.")["success"]
    writes = [{"action": "replace", "target": "memory", "kind": "semantic", "content": "The release owner is Oscar.", "old_text": "no such entry",
               "matched_entry": "no such entry", "metadata": {"write_origin": "background_review"}}]
    assert store.reconcile_apply("memory", writes, "receipt-stale") == ["stale"]      # a replace that lost its target is not turned into an add
    assert [r["content"] for r in _records(server, store)] == ["The release owner is Maya Idris."]


def test_pending_approvals_are_not_searchable_and_are_not_promoted_by_overflow_handling(runtime):  # noqa: F811
    home, server, _ = runtime
    _enable(home)
    pending = home / "pending" / "memory"
    pending.mkdir(parents=True)
    (pending / "g1.json").write_text(json.dumps({"id": "g1", "subsystem": "memory", "action": "add", "summary": "approval needed: add a note",
        "origin": "user_request", "created_at": 1.0, "payload": {"action": "add", "target": "memory", "content": "The vault passphrase hint is tulip.",
                                                                  "old_text": None, "matched_entry": None}}), encoding="utf-8")
    provider = _provider(home)
    store = provider.create_native_store(memory_char_limit=200, user_char_limit=1375)
    for i in range(12):
        store.add("memory", f"Always follow convention {i}: tag every build with team {i}.")   # forces standing overflow into retrievable
    assert (pending / "g1.json").exists()                                                       # overflow handling never touches an approval
    assert not any("tulip" in r["content"] for r in _records(server, store))
    assert json.loads(provider.handle_tool_call("memd_memory", {"action": "list", "query": "tulip", "count_only": True}))["total"] == 0


def test_disabled_decoupled_storage_is_byte_for_byte_the_frozen_behaviour(runtime):  # noqa: F811
    home, server, _ = runtime
    provider = _provider(home)                                 # no decoupled_storage key
    store = provider.create_native_store(memory_char_limit=600, user_char_limit=1375)
    assert store.tiered is False
    results = [store.add("memory", NOTES[i]) for i in range(10)]
    assert results[0]["success"] and not results[-1]["success"]                   # the standing limit still refuses
    assert "stored_as" not in json.dumps(results)
    records = _records(server, store)
    assert all("tier" not in (r.get("metadata") or {}) for r in records)           # no tier metadata is ever written
    text, receipt = provider.build_initial_context(token_budget=1500, memd_only=True)
    assert "more saved facts" not in text and receipt.get("retrievable_count", 0) == 0


# ---- standing classification --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("target,content,expected", [
    ("user", "The user prefers concise answers.", "standing"),
    ("memory", "Always answer in British English.", "standing"),
    ("memory", "Production deploys are forbidden on Fridays.", "standing"),
    ("memory", "Customer data is not allowed in test fixtures.", "standing"),
    ("memory", "The ops notes record that billing-api listens on port 7311.", "retrievable"),
    ("memory", "Access to the dashboard is allowed from the office VPN.", "retrievable"),
    ("memory", "The API token for the ledger service is abc123.", "retrievable"),
])
def test_tier_policy_keeps_durable_instructions_standing_and_incidental_notes_retrievable(target, content, expected):
    from memd.clients.python import tier_policy
    assert tier_policy.tier_for(target, content) == expected
    assert tier_policy.tier_for(target, content, {"pinned": True}) == "standing"                      # an explicit pin wins
    assert tier_policy.tier_for(target, content, {"tier": "retrievable"}) == "retrievable"
    assert tier_policy.tier_for(target, content) == tier_policy.tier_for(target, content)             # deterministic


def test_total_cap_refuses_growth_but_never_blocks_shrinking_an_over_cap_store(runtime):  # noqa: F811
    """A store can end up above its total cap (lowered limit, imported database). Enforcement must stop growth only."""
    home, server, _ = runtime
    _enable(home, semantic_storage_chars=100_000)
    store = _provider(home).create_native_store(memory_char_limit=2200, user_char_limit=1375)
    for note in NOTES[:40]:
        assert store.add("memory", note)["success"]
    used = sum(len(r["content"]) for r in _records(server, store))
    _enable(home, semantic_storage_chars=used - 200)                               # the cap is now below what is stored
    store = _provider(home).create_native_store(memory_char_limit=2200, user_char_limit=1375)
    assert not store.add("memory", "The ops notes record that service svc900 runs on port 7900.")["success"]                      # growth: refused
    longer = "The ops notes record that service svc003 now runs on port 7003 in region r3 with a much longer description than before."
    assert not store.replace("memory", "svc003 runs on port 7003", longer)["success"]                                                   # growth: refused
    same_size = NOTES[3].replace("7003", "7993")
    assert store.replace("memory", "svc003 runs on port 7003", same_size)["success"]                                                    # same size: accepted
    assert store.remove("memory", "svc004 runs on port 7004")["success"]                                                               # removal: accepted
    assert len(_records(server, store)) == 39
