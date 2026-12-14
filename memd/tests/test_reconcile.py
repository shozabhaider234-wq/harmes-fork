"""``memory.review_reconcile: llm``: a review's operation list applied through the real Rust daemon.

Whether two statements mean the same thing is the model's decision and is measured with a real model; these tests
hold what must be true whatever it decides. The test daemon embeds bags of words."""
import json
from types import SimpleNamespace

import pytest

from memd.tests.test_native_review import runtime  # noqa: F401  (fixture)

JOB = ("The user works at Meridian Labs.", "Staging runs on Hetzner with 3 nodes.",
       "The release train leaves on Mondays.")


def _setup(home, **store_options):
    from plugins.memory import load_memory_provider
    from tools.memory_tool import load_on_disk_store
    load_memory_provider("hermes-memd").initialize("s", hermes_home=home)
    store = load_on_disk_store()
    for key, value in store_options.items():
        setattr(store, key, value)
    return store


def _seed(store):
    store.write_checks = False
    assert store.add("user", JOB[0])["success"]
    assert store.add("memory", JOB[1])["success"]
    assert store.add("memory", JOB[2])["success"]


def _agent(store, jobs=None, session="s"):
    agent = SimpleNamespace(_memory_store=store, session_id=session, _parent_session_id="", platform="cli",
                            _memory_write_origin="background_review", _memory_write_context="background_review",
                            _review_reconcile="llm")
    if jobs:
        job_id = jobs.enqueue(session, "scope", [{"role": "user", "content": "x"}], True, False,
                              {"provider": "p", "model": "m"}, {}, "concurrent")
        assert jobs.claim("owner") == job_id
        agent._scheduled_review_job = (jobs, job_id, "owner")
    return agent


def _records(server, store):
    with server.client() as client:
        return {r["content"]: {**r, "target": target} for target in ("user", "memory")
                for r in client.inventory(store._scope(target))}


def _talk(*texts):
    return [message for text in texts for message in
            ({"role": "user", "content": text}, {"role": "assistant", "content": "ok"})]


def _batch(store, *texts, processed=()):
    from agent import review_reconcile
    return review_reconcile.prepare(store, _talk(*texts), processed)


def _id(batch, content):
    return next(ident for ident, record in batch.memories.items() if record["content"] == content)


def _reply(*operations):
    return "```json\n" + json.dumps({"operations": list(operations)}) + "\n```"


def test_each_operation_changes_only_what_it_names(runtime):  # noqa: F811
    """Repeat, correction across stores, enrichment, contradiction, new fact and event, in one reply."""
    from agent import review_reconcile
    home, server, _ = runtime
    store = _setup(home)
    _seed(store)
    batch = _batch(store, "I left Meridian Labs, I am at Northwind now. Staging has 3 nodes on Hetzner in Falkenstein.",
                   "The release train leaves on Fridays? Also the frontend runs on Hetzner. Our CI broke on 3 May.")
    assert set(JOB) <= {r["content"] for r in batch.memories.values()}  # both stores are offered
    outcome = review_reconcile.apply(_agent(store), batch, _reply(
        # the model names the wrong store: the correction still lands on the record it was shown
        {"action": "update", "id": _id(batch, JOB[0]), "target": "memory", "content": "The user works at Northwind.",
         "sources": ["u1"], "reason": "left the old employer"},
        {"action": "enrich", "id": _id(batch, JOB[1]), "content": "Staging runs on Hetzner Falkenstein with 3 nodes.",
         "sources": ["u1"]},
        {"action": "conflict", "id": _id(batch, JOB[2]), "content": "The release train leaves on Fridays.",
         "sources": ["u2"]},
        {"action": "insert", "target": "memory", "kind": "semantic", "content": "The frontend runs on Hetzner.",
         "sources": ["u2"]},
        {"action": "insert", "target": "memory", "kind": "episodic", "content": "CI broke on 3 May.",
         "sources": ["u2"]},
        {"action": "skip", "id": _id(batch, JOB[2]), "sources": ["u2"]}))
    assert not outcome["retry"], outcome
    records = _records(server, store)
    assert set(records) == {"The user works at Northwind.", "Staging runs on Hetzner Falkenstein with 3 nodes.",
                            JOB[2], "Unconfirmed: The release train leaves on Fridays.",
                            "The frontend runs on Hetzner.", "CI broke on 3 May."}
    updated = records["The user works at Northwind."]
    assert updated["target"] == "user" and json.loads(updated["metadata"]["history"])[-1]["content"] == JOB[0]
    assert updated["metadata"]["write_origin"] == "background_review" and updated["metadata"]["review_sources"]
    assert records["CI broke on 3 May."]["kind"] == "episodic"
    assert (records["Unconfirmed: The release train leaves on Fridays."]["metadata"]["conflicts_with"]
            == records[JOB[2]]["id"])


