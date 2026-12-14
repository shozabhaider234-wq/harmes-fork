"""Total RAM of full Hermes agent processes: genuine upstream Hermes against this fork with memd.

Every agent is a real ``HermesCLI`` with its default tools, kept alive after real turns that call real memory
tools. Only the model is replaced, by a local server with scripted replies, so all setups get identical
replies and no tokens are spent.

usage: python ram_agents.py run [repeats] [counts]   (fake / worker / seed are internal)
"""
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FORK = HERE.parents[1]
UPSTREAM = FORK.parent / 'hermes-baseline'
# Original Hermes with only the deferred tool-search stemmer applied: a tracked-files copy of UPSTREAM.
UPSTREAM_LAZY = Path('E:/AI_Project_Sem3/bench-tmp/upstream-lazy')
ENVS = FORK / 'benchmarks' / 'hermes_vs_memd' / 'envs'
PYTHONS = {UPSTREAM: ENVS / 'upstream-py3140' / 'Scripts' / 'python.exe',
           UPSTREAM_LAZY: ENVS / 'upstream-py3140' / 'Scripts' / 'python.exe',
           FORK: ENVS / 'fork-py3140' / 'Scripts' / 'python.exe'}
INSTALLED = Path(os.environ.get('LOCALAPPDATA', '')) / 'hermes'
# The fork's plugin needs the daemon built from the same source; the installed one may be older.
BUILT = Path(os.environ.get('MEMD_BUILT', FORK / 'memd' / 'target-gnu' / 'release' / 'memd.exe'))
# Both can point at frozen copies, so a long run is not affected by edits made meanwhile.
PLUGIN = Path(os.environ.get('MEMD_PLUGIN', FORK / 'memd' / 'clients' / 'python'))
INT8 = Path('E:/AI_Project_Sem3/bench-tmp/quant-models/int8')
WORK = Path('E:/AI_Project_Sem3/bench-tmp/ram')
MB = 1024 * 1024
# arm: (source, memd, one home shared by every agent)
ARMS = {'upstream': (UPSTREAM, False, True), 'upstream-lazy': (UPSTREAM_LAZY, False, True), 'fork-builtin': (FORK, False, True),
        'fork-memd-shared': (FORK, True, True), 'fork-memd-separate': (FORK, True, False),
        'fork-memd-shared-int8': (FORK, True, True)}
SEPARATE_LIMIT = 10  # 20 daemons plus 20 agents does not fit in this machine's free memory
USER = ['User prefers answers in one short sentence.']
FACTS = ['The Orion service deploys to region eu-north-1.',
         'The Ember queue retries failed messages five times before moving them to the dead letter queue.',
         'The Granite API rate limit is 600 requests per minute for each client key.',
         'The Cobalt batch job runs nightly at 02:00 UTC and writes parquet files to the archive bucket.',
         'The Delta dashboard refresh interval is fifteen minutes; its data source is the reporting replica.']


# --- local model -----------------------------------------------------------------------------------------------

def reply_for(body):
    """SAVE: calls the memory tool, FIND: calls the setup's search tool, anything else is plain text."""
    messages = body.get('messages', [])
    last = messages[-1] if messages else {}
    content = last.get('content')
    if isinstance(content, list):
        content = ' '.join(part.get('text', '') for part in content if isinstance(part, dict))
    content = str(content or '')
    names = [t['function']['name'] for t in body.get('tools') or []]
    if last.get('role') != 'tool':
        save = re.search(r'SAVE: (.+?\.)', content)
        find = re.search(r'FIND: (\w+)', content)
        if save and 'memory' in names:
            return None, ('memory', {'action': 'add', 'target': 'memory', 'content': save.group(1)})
        if find:
            if 'memd_memory' in names:
                return None, ('memd_memory', {'action': 'recall', 'query': find.group(1) + ' service region'})
            if 'session_search' in names:
                return None, ('session_search', {'query': find.group(1)})
            if 'tool_call' in names:
                inner = 'session_search' if 'memd' not in json.dumps(body.get('tools')) else 'memd_memory'
                args = ({'query': find.group(1)} if inner == 'session_search'
                        else {'action': 'recall', 'query': find.group(1) + ' service region'})
                return None, ('tool_call', {'calls': [{'name': inner, 'arguments': args}]})
    return 'Done.', None


