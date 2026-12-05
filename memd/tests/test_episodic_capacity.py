"""Past events have their own capacity: they neither fill nor appear in standing memory."""
from types import SimpleNamespace

from memd.tests.test_native_review import runtime  # noqa: F401  (fixture)


def test_events_have_their_own_capacity_and_stay_out_of_standing_memory(runtime):  # noqa: F811
    home, server, _ = runtime
    from hermes_cli.main_agent_cmds import _cmd_memory_reset
    from plugins.memory import load_memory_provider
    from tools.memory_tool import load_on_disk_store
    provider = load_memory_provider("hermes-memd")
    provider.initialize("s", hermes_home=home)
    events = [f"event {i}: the export job failed " + "x" * 190 for i in range(14)]  # beyond 2,200 characters
    for event in events:
        provider.ingest_memory({"content": event, "kind": "episodic"})
    store = load_on_disk_store()
    assert store.memory_entries == [] and not store.format_for_system_prompt("memory")
    assert store.add("memory", "Standing fact: builds use cargo")["success"]
    full = "y" * 2180
    refused = store.add("memory", full)
    assert not refused["success"] and "export job" not in str(refused), refused
    # Events can still be corrected and removed, and removing the last fact leaves them alone.
    assert store.replace("memory", "event 0:", "event zero: it was the disk")["success"]
    assert store.remove("memory", "event 1:")["success"]
    assert store.remove("memory", "builds use cargo")["success"]
    with server.client() as client:
        stored = client.inventory(store._scope("memory"))
    assert len(stored) == 13 and all(record["kind"] == "episodic" for record in stored)

    config = (home / "memd.json").read_text(encoding="utf-8")
    (home / "memd.json").write_text(config.rstrip().rstrip("}") + ', "episodic_char_limit": 3000}', encoding="utf-8")
    try:
        provider.ingest_memory({"content": "one event too many " + "z" * 600, "kind": "episodic"})
        raise AssertionError("the episodic capacity was not applied")
    except RuntimeError as error:
        assert "exceed the limit" in str(error)

    _cmd_memory_reset(SimpleNamespace(target="memory", yes=True))  # a reset still erases everything
    with server.client() as client:
        assert client.inventory(store._scope("memory")) == []
