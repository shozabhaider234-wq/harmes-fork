"""Follow-up to subagents.py: three parallel subagents with the one-shot child limit raised, and whether a
subagent gets the memory list when memd access for subagents is off."""
import json
import re
from contextlib import closing

import harness as h
import subagents as base

SETUPS = {'rxsbtwooff': ('two', False), 'rxsbtwoon': ('two', True), 'rxsboneoff': ('memd-only', False),
          'rxsboneon': ('memd-only', True)}
CASES = [case for case in base.CASES if case[0] in ('fact', 'batch')]


def child_prompt_has_facts(name, parent):
    """Whether any child session of this turn was started with the seeded facts in its system prompt."""
    with closing(h._db(name)) as db:
        rows = db.execute('SELECT system_prompt FROM sessions WHERE parent_session_id IS NOT NULL').fetchall()
    return {'children': len(rows), 'with_facts': sum('dead letter queue' in (r[0] or '') for r in rows),
            'prompts_stored': sum(bool(r[0]) for r in rows)}


def main():
    log = h.BENCH / 'subagents-followup.jsonl'
    assert not log.exists()
    for name, (kind, enabled) in SETUPS.items():
        delegation = {'oneshot_max_children': 3}
        if enabled:
            delegation['memd'] = {'enabled': True}
        h.create(name, kind, {'delegation': delegation})
    try:
        for repeat in (1, 2):
            for key, question, pattern in CASES:
                for name, (kind, _) in SETUPS.items():
                    h.reset(name, kind, facts=base.FACTS, events=[base.EVENT])
                    row = h.turn(name, question, toolsets='memory,session_search,delegation')
                    delegated = ' '.join(c for c in row['calls'] if c.startswith('delegate_task'))
                    row.update(setup=name, case=key, repeat=repeat,
                               children=child_prompt_has_facts(name, row.get('session')),
                               child_used_memd=sum(c.startswith('memd_memory') for c in row.get('child_calls', [])),
                               leaked=bool(key == 'fact' and re.search(pattern, delegated, re.I)),
                               ok=bool(re.search(pattern, ' '.join(row.get('child_answers', [])), re.I | re.S)))
                    h.log_row(log, row)
                    print(repeat, key, name, row['ok'], h.tokens(row), row['children'], 'memd calls',
                          row['child_used_memd'], flush=True)
    finally:
        for name in SETUPS:
            h.delete(name)


if __name__ == '__main__':
    main()
