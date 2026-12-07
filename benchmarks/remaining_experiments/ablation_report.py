"""Where the tokens of the memory arms go, from traced extraction runs (``extraction_trace_worker.py``).

usage: python ablation_report.py LOG [LOG ...]       (logs written with EXTRACT_LOG, several repeats are averaged)

Arms are compared with memory off on the same conversations. The extra tokens are split by operation:
  main loop, rounds of the conversation itself (the same in every arm)
  main loop, extra model calls (each re-reads the whole conversation so far, so its cost grows with the chat)
  background review (its own model calls and context)
  title generation and other auxiliary calls
Write-check replies are counted from the traced tool results.
"""
import json
import sys
from collections import defaultdict

import harness as h

ARMS = ('none', 'base+review', 'checks', 'selective', 'new', 'cur', 'bg1', 'bg3', 'bg5', 'bg8')
CHECK_WORDS = ('already stored', 'duplicate', 'warning', 'conflict', 'replaced', 'may disagree', 'similar')


def total(d):
    return d['uncached'] + d['cached'] + d['output']


def load(paths):
    rows = []
    for path in paths:
        rows += [dict(json.loads(line), log=path) for line in open(path, encoding='utf-8')]
    return rows


def main(paths):
    rows = load(paths)
    by = defaultdict(list)
    for r in rows:
        by[(r['arm'], r['conversation'])].append(r)
    convs = sorted({r['conversation'] for r in rows})
    runs = sorted({r['log'] for r in rows})
    print(f'logs {runs}; conversations {convs}\n')
    summary = {}
    for arm in ARMS:
        group = [r for c in convs for r in by.get((arm, c), [])]
        if not group:
            continue
        n = len(group)
        s = defaultdict(float)
        for r in group:
            cost = r['cost']
            s['main_calls'] += cost['main']['calls']
            s['main_tokens'] += total(cost['main'])
            s['uncached'] += cost['main']['uncached']
            s['output'] += cost['main']['output']
            for task, v in cost['aux'].items():
                key = 'review' if task == 'background_review' else 'other_aux'
                s[key + '_tokens'] += total(v)
                s[key + '_calls'] += v['calls']
            s['review_jobs'] += cost['review_jobs']['jobs']
            s['memory_calls'] += sum(len(t['tool_calls']) for t in r['turns'])
            s['turns'] += len(r['turns'])
            rounds_with_memory = 0
            reply_flags = 0
            for t in r['turns']:
                for step in t.get('steps', []):
                    names = [c[0] for c in step['calls']]
                    if any(x in ('memory', 'memd_memory') for x in names):
                        rounds_with_memory += 1
                    for _, _, result in step['calls']:
                        if any(w in result.lower() for w in CHECK_WORDS):
                            reply_flags += 1
            s['memory_rounds'] += rounds_with_memory
            s['check_replies'] += reply_flags
        summary[arm] = {k: v / n for k, v in s.items()} | {'runs': n}
    none = summary['none']
    print(f"{'per conversation, mean':36s}" + ''.join(f'{a:>14s}' for a in summary))
    lines = [
        ('runs', 'runs', '{:.0f}'), ('main model calls', 'main_calls', '{:.1f}'),
        ('memory tool calls', 'memory_calls', '{:.1f}'), ('rounds that called a memory tool', 'memory_rounds', '{:.1f}'),
        ('main tokens', 'main_tokens', '{:,.0f}'), ('  of which uncached input', 'uncached', '{:,.0f}'),
        ('background review calls', 'review_calls', '{:.1f}'), ('background review tokens', 'review_tokens', '{:,.0f}'),
        ('review jobs', 'review_jobs', '{:.1f}'), ('other auxiliary tokens (titles)', 'other_aux_tokens', '{:,.0f}'),
        ('replies that mention a write check', 'check_replies', '{:.1f}'),
    ]
    for label, key, fmt in lines:
        print(f'{label:36s}' + ''.join(f'{fmt.format(summary[a].get(key, 0)):>14s}' for a in summary))
    print('\nextra tokens over memory off, split by operation (mean per conversation)')
    per_call = none['main_tokens'] / none['main_calls']
    for arm, s in summary.items():
        if arm == 'none':
            continue
        extra_calls = s['main_calls'] - none['main_calls']
        extra_main = s['main_tokens'] - none['main_tokens']
        extra_review = s.get('review_tokens', 0)
        extra_aux = s.get('other_aux_tokens', 0) - none.get('other_aux_tokens', 0)
        all_extra = extra_main + extra_review + extra_aux
        # a round costs about the conversation read so far; the average round of the memory-off chat is the yardstick
        print(f"  {arm:12s} total {all_extra:+9,.0f} = main {extra_main:+9,.0f} ({extra_calls:+.1f} calls, "
              f"{s['main_tokens'] / s['main_calls']:,.0f} per call vs {per_call:,.0f} off) + review {extra_review:+9,.0f} "
              f"+ other {extra_aux:+7,.0f}")
    print('\nper turn, extra model calls over memory off, by turn number (mean over runs)')
    for arm in summary:
        if arm == 'none':
            continue
        extra = defaultdict(list)
        for c in convs:
            for r in by.get((arm, c), []):
                base = by[('none', c)][0]['turns']
                for t, b in zip(r['turns'], base):
                    extra[t['turn']].append((t.get('api_calls', 0) or 0) - (b.get('api_calls', 0) or 0))
        print(f'  {arm:12s}', ' '.join(f'{sum(v) / len(v):+.1f}' for _, v in sorted(extra.items())))
    split_by_turn(by, convs, summary)


def split_by_turn(by, convs, summary):
    """Extra main-loop tokens over memory off, per turn, split into turns where the model called a memory tool and
    turns where it did not (those pay only for the bigger prompt and tool list)."""
    print()
    print('main-loop extra tokens by kind of turn (mean per conversation)')
    for arm in summary:
        if arm == 'none':
            continue
        acc = defaultdict(float)
        runs = 0
        for c in convs:
            for r in by.get((arm, c), []):
                runs += 1
                base = by[('none', c)][0]['turns']
                for t, b in zip(r['turns'], base):
                    if 'cached' not in t:
                        continue
                    spent = t['uncached'] + t['cached'] + t['output']
                    free = b['uncached'] + b['cached'] + b['output']
                    kind = 'memory' if t['tool_calls'] else 'plain'
                    acc[kind + ' tokens'] += spent - free
                    acc[kind + ' turns'] += 1
                    acc[kind + ' calls'] += (t['api_calls'] or 0) - (b['api_calls'] or 0)
        if runs:
            print(f"  {arm:12s} turns with a memory call: {acc['memory turns'] / runs:.1f} turns, "
                  f"{acc['memory calls'] / runs:+.1f} calls, {acc['memory tokens'] / runs:+,.0f} tokens | "
                  f"other turns: {acc['plain turns'] / runs:.1f} turns, {acc['plain calls'] / runs:+.1f} calls, "
                  f"{acc['plain tokens'] / runs:+,.0f} tokens")


if __name__ == '__main__':
    main(sys.argv[1:])