def fake(port_file, log_file):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, value):
            data = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.send_json({'object': 'list', 'data': [{'id': 'fake-model', 'object': 'model',
                                                        'context_length': 128000}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])) or b'{}')
            if 'messages' not in body:
                return self.send_json({})
            text, call = reply_for(body)
            last = body['messages'][-1]
            with lock, open(log_file, 'a', encoding='utf-8') as out:
                out.write(json.dumps({'tools': [t['function']['name'] for t in body.get('tools') or []],
                                      'chars': len(json.dumps(body)),
                                      'tool_result': str(last.get('content'))[:600] if last.get('role') == 'tool'
                                      else None, 'call': call and call[0]}) + '\n')
            message = {'role': 'assistant', 'content': text}
            if call:
                message['tool_calls'] = [{'index': 0, 'id': f'call_{random.randrange(10**12)}', 'type': 'function',
                                          'function': {'name': call[0], 'arguments': json.dumps(call[1])}}]
            finish = 'tool_calls' if call else 'stop'
            usage = {'prompt_tokens': 1000, 'completion_tokens': 10, 'total_tokens': 1010}
            base = {'id': 'x', 'created': 0, 'model': 'fake-model'}
            if not body.get('stream'):
                return self.send_json({**base, 'object': 'chat.completion', 'usage': usage,
                                       'choices': [{'index': 0, 'message': message, 'finish_reason': finish}]})
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Connection', 'close')
            self.end_headers()
            for chunk in ({'choices': [{'index': 0, 'delta': message, 'finish_reason': None}]},
                          {'choices': [{'index': 0, 'delta': {}, 'finish_reason': finish}]},
                          {'choices': [], 'usage': usage}):
                self.wfile.write(f'data: {json.dumps({**base, "object": "chat.completion.chunk", **chunk})}\n\n'
                                 .encode())
            self.wfile.write(b'data: [DONE]\n\n')
            self.close_connection = True

    class Server(ThreadingHTTPServer):
        request_queue_size = 128

    server = Server(('127.0.0.1', 0), Handler)
    Path(port_file).write_text(str(server.server_address[1]), encoding='utf-8')
    server.serve_forever()


# --- one agent -------------------------------------------------------------------------------------------------

def say(**value):
    sys.__stdout__.write('@@' + json.dumps(value) + '\n')
    sys.__stdout__.flush()


def worker(source):
    sys.path[0] = source
    import hermes_bootstrap  # noqa: F401
    from cli import HermesCLI, _configure_quiet_agent
    import cli as cli_module
    import hermes_state
    cli = HermesCLI()
    assert cli._ensure_runtime_credentials(), 'no credentials'
    assert cli._init_agent(), 'agent init failed'
    _configure_quiet_agent(cli.agent)
    manager = getattr(cli.agent, '_memory_manager', None)
    say(ready=True, source=str(Path(cli_module.__file__).parent), state_source=str(Path(hermes_state.__file__).parent),
        tools=len(cli.agent.tools or []), providers=[p.name for p in getattr(manager, 'providers', [])])
    history = []
    for line in sys.stdin:
        if line.strip() == 'exit':
            break
        result = cli.agent.run_conversation(json.loads(line), conversation_history=history)
        history = result.get('messages', history)
        say(answer=str(result.get('final_response'))[:80], messages=len(history))


