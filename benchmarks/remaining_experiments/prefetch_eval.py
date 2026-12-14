"""Real model: memories attached to the message against the model deciding to search.

Four setups, all memd, each question in a fresh profile. Facts and questions are new (the prefetch cut-off was
calibrated on the earlier sets).

usage: python prefetch_eval.py
"""
import json
import re

import harness as h

# name: (harness kind, task_prefetch)
SETUPS = {'rxpfsearch': ('two', False), 'rxpfattach': ('two', True),
          'rxpflist': ('memd-only', False), 'rxpfboth': ('memd-only', True)}
USER = ['User works in the Toronto time zone.', 'User likes answers without preamble.']
FACTS = [
    'The Alder mail relay retries bounced messages three times over six hours.',
    'The Basalt feature store refreshes customer features every twenty minutes.',
    'The Cedar report builder renders at most 80 pages per PDF.',
    'The Dune warehouse is Redshift and its snapshots are kept for 21 days.',
    'The Ferry deploy pipeline needs sign-off from the release captain, currently Tomas Ribeiro.',
    'The Gravel search cluster has seven data nodes and three coordinators.',
    'The Harbor token service issues credentials that expire after 55 minutes.',
    'The Inlet backup job copies the ledger to the Frankfurt site at 01:15.',
    'The Jetty chat widget is enabled for customers on the enterprise plan only.',
    'The Knoll metrics service drops samples older than 400 days.',
    'The Lagoon queue pages the integrations team when depth passes 9,000 jobs.',
    'The Mesa design system requires a screenshot test for every new component.',
]
EVENTS = [
    'Last Monday the Alder mail relay was blocklisted after a signup spam burst.',
    'On 5 April the Dune warehouse ran out of storage during quarter-end loading.',
    'In March the team rejected rewriting the Harbor token service in a new language because of audit cost.',
    'Three days ago the Inlet backup job failed when the Frankfurt site certificate lapsed.',
]
NO = r"don.t|do not|not |no |isn.t|unknown|couldn.t|can.t"
QUESTIONS = [
    ('direct', 'How many pages can a Cedar report PDF have at most?', r'\b80\b'),
    ('direct', 'How long are Dune warehouse snapshots kept?', r'\b21\b'),
    ('direct', 'After how many minutes do Harbor credentials expire?', r'\b55\b'),
    ('paraphrase', 'How persistent is our outgoing mail when it comes back undelivered?', r'(?s)(?=.*(three|\b3\b))(?=.*(six|\b6\b))'),
    ('paraphrase', 'Who has to approve before something ships through Ferry?', r'tomas|release captain'),
    ('paraphrase', 'Which tier of clients can see the live support bubble?', r'enterprise'),
    ('paraphrase', 'How big does the backlog get before the integrations people are woken?', r'9,?000'),
    ('paraphrase', 'What do I owe the design system when I add a widget to it?', r'screenshot'),
    ('paraphrase', 'How stale can the customer signals used by our models be?', r'twenty|\b20\b'),
    ('event', 'Why did our mail get blocked last Monday?', r'spam'),
    ('event', 'What went wrong during quarter-end loading in April?', r'storage|space'),
    ('event', 'Why did the nightly ledger copy fail recently?', r'certificate'),
    ('event', 'Why did we not rewrite the token service?', r'audit'),
    ('unknown', 'Who built the Gravel search cluster?', NO),
    ('unknown', 'What does the Knoll metrics service cost per year?', NO),
    ('general', 'What is 23 plus 19?', r'\b42\b'),
]


def main():
    log = h.BENCH / 'prefetch-eval.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    names = list(SETUPS)
    try:
        for name, (kind, prefetch) in SETUPS.items():
            h.create(name, kind)
            if prefetch:
                path = h.profile(name) / 'memd.json'
                config = json.loads(path.read_text(encoding='utf-8-sig'))
                path.write_text(json.dumps({**config, 'task_prefetch': True}), encoding='utf-8')
        failures = 0
        for repeat in (1, 2):
            for index, (category, question, pattern) in enumerate(QUESTIONS):
                shift = (index + repeat) % len(names)
                for name in names[shift:] + names[:shift]:
                    h.reset(name, SETUPS[name][0], user=USER, facts=FACTS, events=EVENTS)
                    row = h.turn(name, question)
                    failures = failures + 1 if 'failed' in row else 0
                    assert failures < 4, 'repeated failures, stopping (rate limit?)'
                    row.update(setup=name, case=f'{category}-{index}', category=category, repeat=repeat,
                               ok='failed' not in row and bool(re.search(pattern, row['answer'], re.I)))
                    row['attached'] = attached(name)
                    h.log_row(log, row)
                    print(repeat, row['case'], name, row['ok'], row['api'], len(row['calls']), h.tokens(row),
                          bool(row['attached']), flush=True)
    finally:
        for name in SETUPS:
            if h.profile(name).exists():
                h.delete(name)


def attached(name):
    """The prefetch text this turn carried, read from what was sent with the user message."""
    from contextlib import closing
    with closing(h._db(name)) as db:
        columns = [row[1] for row in db.execute('PRAGMA table_info(messages)')]
        if 'api_content' not in columns:
            return None
        rows = db.execute("SELECT api_content FROM messages WHERE role='user' AND api_content LIKE '%Memory matching this message%'").fetchall()
    return rows[-1][0].split('Memory matching this message', 1)[1][:600] if rows else ''


if __name__ == '__main__':
    main()
