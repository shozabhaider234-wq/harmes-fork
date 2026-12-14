"""Many processes saving to one shared daemon at the same moment, before and after the save retry.

No model calls. "before" is native_store.py from the last commit without the retry; "after" is the working copy.

usage: python save_stress.py [writers] [saves_each] [records already stored]   (writer is internal)
With records given, only "after" runs: the older store cannot save into a large namespace at all (save_large.py).
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import ram_agents as r
import save_large

BEFORE = '3d17b7a023'  # last commit whose native store tried a save only once


def writer(home, index, saves, start):
    os.environ['HERMES_HOME'] = home
    sys.path[0] = str(r.FORK)
    import hermes_bootstrap  # noqa: F401
    from plugins.memory import load_memory_provider
    provider = load_memory_provider('hermes-memd')
    provider.initialize(f'writer-{index}', hermes_home=Path(home), agent_context='primary')
    store = provider.create_native_store(memory_enabled=True, user_profile_enabled=True,
                                         memory_char_limit=5_000_000, user_char_limit=1375)
    store.load_from_disk()
    while time.time() < float(start):
        time.sleep(0.005)
    rows = []
    for number in range(int(saves)):
        began = time.perf_counter()
        result = store.add('memory', f'Writer {index} saved item {number}.')
        rows.append([bool(result['success']), round(time.perf_counter() - began, 3), result.get('error')])
    provider.shutdown()
    print('@@' + json.dumps(rows))


def trial(label, writers, saves, root, records=0):
    home = root / label
    r.make_home(home, True, 1)
    if label == 'before':
        old = subprocess.run(['git', '-C', str(r.FORK), 'show', f'{BEFORE}:memd/clients/python/native_store.py'],
                             capture_output=True, check=True).stdout
        (home / 'plugins' / 'hermes-memd' / 'native_store.py').write_bytes(old)
    if records:
        scope = save_large.run_helper('scope', str(home))
        r.stop_daemons(home)
        time.sleep(1)
        os.environ['SAVE_HOME'] = str(home)
        assert save_large.large_database(records, scope)[0] == records
    start = str(time.time() + 40)  # long enough for every writer to import and connect
    env = {**os.environ, 'HERMES_HOME': str(home), 'PYTHONIOENCODING': 'utf-8'}
    try:
        processes = [subprocess.Popen([str(r.PYTHONS[r.FORK]), __file__, 'writer', str(home), str(i), str(saves), start],
                                      env=env, stdout=subprocess.PIPE, text=True) for i in range(writers)]
        rows = []
        for process in processes:
            out = process.communicate(timeout=600)[0]
            assert not process.returncode, out
            rows += json.loads(out.split('@@', 1)[1])
        import sqlite3
        db = sqlite3.connect((home / 'memd' / 'memories.db').resolve().as_uri() + '?mode=ro', uri=True)
        stored = db.execute("SELECT COUNT(*) FROM memories WHERE payload LIKE '%saved item%'").fetchone()[0]
        db.close()
    finally:
        r.stop_daemons(root)
    seconds = sorted(row[1] for row in rows)
    return {'label': label, 'records': records, 'writers': writers, 'attempted': len(rows), 'succeeded': sum(row[0] for row in rows),
            'stored': stored, 'median_s': seconds[len(seconds) // 2], 'max_s': seconds[-1],
            'errors': sorted({row[2] for row in rows if row[2]})}


if __name__ == '__main__':
    if sys.argv[1:2] == ['writer']:
        writer(*sys.argv[2:6])
    else:
        count = int(sys.argv[1]) if len(sys.argv) > 1 else 20
        each = int(sys.argv[2]) if len(sys.argv) > 2 else 5
        records = int(sys.argv[3]) if len(sys.argv) > 3 else 0
        folder = r.WORK / ('stress-' + time.strftime('%H%M%S'))
        with (r.HERE / 'results' / f'save-{folder.name}.jsonl').open('a', encoding='utf-8') as log:
            for name in ('after',) if records else ('before', 'after'):
                row = trial(name, count, each, folder, records)
                log.write(json.dumps(row) + '\n')
                print(json.dumps(row), flush=True)
