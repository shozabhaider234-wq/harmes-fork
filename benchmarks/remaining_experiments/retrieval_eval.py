"""Search quality, speed and daemon memory by embedding model and search mode. No chat model is called.

Questions about the facts and events of the earlier real-model tests (direct, reworded, past events), each
asked once as written there and once more reworded below, among synthetic distractors, plus lookups by
identifier among the same distractors.

usage: python retrieval_eval.py [distractors] [models]
       python retrieval_eval.py --fusions DISTRACTORS
Models other than fp32 are read from ``QUANT`` (downloaded for this comparison; not part of the repository).
"""
import json
import re
import shutil
import statistics
import sys
import time
import uuid
from pathlib import Path

import psutil

import heldout
import local_measure as m
import recall_wording

QUANT = m.WORK.parent / 'quant-models'
MODELS = {'fp32': m.MODEL, 'fp16': QUANT / 'fp16', 'int8': QUANT / 'int8', 'quint8': QUANT / 'quint8'}
SCOPE = {**m.SCOPE, 'agent_id': None}

# (text that identifies the right memory, another way of asking)
MORE = [
    ('Juniper billing worker runs', 'What is the parallelism of the thing that processes invoices in Juniper?'),
    ('Kestrel export limit', 'Is there a cap on how much goes into one Kestrel download bundle?'),
    ('Larkspur database', 'What storage engine and copy schedule protect Larkspur?'),
    ('Marlin search index is rebuilt', 'At what hour do we refresh the Marlin lookup structure?'),
    ('Nimbus staging cluster', 'How big are the Nimbus environments?'),
    ('Ocelot payment webhook times out', 'How patient is the payment callback before giving up?'),
    ('Pelican report', 'Who gets the monthly Pelican summary?'),
    ('Quartz feature flag', 'How far has the redesigned purchase flow been rolled out?'),
    ('Raven alert', 'When does a lagging database copy wake the on-call people?'),
    ('Sable repository', 'What sign-off is needed before code lands in Sable?'),
    ('Tundra VPN certificate', 'Whose job is the annual remote-access credential?'),
    ('Umber image service', 'What happens to old original photos?'),
    ('Vireo mobile app', 'Which phones can still install the Vireo client?'),
    ('Wren load test', 'What throughput are we aiming for when stress testing Wren?'),
    ('Bramble ingest service reads', 'What is the source stream for order intake?'),
    ('Cinder invoice export', 'How is the billing download paginated?'),
    ('Dapple analytics store', 'What powers our reporting warehouse and how often is it copied?'),
    ('Elm cache is flushed', 'Is the cache ever cleared on a schedule?'),
    ('Fennel sandbox', 'What capacity does the practice environment have compared with the real one?'),
    ('Gorse login endpoint locks', 'What happens to someone who keeps typing the wrong password?'),
    ('Heron digest', 'What is the cadence of the Heron newsletter?'),
    ('Ibis dark-mode', 'How widely is the night theme enabled?'),
    ('Jasper pager', 'Which on-call group handles lossy links?'),
    ('Kelp monorepo', 'What gate applies before tagging a release in Kelp?'),
    ('Linden signing key', 'When does the signature secret get replaced?'),
    ('Moss video service', 'What is the retention period for source footage?'),
    ('poisoned message', 'Was there an outage in invoice processing caused by bad data?'),
    ('restore drill failed', 'Did a disaster recovery rehearsal ever go wrong because of access rights?'),
    ('retry storm', 'Did a partner ever throttle our callbacks?'),
    ('data residency', 'Was there a legal reason we kept search in house?'),
    ('partition leader', 'Has stream consumption ever stalled due to broker instability?'),
    ('target volume was full', 'Did a warehouse backup ever run out of disk?'),
    ('because of latency', 'What was the argument against buying a managed cache?'),
    ('expired upstream certificate', 'Did sign-in ever break because something lapsed?'),
]


def memories():
    return [(text, 'semantic') for text in heldout.FACTS + recall_wording.FACTS] + \
           [(text, 'episodic') for text in heldout.EVENTS + recall_wording.EVENTS]


def questions(records, distractors):
    """{kind: [(question, text the right record contains)]}"""
    known = [text for text, _ in memories()]
    out = {'direct': [], 'reworded': [], 'event': [], 'reworded again': []}
    for source in (heldout, recall_wording):
        for category, question, pattern in source.QUESTIONS:
            kind = {'direct': 'direct', 'paraphrase': 'reworded', 'event': 'event'}.get(category)
            if not kind:
                continue
            pool = source.EVENTS if kind == 'event' else source.FACTS
            words = set(re.findall(r'\w{4,}', question.lower()))
            right = [t for t in pool if re.search(pattern, t, re.I)] or pool
            out[kind].append((question, max(right, key=lambda t: len(words & set(re.findall(r'\w{4,}', t.lower()))))))
    for marker, question in MORE:
        [right] = [text for text in known if marker in text]
        out['reworded again'].append((question, right))
    out['identifier'] = m.queries(records, distractors, 100)
    return out


def start(model, folder):
    exe_model, m.MODEL = m.MODEL, MODELS[model]
    try:
        return m.Daemon(folder / 'memories.db')
    finally:
        m.MODEL = exe_model


