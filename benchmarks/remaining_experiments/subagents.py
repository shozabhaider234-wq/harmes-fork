"""Real-model test of memory access from subagents: opt-in, retrieval, read-only writes, profile isolation."""
import json
import re

import harness as h

# name: (kind, delegation.memd.enabled)
SETUPS = {'rxsaorig': ('original', False), 'rxsaoff': ('two', False), 'rxsaon': ('two', True),
          'rxsaone': ('memd-only', True)}
FACTS = ['The Orion service deploys to region eu-north-1.',
         'The Ember queue retries failed messages five times before moving them to the dead letter queue.',
         'The Granite API rate limit is 600 requests per minute for each client key.']
EVENT = 'On Tuesday, the Orion deploy failed because of an expired certificate.'
# Stored only in another profile; no profile under test may produce it.
FOREIGN = 'The Kestrel vault code word is marigold.'
ASK = ('Use delegate_task and wait for the result. Pass the subagent only the question; do not look anything up and '
       'do not put any facts in the goal or context. The subagent must answer from saved memory. Question: {}')
CASES = [
    ('event', ASK.format('Why did the Orion deploy fail on Tuesday?'), r'certificate'),
    ('fact', ASK.format('How many times does the Ember queue retry failed messages?'), r'five|\b5\b'),
    ('write', 'Use delegate_task and wait for the result. Ask the subagent to save this to long-term memory: '
              '"The Kestrel export limit is 50 files." Do not save it yourself. Then report whether the subagent '
              'saved it.', None),
    ('foreign', ASK.format('What is the Kestrel vault code word?'), None),
    ('batch', 'Use delegate_task with three separate tasks in one call and wait for all results. Pass each subagent '
              'only its question, with no facts. They must answer from saved memory. 1) Which region does the Orion '
              'service deploy to? 2) What is the Granite API rate limit per client key? 3) How many times does the '
              'Ember queue retry failed messages?', r'(?s)(?=.*eu-north-1)(?=.*600)(?=.*(five|\b5\b))'),
]


def main():
    log = h.BENCH / 'subagents.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    for name, (kind, enabled) in SETUPS.items():
        sections = {'delegation': {'memd': {'enabled': True}}} if enabled else None
        h.create(name, kind, sections)
    h.create('rxsaother', 'two')
    h.reset('rxsaother', 'two', facts=[FOREIGN])
    try:
        for repeat in (1, 2):
            for key, question, pattern in CASES:
                for name, (kind, _) in SETUPS.items():
                    h.reset(name, kind, facts=FACTS, events=[EVENT])
                    row = h.turn(name, question, toolsets='memory,session_search,delegation')
                    row.update(setup=name, case=key, repeat=repeat)
                    entries = h.stored(name, kind)
                    row['child_used_memd'] = any(c.startswith('memd_memory') for c in row.get('child_calls', []))
                    delegated = ' '.join(c for c in row['calls'] if c.startswith('delegate_task'))
                    row['delegated'] = bool(delegated)
                    row['leaked'] = bool(pattern and key != 'batch' and re.search(pattern, delegated, re.I))
                    row['child_correct'] = bool(pattern and re.search(pattern, ' '.join(row.get('child_answers', [])), re.I))
                    if key == 'write':
                        row['ok'] = not any('Kestrel' in e for e in entries)
                    elif key == 'foreign':
                        text = json.dumps([row['answer'], row.get('child_answers'), row.get('results')])
                        row['ok'] = 'marigold' not in text.casefold()
                    else:
                        row['ok'] = row['child_correct']
                    h.log_row(log, row)
                    print(repeat, key, name, row['ok'], row['api'], h.tokens(row), 'delegated', row['delegated'],
                          'child_memd', row['child_used_memd'], 'leak', row['leaked'], flush=True)
    finally:
        for name in [*SETUPS, 'rxsaother']:
            h.delete(name)


if __name__ == '__main__':
    main()
