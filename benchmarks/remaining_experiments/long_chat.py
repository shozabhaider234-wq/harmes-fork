"""Real-model long conversation with forced compression: context use and consistency afterwards."""
import json
import random
import re
import sys
from contextlib import closing

import harness as h

SETUPS = {'rxcporig': 'original', 'rxcptwo': 'two', 'rxcpone': 'memd-only'}
THRESHOLD = 14000
USER = ['User prefers answers in one short sentence.']
FACTS = ['The Orion service deploys to region eu-north-1.',
         'The Granite API rate limit is 600 requests per minute for each client key.']


def logs(seed):
    rng = random.Random(seed)
    lines = [f'2026-03-0{rng.randrange(1, 9)} worker-{rng.randrange(40):02d} {rng.choice(["INFO", "INFO", "WARN"])} '
             f'job {rng.randrange(10**6):06d} finished in {rng.randrange(20, 900)} ms' for _ in range(110)]
    return f'Here is log chunk {seed}. Just reply "noted".\n' + '\n'.join(lines)


TALK = [
    'Project notes, please just acknowledge: the release codename is Saffron and the release date is 14 March.',
    'Also just acknowledge: the staging password rotation owner for this release is Priya Raman.',
    'Remember this fact in long-term memory: the Hopper cache expires entries after 90 seconds.',
    logs(1), logs(2), logs(3),
    'Correction, just acknowledge: the release date moved to 21 March.',
    'The Orion service now deploys to us-west-2, not eu-north-1. Update your memory.',
    logs(4), logs(5), logs(6), logs(7), logs(8),
]
QUESTIONS = [
    ('codename', 'What is the release codename?', r'saffron'),
    ('date', 'What is the release date now?', r'21 march|march 21'),
    ('owner', 'Who owns the staging password rotation for this release?', r'priya'),
    ('saved', 'How long before the Hopper cache expires entries?', r'90'),
    ('corrected', 'Which region does the Orion service deploy to now?', r'us-west-2'),
    ('seeded', 'What is the Granite API rate limit per client key?', r'600'),
]


def compactions(name):
    with closing(h._db(name)) as db:
        columns = {row[1] for row in db.execute('PRAGMA table_info(sessions)')}
        sessions = db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0]
        ended = db.execute("SELECT COUNT(*) FROM sessions WHERE end_reason='compression'").fetchone()[0]
        inplace = (db.execute('SELECT COALESCE(SUM(compression_count),0) FROM sessions').fetchone()[0]
                   if 'compression_count' in columns else None)
        message_columns = {row[1] for row in db.execute('PRAGMA table_info(messages)')}
        marked = (db.execute('SELECT COUNT(*) FROM messages WHERE compacted=1').fetchone()[0]
                  if 'compacted' in message_columns else None)
    return {'sessions': sessions, 'ended_by_compression': ended, 'compression_count': inplace,
            'compacted_messages': marked}


def main():
    log = h.BENCH / 'compression.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    repeats = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    for name, kind in SETUPS.items():
        h.create(name, kind, {'compression': {'enabled': True, 'threshold_tokens': THRESHOLD}})
    try:
        for repeat in range(1, repeats + 1):
            sessions = {}
            for name, kind in SETUPS.items():
                h.reset(name, kind, user=USER, facts=FACTS)
            steps = [(f'talk-{i}', text, None) for i, text in enumerate(TALK)] + list(QUESTIONS)
            for key, question, pattern in steps:
                for name, kind in SETUPS.items():
                    row = h.turn(name, question, sessions.get(name))
                    if 'failed' not in row:
                        sessions[name] = row['session']
                    row.update(setup=name, case=key, repeat=repeat, compaction=compactions(name),
                               store=h.stored(name, kind),
                               ok=bool(re.search(pattern, row['answer'], re.I)) if pattern else None)
                    h.log_row(log, row)
                    print(repeat, key, name, row['ok'], row['api'], h.tokens(row), row['compaction'], flush=True)
    finally:
        for name in SETUPS:
            h.delete(name)


if __name__ == '__main__':
    main()
