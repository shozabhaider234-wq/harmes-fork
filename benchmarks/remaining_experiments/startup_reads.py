"""What a session pays to read a large namespace: at startup and on every user message.

No model calls. Uses the 10,000-record database left by ``local_measure.py scale``. Each step runs in a fresh
process so its memory figure is its own.

usage: python startup_reads.py   (step is internal)
"""
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil

import local_measure as m

SCOPE = {**m.SCOPE, 'agent_id': None}
STEPS = ('move', 'memory_store', 'startup_list', 'per_message')


def run_step(step, pipe, home):
    os.environ['HERMES_HOME'] = home
    sys.path.insert(0, str(m.MEMD_DIR / 'clients'))
    import hermes_bootstrap  # noqa: F401
    from python import initial_context, profile_storage
    from python.native_store import RustMemoryStore

    process = psutil.Process()
    client = m.MemdClient(pipe_name=pipe, timeout=60)
    client.ping()
    store = RustMemoryStore(endpoint={'pipe_name': pipe}, scope=SCOPE, home=Path(home))
    text, _ = initial_context.build_initial_context(
        m.MemdClient(pipe_name=pipe, timeout=60), {**SCOPE, 'namespace': 'empty'}, token_budget=2000)
    snapshot_time = time.time()
    actions = {
        'move': lambda: profile_storage.move_records(client, Path(home), SCOPE),
        'memory_store': store.load_from_disk,
        'startup_list': lambda: initial_context.build_initial_context(client, SCOPE, token_budget=2000),
        'per_message': lambda: initial_context.updates_since(client, SCOPE, text, snapshot_time, set()),
    }
    before = process.memory_info()
    times = []
    for _ in range(1 if step == 'memory_store' else 5):
        started = time.perf_counter()
        actions[step]()
        times.append((time.perf_counter() - started) * 1000)
    after = process.memory_info()
    print('@@' + json.dumps({
        'ms': round(statistics.median(times), 1),
        'peak_added_mb': round((after.peak_wset - before.rss) / m.MB, 1),
        'kept_mb': round((after.rss - before.rss) / m.MB, 1)}))


def main(label):
    source = max((p.parent for p in m.WORK.glob('*/memories.db')
                  if p.parent.name != 'db-1000' and p.stat().st_size > 20 * m.MB), key=lambda p: p.stat().st_mtime)
    folder = m.WORK / ('startup-' + uuid.uuid4().hex[:6])
    (folder / 'home').mkdir(parents=True)
    for path in source.glob('memories.db*'):
        shutil.copy2(path, folder / path.name)
    daemon = m.Daemon(folder / 'memories.db')
    result = {'label': label}
    try:
        for step in STEPS:
            done = subprocess.run([sys.executable, __file__, 'step', step, daemon.pipe, str(folder / 'home')],
                                  capture_output=True, text=True, timeout=600,
                                  env={**os.environ, 'HERMES_HOME': str(folder / 'home')})
            assert done.returncode == 0, done.stderr[-2000:]
            result[step] = json.loads(done.stdout.split('@@', 1)[1])
            print(step, result[step], flush=True)
    finally:
        daemon.stop()
        shutil.rmtree(folder, ignore_errors=True)
    with (m.OUT / 'startup-reads.jsonl').open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(result) + '\n')


if __name__ == '__main__':
    if sys.argv[1:2] == ['step']:
        run_step(*sys.argv[2:5])
    else:
        main(sys.argv[1] if len(sys.argv) > 1 else 'current')
