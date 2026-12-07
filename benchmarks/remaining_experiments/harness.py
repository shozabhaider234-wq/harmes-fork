"""Shared helpers for the real-model tests. Every profile is a throwaway clone of the default one.

internal usage: python harness.py seed HOME SPEC_JSON
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

HERMES = Path(os.environ.get('LOCALAPPDATA', '')) / 'hermes'
REPO = Path(__file__).resolve().parents[2]
BENCH = Path('E:/AI_Project_Sem3/bench-tmp/remaining')
HERMES_CMD = str(HERMES / 'bin' / 'hermes.cmd')
LIST = '  compact_initial_context:\n    enabled: true\n    single_tool_when_complete: true\n'
KINDS = {'original': None, 'two': '', 'memd-only': LIST + '    single_tool: memd_memory\n'}


def profile(name):
    return HERMES / 'profiles' / name


def venv_python():
    facts = json.loads((HERMES / 'installs' / 'da256e215b88f355' / 'facts.json').read_text(encoding='utf-8'))
    return str(Path(facts['packages']['venv']['environment']) / 'Scripts' / 'python.exe')


def stop_daemon(name):
    command = ("Get-CimInstance Win32_Process -Filter \"Name='memd.exe'\" | Where-Object { $_.ExecutablePath -like "
               f"'*\\profiles\\{name}\\*' }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -Confirm:$false }}")
    subprocess.run(['powershell', '-NoProfile', '-Command', command], check=True, capture_output=True)
    time.sleep(1.5)


def create(name, kind, sections=None):
    """Clone the default profile. ``sections`` are extra top-level config keys, merged one level deep."""
    home = profile(name)
    assert not home.exists(), f'{home} already exists'
    subprocess.run([HERMES_CMD, 'profile', 'create', name, '--clone', '--no-alias'], check=True, capture_output=True)
    config = (home / 'config.yaml').read_text(encoding='utf-8')
    assert 'compact_initial_context' not in config and 'memory:\n  provider: hermes-memd\n' in config
    if kind == 'original':
        config = config.replace('  provider: hermes-memd\n', "  provider: ''\n", 1)
    else:
        config = config.replace('memory:\n', 'memory:\n' + KINDS[kind], 1)
        plugin = home / 'plugins' / 'hermes-memd'
        plugin.mkdir(parents=True)
        source = Path(os.environ.get('PLUGIN_SOURCE', REPO / 'memd' / 'clients' / 'python'))
        for item in [*source.glob('*.py'), source / 'plugin.yaml']:
            shutil.copy2(item, plugin / item.name)
        (home / 'memd').mkdir(exist_ok=True)
        # The checkout's plugin needs the daemon built from the same source.
        shutil.copy2(REPO / 'memd' / 'target-gnu' / 'release' / 'memd.exe', home / 'memd' / 'memd.exe')
        for folder in ('models', 'lib'):
            shutil.copytree(HERMES / 'memd' / folder, home / 'memd' / folder)
        shutil.copy2(HERMES / 'memd.json', home / 'memd.json')
    (home / 'config.yaml').write_text(config, encoding='utf-8')
    if sections:
        _merge(home / 'config.yaml', sections)


def _merge(path, sections):
    """Set second-level config keys by editing lines (values are written as inline JSON, which is YAML)."""
    lines = path.read_text(encoding='utf-8').rstrip().splitlines()
    for key, values in sections.items():
        if f'{key}:' not in lines:
            assert not any(line.startswith(f'{key}:') for line in lines), f'inline {key} section'
            lines.append(f'{key}:')
        start = lines.index(f'{key}:') + 1
        end = next((i for i in range(start, len(lines)) if lines[i] and not lines[i].startswith((' ', '#'))), len(lines))
        block = lines[start:end]
        for sub in values:
            found = [i for i, line in enumerate(block) if line.startswith(f'  {sub}:')]
            if found:
                stop = next((i for i in range(found[0] + 1, len(block)) if not block[i].startswith('   ')), len(block))
                del block[found[0]:stop]
        lines[start:end] = [f'  {sub}: {json.dumps(value)}' for sub, value in values.items()] + block
    path.write_text(''.join(f'{line}{chr(10)}' for line in lines), encoding='utf-8')


def delete(name):
    stop_daemon(name)
    done = subprocess.run([HERMES_CMD, 'profile', 'delete', name, '--yes'], capture_output=True, text=True)
    if profile(name).exists():
        print('could not delete profile', name, (done.stdout + done.stderr)[-300:], flush=True)


def reset(name, kind, user=(), facts=(), events=()):
    """A profile holding exactly these memories and no earlier conversations."""
    home = profile(name)
    stop_daemon(name)
    for pattern in ('state.db*', 'memd/memories.db*'):
        for path in home.glob(pattern):
            path.unlink()
    if kind == 'original':
        (home / 'memories').mkdir(exist_ok=True)
        # Original Hermes has no event records, so events sit in its notes.
        (home / 'memories' / 'MEMORY.md').write_text('\n§\n'.join([*facts, *events]), encoding='utf-8')
        (home / 'memories' / 'USER.md').write_text('\n§\n'.join(user), encoding='utf-8')
    else:
        spec = json.dumps({'user': list(user), 'facts': list(facts), 'events': list(events)})
        done = subprocess.run([venv_python(), '-I', __file__, 'seed', str(home), spec], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr[-1500:]


def _bind(home):
    os.environ['HERMES_HOME'] = home
    os.chdir(REPO)
    sys.path.insert(0, str(REPO))
    import hermes_bootstrap  # noqa: F401


def _seed(home, spec):
    _bind(home)
    from plugins.memory import load_memory_provider
    provider = load_memory_provider('hermes-memd')
    provider.initialize('seed', hermes_home=Path(home), agent_context='primary')
    store = provider.create_native_store(memory_enabled=True, user_profile_enabled=True,
                                         memory_char_limit=2200, user_char_limit=1375)
    store.load_from_disk()
    for target, entries in (('user', spec['user']), ('memory', spec['facts'])):
        for entry in entries:
            result = store.add(target, entry)
            assert result['success'], result
    for event in spec['events']:
        provider.ingest_memory({'content': event, 'kind': 'episodic'})
    provider.shutdown()


def stored(name, kind):
    home = profile(name)
    if kind == 'original':
        return [e.strip() for f in ('MEMORY.md', 'USER.md') if (home / 'memories' / f).exists()
                for e in (home / 'memories' / f).read_text(encoding='utf-8').split('§') if e.strip()]
    with closing(sqlite3.connect((home / 'memd' / 'memories.db').resolve().as_uri() + '?mode=ro', uri=True,
                                 timeout=10)) as db:
        return [json.loads(p)['content'] for p, in db.execute('SELECT payload FROM memories ORDER BY rowid')]


def _db(name):
    return sqlite3.connect((profile(name) / 'state.db').resolve().as_uri() + '?mode=ro', uri=True, timeout=10)


def _totals(name):
    if not (profile(name) / 'state.db').exists():
        return (0, 0, 0, 0), 0, 0
    with closing(_db(name)) as db:
        usage = db.execute('SELECT COALESCE(SUM(api_call_count),0), COALESCE(SUM(input_tokens),0), '
                           'COALESCE(SUM(cache_read_tokens),0), COALESCE(SUM(output_tokens),0) FROM sessions').fetchone()
        last = db.execute('SELECT COALESCE(MAX(id),0) FROM messages').fetchone()[0]
        count = db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0]
    return usage, last, count


def turn(name, question, resume=None, toolsets='memory,session_search', timeout=600):
    """One real turn. Usage is the change over every session in the profile, so subagent and compaction
    child sessions are counted."""
    BENCH.mkdir(parents=True, exist_ok=True)
    query = BENCH / f'query-{name}.txt'
    query.write_text(question, encoding='utf-8')
    before, last, _ = _totals(name)
    command = [HERMES_CMD, '-p', name, 'chat', '-Q', '-t', toolsets, '--query-file', str(query)]
    if resume:
        command += ['--resume', resume]
    for attempt in (1, 2):
        started = time.perf_counter()
        try:
            done = subprocess.run(command, cwd=BENCH, capture_output=True, text=True, encoding='utf-8',
                                  errors='replace', timeout=timeout)
        except subprocess.TimeoutExpired:
            done = None
        seconds = time.perf_counter() - started
        output = '' if done is None else done.stdout + done.stderr
        found = re.findall(r'session_id:\s*(\S+)', output)
        if done is not None and not done.returncode and found:
            break
        print('failed attempt', name, attempt, output[-300:].replace('\n', ' '), flush=True)
    else:
        return {'failed': output[-800:], 'answer': '', 'calls': [], 'api': 0, 'input': 0, 'cached': 0, 'output': 0}
    session = found[-1]
    after, _, _ = _totals(name)
    with closing(_db(name)) as db:
        rows = db.execute('SELECT session_id, role, content, tool_calls FROM messages WHERE id>? ORDER BY id',
                          (last,)).fetchall()
        lineage = {session}
        parent = dict(db.execute('SELECT id, parent_session_id FROM sessions').fetchall())
    node = session
    while parent.get(node):
        node = parent[node]
        lineage.add(node)
    answer, calls, child_calls, child_text, results = '', [], [], [], []
    for owner, role, content, tool_calls in rows:
        mine = owner in lineage
        if role == 'assistant' and content:
            if mine:
                answer = content
            else:
                child_text.append(content)
        if role == 'tool':
            results.append(str(content)[:600])
        for call in json.loads(tool_calls or '[]'):
            (calls if mine else child_calls).append(call['function']['name'] + ' ' + call['function']['arguments'][:600])
    api, inp, cached, out = (a - b for a, b in zip(after, before))
    return {'session': session, 'api': api, 'input': inp, 'cached': cached, 'output': out, 'answer': answer,
            'calls': calls, 'child_calls': child_calls, 'child_answers': child_text, 'results': results,
            'seconds': round(seconds, 1)}


def tokens(row):
    return row['input'] + row['cached'] + row['output']


def log_row(path, row):
    with path.open('a', encoding='utf-8') as out:
        out.write(json.dumps(row) + '\n')


if __name__ == '__main__':
    {'seed': _seed}[sys.argv[1]](sys.argv[2], json.loads(sys.argv[3]))