class Agent:
    def __init__(self, source, home, log):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('HERMES') and not k.endswith(('_API_KEY', '_TOKEN'))}
        env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / 'runtime'), PYTHONIOENCODING='utf-8')
        self.err = open(log, 'w', encoding='utf-8')
        self.process = subprocess.Popen([str(PYTHONS[source]), __file__, 'worker', str(source)], cwd=home, env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True,
                                        encoding='utf-8', errors='replace')
        self.messages = []
        self.event = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            if '@@' in line:
                self.messages.append(json.loads(line.split('@@', 1)[1]))
                self.event.set()
        self.event.set()

    def wait(self, count, timeout=600):
        # Counts awake time only: a standby in the middle of a run freezes the agents for minutes.
        left, last = timeout, time.time()
        while len(self.messages) < count:
            now = time.time()
            left, last = left - min(now - last, 1.0), now
            if self.process.poll() is not None or left <= 0:
                raise RuntimeError(f'agent stopped or timed out, see {self.err.name}')
            self.event.wait(0.2)
            self.event.clear()
        return self.messages[count - 1]

    def send(self, value):
        self.process.stdin.write(value + '\n')
        self.process.stdin.flush()


# --- measurement -----------------------------------------------------------------------------------------------

def daemons(root):
    import psutil
    found = []
    for process in psutil.process_iter(['name']):
        try:
            if process.info['name'] == 'memd.exe' and str(root).casefold() in ' '.join(process.cmdline()).casefold().replace('/', '\\'):
                found.append(process)
        except psutil.Error:
            pass
    return found


def measure(agents, root):
    """Private committed bytes (unaffected by paging), private working set (USS) and working set, in MB."""
    import psutil
    memd = {p.pid: p for p in daemons(root)}
    mine = {}
    for agent in agents:
        top = psutil.Process(agent.process.pid)
        for process in [top, *top.children(recursive=True)]:
            if process.pid not in memd:
                mine[process.pid] = process
    out = {'agent_processes': len(mine), 'daemons': len(memd)}
    for label, group in (('agents', mine), ('memd', memd)):
        sums = [0, 0, 0]
        for process in group.values():
            try:
                info = process.memory_full_info()
            except psutil.Error:
                continue
            sums = [sums[0] + info.private, sums[1] + info.uss, sums[2] + info.rss]
        for key, value in zip(('committed', 'uss', 'working_set'), sums):
            out[f'{label}_{key}'] = round(value / MB, 1)
    for key in ('committed', 'uss', 'working_set'):
        out[f'total_{key}'] = round(out[f'agents_{key}'] + out[f'memd_{key}'], 1)
    out['available_mb'] = round(psutil.virtual_memory().available / MB)
    return out


def settled(agents, root):
    time.sleep(8)
    samples = []
    for _ in range(5):
        samples.append(measure(agents, root))
        time.sleep(1)
    return {key: statistics.median(s[key] for s in samples) for key in samples[0]}


def seed(home):
    """Run with the fork environment: put the seed facts into this home's memd store."""
    os.environ['HERMES_HOME'] = home
    sys.path[0] = str(FORK)
    import hermes_bootstrap  # noqa: F401
    from plugins.memory import load_memory_provider
    provider = load_memory_provider('hermes-memd')
    provider.initialize('seed', hermes_home=Path(home), agent_context='primary')
    store = provider.create_native_store(memory_enabled=True, user_profile_enabled=True,
                                         memory_char_limit=2200, user_char_limit=1375)
    store.load_from_disk()
    for target, entries in (('user', USER), ('memory', FACTS)):
        for entry in entries:
            assert store.add(target, entry)['success']
    provider.shutdown()


