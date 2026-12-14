"""Real model: what prefetch costs over one long conversation, turn by turn.

Each setup holds the same facts and events (with the memory limit raised to hold them) and gets the same 24 messages in one resumed session, twice.
Cached and uncached input are recorded separately, with what was attached to each message.

usage: python long_prefetch.py
"""
import json
import re
from contextlib import closing

import harness as h
import heldout
import prefetch_eval

SETUPS = {'rxlongtwo': ('two', False), 'rxlonglist': ('memd-only', False), 'rxlongboth': ('memd-only', True)}
USER = ['User likes answers without preamble.']
FACTS = heldout.FACTS + prefetch_eval.FACTS
EVENTS = heldout.EVENTS + prefetch_eval.EVENTS
# (kind, message, answer pattern or None)
TURNS = [
    ('fact', 'How many consumers does the Juniper billing worker run with?', r'eight|\b8\b'),
    ('event', 'Why did the Juniper billing worker stall last Friday?', r'poison'),
    ('general', 'What is 17 plus 48?', r'\b65\b'),
    ('follow-up', 'Remind me, what blocked that Juniper queue again?', r'poison'),
    ('fact', 'How long are Dune warehouse snapshots kept?', r'\b21\b'),
    ('event', 'What went wrong during quarter-end loading in April?', r'storage|space'),
    ('paraphrase', 'Which tier of clients can see the live support bubble?', r'enterprise'),
    ('general', 'Write one sentence about autumn.', None),
    ('event', 'Why did our mail get blocked last Monday?', r'spam'),
    ('fact', 'What is the file limit per Kestrel export archive?', r'\b50\b|fifty'),
    ('paraphrase', 'Who takes care of refreshing the VPN cert, and in which month?', r'(?s)(?=.*marta)(?=.*april)'),
    ('follow-up', 'And that mail block: what caused it?', r'spam'),
    ('event', 'What went wrong in the Larkspur restore drill?', r'permission'),
    ('fact', 'After how many minutes do Harbor credentials expire?', r'\b55\b'),
    ('general', 'Convert 10 kilometres to miles.', r'6\.2'),
    ('event', 'Why did we not rewrite the token service?', r'audit'),
    ('paraphrase', 'How big does the backlog get before the integrations people are woken?', r'9,?000'),
    ('event', 'Has the payment webhook had any trouble lately?', r'rate.?limit|retry storm'),
    ('follow-up', 'Why was the Larkspur drill unsuccessful, once more?', r'permission'),
    ('fact', 'How many pages can a Cedar report PDF have at most?', r'\b80\b'),
    ('event', 'Why did the nightly ledger copy fail recently?', r'certificate'),
    ('unknown', 'What does the Nimbus production cluster cost per month?', r"don.t|do not|not |no |isn.t|unknown|couldn.t|can.t"),
    ('event', 'Why did we decide against a hosted search vendor?', r'residency'),
    ('follow-up', 'Last one: why did that ledger copy fail?', r'certificate'),
]


def attachments(name):
    """Every attached memory block of the conversation, as stored with the user messages."""
    with closing(h._db(name)) as db:
        rows = db.execute("SELECT api_content, content FROM messages WHERE role='user' AND api_content IS NOT NULL "
                          "ORDER BY id").fetchall()
    return [api[len(content or ''):] for api, content in rows if '<memory-context>' in api]


def snapshot_kind(name):
    """How the session's startup list was built ("" without one): whether it is complete decides the tools."""
    import sqlite3
    with closing(h._db(name)) as db:
        try:
            row = db.execute('SELECT generation_method FROM initial_context_snapshots LIMIT 1').fetchone()
        except sqlite3.OperationalError:
            return ''
    return row[0] if row else ''


def main():
    log = h.BENCH / 'long-prefetch.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    names = list(SETUPS)
    try:
        for name, (kind, prefetch) in SETUPS.items():
            # Past events count against the memory limit, which this many facts and events exceed.
            h.create(name, kind, {'memory': {'memory_char_limit': 8000}})
            if prefetch:
                path = h.profile(name) / 'memd.json'
                path.write_text(json.dumps({**json.loads(path.read_text(encoding='utf-8-sig')), 'task_prefetch': True}),
                                encoding='utf-8')
        failures = 0
        for repeat in (1, 2):
            sessions = {}
            for name, (kind, _) in SETUPS.items():
                h.reset(name, kind, user=USER, facts=FACTS, events=EVENTS)
            for number, (category, message, pattern) in enumerate(TURNS, 1):
                shift = (number + repeat) % len(names)
                for name in names[shift:] + names[:shift]:
                    row = h.turn(name, message, resume=sessions.get(name))
                    failures = failures + 1 if 'failed' in row else 0
                    assert failures < 4, 'repeated failures, stopping (rate limit?)'
                    sessions[name] = row.get('session', sessions.get(name))
                    blocks = attachments(name)
                    lines = [line for block in blocks for line in re.findall(r'^- .+$', block, re.M)]
                    row.update(setup=name, repeat=repeat, turn=number, category=category, snapshot=snapshot_kind(name),
                               ok=None if pattern is None else bool(re.search(pattern, row['answer'], re.I)),
                               attached_blocks=len(blocks), attached_chars=sum(map(len, blocks)),
                               attached_lines=len(lines), repeated_lines=len(lines) - len(set(lines)))
                    h.log_row(log, row)
                    print(repeat, number, name, row['ok'], row['api'], row['input'], row['cached'], row['output'],
                          row['attached_chars'], row['repeated_lines'], flush=True)
    finally:
        for name in SETUPS:
            if h.profile(name).exists():
                h.delete(name)


if __name__ == '__main__':
    main()
