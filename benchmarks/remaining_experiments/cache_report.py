"""Cached and uncached tokens, reported separately, for the real-model runs already recorded.

Hermes stores ``input_tokens`` without the cached part (``cache_read_tokens`` is separate), so the three
columns add up to everything the model processed. Cache hits depend on what the provider still holds from
earlier requests, including other setups' identical prefixes, so uncached figures vary more than totals.

usage: python cache_report.py [log.jsonl ...]
"""
import json
import sys

import harness as h

LOGS = ('heldout.jsonl', 'heldout-repeat.jsonl', 'prefetch-eval.jsonl', 'recall-wording.jsonl', 'long-prefetch.jsonl')


def report(name):
    rows = [json.loads(line) for line in (h.BENCH / name).open(encoding='utf-8')]
    # A question that failed to run in one setup is left out of every setup.
    bad = {(r.get('case', r.get('turn')), r.get('repeat')) for r in rows if 'failed' in r}
    rows = [r for r in rows if (r.get('case', r.get('turn')), r.get('repeat')) not in bad]
    print(f'== {name} ({len(bad)} excluded)')
    print(f"{'setup':12s} {'runs':>4s} {'uncached':>9s} {'cached':>9s} {'output':>7s} {'total':>9s} {'cached %':>8s}")
    out = {}
    for setup in sorted({r['setup'] for r in rows}):
        mine = [r for r in rows if r['setup'] == setup]
        uncached, cached, output = (sum(r[key] for r in mine) for key in ('input', 'cached', 'output'))
        out[setup] = {'runs': len(mine), 'uncached': uncached, 'cached': cached, 'output': output}
        print(f'{setup:12s} {len(mine):4d} {uncached:9,d} {cached:9,d} {output:7,d} {uncached + cached + output:9,d} '
              f'{100 * cached / max(1, uncached + cached):7.1f}%')
    return out


if __name__ == '__main__':
    found = {name: report(name) for name in (sys.argv[1:] or LOGS) if (h.BENCH / name).exists()}
    (h.REPO / 'benchmarks' / 'remaining_experiments' / 'results' / 'cache-report.json').write_text(
        json.dumps(found, indent=2), encoding='utf-8')
