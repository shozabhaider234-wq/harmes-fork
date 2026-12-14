"""Where does the right memory rank? Hybrid fusion variants, on local searches only (no model calls).

Two question types among synthetic distractors: lookups by identifier, and reworded questions about ordinary
facts. Variants are chosen on the "tune" questions and reported on separate "test" questions.

usage: python rank_eval.py [sizes]            fuse in Python from the daemon's two branches
       python rank_eval.py --engine [sizes]   measure what the daemon itself returns
"""
import json
import shutil
import statistics
import sys
import uuid
from pathlib import Path

import heldout
import local_measure as m
import recall_wording

SCOPE = {**m.SCOPE, 'agent_id': None}
STOP = set('a an and are as at be before by do does for from get gets has have how i in is it its long many much of '
           'on or our over still that the their them to up we what when where which who why with you'.split())


def question_sets(records, size):
    """{split: {kind: [(question, text the right record must contain)]}}"""
    identifiers = m.queries(records, size, 200)
    sets = {}
    for split, ids, source in (('tune', identifiers[:100], heldout), ('test', identifiers[100:], recall_wording)):
        reworded = []
        for category, question, pattern in source.QUESTIONS:
            if category in ('direct', 'paraphrase'):
                answers = [f for f in source.FACTS if _matches(pattern, f)]
                shared = set(_words(question))
                best = max(answers or source.FACTS, key=lambda f: len(shared & set(_words(f))))
                reworded.append((category, question, best))
        sets[split] = {'identifier': ids, 'direct': [(q, f) for c, q, f in reworded if c == 'direct'],
                       'reworded': [(q, f) for c, q, f in reworded if c == 'paraphrase']}
    return sets


def _words(text):
    return [w for w in ''.join(c if c.isalnum() else ' ' for c in text.lower()).split() if w not in STOP]


def _matches(pattern, fact):
    import re
    return bool(re.search(pattern, fact, re.I))


def database(size):
    folder = m.WORK / ('rank-' + uuid.uuid4().hex[:6])
    folder.mkdir(parents=True)
    records = [json.loads(line) for line in m.DATA.open(encoding='utf-8')]
    if size >= 10000:
        source = max((p.parent for p in m.WORK.glob('*/memories.db')
                      if p.parent.name != 'db-1000' and p.stat().st_size > 20 * m.MB), key=lambda p: p.stat().st_mtime)
        for path in source.glob('memories.db*'):
            shutil.copy2(path, folder / path.name)
    daemon = m.Daemon(folder / 'memories.db')
    with daemon.client() as client:
        if size < 10000:
            for item in records[:size]:
                client.store({**m.entry(item), **SCOPE})
        for fact in heldout.FACTS + recall_wording.FACTS:
            client.store({'content': fact, 'kind': 'semantic', **SCOPE})
    return daemon, folder, records


def fuse(branches, depth, constant, keyword_weight):
    scores = {}
    for weight, ranked in ((1.0, branches[0]), (keyword_weight, branches[1])):
        for rank, text in enumerate(ranked[:depth]):
            scores[text] = scores.get(text, 0.0) + weight / (constant + rank + 1)
    return sorted(scores, key=lambda text: -scores[text])


def score(results):
    ranks = [next((i + 1 for i, text in enumerate(found) if wanted in text), None) for found, wanted in results]
    return {'n': len(ranks), 'first': sum(r == 1 for r in ranks), 'top3': sum(bool(r and r <= 3) for r in ranks),
            'top10': sum(bool(r and r <= 10) for r in ranks),
            'mrr': round(statistics.mean(1 / r if r and r <= 10 else 0 for r in ranks), 3)}


def search(client, query, mode, k):
    return [hit['entry']['content'] for hit in client.retrieve(query, k=k, scope=SCOPE, mode=mode)]


VARIANTS = {  # name: (candidates per branch, rank constant, keyword weight, drop common words)
    'current (10 each, c=60)': (10, 60, 1.0, False), '50 each': (50, 60, 1.0, False),
    '100 each': (100, 60, 1.0, False), '100 each, c=10': (100, 10, 1.0, False),
    '100 each, keyword x2': (100, 60, 2.0, False), '100 each, c=10, keyword x2': (100, 10, 2.0, False),
    '100 each, no common words': (100, 60, 1.0, True), '100 each, c=10, no common words': (100, 10, 1.0, True),
    'vector only': (100, 60, 0.0, False), 'keyword only': (100, 60, None, False),
}


def evaluate(size):
    daemon, folder, records = database(size)
    out = []
    try:
        with daemon.client() as client:
            for split, kinds in question_sets(records, size).items():
                for kind, questions in kinds.items():
                    pools = []
                    for question, wanted in questions:
                        trimmed = ' '.join(w for w in question.split() if w.strip('?,.').lower() not in STOP)
                        pools.append((search(client, question, 'vector', 100), search(client, question, 'keyword', 100),
                                      search(client, trimmed, 'keyword', 100), wanted))
                    for name, (depth, constant, weight, trim) in VARIANTS.items():
                        results = []
                        for vector, keyword, trimmed, wanted in pools:
                            words = trimmed if trim else keyword
                            found = (words if weight is None else vector if weight == 0.0
                                     else fuse((vector, words), depth, constant, weight))
                            results.append((found[:10], wanted))
                        out.append({'size': size, 'split': split, 'kind': kind, 'variant': name, **score(results)})
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)
    return out


def engine(size):
    daemon, folder, records = database(size)
    out = []
    try:
        with daemon.client() as client:
            for split, kinds in question_sets(records, size).items():
                for kind, questions in kinds.items():
                    times, results = [], []
                    for question, wanted in questions:
                        ms, found = m.timed(lambda: search(client, question, 'hybrid', 10))
                        times.append(ms)
                        results.append((found, wanted))
                    out.append({'size': size, 'split': split, 'kind': kind, 'variant': 'daemon',
                                'median_ms': round(statistics.median(times), 1), **score(results)})
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)
    return out


def main(args):
    run = engine if '--engine' in args else evaluate
    sizes = [int(x) for x in next((a for a in args if a[0].isdigit()), '1000,10000').split(',')]
    for size in sizes:
        for row in run(size):
            print(json.dumps(row), flush=True)
            with (m.OUT / 'rank-eval.jsonl').open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(row) + '\n')


if __name__ == '__main__':
    main(sys.argv[1:])
