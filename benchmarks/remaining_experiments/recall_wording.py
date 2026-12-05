"""Real model, one-tool mode: would a tighter ``memd_memory`` wording stop searches for listed facts without
losing the searches that past events need? Facts and questions are new: the held-out set showed the problem.

usage: python recall_wording.py
"""
import re
from pathlib import Path

import harness as h

SETUPS = ('rxwordold', 'rxwordnew')
# The wording that was tried (and not kept), put into the "new" profile's plugin copy: (current, tried).
TRIED = (
    ('without calling anything. Save',
     'without calling anything, also when the question words a listed fact differently; never search to "\n'
     '            "confirm what is listed. Save'),
    ('"description":"A question about a past event, fact or decision is a recall request. history searches only chat '
     'transcripts; source inspects a source_ref."}',
     '"description":"recall is for a past event or decision that the startup list does not hold; a listed fact needs no call. '
     'history searches only chat transcripts; source inspects a source_ref."}'),
)
USER = ['User works in the Nairobi time zone.', 'User prefers metric units.']
FACTS = [
    'The Bramble ingest service reads from topic orders-raw with six partitions per region.',
    'The Cinder invoice export is capped at 200 rows per page.',
    'The Dapple analytics store is ClickHouse 24 and snapshots run every four hours.',
    'The Elm cache is flushed automatically every Wednesday at 23:00.',
    'The Fennel sandbox has two workers; the live fleet has nine.',
    'The Gorse login endpoint locks an account after 7 failed attempts.',
    'The Heron digest is sent to the support leads every second Monday.',
    'The Ibis dark-mode flag is on for 35 percent of accounts.',
    'The Jasper pager calls the network team when packet loss exceeds 3 percent.',
    'The Kelp monorepo needs a passing smoke suite before any release tag.',
    'The Linden signing key is rotated by Priya Nand each September.',
    'The Moss video service deletes raw uploads after 45 days.',
]
EVENTS = [
    'Last Tuesday the Bramble ingest service fell behind because one partition leader was restarting in a loop.',
    'On 12 March the Dapple snapshot failed because the target volume was full.',
    'In February the team decided against replacing the Elm cache with a hosted product because of latency.',
    'Two weeks ago the Gorse login endpoint was blocked by an expired upstream certificate.',
]
NO = r"don.t|do not|not |no |isn.t|unknown|couldn.t|can.t"
QUESTIONS = [
    ('direct', 'How many rows per page does the Cinder invoice export allow?', r'\b200\b'),
    ('direct', 'Which analytics store does Dapple use?', r'clickhouse'),
    ('direct', 'After how many failed attempts does Gorse lock an account?', r'\b7\b|seven'),
    ('paraphrase', 'Where does the order intake pipeline pull its messages from?', r'orders-raw'),
    ('paraphrase', 'Who looks after swapping the signing credential, and when in the year?', r'(?s)(?=.*priya)(?=.*sep)'),
    ('paraphrase', 'How long do we hang on to unprocessed video before it is gone?', r'\b45\b'),
    ('paraphrase', 'What share of people currently see the dark theme?', r'\b35\b'),
    ('paraphrase', 'How bad does network dropping have to get before someone is woken up?', r'\b3\b|three'),
    ('paraphrase', 'What has to be green before we can cut a version?', r'smoke'),
    ('paraphrase', 'On which evening does the cached data get wiped?', r'wednesday'),
    ('paraphrase', 'How much bigger is the production fleet than the test one?', r'\b7\b|seven|\b9\b|nine'),
    ('paraphrase', 'Which people receive the fortnightly summary mail?', r'support'),
    ('event', 'Why did order ingestion lag last Tuesday?', r'restart|partition leader'),
    ('event', 'What broke the March snapshot of the analytics store?', r'full'),
    ('event', 'Why did we not move to a hosted cache?', r'latency'),
    ('event', 'Has the login endpoint had problems recently?', r'certificate'),
    ('unknown', 'Who approved the dark-mode rollout?', NO),
    ('unknown', 'What does the Dapple store cost each month?', NO),
]


def main():
    log = h.BENCH / 'recall-wording.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    try:
        for name in SETUPS:
            h.create(name, 'memd-only')
        bridge = h.profile('rxwordnew') / 'plugins' / 'hermes-memd' / 'hermes_bridge.py'
        text = bridge.read_text(encoding='utf-8')
        for current, tried in TRIED:
            assert text.count(current) == 1, current[:60]
            text = text.replace(current, tried)
        bridge.write_text(text, encoding='utf-8')
        failures = 0
        for repeat in (1, 2):
            for index, (category, question, pattern) in enumerate(QUESTIONS):
                shift = (index + repeat) % 2
                for name in SETUPS[shift:] + SETUPS[:shift]:
                    h.reset(name, 'memd-only', user=USER, facts=FACTS, events=EVENTS)
                    row = h.turn(name, question)
                    failures = failures + 1 if 'failed' in row else 0
                    assert failures < 4, 'repeated failures, stopping (rate limit?)'
                    row.update(setup=name, case=f'{category}-{index}', category=category, repeat=repeat,
                               ok='failed' not in row and bool(re.search(pattern, row['answer'], re.I)))
                    h.log_row(log, row)
                    print(repeat, row['case'], name, row['ok'], row['api'], len(row['calls']), h.tokens(row), flush=True)
    finally:
        for name in SETUPS:
            if h.profile(name).exists():
                h.delete(name)


if __name__ == '__main__':
    main()
