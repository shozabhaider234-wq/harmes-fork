"""One multi-turn conversation in ONE long-lived agent process (like an interactive session), for the lean-review comparison.
Adapted from benchmarks/remaining_experiments/extraction_trace_worker.py (same loop); additionally seeds stored memories first.

usage (fork venv python, env as built by benchmarks.complete_architecture.common.clean_env):
  python lean_worker.py HOME REPO TURNS_JSON SEED_JSON
Writes one line  @@{json}  to stdout with the per-turn rows and what each reconciling review was shown and answered."""
import json
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path


def unfinished(home):
    path = Path(home) / "review_queue.sqlite3"
    if not path.is_file():
        return 0
    try:
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5) as db:
            return db.execute("SELECT count(*) FROM review_jobs WHERE status NOT IN ('completed','permanently-failed')").fetchone()[0]
    except sqlite3.Error:
        return 0


def wait_idle(home, seconds):
    end, waited = time.time() + seconds, 0.0
    while time.time() < end and (unfinished(home) or sum(1 for t in threading.enumerate() if t.name == "bg-review")):
        time.sleep(2)
        waited += 2
    return waited


def trace_reconciliations():
    seen = []
    from agent import review_reconcile
    original = review_reconcile.apply

    def apply(agent, batch, reply):
        entry = {"messages": {i: t for i, (_, t) in batch.messages.items()}, "candidates": len(batch.memories),
                 "full_prompt_chars": len(review_reconcile.prompt(batch)), "reply": str(reply)[:3000],
                 "lean": getattr(agent, "_review_request", "full")}
        seen.append(entry)
        outcome = original(agent, batch, reply)
        entry.update(retry=outcome["retry"], rejected=[[why, op] for op, why in outcome["plan"]["invalid"]],
                     done=[[o["operation"], o["status"], o["target"], o["kind"], o["content"]] for o in outcome["outcomes"]])
        return outcome

    review_reconcile.apply = apply
    return seen


def seed_store(home, spec):
    from plugins.memory import load_memory_provider
    provider = load_memory_provider("hermes-memd")
    provider.initialize("seed", hermes_home=Path(home), agent_context="primary")
    store = provider.create_native_store(memory_enabled=True, user_profile_enabled=True, memory_char_limit=2200, user_char_limit=1375)
    store.load_from_disk()
    for target, entries in (("user", spec[0]), ("memory", spec[1])):
        for entry in entries:
            assert store.add(target, entry)["success"]
    for event in spec[2]:
        provider.ingest_memory({"content": event, "kind": "episodic"})
    provider.shutdown()


def main(home, repo, turns_file, seed_file):
    os.environ["HERMES_HOME"] = home
    sys.path.insert(0, repo)
    import hermes_bootstrap  # noqa: F401
    seed = json.loads(Path(seed_file).read_text(encoding="utf-8"))
    if any(seed):
        seed_store(home, seed)
    from cli import HermesCLI, _configure_quiet_agent
    reconciliations = trace_reconciliations()
    turns = json.loads(Path(turns_file).read_text(encoding="utf-8"))
    cli = HermesCLI()
    assert cli._ensure_runtime_credentials(), "no credentials"
    assert cli._init_agent(), "agent init failed"
    _configure_quiet_agent(cli.agent)
    history, rows = [], []
    for number, message in enumerate(turns, 1):
        before = len(history)
        started = time.time()
        result = cli.agent.run_conversation(message, conversation_history=history)
        history = result.get("messages", history)
        calls = [c["function"]["name"] for e in history[before:] if e.get("role") == "assistant" for c in e.get("tool_calls") or []]
        rows.append({"turn": number, "answer": str(result.get("final_response"))[:300], "tool_calls": calls,
                     "seconds": round(time.time() - started, 2), "review_waited_s": wait_idle(home, 300)})
    cli.agent.shutdown_memory_provider(history)
    time.sleep(3)
    rows[-1]["final_review_wait_s"] = wait_idle(home, 600)
    rows[-1]["unfinished_reviews"] = unfinished(home)
    sys.__stdout__.write("@@" + json.dumps({"turns": rows, "reconciliations": reconciliations, "session_id": cli.agent.session_id}) + "\n")
    sys.__stdout__.flush()


if __name__ == "__main__":
    main(*sys.argv[1:5])
