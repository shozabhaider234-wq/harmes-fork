"""Would a query-dependent fusion rank better than the shipped hybrid search? Local searches only.

Each rule fuses 100 candidates of each branch here, in Python. Rules are chosen on the question sets used
before and reported on questions written for this test, about the third real-model fact set.

usage: python adaptive_eval.py [distractors]
"""
import json
import re
import shutil
import sys
import uuid

import local_measure as m
import prefetch_eval
import retrieval_eval as e
import threshold_eval as t

# Written for this test only: (text identifying the right memory, question)
NEW = [
    ('Alder mail relay retries', 'If an email bounces, do we ever try again?'),
    ('Basalt feature store', 'How fresh is the input data for our recommendations?'),
    ('Cedar report builder', 'Is there a length limit on generated documents?'),
    ('Dune warehouse is Redshift', 'What technology sits under our analytics warehouse?'),
    ('Ferry deploy pipeline', 'Can anyone ship to production without a second person?'),
    ('Gravel search cluster', 'What is the shape of the search deployment?'),
    ('Harbor token service', 'Do login credentials stay valid forever?'),
    ('Inlet backup job', 'Where does the offsite copy of our books go, and when?'),
    ('Jetty chat widget', 'Do free users get live support?'),
    ('Knoll metrics service', 'How far back can we look at old measurements?'),
    ('Lagoon queue pages', 'When does a growing backlog wake somebody up?'),
    ('Mesa design system', 'Is visual verification required for new UI pieces?'),
    ('signup spam burst', 'Has abuse ever hurt our email reputation?'),
    ('ran out of storage', 'Did we ever run short of space at a busy time?'),
    ('because of audit cost', 'Why is the credential issuer still in its old language?'),
    ('certificate lapsed', 'Did an expired credential ever break a nightly copy?'),
    ('Alder mail relay retries', 'What is the policy for undeliverable messages?'),
    ('Dune warehouse is Redshift', 'For how long can we restore the warehouse from a copy?'),
    ('Lagoon queue pages', 'Which team is on the hook for queue congestion?'),
    ('Ferry deploy pipeline', 'Whose name do I need before releasing?'),
]
STOP = set('a an and any are as at be been before by can did do does ever for from get gets has have how i if in is it its '
           'kind long many much of on or our over some still that the their them there to up was we what when where which '
           'who whose why with you'.split())


def has_identifier(question):
    return bool(re.search(r'\d', question))


def content_words(question):
    return ' '.join(w for w in question.split() if w.strip('?,.').lower() not in STOP) or question


# rule: question -> (vector weight, drop common words from the keyword query)
RULES = {
    'shipped': lambda q: (1.0, False),
    'drop common words': lambda q: (1.0, True),
    'by identifier: vector x2 and drop words, else shipped': lambda q: (1.0, False) if has_identifier(q) else (2.0, True),
    'by identifier: vector x4, else shipped': lambda q: (1.0, False) if has_identifier(q) else (4.0, False),
    'by identifier: vector x2, else shipped': lambda q: (1.0, False) if has_identifier(q) else (2.0, False),
    'vector only': lambda q: (None, False),
}


def sets(records, distractors):
    known = [text for text, _ in e.memories()]
    old = e.questions(records, distractors)
    third = prefetch_eval.FACTS + prefetch_eval.EVENTS
    return {'chosen on': {'reworded': old['reworded'] + old['reworded again'], 'direct and events': old['direct'] + old['event'],
                          'identifier': old['identifier'][:100]},
            'tested on': {'reworded': [(q, next(f for f in third if marker in f)) for marker, q in NEW]
                          + [(q, right) for q, right in t.related(prefetch_eval)],
                          'identifier': m.queries(records, distractors - 1, 100)}}


def main(distractors):
    folder = m.WORK / f'adapt-{uuid.uuid4().hex[:6]}'
    folder.mkdir(parents=True)
    records = [json.loads(line) for line in m.DATA.open(encoding='utf-8')]
    if distractors >= 10000:
        source = max((p.parent for p in m.WORK.glob('*/memories.db')
                      if p.parent.name != 'db-1000' and p.stat().st_size > 20 * m.MB), key=lambda p: p.stat().st_mtime)
        for path in source.glob('memories.db*'):
            shutil.copy2(path, folder / path.name)
    daemon = e.start('fp32', folder)
    try:
        with daemon.client() as client:
            for item in records[:0 if distractors >= 10000 else distractors]:
                client.store({**m.entry(item), **e.SCOPE})
            for text, kind in e.memories() + [(x, 'semantic') for x in prefetch_eval.FACTS] \
                    + [(x, 'episodic') for x in prefetch_eval.EVENTS]:
                client.store({'content': text, 'kind': kind, **e.SCOPE})

            def branch(text, mode):
                return [h['entry']['content'] for h in client.retrieve(text, k=100, scope=e.SCOPE, mode=mode)]

            for split, kinds in sets(records, distractors).items():
                for kind, asked in kinds.items():
                    pools = [(q, right, branch(q, 'vector'), branch(q, 'keyword'), branch(content_words(q), 'keyword'))
                             for q, right in asked]
                    for name, rule in RULES.items():
                        ranks = []
                        for question, right, vector, keyword, trimmed in pools:
                            weight, drop = rule(question)
                            scores = {}
                            for factor, ranked in (((1.0, vector),) if weight is None
                                                   else ((weight, vector), (1.0, trimmed if drop else keyword))):
                                for place, text in enumerate(ranked):
                                    scores[text] = scores.get(text, 0.0) + factor / (10 + place + 1)
                            found = sorted(scores, key=lambda x: -scores[x])[:10]
                            ranks.append(next((i + 1 for i, x in enumerate(found) if right in x), 0))
                        row = {'distractors': distractors, 'split': split, 'kind': kind, 'rule': name, 'n': len(ranks),
                               'first': sum(r == 1 for r in ranks), 'top3': sum(0 < r <= 3 for r in ranks),
                               'top10': sum(r > 0 for r in ranks)}
                        print(json.dumps(row), flush=True)
                        with (m.OUT / 'adaptive-eval.jsonl').open('a', encoding='utf-8') as handle:
                            handle.write(json.dumps(row) + '\n')
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == '__main__':
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 1000)
