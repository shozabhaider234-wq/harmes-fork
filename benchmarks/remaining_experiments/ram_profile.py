"""Where the memory of the memd daemon and of one Hermes agent process goes. No model calls.

usage: python ram_profile.py daemon|agent   (worker is internal)
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path

import psutil

import local_measure as m
import ram_agents as r

MB = 1024 * 1024


class _Region(ctypes.Structure):
    _fields_ = [('base', ctypes.c_void_p), ('allocation_base', ctypes.c_void_p), ('allocation_protect', wintypes.DWORD),
                ('partition', wintypes.WORD), ('size', ctypes.c_size_t), ('state', wintypes.DWORD),
                ('protect', wintypes.DWORD), ('kind', wintypes.DWORD)]


def private_allocations(pid):
    """Committed private memory per allocation, in MB, largest first."""
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.OpenProcess.restype = wintypes.HANDLE
    api.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_Region), ctypes.c_size_t]
    api.VirtualQueryEx.restype = ctypes.c_size_t
    handle = api.OpenProcess(0x0400, False, pid)
    region, address, sizes = _Region(), 0, {}
    while api.VirtualQueryEx(handle, address, ctypes.byref(region), ctypes.sizeof(region)):
        if region.state == 0x1000 and region.kind == 0x20000:  # MEM_COMMIT, MEM_PRIVATE
            sizes[region.allocation_base] = sizes.get(region.allocation_base, 0) + region.size
        address = (region.base or 0) + region.size
    api.CloseHandle(wintypes.HANDLE(handle))
    return sorted((value / MB for value in sizes.values()), reverse=True)


def snapshot(pid):
    info = psutil.Process(pid).memory_full_info()
    sizes = private_allocations(pid)
    return {'committed_mb': round(info.private / MB, 1), 'private_ws_mb': round(info.uss / MB, 1),
            'working_set_mb': round(info.rss / MB, 1), 'peak_working_set_mb': round(info.peak_wset / MB, 1),
            'allocations_over_8mb': [round(size) for size in sizes if size >= 8],
            'private_regions_mb': round(sum(sizes), 1)}


def daemon_stages(label, extra):
    folder = m.WORK / ('ramd-' + uuid.uuid4().hex[:6])
    folder.mkdir(parents=True)
    pipe = 'memd-ram-' + uuid.uuid4().hex
    env = {**os.environ, 'ORT_DYLIB_PATH': str(m.ORT),
           'PATH': str(m.MEMD_DIR / 'msys2' / 'mingw64' / 'bin') + os.pathsep + os.environ['PATH']}
    process = subprocess.Popen([str(m.EXE), '--pipe', pipe, '--store', str(folder / 'memories.db'), *extra],
                               env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rows = []
    try:
        deadline = time.time() + 60
        while True:
            try:
                with m.MemdClient(pipe_name=pipe, timeout=1) as client:
                    client.ping()
                break
            except Exception:
                assert process.poll() is None and time.time() < deadline
                time.sleep(0.05)
        records = [json.loads(line) for line in m.DATA.open(encoding='utf-8')]

        def mark(stage):
            time.sleep(1)
            rows.append({'daemon': label, 'stage': stage, **snapshot(process.pid)})
            print(json.dumps(rows[-1]), flush=True)

        mark('started')
        with m.MemdClient(pipe_name=pipe, timeout=600) as client:
            client.store(m.entry(records[0]))
            mark('one short record stored')
            for item in records[1:1000]:
                client.store(m.entry(item))
            mark('1,000 records stored')
            for item in records[:100]:
                client.retrieve(item['content'][:80], k=10, scope=m.SCOPE, mode='hybrid')
            mark('100 searches')
            client.store({**m.entry(records[0]), 'content': 'long ' + ' '.join(f'word{i}' for i in range(3000))})
            mark('one 512-token record stored')
    finally:
        process.terminate()
        process.wait(timeout=20)
        shutil.rmtree(folder, ignore_errors=True)
    return rows


def daemon():
    rows = daemon_stages('synthetic embeddings (no model)', ['--synthetic'])
    rows += daemon_stages('real model', ['--model-dir', str(m.MODEL), '--ort-dylib', str(m.ORT)])
    (m.OUT / 'ram-daemon.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')


# --- one agent -------------------------------------------------------------------------------------------------

def worker(source):
    """A Hermes agent that reports committed memory per stage and per imported package."""
    import builtins
    process = psutil.Process()
    committed = lambda: process.memory_info().private / MB
    stages = [('interpreter and this script', committed())]
    packages, stack = {}, []
    real = builtins.__import__

    def measured(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name in sys.modules:
            return real(name, globals, locals, fromlist, level)
        before = committed()
        stack.append(0.0)
        try:
            return real(name, globals, locals, fromlist, level)
        finally:
            total = committed() - before
            own = total - stack.pop()
            if stack:
                stack[-1] += total
            top = name.partition('.')[0]
            packages[top] = packages.get(top, 0.0) + own

    builtins.__import__ = measured
    sys.path[0] = source
    import hermes_bootstrap  # noqa: F401
    from cli import HermesCLI, _configure_quiet_agent
    stages.append(('imports of cli', committed()))
    cli = HermesCLI()
    stages.append(('HermesCLI()', committed()))
    assert cli._ensure_runtime_credentials() and cli._init_agent()
    _configure_quiet_agent(cli.agent)
    stages.append(('agent initialised', committed()))
    history = []
    for text in ('Hello.', 'SAVE: The export limit is 50 files.', 'FIND: Orion', 'Thanks.'):
        history = cli.agent.run_conversation(text, conversation_history=history).get('messages', history)
    stages.append(('four turns', committed()))
    builtins.__import__ = real
    import gc
    gc.collect()
    stages.append(('after gc.collect', committed()))
    sys.__stdout__.write('@@' + json.dumps({
        'stages': [[name, round(value, 1)] for name, value in stages],
        'packages': {name: round(size, 1) for name, size in sorted(packages.items(), key=lambda i: -i[1])[:25]},
        'imported_total_mb': round(sum(packages.values()), 1), 'modules': len(sys.modules),
        'process': snapshot(os.getpid())}) + '\n')
    sys.__stdout__.flush()


def agent():
    result = {}
    for arm in ('upstream', 'fork-builtin', 'fork-memd-shared'):
        source, memd, _ = r.ARMS[arm]
        root = r.WORK / ('profile-' + uuid.uuid4().hex[:6])
        root.mkdir(parents=True)
        port_file = root / 'port'
        server = subprocess.Popen([sys.executable, r.__file__, 'fake', str(port_file), str(root / 'model.jsonl')])
        try:
            while not port_file.exists() or not port_file.read_text():
                time.sleep(0.05)
            home = root / 'home'
            r.make_home(home, memd, port_file.read_text())
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith('HERMES') and not k.endswith(('_API_KEY', '_TOKEN'))}
            env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / 'runtime'), PYTHONIOENCODING='utf-8')
            done = subprocess.run([str(r.PYTHONS[source]), __file__, 'worker', str(source)], cwd=home, env=env,
                                  capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)
            assert done.returncode == 0 and '@@' in done.stdout, done.stderr[-2000:]
            result[arm] = json.loads(done.stdout.split('@@', 1)[1].splitlines()[0])
            print(arm, json.dumps(result[arm]), flush=True)
        finally:
            r.stop_daemons(root)
            server.terminate()
            for path in [*root.glob('home/memd/models'), *root.glob('home/memd/lib')]:
                shutil.rmtree(path, ignore_errors=True)
    (m.OUT / 'ram-agent-profile.json').write_text(json.dumps(result, indent=2), encoding='utf-8')


if __name__ == '__main__':
    if sys.argv[1] == 'worker':
        worker(sys.argv[2])
    else:
        {'daemon': daemon, 'agent': agent}[sys.argv[1]]()