def test_nothing_stored_is_overwritten_on_weak_grounds(runtime):  # noqa: F811
    """An unknown ID, a source the user never wrote, a lost number and two changes to one record."""
    from agent import review_reconcile
    home, server, _ = runtime
    store = _setup(home)
    _seed(store)
    batch = _batch(store, "Staging moved. Release day is changing.")
    outcome = review_reconcile.apply(_agent(store), batch, _reply(
        {"action": "update", "id": "M99", "content": "The office is in Lyon.", "sources": ["u1"]},
        {"action": "enrich", "id": _id(batch, JOB[1]), "content": "Staging runs on Hetzner in Helsinki.",
         "sources": ["u1"]},
        {"action": "update", "id": _id(batch, JOB[2]), "content": "The release train leaves on Tuesdays.",
         "sources": ["u1"]},
        {"action": "update", "id": _id(batch, JOB[2]), "content": "The release train leaves on Wednesdays.",
         "sources": ["u1"]},
        {"action": "update", "id": _id(batch, JOB[0]), "content": "The user is retired.", "sources": ["u7"]}))
    assert outcome["retry"]  # the operation without a user source is reviewed again, not silently dropped
    assert set(_records(server, store)) == {JOB[0], JOB[1], "The office is in Lyon.",
                                            "Staging runs on Hetzner in Helsinki.",
                                            "The release train leaves on Wednesdays."}


def test_a_change_made_during_the_review_is_not_overwritten(runtime):  # noqa: F811
    from agent import review_reconcile
    home, server, _ = runtime
    store = _setup(home)
    _seed(store)
    batch = _batch(store, "Release day moved to Tuesdays, and we use Linear for tickets.")
    ident = _id(batch, JOB[2])
    assert store.replace("memory", JOB[2], "The release train leaves on Thursdays.")["success"]
    outcome = review_reconcile.apply(_agent(store), batch, _reply(
        {"action": "update", "id": ident, "content": "The release train leaves on Tuesdays.", "sources": ["u1"]},
        {"action": "insert", "target": "memory", "content": "Tickets are tracked in Linear.", "sources": ["u1"]}))
    assert outcome["retry"]
    assert [o["status"] for o in outcome["outcomes"]] == ["stale", "committed"]
    assert set(_records(server, store)) == {JOB[0], JOB[1], "The release train leaves on Thursdays.",
                                            "Tickets are tracked in Linear."}


@pytest.mark.parametrize("reply", ["Saved.", "{\"operations\": [", "{\"operations\": \"none\"}"])
def test_an_unusable_reply_writes_nothing_and_leaves_the_messages_pending(runtime, reply):  # noqa: F811
    from agent.background_review import _BackgroundReviewRun, _apply_reconciliation
    from agent.review_jobs import ReviewJobs
    home, server, _ = runtime
    store = _setup(home)
    _seed(store)
    jobs, run = ReviewJobs(home), _BackgroundReviewRun()
    batch = _batch(store, "We use Linear for tickets.")
    assert _apply_reconciliation(_agent(store, jobs), batch, {"final_response": reply}, run) == []
    assert (run.error, run.transient) == ("reconcile_malformed", True)
    assert set(_records(server, store)) == set(JOB) and jobs.processed("s") == set()


