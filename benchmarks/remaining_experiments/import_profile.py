"""Which imports cost one Hermes agent the most memory, and which project line pulls each of them in.

Runs a real agent (scripted local model, no tokens) with every import measured.

usage: python import_profile.py [source]   (worker is internal)
"""
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil

import ram_agents as r

MB = 1024 * 1024


def worker(source):
    import builtins
    process = psutil.Process()
    committed = lambda: process.memory_info().private / MB
    real, stack, groups = builtins.__import__, [], {}
    root = os.path.normcase(source)

    def importer():
        """The nearest line of the project on the stack: where the dependency is pulled in from."""
        frame = sys._getframe(2)
        while frame:
            name = os.path.normcase(frame.f_code.co_filename)
            if name.startswith(root) and 'envs' not in name and 'benchmarks' not in name:
                return f'{os.path.relpath(frame.f_code.co_filename, source)}:{frame.f_lineno}'.replace('\\', '/')
            frame = frame.f_back
        return '?'

    def measured(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name in sys.modules:
            return real(name, globals, locals, fromlist, level)
        top, before = name.partition('.')[0], committed()
        outer = not any(item[0] == top for item in stack)
        where = importer() if outer and not (groups.get(top) or {}).get('from') else None
        stack.append([top, 0.0])
        try:
            return real(name, globals, locals, fromlist, level)
        finally:
            total = committed() - before
            _, inner = stack.pop()
            if stack:
                stack[-1][1] += total
            entry = groups.setdefault(top, {'own_mb': 0.0, 'with_dependencies_mb': 0.0, 'from': None})
            entry['from'] = entry['from'] or where
            entry['own_mb'] += total - inner
            if outer:
                entry['with_dependencies_mb'] += total

    builtins.__import__ = measured
    sys.path[0] = source
    import hermes_bootstrap  # noqa: F401
    from cli import HermesCLI, _configure_quiet_agent
    cli = HermesCLI()
    assert cli._ensure_runtime_credentials() and cli._init_agent()
    _configure_quiet_agent(cli.agent)
    history = []
    for text in ('Hello.', 'SAVE: The export limit is 50 files.', 'FIND: Orion', 'Thanks.'):
        history = cli.agent.run_conversation(text, conversation_history=history).get('messages', history)
    builtins.__import__ = real
    third_party = {k: v for k, v in groups.items() if not (Path(source) / k).exists()
                   and not (Path(source) / f'{k}.py').exists() and k not in sys.stdlib_module_names}
    top = sorted(third_party.items(), key=lambda i: -i[1]['with_dependencies_mb'])[:18]
    sys.__stdout__.write('@@' + json.dumps({
        'agent_committed_mb': round(committed(), 1),
        'modules': len(sys.modules),
        'third_party': [{'package': k, **{n: round(v, 1) if isinstance(v, float) else v for n, v in d.items()}}
                        for k, d in top]}) + '\n')
    sys.__stdout__.flush()


def run(source, arm='fork-builtin', repeats=1):
    """One or more measured agents; returns the last report and every committed figure."""
    memd = r.ARMS[arm][1]
    reports = []
    for _ in range(repeats):
        root = r.WORK / ('imports-' + uuid.uuid4().hex[:6])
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
            python = r.PYTHONS[r.UPSTREAM if Path(source) == r.UPSTREAM else r.FORK]
            done = subprocess.run([str(python), __file__, 'worker', str(source)], cwd=home, env=env,
                                  capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)
            assert done.returncode == 0 and '@@' in done.stdout, done.stderr[-2000:]
            reports.append(json.loads(done.stdout.split('@@', 1)[1].splitlines()[0]))
        finally:
            r.stop_daemons(root)
            server.terminate()
            for path in [*root.glob('home/memd/models'), *root.glob('home/memd/lib')]:
                shutil.rmtree(path, ignore_errors=True)
    return reports[-1], [report['agent_committed_mb'] for report in reports]


if __name__ == '__main__':
    if sys.argv[1:2] == ['worker']:
        worker(sys.argv[2])
    else:
        report, _ = run(Path(sys.argv[1]) if len(sys.argv) > 1 else r.FORK)
        print('agent', report['agent_committed_mb'], 'MB,', report['modules'], 'modules')
        for row in report['third_party']:
            print(f"{row['package']:20s} {row['with_dependencies_mb']:6.1f} with deps {row['own_mb']:6.1f} own  from {row['from']}")
        (r.HERE / 'results' / 'import-profile.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