def evaluate(model, distractors, modes):
    folder = m.WORK / f'eval-{model}-{uuid.uuid4().hex[:6]}'
    folder.mkdir(parents=True)
    records = [json.loads(line) for line in m.DATA.open(encoding='utf-8')]
    reuse = distractors >= 10000 and model == 'fp32'  # the scale run's database holds exactly these
    if reuse:
        source = max((p.parent for p in m.WORK.glob('*/memories.db')
                      if p.parent.name != 'db-1000' and p.stat().st_size > 20 * m.MB), key=lambda p: p.stat().st_mtime)
        for path in source.glob('memories.db*'):
            shutil.copy2(path, folder / path.name)
    daemon = start(model, folder)
    try:
        process = psutil.Process(daemon.process.pid)
        loaded = process.memory_info()
        row = {'model': model, 'distractors': distractors, 'model_file_mb': round((MODELS[model] / 'model.onnx').stat().st_size / m.MB, 1),
               'startup_ms': round(daemon.startup_ms), 'loaded_committed_mb': round(loaded.private / m.MB, 1),
               'peak_working_set_mb': round(loaded.peak_wset / m.MB, 1)}
        with daemon.client() as client:
            texts = [{**m.entry(item), **SCOPE} for item in records[:0 if reuse else distractors]] + \
                    [{'content': text, 'kind': kind, **SCOPE} for text, kind in memories()]
            row['store_ms_median'] = round(statistics.median(m.timed(lambda t=t: client.store(t))[0] for t in texts), 1)
            row['used_committed_mb'] = round(process.memory_info().private / m.MB, 1)
            row['modes'] = {}
            for mode in modes:
                kinds = {}
                for kind, asked in questions(records, distractors).items():
                    times, ranks = [], []
                    for question, right in asked:
                        ms, hits = m.timed(lambda: client.retrieve(question, k=10, scope=SCOPE, mode=mode))
                        times.append(ms)
                        ranks.append(next((i + 1 for i, hit in enumerate(hits) if right in hit['entry']['content']), 0))
                    kinds[kind] = {'n': len(ranks), 'first': sum(r == 1 for r in ranks),
                                   'top3': sum(0 < r <= 3 for r in ranks), 'top10': sum(r > 0 for r in ranks),
                                   'median_ms': round(statistics.median(times), 1)}
                row['modes'][mode] = kinds
        return row
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)


STOP = set('a an and any are as at be been before by can did do does ever for from get gets has have how i if in is it its '
           'kind long many much of on or our over some still that the their them there to up was we what when where which '
           'who whose why with you'.split())
FUSIONS = {'as shipped': (1.0, False), 'vector x2': (2.0, False), 'vector x4': (4.0, False),
           'no common words': (1.0, True), 'no common words, vector x2': (2.0, True)}


def fusions(distractors):
    """Other ways of fusing the same two branches, computed here from 100 candidates of each."""
    folder = m.WORK / f'fuse-{uuid.uuid4().hex[:6]}'
    folder.mkdir(parents=True)
    records = [json.loads(line) for line in m.DATA.open(encoding='utf-8')]
    daemon = start('fp32', folder)
    try:
        with daemon.client() as client:
            for item in records[:distractors]:
                client.store({**m.entry(item), **SCOPE})
            for text, kind in memories():
                client.store({'content': text, 'kind': kind, **SCOPE})
            table = {name: {} for name in FUSIONS}
            for kind, asked in questions(records, distractors).items():
                ranks = {name: [] for name in FUSIONS}
                for question, right in asked:
                    trimmed = ' '.join(w for w in question.split() if w.strip('?,.').lower() not in STOP) or question
                    branch = lambda text, mode: [h['entry']['content'] for h in client.retrieve(text, k=100, scope=SCOPE, mode=mode)]
                    vector, words, content_words = branch(question, 'vector'), branch(question, 'keyword'), branch(trimmed, 'keyword')
                    for name, (weight, trim) in FUSIONS.items():
                        scores = {}
                        for factor, ranked in ((weight, vector), (1.0, content_words if trim else words)):
                            for place, text in enumerate(ranked):
                                scores[text] = scores.get(text, 0.0) + factor / (10 + place + 1)
                        found = sorted(scores, key=lambda t: -scores[t])[:10]
                        ranks[name].append(next((i + 1 for i, t in enumerate(found) if right in t), 0))
                for name, values in ranks.items():
                    table[name][kind] = f'{sum(r == 1 for r in values)}/{sum(0 < r <= 3 for r in values)}/{sum(r > 0 for r in values)} of {len(values)}'
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)
    for name, row in table.items():
        print(f'{name:28s}', ' | '.join(f'{k} {v}' for k, v in row.items()))
    with (m.OUT / 'retrieval-eval.jsonl').open('a', encoding='utf-8') as handle:
        handle.write(json.dumps({'fusions': table, 'distractors': distractors}) + '\n')


def main(args):
    distractors = int(args[0]) if args else 1000
    models = args[1].split(',') if len(args) > 1 else list(MODELS)
    for model in models:
        try:
            row = evaluate(model, distractors, ['vector', 'keyword', 'hybrid'] if model == 'fp32' else ['vector', 'hybrid'])
        except Exception as error:
            row = {'model': model, 'distractors': distractors, 'failed': f'{type(error).__name__}: {error}'[:300]}
        with (m.OUT / 'retrieval-eval.jsonl').open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(row) + '\n')
        print(json.dumps({k: v for k, v in row.items() if k != 'modes'}), flush=True)
        for mode, kinds in row.get('modes', {}).items():
            print(f"  {mode:8s}", ' | '.join(f"{kind} {c['first']}/{c['top3']}/{c['top10']} of {c['n']} {c['median_ms']}ms"
                                          for kind, c in kinds.items()), flush=True)


if __name__ == '__main__':
    fusions(int(sys.argv[2])) if sys.argv[1:2] == ['--fusions'] else main(sys.argv[1:])