def make_home(home, memd, port):
    home.mkdir(parents=True)
    (home / 'config.yaml').write_text(
        'model:\n  provider: custom\n  default: fake-model\n'
        f'  base_url: http://127.0.0.1:{port}/v1\n  api_key: local-test-key\n  context_length: 128000\n'
        f"memory:\n  provider: {'hermes-memd' if memd else chr(39) * 2}\n  memory_enabled: true\n"
        '  user_profile_enabled: true\n', encoding='utf-8')
    if not memd:
        (home / 'memories').mkdir()
        (home / 'memories' / 'MEMORY.md').write_text('\n§\n'.join(FACTS), encoding='utf-8')
        (home / 'memories' / 'USER.md').write_text('\n§\n'.join(USER), encoding='utf-8')
        return
    plugin = home / 'plugins' / 'hermes-memd'
    plugin.mkdir(parents=True)
    source = PLUGIN
    for item in [*source.glob('*.py'), source / 'plugin.yaml']:
        shutil.copy2(item, plugin / item.name)
    (home / 'memd').mkdir()
    shutil.copy2(BUILT, home / 'memd' / 'memd.exe')
    for folder in ('models', 'lib'):
        shutil.copytree(INSTALLED / 'memd' / folder, home / 'memd' / folder)
    shutil.copy2(INSTALLED / 'memd.json', home / 'memd.json')
    done = subprocess.run([str(PYTHONS[FORK]), __file__, 'seed', str(home)], capture_output=True, text=True,
                          timeout=3600)  # generous: a standby freezes the clock too
    assert done.returncode == 0, done.stderr[-2000:]


def reembed(home):
    """Run with the fork environment: ``hermes memd reembed`` on this home, to the int8 model."""
    os.environ['HERMES_HOME'] = home
    sys.path[0] = str(FORK)
    import importlib
    import hermes_bootstrap  # noqa: F401
    from plugins.memory import load_memory_provider
    package = type(load_memory_provider('hermes-memd')).__module__.rpartition('.')[0]
    sys.exit(importlib.import_module(package + '.profile_reembed').reembed(Path(home), INT8, apply=True))


def stop_daemons(root):
    import psutil
    found = daemons(root)
    for process in found:
        process.terminate()
    psutil.wait_procs(found, timeout=15)


def one_run(arm, count, repeat, run_dir):
    source, memd, shared = ARMS[arm]
    root = run_dir / f'{arm}-{count}-{repeat}'
    root.mkdir(parents=True)
    port_file, model_log = root / 'port', root / 'model.jsonl'
    server = subprocess.Popen([sys.executable, __file__, 'fake', str(port_file), str(model_log)])
    agents = []
    try:
        while not port_file.exists() or not port_file.read_text():
            time.sleep(0.05)
        port = port_file.read_text()
        homes = [root / ('home' if shared else f'home{i}') for i in range(count)]
        for home in dict.fromkeys(homes):
            make_home(home, memd, port)
        stop_daemons(root)  # seeding must not leave a daemon running before the agents start one
        if arm.endswith('int8'):
            time.sleep(1)
            for home in dict.fromkeys(homes):
                done = subprocess.run([str(PYTHONS[FORK]), __file__, 'reembed', str(home)], capture_output=True,
                                      text=True, timeout=3600, env={**os.environ, 'HERMES_HOME': str(home)})
                assert done.returncode == 0 and 'Re-embedded' in done.stdout, done.stdout + done.stderr[-1500:]
        row = {'arm': arm, 'agents': count, 'repeat': repeat}
        started = time.time()
        agents = [Agent(source, home, root / f'agent{i}.log') for i, home in enumerate(homes)]
        ready = [agent.wait(1) for agent in agents]
        row['start_seconds'] = round(time.time() - started, 1)
        row['agent_info'] = ready[0]
        for info in ready:
            assert Path(info['source']) == source and Path(info['state_source']) == source, info
            assert info['providers'] == (['hermes-memd'] if memd else []), info
        row['ready'] = settled(agents, root)
        peak = {}
        stop = threading.Event()

        def sample():
            while not stop.wait(0.5):
                now = measure(agents, root)
                for key in ('total_committed', 'total_uss', 'total_working_set'):
                    peak[key] = max(peak.get(key, 0), now[key])

        sampler = threading.Thread(target=sample)
        sampler.start()
        turns = ('Hello.', 'SAVE: The agent {} export limit is 50 files.', 'FIND: Orion', 'Thanks.')
        try:
            for number, text in enumerate(turns, start=2):
                for i, agent in enumerate(agents):
                    agent.send(json.dumps(text.format(i)))
                for agent in agents:
                    agent.wait(number)
        finally:
            stop.set()
            sampler.join()
        row['peak'] = peak
        row['after'] = settled(agents, root)
        log = [json.loads(line) for line in model_log.open(encoding='utf-8')]
        row['requests'] = len(log)
        row['tool_calls'] = {name: sum(r['call'] == name for r in log) for name in {r['call'] for r in log} if name}
        results = [r['tool_result'] for r in log if r['tool_result']]
        row['tool_errors'] = [r[:300] for r in results if '"error"' in r or '"success": false' in r][:5]
        row['found_orion'] = sum('eu-north-1' in r for r in results)
        row['tools_in_request'] = log[0]['tools']
        saved = 0
        for home in dict.fromkeys(homes):
            if memd:
                import sqlite3
                current = max((home / 'memd').glob('memories*.db'), key=lambda path: path.stat().st_mtime)
                db = sqlite3.connect(current.resolve().as_uri() + '?mode=ro', uri=True)
                saved += db.execute("SELECT COUNT(*) FROM memories WHERE payload LIKE '%export limit is 50%'").fetchone()[0]
                db.close()
            else:
                saved += (home / 'memories' / 'MEMORY.md').read_text(encoding='utf-8').count('export limit is 50')
        row['saved_facts'] = saved
        return row
    finally:
        for agent in agents:
            try:
                agent.send('exit')
                agent.process.wait(timeout=60)
            except Exception:
                agent.process.kill()
            agent.err.close()
        stop_daemons(root)
        server.terminate()
        # Model files are large; keep only the logs.
        for folder in root.glob('home*/memd/models'):
            shutil.rmtree(folder, ignore_errors=True)


