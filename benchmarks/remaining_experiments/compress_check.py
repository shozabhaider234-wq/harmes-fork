"""Prefetch deduplication and memory consistency across a real compression. A scripted model, no tokens.

One agent (real HermesCLI, real daemon, ``task_prefetch`` on) is asked about the same fact repeatedly, the fact is
edited, the history is compressed the way ``/compress`` does it (which starts a child session), and what each
message carried is read back from the session database.

usage: python compress_check.py   (worker is internal)
"""
import json
import os
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import ram_agents as r

OLD = 'The Orion service deploys to region eu-north-1.'
NEW = 'The Orion service deploys to region us-west-2.'
FILLER = 'Log excerpt for the record, nothing to answer: ' + 'the nightly batch finished and archived its output files; ' * 60
ASK = [('first', 'What region does the Orion service deploy to?'),
       ('same again', 'Remind me which region Orion deploys to.'),
       ('after edit', 'And now, what region does the Orion service deploy to?'),
       ('after edit, again', 'Which region does Orion deploy to now?'),
       *[(f'filler {i}', FILLER + str(i)) for i in range(1, 9)],
       ('COMPRESS', None),
       ('after compression', 'Sorry, what region does the Orion service deploy to?'),
       ('after compression, again', 'Which region does Orion deploy to?')]


def attached(home, session_id):
    """(memory text attached to the last user message of this session, whether it is still in context)."""
    with closing(sqlite3.connect((Path(home) / 'state.db').resolve().as_uri() + '?mode=ro', uri=True)) as db:
        row = db.execute("SELECT api_content, active FROM messages WHERE session_id=? AND role='user' "
                         "ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
        live = db.execute("SELECT COUNT(*) FROM messages WHERE session_id=? AND active=1 AND "
                          "(api_content LIKE '%Orion%' OR content LIKE '%Orion%')", (session_id,)).fetchone()[0]
    block = (row[0] or '').split('Memory matching this message', 1)[1][:260] if row and 'Memory matching' in (row[0] or '') else ''
    return block, live


def worker(source, home):
    sys.path[0] = source
    import hermes_bootstrap  # noqa: F401
    from cli import HermesCLI, _configure_quiet_agent
    from agent.conversation_compression_manual import compress_now, parse_compress_args
    cli = HermesCLI()
    assert cli._ensure_runtime_credentials() and cli._init_agent()
    _configure_quiet_agent(cli.agent)
    history, rows = [], []
    for label, text in ASK:
        if label == 'after edit':  # the fact changes after it was attached once
            store = cli.agent._memory_store
            assert store.replace('memory', 'Orion service deploys', NEW)['success']
        if text is None:
            before = len(history)
            result = compress_now(cli.agent, history, parse_compress_args(''), task_id=cli.agent.session_id)
            history = result.after_messages
            cli.agent._flush_messages_to_session_db(history, None)
            rows.append({'turn': label, 'status': result.status, 'messages_before': before,
                         'messages_after': len(history), 'new_session': cli.agent.session_id})
            continue
        result = cli.agent.run_conversation(text, conversation_history=history)
        history = result.get('messages', history)
        block, live = attached(home, cli.agent.session_id)
        rows.append({'turn': label, 'attached': block, 'orion_messages_in_context': live,
                     'session': cli.agent.session_id})
    sys.__stdout__.write('@@' + json.dumps(rows) + '\n')
    sys.__stdout__.flush()


def main():
    root = r.WORK / ('compress-' + time.strftime('%H%M%S'))
    root.mkdir(parents=True)
    port_file = root / 'port'
    server = subprocess.Popen([sys.executable, r.__file__, 'fake', str(port_file), str(root / 'model.jsonl')])
    try:
        while not port_file.exists() or not port_file.read_text():
            time.sleep(0.05)
        home = root / 'home'
        r.make_home(home, True, port_file.read_text())
        meta = home / 'memd.json'
        meta.write_text(json.dumps({**json.loads(meta.read_text(encoding='utf-8-sig')), 'task_prefetch': True}),
                        encoding='utf-8')
        r.stop_daemons(home)
        env = {k: v for k, v in os.environ.items() if not k.startswith('HERMES') and not k.endswith(('_API_KEY', '_TOKEN'))}
        env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / 'runtime'), PYTHONIOENCODING='utf-8')
        done = subprocess.run([str(r.PYTHONS[r.FORK]), __file__, 'worker', str(r.FORK), str(home)], cwd=home, env=env,
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=1800)
        assert done.returncode == 0 and '@@' in done.stdout, done.stdout[-1500:] + done.stderr[-2500:]
        rows = json.loads(done.stdout.split('@@', 1)[1].splitlines()[0])
        for row in rows:
            print(json.dumps(row))
        (r.HERE / 'results' / 'compress-check.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
    finally:
        r.stop_daemons(root)
        server.terminate()
        for path in [*root.glob('home/memd/models'), *root.glob('home/memd/lib')]:
            import shutil
            shutil.rmtree(path, ignore_errors=True)


if __name__ == '__main__':
    worker(*sys.argv[2:4]) if sys.argv[1:2] == ['worker'] else main()
