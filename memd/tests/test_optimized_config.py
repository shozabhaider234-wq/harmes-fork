"""The shipped optimized configuration (``memd/optimized/``): its parts must not switch each other off."""
import json
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from memd.tests.test_native_review import runtime  # noqa: F401  (fixture)

OPTIMIZED = Path(__file__).resolve().parents[1] / "optimized"


def _agent(home, config, **memory):
    """A real agent for the optimized profile, with its system prompt built."""
    shipped = YAML(typ="safe").load((OPTIMIZED / "config.yaml").read_text(encoding="utf-8"))
    config["memory"] = {**shipped["memory"], **memory}
    (home / "config.yaml").write_text(json.dumps(config), encoding="utf-8")
    memd = json.loads((home / "memd.json").read_text(encoding="utf-8"))
    memd.update(json.loads((OPTIMIZED / "memd.json").read_text(encoding="utf-8")))
    (home / "memd.json").write_text(json.dumps(memd), encoding="utf-8")
    from hermes_state import SessionDB
    from run_agent import AIAgent
    agent = AIAgent(api_key="test-only", base_url="http://127.0.0.1:1/v1", model="test/model", quiet_mode=True,
                    session_db=SessionDB(db_path=home / "state.db"), session_id="s", skip_context_files=True)
    agent._cached_system_prompt = agent._build_system_prompt("")
    return agent


@pytest.mark.parametrize("reconcile", ["llm", "heuristic"])
def test_background_extraction_survives_every_setting(runtime, reconcile):  # noqa: F811
    from agent.prompt_builder import BACKGROUND_MEMORY_GUIDANCE, MEMD_BACKGROUND_GUIDANCE
    from agent.review_context import flush_pending_review
    from agent.turn_context import _tick_memory_nudge
    home, _, config = runtime
    agent = _agent(home, config, review_reconcile=reconcile)
    spawned = []
    agent._spawn_background_review = lambda **kwargs: spawned.append(kwargs)
    # llm reviews need no tool, so the one-tool surface applies; heuristic reviews write with `memory`, so it stays
    assert ("memory" in agent.valid_tool_names) is (reconcile == "heuristic")
    assert "memd_memory" in agent.valid_tool_names
    guidance = MEMD_BACKGROUND_GUIDANCE if reconcile == "llm" else BACKGROUND_MEMORY_GUIDANCE
    assert guidance in agent._cached_system_prompt
    if reconcile == "llm":  # the only memory tool must not tell the model to save what the review saves
        (tool,) = [t["function"] for t in agent.tools if t["function"]["name"] == "memd_memory"]
        assert "background review saves" in tool["description"]
    assert [_tick_memory_nudge(agent) for _ in range(5)] == [False] * 4 + [True]
    flush_pending_review(agent, [{"role": "user", "content": "Our staging cluster has three nodes."}])
    assert len(spawned) == 1


def test_write_approval_covers_every_way_the_memd_tool_saves(runtime):  # noqa: F811
    from tools import write_approval as wa
    home, server, config = runtime
    agent = _agent(home, config, write_approval=True)
    provider = agent._memory_manager.get_provider("hermes-memd")
    result = json.loads(provider.handle_tool_call(
        "memd_memory", {"action": "remember", "record": {"content": "Staging runs on Hetzner."}}))
    assert result["staged"]
    with server.client() as client:
        assert client.inventory(agent._memory_store._scope("memory")) == []
    assert [p["payload"]["content"] for p in wa.list_pending(wa.MEMORY)] == ["Staging runs on Hetzner."]


def test_a_correction_reaches_the_running_session_once(runtime):  # noqa: F811
    """The startup list is frozen, so a value a review changes has to travel with the next message."""
    from agent import review_reconcile
    home, _, config = runtime
    from plugins.memory import load_memory_provider
    from tools.memory_tool import load_on_disk_store
    load_memory_provider("hermes-memd").initialize("seed", hermes_home=home)
    assert load_on_disk_store().add("memory", "The release train leaves on Mondays.")["success"]
    agent = _agent(home, config)
    assert "leaves on Mondays" in agent._cached_system_prompt
    batch = review_reconcile.prepare(agent._memory_store,
                                     [{"role": "user", "content": "The release train leaves on Fridays now."}])
    reply = json.dumps({"operations": [{"action": "update", "id": "M1", "sources": ["u1"],
                                        "content": "The release train leaves on Fridays."}]})
    outcome = review_reconcile.apply(agent, batch, reply)
    assert [o["status"] for o in outcome["outcomes"]] == ["committed"]
    provider = agent._memory_manager.get_provider("hermes-memd")
    assert "leaves on Fridays" in provider.prefetch("When does it leave?", session_id="s")
    assert "leaves on Fridays" not in provider.prefetch("When does it leave?", session_id="s")


@pytest.mark.parametrize("request_mode", ["lean", "full"])
def test_the_optimized_configuration_selects_the_lean_review_and_full_is_the_rollback(runtime, request_mode):  # noqa: F811
    from agent import review_lean
    home, _, config = runtime
    shipped = YAML(typ="safe").load((OPTIMIZED / "config.yaml").read_text(encoding="utf-8"))
    assert shipped["memory"]["review_request"] == "lean" and shipped["memory"]["review_reconcile"] == "llm"
    agent = _agent(home, config, review_request=request_mode)
    assert agent._review_request == request_mode and review_lean.enabled(agent) is (request_mode == "lean")


def test_the_optimized_configuration_carries_the_main_agent_overhead_flags():
    shipped = YAML(typ="safe").load((OPTIMIZED / "config.yaml").read_text(encoding="utf-8"))
    assert shipped["memory"]["background_save_guard"] == "capacity"
    assert json.loads((OPTIMIZED / "memd.json").read_text(encoding="utf-8"))["search_note_asks_only"] is True


def test_the_optimized_configuration_enables_decoupled_storage_with_total_budgets_above_the_standing_ones():
    shipped = json.loads((OPTIMIZED / "memd.json").read_text(encoding="utf-8"))
    memory = YAML(typ="safe").load((OPTIMIZED / "config.yaml").read_text(encoding="utf-8"))["memory"]
    assert shipped["decoupled_storage"] is True
    # total storage is a separate, larger budget than the standing (startup) one, which stays at the Hermes defaults
    assert shipped["semantic_storage_chars"] > 2200 and shipped["user_storage_chars"] > 1375
    from agent.compact_initial_context import DEFAULT_TOKEN_BUDGET
    from hermes_cli.config_defaults import DEFAULT_CONFIG
    from memd.clients.python.native_store import EPISODIC_CHAR_LIMIT
    for key in ("memory_char_limit", "user_char_limit"):
        assert memory[key] == DEFAULT_CONFIG["memory"][key]
    assert memory["compact_initial_context"]["token_budget"] == DEFAULT_TOKEN_BUDGET
    assert shipped["episodic_char_limit"] == EPISODIC_CHAR_LIMIT


def test_the_optimized_configuration_runs_the_benchmarked_procedural_learning():
    from benchmarks.complete_architecture.common import CONFIG_B
    yaml = YAML(typ="safe")
    shipped = yaml.load((OPTIMIZED / "config.yaml").read_text(encoding="utf-8"))
    assert shipped["learning"] == yaml.load(CONFIG_B)["learning"]
