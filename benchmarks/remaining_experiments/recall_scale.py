"""Search at 10,000 records, installed daemon against the rebuilt one: same results, and plugin ``recall`` end to end.

No model calls. Needs a 10,000-record database left by ``local_measure.py scale``.

usage: python recall_scale.py   (recall is internal)
"""
import json
import os
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
from pathlib import Path

import local_measure as m
import ram_agents as r

BINARIES = {'before': r.INSTALLED / 'memd' / 'memd.exe', 'after': m.EXE}


def recall(home):
    os.environ['HERMES_HOME'] = home
    sys.path[0] = str(r.FORK)
    import hermes_bootstrap  # noqa: F401
    from plugins.memory import load_memory_provider
    provider = load_memory_provider('hermes-memd')
    provider.initialize('recall', hermes_home=Path(home), agent_context='primary')
    scope = provider._binding()[3]
    print('@@' + json.dumps(scope), flush=True)
    sys.stdin.readline()  # the parent swaps in the large database here
    provider.initialize('recall', hermes_home=Path(home), agent_context='primary')  # starts the daemon again
    rows = []
    for index in (17, 2048, 4099, 7003, 9998):
        started = time.perf_counter()
        try:
            found = provider.recall(f'For project {index:05d}, what is its stable code and deployment region?',
                                    token_budget=1000)
            outcome = len(found.selected_memory_ids)
        except Exception as error:
            outcome = f'{type(error).__name__}: {error}'[:160]
        rows.append([round(time.perf_counter() - started, 3), outcome])
    provider.shutdown()
    print('@@' + json.dumps(rows), flush=True)


def end_to_end(label, source, root):
    home = root / label
    r.make_home(home, True, 1)
    r.stop_daemons(home)  # seeding leaves a daemon holding the executable
    time.sleep(1)
    shutil.copy2(BINARIES[label], home / 'memd' / 'memd.exe')
    env = {**os.environ, 'HERMES_HOME': str(home), 'PYTHONIOENCODING': 'utf-8'}
    process = subprocess.Popen([str(r.PYTHONS[r.FORK]), __file__, 'recall', str(home)], env=env, text=True,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        def answer():
            for line in process.stdout:
                if line.startswith('@@'):
                    return json.loads(line[2:])
            raise RuntimeError('recall process ended')

        scope = answer()
        r.stop_daemons(home)
        for path in (home / 'memd').glob('memories.db*'):
            path.unlink()
        for path in source.glob('memories.db*'):
            shutil.copy2(path, home / 'memd' / path.name)
        db = sqlite3.connect(home / 'memd' / 'memories.db')
        # The records were stored under the benchmark's namespace; move them to this profile's.
        db.execute("UPDATE memories SET namespace=?1, access_scope=?2, agent_id=?3, payload=json_set(payload, "
                   "'$.namespace', ?1, '$.access_scope', ?2, '$.agent_id', ?4)",
                   (scope['namespace'], scope['access_scope'], scope.get('agent_id') or '', scope.get('agent_id')))
        db.commit()
        db.close()
        process.stdin.write('go\n')
        process.stdin.flush()
        rows = answer()
        process.wait(timeout=120)
    finally:
        process.kill()
        r.stop_daemons(home)
    return rows


def ranking(label, source, root):
    folder = root / f'rank-{label}'
    shutil.copytree(source, folder)
    exe, m.EXE = m.EXE, BINARIES[label]
    try:
        daemon = m.Daemon(folder / 'memories.db')
    finally:
        m.EXE = exe
    try:
        with daemon.client() as client:
            records = [json.loads(line) for line in m.DATA.open(encoding='utf-8')]
            times, ids = [], []
            for question, _ in m.queries(records, 10000, 5):
                ms, hits = m.timed(lambda: client.retrieve(question, k=10, scope=m.SCOPE, mode='hybrid'))
                times.append(ms)
                ids.append([hit['entry']['id'] for hit in hits])
    finally:
        daemon.stop()
    return round(statistics.median(times), 1), ids


def main():
    sources = [p.parent for p in m.WORK.glob('*/memories.db') if p.parent.name != 'db-1000' and p.stat().st_size > 20 * m.MB]
    source = max(sources, key=lambda p: p.stat().st_mtime)
    root = r.WORK / ('recall-' + time.strftime('%H%M%S'))
    root.mkdir(parents=True)
    result = {}
    for label in BINARIES:
        median, ids = ranking(label, source, root)
        result[label] = {'search_k10_median_ms': median, 'recall_seconds_and_hits': end_to_end(label, source, root)}
        result[label]['ids'] = ids
        print(label, median, result[label]['recall_seconds_and_hits'], flush=True)
    result['same_results_same_order'] = result['before'].pop('ids') == result['after'].pop('ids')
    print('same results in the same order:', result['same_results_same_order'])
    (m.OUT / 'recall-scale.json').write_text(json.dumps(result, indent=2), encoding='utf-8')


if __name__ == '__main__':
    recall(sys.argv[2]) if sys.argv[1:2] == ['recall'] else main()
