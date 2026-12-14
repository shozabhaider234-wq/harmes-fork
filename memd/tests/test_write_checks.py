"""A memory saved through the memory tool is checked against the most similar one already stored.

The test daemon embeds bags of words, so 'similar' here means 'shares most of its words'."""
from memd.tests.test_native_review import runtime  # noqa: F401  (fixture)


def _stored(server, store):
    with server.client() as client:
        return [(r["kind"], r["content"]) for r in client.inventory(store._scope("memory"))]


def test_repeat_correction_conflict_and_event_are_told_apart(runtime):  # noqa: F811
    from plugins.memory import load_memory_provider
    from tools.memory_tool import load_on_disk_store
    home, server, _ = runtime
    load_memory_provider("hermes-memd").initialize("s", hermes_home=home)
    store = load_on_disk_store()

    assert store.add("memory", "The project uses PostgreSQL as its main datastore.")["success"]
    repeat = store.add("memory", "The project uses PostgreSQL as its primary datastore.")
    assert repeat["success"] and "already stored" in repeat["message"], repeat
    assert len(_stored(server, store)) == 1

    moved = store.add("memory", "The project now uses MongoDB as its main datastore.")
    assert moved["success"] and moved.get("replaced_entry"), moved
    assert [c for _, c in _stored(server, store)] == ["The project now uses MongoDB as its main datastore."]

    assert store.add("memory", "The CI pipeline runs on GitHub Actions.")["success"]  # unrelated: kept next to it
    assert len(_stored(server, store)) == 2

    incident = store.add("memory", "The deploy failed yesterday because of wrong credentials.")
    assert incident["success"]
    kinds = dict((c, k) for k, c in _stored(server, store))
    assert kinds["The deploy failed yesterday because of wrong credentials."] == "episodic"
    assert kinds["The CI pipeline runs on GitHub Actions."] == "semantic"
    assert "deploy failed" not in (store.format_for_system_prompt("memory") or "")


def test_checks_can_be_turned_off(runtime):  # noqa: F811
    from plugins.memory import load_memory_provider
    from tools.memory_tool import load_on_disk_store
    home, server, _ = runtime
    config = (home / "memd.json").read_text(encoding="utf-8")
    (home / "memd.json").write_text(config.rstrip().rstrip("}") + ', "write_checks": false}', encoding="utf-8")
    load_memory_provider("hermes-memd").initialize("s", hermes_home=home)
    store = load_on_disk_store()
    assert store.add("memory", "The project uses PostgreSQL as its main datastore.")["success"]
    assert store.add("memory", "The project uses PostgreSQL as its primary datastore.")["success"]
    assert len(_stored(server, store)) == 2


def test_a_correction_added_by_a_review_replaces_the_old_value_even_inside_a_batch(runtime):  # noqa: F811
    """An unattended review may only add, so its adds (batched or not) must apply corrections themselves."""
    from plugins.memory import load_memory_provider
    from tools.memory_tool import load_on_disk_store, memory_tool
    home, server, _ = runtime
    load_memory_provider("hermes-memd").initialize("s", hermes_home=home)
    store = load_on_disk_store()
    assert store.add("memory", "The kitchen renovation budget is 18000 dollars.")["success"]
    with store.write_context({"write_origin": "background_review", "review_operation_id": "receipt"}):
        reply = memory_tool(target="memory", store=store, operations=[
            {"action": "add", "content": "Fact: The kitchen renovation budget is now 21000 dollars, changed from 18000."},
            {"action": "add", "content": "Event: The plumber did not show up on Monday."}])
    assert '"success": true' in reply, reply
    stored = _stored(server, store)
    assert sorted(c for _, c in stored) == [
        "The kitchen renovation budget is now 21000 dollars, changed from 18000.",
        "The plumber did not show up on Monday."]
    assert dict((c, k) for k, c in stored)["The plumber did not show up on Monday."] == "episodic"


def test_the_class_a_review_states_decides_the_kind(runtime):  # noqa: F811
    """The stated class wins over the wording: a decision with no failure words is an event, and a standing rule
    that mentions yesterday's failure stays a fact. The marker itself is not stored."""
    from plugins.memory import load_memory_provider
    from tools.memory_tool import load_on_disk_store, memory_tool
    home, server, _ = runtime
    load_memory_provider("hermes-memd").initialize("s", hermes_home=home)
    store = load_on_disk_store()
    with store.write_context({"write_origin": "background_review"}):
        memory_tool(action="add", target="memory", store=store, content="Event: On 2 December we chose PostgreSQL.")
        memory_tool(action="add", target="user", store=store, content="Fact: Ping Ana when a deploy failed yesterday.")
    assert _stored(server, store) == [("episodic", "On 2 December we chose PostgreSQL.")]
    with server.client() as client:
        user = [(r["kind"], r["content"]) for r in client.inventory(store._scope("user"))]
    assert user == [("semantic", "Ping Ana when a deploy failed yesterday.")]
