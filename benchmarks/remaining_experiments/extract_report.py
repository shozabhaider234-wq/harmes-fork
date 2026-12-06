"""Tables for the extraction-quality benchmark from its recorded rows.

usage: python extract_report.py [log.jsonl]      (default: the bench-tmp log); ``--records`` lists what was stored
"""
import json
import sys
from collections import defaultdict

import harness as h
from extraction_data import CONVERSATIONS
from extract_bench import score

ARMS = ('two', 'original', 'two+review', 'original+review', 'base', 'base+review', 'new')


def load(path):
    return [json.loads(line) for line in open(path, encoding='utf-8')]


def total(cost):
    main = cost['main']
    aux = sum(v['uncached'] + v['cached'] + v['output'] for v in cost['aux'].values())
    return main['uncached'] + main['cached'] + main['output'] + aux


def pct(a, b):
    return f'{100 * a / b:.0f}%' if b else 'n/a'


def main(path, records):
    rows = load(path)
    global ARMS
    ARMS = tuple(a for a in ARMS if any(r['arm'] == a for r in rows))
    by = {(r['arm'], r['conversation']): r for r in rows}
    conv_ids = sorted({r['conversation'] for r in rows})
    for r in rows:
        if 'records' in r:
            r['score'] = score(CONVERSATIONS[r['conversation']], r['records'])  # re-scored with the current rules
    print(f"{'metric':44s}" + ''.join(f'{a:>14s}' for a in ARMS))
    agg = {a: defaultdict(int) for a in ARMS}
    for a in ARMS:
        for c in conv_ids:
            for k, v in by[(a, c)]['score'].items():
                if isinstance(v, int):
                    agg[a][k] += v
            agg[a]['retained'] += sum(x['ok'] for x in by[(a, c)]['retention'])
            agg[a]['asked'] += len(by[(a, c)]['retention'])
    lines = [
        ('records stored', lambda s: s['records']),
        ('extraction recall (gold remembered)', lambda s: f"{s['recalled']}/{s['gold']} {pct(s['recalled'], s['gold'])}"),
        ('extraction precision (useful / stored)', lambda s: f"{s['useful_records']}/{s['records']} {pct(s['useful_records'], s['records'])}"),
        ('type: user vs project placement', lambda s: f"{s['target_right']}/{s['target_checked']} {pct(s['target_right'], s['target_checked'])}"),
        ('type: event kept as episodic', lambda s: f"{s['episodic_right']}/{s['episodic_expected']}"),
        ('correction: new value in, old value gone', lambda s: f"{s['updates_right']}/{s['updates']}"),
        ('duplicate rate (redundant records)', lambda s: f"{s['redundant']}/{s['records']} {pct(s['redundant'], s['records'])}"),
        ('pollution rate (matches do-not-store)', lambda s: f"{s['polluted']}/{s['records']} {pct(s['polluted'], s['records'])}"),
        ('retention in fresh sessions', lambda s: f"{s['retained']}/{s['asked']} {pct(s['retained'], s['asked'])}"),
    ]
    for label, fn in lines:
        print(f'{label:44s}' + ''.join(f'{fn(agg[a]):>14}' for a in ARMS))
    print('\nextraction token cost (conversation with memory minus the same conversation with memory off)')
    for c in conv_ids:
        base = total(by[('none', c)]['cost'])
        cells = []
        for a in ARMS:
            cost = by[(a, c)]['cost']
            cells.append(f"{a}: {total(cost) - base:+,d} tokens ({pct(total(cost) - base, base)}), model calls "
                         f"{cost['main']['calls'] - by[('none', c)]['cost']['main']['calls']:+d}, review jobs {cost['review_jobs']['jobs']}")
        print(f'  conversation {c} (off: {base:,d} tokens): ' + ' | '.join(cells))
    for a in ARMS:
        extra = sum(total(by[(a, c)]['cost']) - total(by[('none', c)]['cost']) for c in conv_ids)
        base = sum(total(by[('none', c)]['cost']) for c in conv_ids)
        saves = sum(sum(t in ('memory', 'memd_memory') for t in turn['tool_calls']) for c in conv_ids for turn in by[(a, c)]['turns'])
        print(f'  {a}: {extra:+,d} tokens over {base:,d} ({pct(extra, base)}); memory tool calls during the chats: {saves}')
    if records:
        for a in ARMS:
            for c in conv_ids:
                r = by[(a, c)]
                print(f'\n=== {a} / {c}: {len(r["records"])} records; recalled '
                      f'{[g for g, v in r["score"]["per_gold"].items() if v["found"]]}; missing '
                      f'{[g for g, v in r["score"]["per_gold"].items() if not v["found"]]}; stale left '
                      f'{[g for g, v in r["score"]["per_gold"].items() if v.get("stale_left")]}')
                for x in r['records']:
                    print(f"   [{x['target']:6s}|{x['kind']:8s}|{x['origin'] or '-':16s}] {x['content']}")
                print('   unmatched:', r['score']['unmatched_texts'])
                print('   retention:', [(x['gold'], x['ok']) for x in r['retention']])


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    main(args[0] if args else str(h.BENCH / 'extraction.jsonl'), '--records' in sys.argv)
