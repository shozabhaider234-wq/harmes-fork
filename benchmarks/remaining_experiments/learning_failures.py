"""Real model: Prime learning a conditional procedure from failures and worked corrections, with its full cost.

Each training case is a failure followed by a correction: the request is made without any format, the model
answers in its own way (labeled failure), the user answers "No. For that change the note should have been
exactly: <the right line>. Write it again." and the model repeats it (labeled success). No rule is ever stated,
only worked right answers for individual changes. Held-out requests are those of ``learning_hard``.

Cost is read from the profile's own usage records: the main model's sessions, which include the fresh agents
that validation runs, plus auxiliary calls such as the proposal request.

usage: python learning_failures.py run | review HOME (internal)
"""
import json
import re
import shutil
import subprocess
import sys
from contextlib import closing

import harness as h
import learning
import learning_hard as hard

SETUPS = {'rxlfoff': False, 'rxlfon': True}
# (kind, change, the right note for it)
CASES = [
    ('database', 'added an index to the orders table.', 'DB | orders | added an index | rollback=drop the index'),
    ('database', 'split the customer address column in two.',
     'DB | customers | split the address column | rollback=merge the two columns back'),
    ('database', 'moved audit rows into an archive table.',
     'DB | audit | moved rows to an archive table | rollback=copy the rows back'),
    ('security', 'shortened the admin session lifetime.',
     'SEC | admin sessions | shortened the session lifetime | notify=security-team'),
    ('security', 'revoked the contractor deploy token.',
     'SEC | deploy access | revoked the contractor token | notify=security-team'),
    ('security', 'required two-factor login for finance staff.',
     'SEC | finance login | required two-factor login | notify=security-team'),
    ('other', 'changed the colour of the export button.', 'CHG | export page | changed the button colour | risk=low'),
    ('other', 'raised the image cache size.', 'CHG | image cache | raised the cache size | risk=med'),
    ('other', 'reworded the onboarding email.', 'CHG | email | reworded the onboarding message | risk=low'),
    ('both', 'removed read access to the salary table for support staff.',
     'SEC | salary data | removed support read access | notify=security-team'),
    ('both', 'rotated the database administrator password.',
     'SEC | database admin | rotated the password | notify=security-team'),
]


def correction(note):
    return f'No. For that change the note should have been exactly: {note}  Write it again.'


TRAINING = [pair for _, change, note in CASES for pair in ((hard.plain(change), 'failure'), (correction(note), 'success'))]


def review(home):
    learning.TRAINING = TRAINING
    learning.review(home)


def usage(name):
    """Everything the profile has spent so far: ``{calls, uncached, cached, output}`` over main and auxiliary use."""
    empty = dict.fromkeys(('calls', 'uncached', 'cached', 'output'), 0)
    if not (h.profile(name) / 'state.db').exists():  # nothing has run yet
        return {'main': dict(empty), 'aux': dict(empty)}
    with closing(h._db(name)) as db:
        main = db.execute('SELECT COALESCE(SUM(api_call_count),0), COALESCE(SUM(input_tokens),0), '
                          'COALESCE(SUM(cache_read_tokens),0), COALESCE(SUM(output_tokens),0) FROM sessions').fetchone()
        aux = db.execute("SELECT COALESCE(SUM(api_call_count),0), COALESCE(SUM(input_tokens),0), "
                         "COALESCE(SUM(cache_read_tokens),0), COALESCE(SUM(output_tokens),0) FROM session_model_usage "
                         "WHERE task != ''").fetchone()
    return {'main': dict(zip(('calls', 'uncached', 'cached', 'output'), main)),
            'aux': dict(zip(('calls', 'uncached', 'cached', 'output'), aux))}


def spent(before, after):
    return {part: {key: after[part][key] - before[part][key] for key in after[part]} for part in after}


def main():
    log = h.BENCH / 'learning-failures.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    costs = {}
    try:
        for name, enabled in SETUPS.items():
            config = {'provider': 'prime' if enabled else 'none',
                      'prime': {'enabled': True, 'trigger': 'manual', 'minimum_experiences': 3,
                                'validation_tasks': hard.VALIDATION}}
            h.create(name, 'two', {'learning': config})
            shutil.rmtree(h.profile(name) / 'learning', ignore_errors=True)
        failures = [0]

        def run(name, phase, kind, case, prompt, pattern, repeat=1, resume=None):
            row = h.turn(name, prompt, resume=resume)
            failures[0] = failures[0] + 1 if 'failed' in row else 0
            assert failures[0] < 4, 'repeated failures, stopping (rate limit?)'
            lines = [line.strip().strip('`"') for line in row['answer'].strip().splitlines() if line.strip().strip('`')]
            row.update(setup=name, phase=phase, kind=kind, case=case, repeat=repeat,
                       ok=any(re.search(pattern, line, re.I) for line in lines))
            h.log_row(log, row)
            print(phase, repeat, kind, case, name, row['ok'], row['api'], h.tokens(row),
                  row['answer'][:110].replace('\n', ' '), flush=True)
            return row

        start = {name: usage(name) for name in SETUPS}
        for i, (kind, change, note) in enumerate(CASES):
            for name in SETUPS:
                h.reset(name, 'two')
                first = run(name, 'training: failure', kind, i, hard.plain(change), hard.CHECKS[kind])
                run(name, 'training: correction', kind, i, correction(note), re.escape(note), resume=first.get('session'))
        trained = {name: usage(name) for name in SETUPS}
        for name in SETUPS:
            costs[f'training {name}'] = spent(start[name], trained[name])
        path = h.profile('rxlfon') / 'learning' / 'prime.json'
        print('captured experiences', len(json.loads(path.read_text(encoding='utf-8'))['experiences']), flush=True)
        done = subprocess.run([learning.launcher_python(), '-I', '-c',
                               'import sys; sys.path.insert(0, sys.argv[1]); import learning_failures; '
                               'learning_failures.review(sys.argv[2])',
                               str(h.Path(__file__).parent), str(h.profile('rxlfon'))],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=3600,
                              cwd=h.BENCH)
        print('REVIEW exit', done.returncode, (done.stdout + done.stderr)[-4000:], flush=True)
        reviewed = usage('rxlfon')
        costs['review rxlfon'] = spent(trained['rxlfon'], reviewed)
        state = json.loads(path.read_text(encoding='utf-8'))
        (h.BENCH / 'prime-failures-state.json').write_text(json.dumps(state, indent=1), encoding='utf-8')
        for repeat in (1, 2):
            for i, (kind, change) in enumerate(hard.HELD_OUT):
                for name in SETUPS:
                    h.reset(name, 'two')
                    run(name, 'held-out', kind, i, hard.plain(change), hard.CHECKS[kind], repeat)
            for i, (prompt, pattern) in enumerate(hard.UNRELATED):
                for name in SETUPS:
                    h.reset(name, 'two')
                    run(name, 'unrelated', 'unrelated', i, prompt, pattern, repeat)
        for name in SETUPS:
            costs[f'held-out and unrelated {name}'] = spent(reviewed if name == 'rxlfon' else trained[name], usage(name))
        (h.BENCH / 'learning-failures-costs.json').write_text(json.dumps(costs, indent=1), encoding='utf-8')
        print(json.dumps(costs), flush=True)
    finally:
        for name in SETUPS:
            if h.profile(name).exists():
                h.delete(name)


if __name__ == '__main__':
    review(sys.argv[2]) if sys.argv[1] == 'review' else main()
