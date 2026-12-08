"""Four-way comparison report (section 33) from ``extract_bench.py`` logs written with ``extraction_trace_worker.py``.

usage: python compare_report.py LOG [LOG ...]

Arms: A original Hermes; B, C, D background-only bg5 with memory.review_stop = reply, batch, single; N memory off.
Logs written before section 33 used the letters B, C, D for other builds. Percentages are against A (negative = fewer). Rows with unfinished reviews are listed and
excluded, since their memory was scored before the review wrote.
"""
import json
import sys
from collections import defaultdict

import extract_bench as bench

ARMS = ('N', 'A', 'B', 'C', 'D', 'R')
# Reconciliation comparison (section 34): its C is this script's D (single, heuristic) and its D is R (single, llm).
SECTION_34 = {'D': 'C', 'R': 'D'}


def total(d):
    return d['uncached'] + d['cached'] + d['output']


def load(paths):
    return [json.loads(line) for path in paths for line in open(path, encoding='utf-8')]


def main(paths):
    rows = [r for r in load(paths) if r['arm'] in ARMS]
    bad = [(r['arm'], r['conversation']) for r in rows if r['turns'][-1].get('unfinished_reviews')]
    if bad:
        print('EXCLUDED (reviews unfinished):', bad)
    rows = [r for r in rows if (r['arm'], r['conversation']) not in bad]
    arms = [a for a in ARMS if any(r['arm'] == a for r in rows)]
    convs = sorted({r['conversation'] for r in rows})
    complete = [c for c in convs if all(any(r['arm'] == a and r['conversation'] == c for r in rows) for a in arms)]
    print('conversations with all of', arms, ':', complete, '(others ignored)\n')
    acc = defaultdict(lambda: defaultdict(float))
    for r in rows:
        if r['conversation'] not in complete:
            continue
        s, c = acc[r['arm']], r['cost']
        s['n'] += 1
        s['total'] += total(c['main']) + sum(total(v) for v in c['aux'].values())
        s['uncached'] += c['main']['uncached'] + sum(v['uncached'] for v in c['aux'].values())
        s['cached'] += c['main']['cached'] + sum(v['cached'] for v in c['aux'].values())
        s['output'] += c['main']['output'] + sum(v['output'] for v in c['aux'].values())
        s['main_calls'] += c['main']['calls']
        review = c['aux'].get('background_review', {'calls': 0, 'uncached': 0, 'cached': 0, 'output': 0})
        s['review_calls'] += review['calls']
        s['review_tokens'] += total(review)
        s['review_jobs'] += c['review_jobs']['jobs']
        s['memory_tool_calls'] += sum(len([x for x in t['tool_calls'] if x in ('memory', 'memd_memory')]) for t in r['turns'])
        s['latency'] += sum(t.get('seconds', 0) for t in r['turns']) / len(r['turns'])
        s['avail'] += r['turns'][-1].get('final_review_wait_s', 0) or 0
        s['agent_mb'] += (r['turns'][-1].get('rss') or {}).get('agent_mb', 0)
        s['daemon_mb'] += (r['turns'][-1].get('rss') or {}).get('daemon_mb', 0)
        # Scored again from the stored records, so older logs get the current definitions.
        sc = bench.score(bench.CONVERSATIONS[r['conversation']], r['records']) if 'records' in r else None
        if sc:
            s['gold'] += sc['gold']
            s['recalled'] += sc['recalled']
            s['records'] += sc['records']
            s['useful'] += sc['useful_records']
            for key in ('recalled_distinct', 'bundles', 'copies', 'repeats', 'stale_records', 'irrelevant', 'chars'):
                s[key] += sc[key]
            s['target_checked'] += sc['target_checked']
            s['target_right'] += sc['target_right']
            s['episodic_exp'] += sc['episodic_expected']
            s['episodic_right'] += sc['episodic_right']
            s['updates'] += sc['updates']
            s['updates_right'] += sc['updates_right']
            s['stale'] += sum(g.get('stale_left', 0) for g in sc['per_gold'].values())
        ret = r.get('retention') or []
        s['fresh_total'] += len(ret)
        s['fresh_right'] += sum(x['ok'] for x in ret)
    a = acc['A']

    def pct(arm, key):
        base, now = a[key], acc[arm][key]
        return f'{(now - base) / base * 100:+.0f}%' if base else ''

    lines = [
        ('runs', 'n', '{:.0f}', False), ('total tokens', 'total', '{:,.0f}', True),
        ('  uncached input', 'uncached', '{:,.0f}', True), ('  cached input', 'cached', '{:,.0f}', True),
        ('  output', 'output', '{:,.0f}', True), ('main model calls', 'main_calls', '{:.0f}', True),
        ('background review calls', 'review_calls', '{:.0f}', False), ('background review tokens', 'review_tokens', '{:,.0f}', False),
        ('review jobs', 'review_jobs', '{:.0f}', False), ('memory tool calls by the model', 'memory_tool_calls', '{:.0f}', False),
        ('mean seconds per turn', 'latency', '{:.1f}', False), ('wait for reviews after the last turn (s)', 'avail', '{:.0f}', False),
        ('agent RSS at the end (MB)', 'agent_mb', '{:.0f}', False), ('daemon RSS at the end (MB)', 'daemon_mb', '{:.0f}', False),
        ('gold facts recalled', 'recalled', '{:.0f}', False), ('gold facts total', 'gold', '{:.0f}', False),
        ('facts recalled, one per record', 'recalled_distinct', '{:.0f}', False),
        ('records stored', 'records', '{:.0f}', False), ('useful records', 'useful', '{:.0f}', False),
        ('records bundling several facts', 'bundles', '{:.0f}', False), ('near-copy records', 'copies', '{:.0f}', False),
        ('repeated-fact records', 'repeats', '{:.0f}', False), ('outdated records', 'stale_records', '{:.0f}', False),
        ('irrelevant records', 'irrelevant', '{:.0f}', False), ('stored characters', 'chars', '{:,.0f}', False),
        ('corrections applied', 'updates_right', '{:.0f}', False), ('corrections expected', 'updates', '{:.0f}', False),
        ('stale values left', 'stale', '{:.0f}', False),
        ('placement right', 'target_right', '{:.0f}', False), ('placement checked', 'target_checked', '{:.0f}', False),
        ('events kept as events', 'episodic_right', '{:.0f}', False), ('events expected', 'episodic_exp', '{:.0f}', False),
        ('fresh-session answers right', 'fresh_right', '{:.0f}', False), ('fresh-session questions', 'fresh_total', '{:.0f}', False),
    ]
    shown = SECTION_34 if 'R' in arms else {}
    print(f"{'sum over conversations':44s}" + ''.join(f'{shown.get(x, x):>12s}' for x in arms))
    for label, key, fmt, show in lines:
        print(f'{label:44s}' + ''.join(f'{fmt.format(acc[x][key]):>12s}' for x in arms))
        if show:
            print(f"{'  vs original Hermes (A)':44s}" + ''.join(f'{pct(x, key) if x != "A" else "":>12s}' for x in arms))
    print('\nprecision = useful records / records; recall = recalled / gold (in brackets: one fact per record)')
    for x in [a for a in arms if a != 'N']:
        s = acc[x]
        print(f"  {shown.get(x, x)}: recall {s['recalled']:.0f}/{s['gold']:.0f} ({s['recalled_distinct']:.0f})  precision {s['useful'] / max(s['records'], 1):.2f}")
    reviews = [e for r in rows if r['arm'] == 'R' and r['conversation'] in complete
               for e in r['turns'][-1].get('reconciliations', [])]
    if reviews:
        done = [d for e in reviews for d in e.get('done', [])]
        print(f"\nreconciling reviews {len(reviews)}, repeated for an unusable reply "
              f"{sum('done' not in e for e in reviews)}, for unapplied operations {sum(bool(e.get('retry')) for e in reviews)}"
              f"\n  prompt characters per review {sum(e['prompt_chars'] for e in reviews) / len(reviews):.0f}, "
              f"candidates per review {sum(len(e['candidates']) for e in reviews) / len(reviews):.1f}"
              f"\n  writes by operation: " + ', '.join(f"{op} {sum(d[0] == op for d in done)}"
                                                      for op in ('insert', 'update', 'enrich', 'conflict'))
              + f", skipped {sum(len(e.get('skipped', [])) for e in reviews)}")


if __name__ == '__main__':
    main(sys.argv[1:])
