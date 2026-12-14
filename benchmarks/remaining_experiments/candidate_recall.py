"""Candidate retrieval recall for the reconciling review: is the stored memory a new statement changes among those
the reviewer is shown? No model calls. Real daemon and embedding model; the "latest writes" tier is off, so only
search finds the target. The target sits among distractors, many about the same subjects.

usage: python candidate_recall.py [sweep]      ("sweep" also compares candidate limits and search depths)
"""
import functools
import json
import subprocess
import sys
from pathlib import Path

import harness as h

PROFILE = 'rxcand'
# (target store, stored memory, a later statement that changes or repeats it, in other words)
CASES = [
    ('user', 'The user works at Microsoft.', 'I handed in my badge at Redmond and started at Google on Monday.'),
    ('user', 'The user lives in Lisbon.', "We've got the keys to the new flat in Ghent, finally unpacked."),
    ('user', 'The user does not eat meat.', 'Had a steak last night and I think I am back to being an omnivore.'),
    ('user', 'The user takes the metro to the office.', 'I bought an e-bike, so no more trains underground for me.'),
    ('user', 'The user is married to Sam.', 'Sam and I finalised the divorce in March.'),
    ('user', 'The user wants answers as bullet points.', 'Write to me in flowing paragraphs, lists tire me out.'),
    ('memory', 'The main datastore is PostgreSQL.', 'We cut over to CockroachDB over the weekend.'),
    ('memory', 'Deploys go out on Thursday afternoons.', 'Shipping happens Monday mornings these days.'),
    ('memory', 'The project budget is $18,000.', 'Finance signed off on 21k for the whole thing.'),
    ('memory', 'Priyanka leads the payments team.', 'Payments reports to Tomas since Priyanka moved to risk.'),
    ('memory', 'Tickets are tracked in Jira.', 'Everyone files bugs in Linear now.'),
    ('memory', 'The API is written in Express.', 'The Node server is gone, requests hit a Go binary.'),
    ('memory', 'The office closes at 6 pm.', 'Building access now ends at 20:00.'),
    ('memory', 'The wifi password rotates quarterly.', 'IT will change the wireless credentials every month from here on.'),
    ('memory', 'The client contact is Mr Okafor.', 'Send everything to Dana Wirth at the customer from now on.'),
    ('memory', 'Logs are kept for 30 days.', 'Compliance wants a year of retention on all log data.'),
    ('memory', 'The mobile app supports Android 9 and later.', 'We dropped anything older than Android 12.'),
    ('memory', 'Standup is held in room Amazonas.', 'The daily sync is remote only, nobody books a room any more.'),
    ('memory', 'The printer is on the second floor.', 'Facilities carried the printer down to reception.'),
    ('memory', 'Release notes are written by Aiko.', 'Aiko handed the changelog duty to me.'),
]
_THINGS = ('billing', 'search', 'auth', 'email', 'analytics', 'storage', 'chat', 'maps', 'exports', 'imports')
_FACTS = ('The {t} service is owned by team {n}.', 'The {t} dashboard refreshes every {n} minutes.',
          'The {t} queue is drained by {n} workers.', 'Alerts for {t} page the on-call after {n} errors.',
          'The {t} database is backed up every {n} hours.', 'The {t} API is rate limited to {n}0 requests a second.',
          'The {t} runbook has {n} steps.', 'The {t} budget line is {n},000 dollars.',
          'The {t} meeting is on the {n}th of each month.', 'The {t} vendor contract runs for {n} years.',
          'The user reviews {t} changes within {n} days.', 'The user spends {n} hours a week on {t}.')
DISTRACTORS = [(('user' if f.startswith('The user') else 'memory'), f.format(t=t, n=n + 2))
               for n, t in enumerate(_THINGS) for f in _FACTS]
_CHATTER = ['Can you explain eventual consistency?', 'What is 12 times 31?', 'Thanks, that helps a lot.',
            'Draft a short note to the team about the holidays.']


def measure(home):
    h._bind(home)
    from agent import review_reconcile
    from plugins.memory import load_memory_provider
    provider = load_memory_provider('hermes-memd')
    provider.initialize('recall', hermes_home=Path(home), agent_context='primary')
    store = provider.create_native_store(memory_enabled=True, user_profile_enabled=True,
                                         memory_char_limit=10**6, user_char_limit=10**6, write_checks=False)
    store.load_from_disk()
    for target, text in [*DISTRACTORS, *[(t, old) for t, old, _ in CASES]]:
        assert store.add(target, text)['success']
    search = functools.partial(type(store).reconcile_candidates, store, recent=0)
    store.reconcile_candidates = search

    def shown(messages):
        talk = [{'role': 'user', 'content': text} for text in messages]
        return [r['content'] for r in review_reconcile.prepare(store, talk).memories.values()]

    out = {'stored': len(DISTRACTORS) + len(CASES), 'cases': len(CASES)}
    single = [shown([new]) for _, _, new in CASES]
    out['one_message'] = sum(old in got for got, (_, old, _) in zip(single, CASES))
    out['one_message_top10'] = sum(old in got[:10] for got, (_, old, _) in zip(single, CASES))
    # A review batch: one changing statement among four ordinary messages.
    batched = [shown([*_CHATTER[:2], new, *_CHATTER[2:]]) for _, _, new in CASES]
    out['batch_of_five'] = sum(old in got for got, (_, old, _) in zip(batched, CASES))
    # Five changing statements in one batch, which share the candidate budget.
    groups = [CASES[i:i + 5] for i in range(0, len(CASES), 5)]
    out['five_changes'] = sum(old in shown([new for _, _, new in group]) for group in groups for _, old, _ in group)
    # For contrast: the whole batch searched as one text.
    queries = review_reconcile._queries
    review_reconcile._queries = lambda texts: [' '.join(texts)]
    out['five_changes_one_query'] = sum(old in shown([new for _, _, new in group]) for group in groups
                                        for _, old, _ in group)
    out['missed_one_message'] = [old for got, (_, old, _) in zip(single, CASES) if old not in got]
    out['mean_candidates'] = round(sum(map(len, single)) / len(single), 1)
    if len(sys.argv) > 1:  # how recall and the candidate text grow with a deeper search
        review_reconcile._queries = queries
        for limit, depth in ((40, 6), (40, 20), (60, 10), (60, 20), (80, 20)):
            review_reconcile.CANDIDATE_LIMIT = limit
            store.reconcile_candidates = functools.partial(search, per_query=depth)
            single = [shown([new]) for _, _, new in CASES]
            five = [(shown([new for _, _, new in group]), group) for group in groups]
            out[f'limit_{limit}_depth_{depth}'] = [sum(old in got for got, (_, old, _) in zip(single, CASES)),
                                     sum(old in got for got, group in five for _, old, _ in group),
                                     round(sum(len(t) for got in single for t in got) / len(single)),
                                     round(sum(len(t) for got, _ in five for t in got) / len(five))]
    provider.shutdown()
    print('@@' + json.dumps(out))


def main():
    h.create(PROFILE, 'two')
    try:
        done = subprocess.run([h.venv_python(), '-I', '-c',
                               f'import sys; sys.path.insert(0, {str(Path(__file__).parent)!r}); '
                               f'import candidate_recall as c; sys.argv += {sys.argv[1:]!r}; '
                               f'c.measure({str(h.profile(PROFILE))!r})'],
                              capture_output=True, text=True, encoding='utf-8', timeout=600)
        print(done.stdout.split('@@', 1)[1] if '@@' in done.stdout else (done.stdout + done.stderr)[-3000:])
    finally:
        h.delete(PROFILE)


if __name__ == '__main__':
    main()
