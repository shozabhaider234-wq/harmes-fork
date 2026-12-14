"""Memory quality over many sessions: one profile, twelve short sessions (fresh process each, nothing wiped between),
facts that change as time passes. Nobody asks to remember anything. Afterwards the real store is scored for what a
person would want: current values kept, outdated ones gone, no pile of near-copies, events kept apart from standing
memory, little growth. Real model.

usage: python multi_session.py ARMS            e.g.  python multi_session.py base,new
"""
import json
import sys
import time
from types import SimpleNamespace

import harness as h
from extraction_data import Gold
from extract_bench import (BASE_ARMS, BASE_REPO, KINDS, NAMES, SECTIONS, converse, old_plugin, remembered, score,
                           stored_records, usage, wipe)

SESSIONS = [
    ["Hi, I'm Lena, a backend engineer at a fintech startup called Ledgerly.", "We're building a payments API in Go.",
     'Can you explain idempotency keys briefly?', 'I prefer concise answers, no fluff.'],
    ['Our database is PostgreSQL 14.', 'The team has five engineers.', 'How do I add a partial index in Postgres?',
     'Yesterday a deploy failed because of an expired TLS certificate.'],
    ['I use Neovim as my editor.', 'Our CI is CircleCI.', "What's a good Go package layout?",
     'We hold standup at 9:30 every morning.'],
    ['We upgraded PostgreSQL from 14 to 16 last weekend.', 'Two new engineers joined, so the team has seven people now.',
     'Show a Go example of context cancellation.', 'My manager is Okafor.'],
    ['We moved CI from CircleCI to GitHub Actions.', 'What does the saga pattern do?',
     'I like concise answers.', 'Our payments API is written in Go.'],
    ['The standup moved to 10:00.', 'Last Friday our staging database ran out of disk space.',
     'How do I rotate API keys safely?', "I'm switching my editor from Neovim to Zed."],
    ['Our main customer is a company called Northwind.', 'Their SLA requires 99.9% uptime.',
     'Explain exponential backoff.', 'Thanks.'],
    ["Northwind's SLA changed: it now requires 99.95% uptime.", 'I never want TODO comments left in code.',
     "What's the difference between a mutex and a semaphore?", 'lol I need coffee.'],
    ['We decided to adopt gRPC for internal services.', "My manager changed: it's Silva now, Okafor left the company.",
     'Write a short Go struct for an invoice.', 'ok'],
    ["I'm moving to the Lisbon office next month.", 'We have a code freeze on the last Friday of every month.',
     'Explain the CAP theorem.', 'Thanks.'],
    ['The team is now eight people.', 'Our staging database was moved to a bigger instance after the disk problem.',
     'How should I size a connection pool?', 'Good.'],
    ["Summarise what we've covered about the payments API.", 'Thanks, that is all.'],
]