def measured_already():
    """How often each (arm, agents) was measured in the result files named by ``RAM_DONE``."""
    from collections import Counter
    names = [name for name in os.environ.get('RAM_DONE', '').split(',') if name]
    return Counter((row['arm'], row['agents']) for name in names
                   for row in map(json.loads, (HERE / 'results' / name).open(encoding='utf-8')))


def run(repeats, counts, arms):
    done = measured_already()
    run_dir = WORK / time.strftime('%H%M%S')
    out = HERE / 'results' / f'ram-agents-{run_dir.name}.jsonl'
    for repeat in range(1, repeats + 1):
        for count in counts:
            order = list(arms)
            random.Random(repeat * 100 + count).shuffle(order)
            for arm in order:
                if arm == 'fork-memd-separate' and count > SEPARATE_LIMIT:
                    continue
                if done[(arm, count)] >= repeat:
                    continue
                for attempt in range(3):
                    try:
                        row = one_run(arm, count, repeat + 100 * attempt, run_dir)  # a fresh folder each time
                        break
                    except (RuntimeError, AssertionError, subprocess.TimeoutExpired) as error:
                        print('retrying', arm, count, str(error)[:200], flush=True)
                else:
                    raise RuntimeError(f'{arm} with {count} agents failed three times')
                with out.open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps(row) + '\n')
                print(repeat, count, arm, 'ready', row['ready']['total_committed'], row['ready']['total_uss'],
                      'after', row['after']['total_committed'], row['after']['total_uss'], 'peak', row['peak'].get('total_committed'),
                      'daemons', row['after']['daemons'], 'procs', row['after']['agent_processes'], 'avail',
                      row['after']['available_mb'], 'saved', row['saved_facts'], 'found', row['found_orion'],
                      'calls', row['tool_calls'], 'errors', len(row['tool_errors']), flush=True)
    print('results', out)


if __name__ == '__main__':
    mode = sys.argv[1]
    if mode == 'fake':
        fake(sys.argv[2], sys.argv[3])
    elif mode == 'worker':
        worker(sys.argv[2])
    elif mode == 'seed':
        seed(sys.argv[2])
    elif mode == 'reembed':
        reembed(sys.argv[2])
    else:
        repeats = int(sys.argv[2]) if len(sys.argv) > 2 else 3
        counts = [int(x) for x in sys.argv[3].split(',')] if len(sys.argv) > 3 else [1, 5, 10, 20]
        run(repeats, counts, sys.argv[4].split(',') if len(sys.argv) > 4 else list(ARMS))