def test_progress_survives_a_restart_and_a_repeated_job_writes_once(runtime):  # noqa: F811
    from agent.background_review import _BackgroundReviewRun, _apply_reconciliation
    from agent.review_jobs import ReviewJobs, purge_review_jobs
    home, server, _ = runtime
    store = _setup(home)
    _seed(store)
    jobs = ReviewJobs(home)
    first = ("We use Linear for tickets.",)
    reply = _reply({"action": "insert", "target": "memory", "content": "Tickets are tracked in Linear.",
                    "sources": ["u1"]})
    batch = _batch(store, *first)
    agent = _agent(store, jobs)
    assert _apply_reconciliation(agent, batch, {"final_response": reply}, _BackgroundReviewRun())
    _apply_reconciliation(agent, batch, {"final_response": reply}, _BackgroundReviewRun())
    assert len(_records(server, store)) == 4
    # A resumed session: a new queue object, the same messages plus one more.
    resumed = _batch(store, *first, "Standup is at 9:45.", processed=ReviewJobs(home).processed("s"))
    assert list(resumed.messages) == ["u2"] and resumed.earlier == {"u1"}
    purge_review_jobs(home, ["s"])
    assert ReviewJobs(home).processed("s") == set()


def test_write_approval_stages_every_operation(runtime):  # noqa: F811
    from agent import review_reconcile
    from tools import write_approval as wa
    from tools.memory_tool import apply_memory_pending
    home, server, config = runtime
    store = _setup(home)
    _seed(store)
    config["memory"]["write_approval"] = True
    (home / "config.yaml").write_text(json.dumps(config), encoding="utf-8")
    batch = _batch(store, "Release day moved to Tuesdays. We use Linear for tickets.")
    outcome = review_reconcile.apply(_agent(store), batch, _reply(
        {"action": "update", "id": _id(batch, JOB[2]), "content": "The release train leaves on Tuesdays.",
         "sources": ["u1"]},
        {"action": "insert", "target": "memory", "content": "Tickets are tracked in Linear.", "sources": ["u1"]}))
    assert [o["status"] for o in outcome["outcomes"]] == ["staged", "staged"]
    assert set(_records(server, store)) == set(JOB)
    for record in wa.list_pending(wa.MEMORY):
        assert apply_memory_pending(record["payload"], store)["success"], record
    assert set(_records(server, store)) == {JOB[0], JOB[1], "The release train leaves on Tuesdays.",
                                            "Tickets are tracked in Linear."}


def test_a_write_that_does_not_fit_is_kept_for_the_user(runtime):  # noqa: F811
    from agent import review_reconcile
    from tools import write_approval as wa
    home, server, _ = runtime
    store = _setup(home)
    _seed(store)
    store.memory_char_limit = len("\n§\n".join(JOB[1:])) + 40
    batch = _batch(store, "We use Linear. The data lake holds raw events for ninety days in cold storage.")
    outcome = review_reconcile.apply(_agent(store), batch, _reply(
        {"action": "insert", "target": "memory", "content": "Tickets are in Linear.", "sources": ["u1"]},
        {"action": "insert", "target": "memory",
         "content": "The data lake keeps raw events for ninety days in cold storage.", "sources": ["u1"]}))
    assert [o["status"] for o in outcome["outcomes"]] == ["committed", "full"]
    assert "ninety days" in wa.list_pending(wa.MEMORY)[0]["payload"]["content"]


def test_candidates_are_bounded(runtime):  # noqa: F811
    from agent import review_reconcile
    home, _, _ = runtime
    store = _setup(home, memory_char_limit=100_000)
    store.write_checks = False
    for number in range(60):
        assert store.add("memory", f"Service number {number} runs on host {number}. " + "detail " * 20)["success"]
    batch = _batch(store, "Service number 41 runs on a new host now.")
    assert len(batch.memories) <= review_reconcile.CANDIDATE_LIMIT
    assert sum(len(r["content"]) for r in batch.memories.values()) <= review_reconcile.CANDIDATE_CHARS
    assert any("number 41 " in r["content"] for r in batch.memories.values())
