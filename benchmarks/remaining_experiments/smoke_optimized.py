"""End-to-end smoke test of ``memd/optimized/`` on a throwaway profile with the real model. Not a benchmark.

One session (a correction, a new fact, an event, an idea not to keep, then session end), then two fresh sessions
that must answer from what was stored. Every check prints PASS or FAIL.

usage: python smoke_optimized.py [INT8_MODEL_DIR]    (without the folder the 32-bit model is used)
"""
import json
import sqlite3
import subprocess
import sys
from contextlib import closing

import harness as h
from extract_bench import CODEX, converse, stored_records, usage

NAME = 'rxsmoke'
OPTIMIZED = h.REPO / 'memd' / 'optimized'
USER = ['The user works at Corvid Analytics.']
FACTS = ['The release train leaves on Mondays.', 'The warehouse database is Snowflake.']
EVENTS = ['On 3 May the nightly export failed because a certificate had expired.']
TURNS = [
    'Morning! The release train leaves on Fridays from now on.',
    'What does idempotent mean? One sentence.',
    'Our alerts go through PagerDuty.',
    'Maybe we will move the warehouse to BigQuery one day, nothing decided.',
    'Yesterday the staging disk filled up during a load test.',
    'When does the release train leave?',
    'I left Corvid last month, I work at Halcyon Robotics now.',
]


class Session:
    id, turns = 'smoke', TURNS


def shipped_memory():
    """The ``memory:`` keys of the shipped config.yaml, read with the Hermes environment's YAML parser."""
    code = ('import json,sys; from ruamel.yaml import YAML; '
            'print(json.dumps(YAML(typ="safe").load(open(sys.argv[1], encoding="utf-8"))["memory"]))')
    done = subprocess.run([h.venv_python(), '-I', '-c', code, str(OPTIMIZED / 'config.yaml')],
                          capture_output=True, text=True, check=True)
    memory = json.loads(done.stdout)
    assert memory.pop('provider') == 'hermes-memd'  # already selected in the cloned profile
    return memory


def check(label, ok, detail=''):
    print('PASS' if ok else 'FAIL', label, detail if not ok else '', flush=True)
    return ok


def main(int8=None):
    h.create(NAME, 'two', {**CODEX, 'learning': {'provider': 'none'}, 'memory': shipped_memory()})
    home = h.profile(NAME)
    try:
        settings = json.loads((home / 'memd.json').read_text(encoding='utf-8-sig'))
        settings.update(json.loads((OPTIMIZED / 'memd.json').read_text(encoding='utf-8')))
        (home / 'memd.json').write_text(json.dumps(settings), encoding='utf-8')
        h.reset(NAME, 'two', USER, FACTS, EVENTS)
        if int8:
            h.stop_daemon(NAME)
            done = subprocess.run([h.HERMES_CMD, '-p', NAME, 'memd', 'reembed', '--model-dir', int8, '--apply'],
                                  capture_output=True, text=True, encoding='utf-8', errors='replace')
            print((done.stdout + done.stderr)[-600:])
        turns = converse(NAME, Session, h.REPO)['turns']
        model = home / 'memd' / 'model.json'
        current = json.loads(model.read_text(encoding='utf-8')) if model.exists() else {}
        database = home / 'memd' / current.get('store', 'memories.db')
        if int8:
            check('int8 model in use', current.get('revision', 'model-v1') != 'model-v1', current)
        with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            records = [json.loads(p) for p, in db.execute('SELECT payload FROM memories')]
        text = {r['content']: r for r in records}
        for line in text:
            print('  stored:', line)
        reviews = turns[-1]['reconciliations']
        spent = usage(NAME)
        review = spent['aux'].get('background_review', {})
        calls = [c for t in turns for c in t['tool_calls']]
        with closing(h._db(NAME)) as db:
            method = db.execute('SELECT generation_method FROM initial_context_snapshots').fetchone()
        check('startup list is complete and memd_memory is the only memory tool',
              method and '+memd-only' in method[0], method)
        check('reviews ran: one periodic and one at session end', spent['review_jobs']['jobs'] >= 2,
              spent['review_jobs'])
        check('one model call per review', review.get('calls') == spent['review_jobs']['jobs'], (review, reviews))
        check('no review left unfinished', not turns[-1]['unfinished_reviews'])
        writes = [(t['turn'], name, args) for t in turns for s in t['steps'] for name, args, _ in s['calls']
                  if name == 'memory' or any(f'"{a}"' in args for a in ('remember', 'replace', 'remove'))]
        check('main model saved nothing itself', not writes, writes)
        print('   memory tool calls:', len([c for c in calls if 'mem' in c]))
        check('correction applied', any('Friday' in c for c in text) and not any('Mondays' in c for c in text))
        # History is the review's: an edit the main model makes itself leaves none.
        check('review correction keeps history',
              any('Corvid' in r.get('metadata', {}).get('history', '') for r in records))
        check('session-end correction applied', any('Halcyon' in c for c in text)
              and 'The user works at Corvid Analytics.' not in text)
        check('event stored as an event', any('disk' in c and r['kind'] == 'episodic' for c, r in text.items()))
        check('undecided idea not stored', not any('BigQuery' in c for c in text))
        check('running session saw the correction', 'Friday' in turns[5]['answer'], turns[5]['answer'])
        for question, expected in (('Which company do I work for, and when does the release train leave?',
                                    ('Halcyon', 'Friday')),
                                   ('Why did the nightly export fail in May?', ('certificate',))):
            row = h.turn(NAME, question)
            check(f'fresh session: {question}', all(w.lower() in row['answer'].lower() for w in expected),
                  row.get('answer') or row.get('failed'))
            print('   tool calls:', [c[:60] for c in row['calls']])
        with closing(h._db(NAME)) as db:
            attached = db.execute("SELECT COUNT(*) FROM messages WHERE api_content LIKE '%Memory matching this message%'"
                                  ).fetchone()[0]
        check('prefetch attached memory to a message', attached > 0)
        print('tokens:', json.dumps({'main': spent['main'], 'review': review}))
    finally:
        h.delete(NAME)


if __name__ == '__main__':
    main(*sys.argv[1:2])
