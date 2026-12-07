"""What a selective memory review is told, and the review queued when a session ends."""
from types import SimpleNamespace

from agent import review_context as rc


def _chat():
    return [
        {"role": "user", "content": "I use PyTorch, never TensorFlow."},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "Our lab cluster is managed with Slurm."},
        {"role": "assistant", "content": "ok"},
        {"role": "user", "content": "I always run experiments with seed 42."},
        {"role": "assistant", "content": "ok"},
    ]


class _Store:
    def export_entries(self, target):
        return {"memory": ["The lab cluster is managed with Slurm."], "user": []}[target]


def _agent(**extra):
    spawned = []
    agent = SimpleNamespace(_selective_review=True, _memory_store=_Store(), valid_tool_names={"memory"},
                            _memory_enabled=True, _user_profile_enabled=True, _review_watermark=0,
                            _spawn_background_review=lambda **kw: spawned.append(kw), spawned=spawned)
    agent.__dict__.update(extra)
    return agent


def test_review_prompt_lists_stored_entries_and_the_last_covered_message():
    covered = rc.reviewed_through(_chat(), 4)
    assert covered.startswith("Our lab cluster")
    text = rc.addendum(_agent(), covered)
    assert "[memory] The lab cluster is managed with Slurm." in text
    assert "Our lab cluster" in text and "Event:" in text and "target='user'" in text
    assert "one fact per entry" in text and "single call" in text


def test_session_end_queues_one_review_for_trailing_statements_only_once():
    agent = _agent(_review_watermark=4)
    rc.flush_pending_review(agent, _chat())
    assert len(agent.spawned) == 1 and agent.spawned[0]["review_memory"]
    assert agent.spawned[0]["covered_upto"] == 4
    rc.flush_pending_review(agent, _chat())  # nothing new since: no second review
    assert len(agent.spawned) == 1


def test_session_end_does_nothing_when_selective_review_is_off():
    agent = _agent(_selective_review=False)
    rc.flush_pending_review(agent, _chat())
    assert agent.spawned == []


def test_the_automatic_review_prompt_carries_the_addendum_but_a_refine_focus_does_not():
    from agent.background_review import spawn_background_review_thread
    agent = _agent()
    _, prompt = spawn_background_review_thread(agent, _chat(), review_memory=True, task_cfg={})
    assert "Already stored" in prompt and "Event:" in prompt
    _, focused = spawn_background_review_thread(agent, _chat(), review_memory=True, focus="the seed", task_cfg={})
    assert "Already stored" not in focused


def test_a_queued_review_keeps_what_was_covered_and_is_not_asked_to_replace(tmp_path):
    """The durable queue carries how far earlier reviews got; its worker rebuilds the line from its snapshot."""
    import json

    from agent.background_review import spawn_background_review_thread
    from agent.review_jobs import ReviewJobs
    jobs = ReviewJobs(tmp_path)
    job = jobs.enqueue("s", "scope", _chat(), True, False, {"covered_upto": 4}, {}, "idle")
    covered_upto = json.loads(jobs.get(job, snapshot=True)["route"])["covered_upto"]
    _, prompt = spawn_background_review_thread(_agent(), _chat(), review_memory=True,
                                               task_cfg={"covered_upto": covered_upto})
    assert "beginning \"Our lab cluster" in prompt
    assert "Do not call replace or remove" in prompt
