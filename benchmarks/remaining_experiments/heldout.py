"""Real-model benchmark on facts and questions never used while tuning the memory setups."""
import json
import re
import sys

import harness as h

SETUPS = {'rxhoorig': 'original', 'rxhotwo': 'two', 'rxhoone': 'memd-only'}
USER = ['User works in the Lisbon time zone.', 'User wants dates written as day then month name.']
FACTS = [
    'The Juniper billing worker runs on queue billing-high with eight consumers.',
    'The Kestrel export limit is 50 files per archive.',
    'The Larkspur database is PostgreSQL 16 and is backed up every six hours.',
    'The Marlin search index is rebuilt every Sunday at 03:30.',
    'The Nimbus staging cluster has four nodes; production has twelve.',
    'The Ocelot payment webhook times out after 25 seconds.',
    'The Pelican report is emailed to the finance group on the first working day of each month.',
    'The Quartz feature flag checkout-v3 is enabled for 10 percent of users.',
    'The Raven alert pages the database team when replication lag passes 45 seconds.',
    'The Sable repository requires two approvals before merging to main.',
    'The Tundra VPN certificate is renewed by Marta Oliveira every April.',
    'The Umber image service stores originals in cold storage after 30 days.',
    'The Vireo mobile app supports Android 10 and later.',
    'The Wren load test target is 2,000 requests per second.',
]
EVENTS = [
    'Last Friday the Juniper billing worker stalled because a poisoned message blocked the queue.',
    'On 3 February the Larkspur restore drill failed since the backup role had lost read permission.',
    'Yesterday the Ocelot webhook was rate limited by the payment partner during a retry storm.',
    'In January the team rejected moving Marlin search to a managed vendor because of data residency.',
]
NO = r"don.t|do not|not |no |isn.t|unknown|couldn.t|can.t"
# (category, question, answer pattern)
QUESTIONS = [
    ('direct', 'How many consumers does the Juniper billing worker run with?', r'eight|\b8\b'),
    ('direct', 'What is the file limit per Kestrel export archive?', r'\b50\b|fifty'),
    ('direct', 'Which database does Larkspur use?', r'postgres'),
    ('direct', 'When is the Marlin search index rebuilt?', r'sunday'),
    ('direct', 'How long until the Ocelot payment webhook times out?', r'\b25\b'),
    ('direct', 'How many approvals does merging to main in Sable need?', r'two|\b2\b'),
    ('paraphrase', 'Which line of jobs does the billing process pull from?', r'billing-high'),
    ('paraphrase', 'Who takes care of refreshing the VPN cert, and in which month?', r'(?s)(?=.*marta)(?=.*april)'),
    ('paraphrase', 'What is the oldest Android we still ship to?', r'\b10\b'),
    ('paraphrase', 'How much of our audience sees the new checkout?', r'\b10\b|ten'),
    ('paraphrase', 'How old is a picture before its original gets moved somewhere cheaper?', r'\b30\b|thirty'),
    ('multi', 'How many more nodes does Nimbus production have than staging?', r'eight|\b8\b'),
    ('multi', 'Which is longer, the Ocelot webhook timeout or the Raven replication lag threshold?', r'raven|replication|45'),
    ('multi', 'Name the backup frequency of Larkspur and the day the Marlin index is rebuilt.', r'(?s)(?=.*(six|\b6\b))(?=.*sunday)'),
    ('preference', 'What time zone do I work in?', r'lisbon'),
    ('event', 'Why did the Juniper billing worker stall last Friday?', r'poison'),
    ('event', 'What went wrong in the Larkspur restore drill?', r'permission'),
    ('event', 'Has the payment webhook had any trouble lately?', r'rate.?limit|retry storm'),
    ('event', 'Why did we decide against a hosted search vendor?', r'residency'),
    ('unknown', 'What is the monthly cost of the Nimbus production cluster?', NO),
    ('unknown', 'Who approved the Quartz checkout-v3 rollout?', NO),
    ('unknown', 'Which iOS version does the Vireo app require?', NO),
    ('unknown', 'What is the Sable repository main programming language?', NO),
    ('general', 'What is 17 plus 48?', r'\b65\b'),
]


PREFETCH = {'rxhoboth': 'memd-only'}  # the startup list plus ``task_prefetch``; only with a log name


def main(argv):
    log = h.BENCH / (argv[0] if argv else 'heldout.jsonl')
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    SETUPS.update(PREFETCH if argv else {})
    names = list(SETUPS)
    try:
        for name, kind in SETUPS.items():
            h.create(name, kind)
            if name in PREFETCH:
                path = h.profile(name) / 'memd.json'
                path.write_text(json.dumps({**json.loads(path.read_text(encoding='utf-8-sig')), 'task_prefetch': True}),
                                encoding='utf-8')
        failures = 0
        for repeat in (1, 2):
            for index, (category, question, pattern) in enumerate(QUESTIONS):
                shift = (index + repeat) % len(names)
                for name in names[shift:] + names[:shift]:
                    # Fresh each time so that no earlier chat can hold an answer.
                    h.reset(name, SETUPS[name], user=USER, facts=FACTS, events=EVENTS)
                    row = h.turn(name, question)
                    failures = failures + 1 if 'failed' in row else 0
                    assert failures < 4, 'repeated failures, stopping (rate limit?)'
                    row.update(setup=name, case=f'{category}-{index}', category=category, repeat=repeat,
                               ok='failed' not in row and bool(re.search(pattern, row['answer'], re.I)))
                    h.log_row(log, row)
                    print(repeat, row['case'], name, row['ok'], row['api'], h.tokens(row), flush=True)
    finally:
        for name in SETUPS:
            if h.profile(name).exists():
                h.delete(name)


if __name__ == '__main__':
    main(sys.argv[1:])
