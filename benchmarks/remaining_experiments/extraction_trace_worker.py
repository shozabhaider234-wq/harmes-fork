"""Same as extraction_worker.py, and records per turn the model calls, tokens and each memory tool call with its result.

One long-lived agent session, like an interactive one, for the extraction benchmark. Run with the installed
Hermes environment by ``extract_bench.py``; it imports nothing from this folder.

usage: python -I extraction_worker.py HOME REPO TURNS_JSON_FILE

The messages are sent one at a time. After each, the worker waits until the profile's review queue is empty, as a
person reading a reply would leave the background review time to run. A review a new message would pre-empt
would otherwise never finish.
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path


def unfinished(home):
    path = Path(home) / 'review_queue.sqlite3'
    if not path.is_file():
        return 0
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5) as db:
            return db.execute("SELECT count(*) FROM review_jobs WHERE status NOT IN ('completed','permanently-failed')"
                              ).fetchone()[0]
    except sqlite3.Error:
        return 0


def review_threads():
    """Review work running in this process (original Hermes has no queue: its review is a thread)."""
    import threading
    return sum(1 for t in threading.enumerate() if t.name == 'bg-review')


def rss_mb(home):
    """Resident memory of this agent process and of the profile's own memory daemon, in MB."""
    import psutil
    daemon = 0.0
    for process in psutil.process_iter(['name', 'exe', 'memory_info']):
        try:
            if process.info['name'] == 'memd.exe' and str(home).lower() in str(process.info['exe']).lower():
                daemon += process.info['memory_info'].rss / 2**20
        except psutil.Error:
            pass
    return {'agent_mb': round(psutil.Process().memory_info().rss / 2**20, 1), 'daemon_mb': round(daemon, 1)}


def wait_idle(home, seconds):
    end = time.time() + seconds
    waited = 0.0
    while time.time() < end and (unfinished(home) or review_threads()):
        time.sleep(2)
        waited += 2
    return waited


def trace_reconciliations():
    """What each reconciling review was shown, answered and did. Empty for a checkout without them."""
    seen = []
    try:
        from agent import review_reconcile
    except ImportError:
        return seen
    original = review_reconcile.apply

    def apply(agent, batch, reply):
        entry = {'messages': {ident: text for ident, (_, text) in batch.messages.items()},
                 'candidates': {ident: [r['target'], r['kind'], r['content']] for ident, r in batch.memories.items()},
                 'prompt_chars': len(review_reconcile.prompt(batch)), 'reply': str(reply)}
        seen.append(entry)
        outcome = original(agent, batch, reply)
        entry.update(retry=outcome['retry'], rejected=[[why, op] for op, why in outcome['plan']['invalid']],
                     skipped=[[why, op.get('action'), op.get('id'), op.get('content')]
                              for op, why in outcome['plan']['skipped']],
                     done=[[o['operation'], o['status'], o['target'], o['kind'], o['content'], o.get('matched_entry')]
                           for o in outcome['outcomes']])
        return outcome

    review_reconcile.apply = apply
    return seen


def main(home, repo, turns_file):
    os.environ['HERMES_HOME'] = home
    sys.path.insert(0, repo)
    import hermes_bootstrap  # noqa: F401
    from cli import HermesCLI, _configure_quiet_agent
    reconciliations = trace_reconciliations()
    turns = json.loads(Path(turns_file).read_text(encoding='utf-8'))
    cli = HermesCLI(toolsets=['memory', 'session_search'])
    assert cli._ensure_runtime_credentials(), 'no credentials'
    assert cli._init_agent(), 'agent init failed'
    _configure_quiet_agent(cli.agent)
    history, rows = [], []
    for number, message in enumerate(turns, 1):
        before = len(history)
        counters = [cli.agent.session_api_calls, cli.agent.session_input_tokens, cli.agent.session_cache_read_tokens,
                    cli.agent.session_output_tokens]
        started = time.time()
        result = cli.agent.run_conversation(message, conversation_history=history)
        seconds = round(time.time() - started, 2)
        history = result.get('messages', history)
        calls = [call['function']['name'] for entry in history[before:] if entry.get('role') == 'assistant'
                 for call in entry.get('tool_calls') or []]
        after = [cli.agent.session_api_calls, cli.agent.session_input_tokens, cli.agent.session_cache_read_tokens,
                 cli.agent.session_output_tokens]
        results = {entry.get('tool_call_id'): str(entry.get('content'))[:400] for entry in history[before:]
                   if entry.get('role') == 'tool'}
        steps = [{'calls': [(call['function']['name'], call['function']['arguments'][:300], results.get(call['id'], ''))
                            for call in entry.get('tool_calls') or []]}
                 for entry in history[before:] if entry.get('role') == 'assistant']
        rows.append({'turn': number, 'answer': str(result.get('final_response'))[:300], 'tool_calls': calls,
                     'seconds': seconds, 'api_calls': after[0] - counters[0], 'uncached': after[1] - counters[1],
                     'cached': after[2] - counters[2], 'output': after[3] - counters[3], 'steps': steps,
                     'review_waited_s': wait_idle(home, 300)})
    cli.agent.shutdown_memory_provider(history)  # what the CLI does when the session ends
    time.sleep(3)
    rows[-1]['final_review_wait_s'] = wait_idle(home, 600)
    rows[-1]['unfinished_reviews'] = unfinished(home) + review_threads()
    rows[-1]['rss'] = rss_mb(home)
    rows[-1]['reconciliations'] = reconciliations
    sys.__stdout__.write('@@' + json.dumps({'turns': rows, 'session_id': cli.agent.session_id}) + '\n')
    sys.__stdout__.flush()


if __name__ == '__main__':
    main(*sys.argv[1:4])
