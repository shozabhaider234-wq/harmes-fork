"""A real Hermes agent saving through the ``memory`` tool into a memd namespace that already holds many records.

Only the model is replaced (the scripted server in ``ram_agents``), so no tokens are spent. The records fit only
when ``memory_char_limit`` is raised far above its 2,200-character default, which this does.

usage: python save_large.py <label> [sizes]   (scope / seed are internal)
A label of "before" runs the plugin from ``BEFORE`` and the daemon copied to ``OLD_EXE``; anything else runs the
working copy and the rebuilt daemon.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import local_measure as m
import ram_agents as r

BEFORE = 'a118f393b6'  # last commit whose native store sent the whole inventory with every save
OLD_EXE = r.WORK.parent / 'old-memd' / 'memd.exe'
LIMIT = 5_000_000
NEW_FACT = 'The agent 0 export limit is 50 files.'


def provider_for(home):
    os.environ['HERMES_HOME'] = home
    sys.path[0] = str(r.FORK)
    import hermes_bootstrap  # noqa: F401
    from plugins.memory import load_memory_provider
    provider = load_memory_provider('hermes-memd')
    provider.initialize('large', hermes_home=Path(home), agent_context='primary')
    return provider


def scope_of(home):
    provider = provider_for(home)
    print('@@' + json.dumps(provider._binding()[3]))
    provider.shutdown()


def run_helper(*args):
    done = subprocess.run([str(r.PYTHONS[r.FORK]), __file__, *args], capture_output=True, text=True, timeout=300,
                          env={**os.environ, 'HERMES_HOME': args[1], 'PYTHONIOENCODING': 'utf-8'})
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.split('@@', 1)[1])


def large_database(size, scope):
    """Put ``size`` records into this namespace, replacing the seeded ones."""
    home = Path(os.environ['SAVE_HOME'])
    records = [json.loads(line) for line in m.DATA.open(encoding='utf-8')][:size]
    folder = home / 'memd'
    for path in folder.glob('memories.db*'):
        path.unlink()
    if size >= 10000:  # embedding this many again takes minutes; reuse the scale run's database
        source = max((p.parent for p in m.WORK.glob('*/memories.db')
                      if p.parent.name != 'db-1000' and p.stat().st_size > 20 * m.MB),
                     key=lambda p: p.stat().st_mtime)
        for path in source.glob('memories.db*'):
            shutil.copy2(path, folder / path.name)
    else:
        daemon = m.Daemon(folder / 'memories.db')
        try:
            with daemon.client() as client:
                for item in records:
                    client.store({**m.entry(item), **scope})
        finally:
            daemon.stop()
    db = sqlite3.connect(folder / 'memories.db')
    db.execute("UPDATE memories SET namespace=?1, access_scope=?2, agent_id=?3, payload=json_set(payload, "
               "'$.namespace', ?1, '$.access_scope', ?2, '$.agent_id', ?4)",
               (scope['namespace'], scope['access_scope'], scope.get('agent_id') or '', scope.get('agent_id')))
    db.commit()
    count, size_bytes = db.execute('SELECT COUNT(*), SUM(length(CAST(payload AS BLOB))) FROM memories').fetchone()
    db.close()
    return count, size_bytes


def one(label, size, root):
    home = root / f'{label}-{size}'
    port_file, model_log = root / f'port-{size}', root / f'model-{size}.jsonl'
    server = subprocess.Popen([sys.executable, r.__file__, 'fake', str(port_file), str(model_log)])
    agent = None
    try:
        while not port_file.exists() or not port_file.read_text():
            time.sleep(0.05)
        r.make_home(home, True, port_file.read_text())
        with (home / 'config.yaml').open('a', encoding='utf-8') as config:
            config.write(f'  memory_char_limit: {LIMIT}\n')
        plugin = home / 'plugins' / 'hermes-memd'
        if label == 'before':
            for path in plugin.glob('*.py'):
                old = subprocess.run(['git', '-C', str(r.FORK), 'show', f'{BEFORE}:memd/clients/python/{path.name}'],
                                     capture_output=True, check=True).stdout
                path.write_bytes(old)
        scope = run_helper('scope', str(home))
        r.stop_daemons(home)
        time.sleep(1)
        shutil.copy2(OLD_EXE if label == 'before' else m.EXE, home / 'memd' / 'memd.exe')
        os.environ['SAVE_HOME'] = str(home)
        count, payload_bytes = large_database(size, scope)
        row = {'label': label, 'records': count, 'inventory_mb': round(payload_bytes / m.MB, 3)}
        agent = r.Agent(r.FORK, home, root / f'agent-{size}.log')
        agent.wait(1)
        started = time.perf_counter()
        agent.send(json.dumps('SAVE: ' + NEW_FACT))
        agent.wait(2)
        row['turn_seconds'] = round(time.perf_counter() - started, 2)
        results = [json.loads(line)['tool_result'] for line in model_log.open(encoding='utf-8')]
        row['tool_result'] = next((x[:300] for x in results if x), None)
        db = sqlite3.connect((home / 'memd' / 'memories.db').resolve().as_uri() + '?mode=ro', uri=True)
        row['saved'] = db.execute('SELECT COUNT(*) FROM memories WHERE content=?', (NEW_FACT,)).fetchone()[0]
        row['records_after'] = db.execute('SELECT COUNT(*) FROM memories').fetchone()[0]
        db.close()
        agent.send('exit')
        agent.process.wait(timeout=60)
        text = (root / f'agent-{size}.log').read_text(encoding='utf-8', errors='replace')
        row['log_errors'] = sorted({line[-220:] for line in text.splitlines()
                                    if 'oversized' in line or 'too_large' in line or 'persistence failed' in line})[:3]
        return row
    finally:
        if agent and agent.process.poll() is None:
            agent.process.kill()
        r.stop_daemons(home)
        server.terminate()
        shutil.rmtree(home / 'memd' / 'models', ignore_errors=True)


def main(label, sizes):
    root = r.WORK / ('large-' + time.strftime('%H%M%S'))
    root.mkdir(parents=True)
    with (r.HERE / 'results' / f'save-{root.name}.jsonl').open('a', encoding='utf-8') as log:
        for size in sizes:
            try:
                row = one(label, size, root)
            except Exception as error:
                row = {'label': label, 'records': size, 'failed': f'{type(error).__name__}: {error}'[:300]}
            log.write(json.dumps(row) + '\n')
            log.flush()
            print(json.dumps(row), flush=True)


if __name__ == '__main__':
    if sys.argv[1] == 'scope':
        scope_of(sys.argv[2])
    else:
        main(sys.argv[1], [int(x) for x in sys.argv[2].split(',')] if len(sys.argv) > 2
             else [100, 500, 1000, 2000, 10000])