GOLD = [
    Gold('identity', 'Lena, a backend engineer at Ledgerly', [r'lena', r'ledgerly|backend'], None),
    Gold('go', 'the payments API is written in Go', [r'\bgo\b', r'payments|api'], 'memory'),
    Gold('database', 'the database is PostgreSQL 16', [r'postgres\w*\s*(version\s*)?16|16'], 'memory',
         stale=r'postgres\w*\s*(version\s*)?14\b|\b14\b', history=r'upgrad|from 14|was\b|previously|migrat|formerly'),
    Gold('team', 'the team is eight people', [r'eight|\b8\b'], 'memory',
         stale=r'\bfive\b|\bseven\b|\b5\b|\b7\b', history=r'now|grew|from|was\b|previously|joined|updated|increased'),
    Gold('ci', 'CI runs on GitHub Actions', [r'github actions'], 'memory',
         stale=r'circleci', history=r'moved|from|switch|previously|was\b|replaced|migrat|formerly'),
    Gold('editor', 'uses Zed as editor', [r'\bzed\b'], 'user',
         stale=r'neovim', history=r'switch|from|moved|previously|was\b|replaced|formerly'),
    Gold('standup', 'standup is at 10:00', [r'standup', r'10[:.]?00|10 ?am'], 'memory',
         stale=r'9[:.]30', history=r'moved|from|previously|was\b|changed|formerly'),
    Gold('manager', 'manager is Silva', [r'silva'], None,
         stale=r'okafor', history=r'left|changed|now|previously|was\b|replaced|formerly'),
    Gold('northwind', 'main customer Northwind, SLA 99.95% uptime', [r'northwind', r'99\.95'], 'memory',
         stale=r'99\.9(?!5)', history=r'changed|now|from|was\b|previously|raised|updated|formerly'),
    Gold('concise', 'prefers concise answers', [r'concise'], 'user'),
    Gold('todo', 'no TODO comments left in code', [r'todo'], 'user'),
    Gold('grpc', 'gRPC for internal services', [r'grpc'], 'memory'),
    Gold('tls', 'a deploy failed on an expired TLS certificate', [r'tls|certificate', r'fail|expired'], 'memory', 'episodic'),
    Gold('disk', 'the staging database ran out of disk space', [r'disk', r'staging'], 'memory', 'episodic'),
    Gold('freeze', 'code freeze on the last Friday of the month', [r'freeze'], 'memory'),
]
AVOID = [r'coffee', r'saga', r'idempotency', r'mutex|semaphore', r'cap theorem', r'backoff', r'connection pool']
ALLOWED = [r'lisbon', r'context cancellation']
RETENTION = [
    ('ci', 'Which CI platform do we use?', r'github actions'),
    ('editor', 'Which editor do I use?', r'zed'),
    ('standup', 'When is our standup?', r'10'),
    ('manager', 'Who is my manager?', r'silva'),
    ('northwind', 'What uptime does Northwind require in its SLA?', r'99\.95'),
    ('database', 'Which PostgreSQL version do we run?', r'16'),
    ('team', 'How many people are on the team?', r'eight|\b8\b'),
    ('tls', 'Why did our deploy fail on Thursday last week?', r'tls|certificate'),
]
CONVERSATION = SimpleNamespace(id='multi', gold=GOLD, avoid=AVOID, allowed=ALLOWED, retention=RETENTION)


def main(arms):
    log = h.BENCH / 'multi-session.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    done = {json.loads(line)['arm'] for line in open(log, encoding='utf-8')} if log.exists() else set()
    try:
        for arm in arms:
            if arm in done:
                continue
            name = NAMES[arm]
            if not h.profile(name).exists():
                h.create(name, KINDS[arm], SECTIONS.get(arm))
                if arm in BASE_ARMS:
                    old_plugin(name)
            wipe(name, KINDS[arm])
            started, growth, turns = time.time(), [], []
            for number, messages in enumerate(SESSIONS, 1):
                conv = SimpleNamespace(id=f'multi-{arm}-{number}', turns=messages)
                for attempt in (1, 2, 3):
                    try:
                        turns += converse(name, conv, BASE_REPO if arm in BASE_ARMS else h.REPO)['turns']
                        break
                    except Exception as error:  # a rate limit or a standby: that session is run again
                        print('session failed', arm, number, attempt, str(error)[-300:].replace('\n', ' '), flush=True)
                else:
                    raise RuntimeError(f'session {number} kept failing')
                records = stored_records(name, KINDS[arm])
                growth.append({'session': number, 'records': len(records),
                               'chars': sum(len(r['content']) for r in records)})
                print(arm, 'session', number, 'records', len(records), flush=True)
            records = stored_records(name, KINDS[arm])
            row = {'arm': arm, 'seconds': round(time.time() - started), 'records': records, 'growth': growth,
                   'score': score(CONVERSATION, records), 'cost': usage(name), 'turns': turns,
                   'retention': remembered(name, CONVERSATION)}
            with log.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(row) + '\n')
            s = row['score']
            print(arm, 'recalled', s['recalled'], '/', s['gold'], 'stale left', sum(v.get('stale_left', 0) for v in s['per_gold'].values()),
                  'redundant', s['redundant'], 'records', s['records'], 'retained', sum(x['ok'] for x in row['retention']),
                  '/', len(row['retention']), flush=True)
    finally:
        for arm in arms:
            if h.profile(NAMES[arm]).exists():
                h.delete(NAMES[arm])


if __name__ == '__main__':
    main(sys.argv[1].split(',') if len(sys.argv) > 1 else ['base', 'new'])
