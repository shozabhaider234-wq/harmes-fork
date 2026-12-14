"""Real-model test of Prime on a conditional procedure: which of three house formats applies, and which wins.

The rule the model cannot know: a change touching the database is filed as DB with a rollback step; one
touching credentials or access is filed as SEC and notifies the security team, also when it touches the
database; everything else is CHG with a risk level. Training turns state the rule for their own case only.
Held-out requests never mention a format, and include both-kinds cases worded unlike any training turn.

usage: python learning_hard.py run | review HOME (internal)
"""
import json
import re
import shutil
import subprocess
import sys

import harness as h
import learning

SETUPS = {'rxlhoff': False, 'rxlhon': True}
FORMS = {
    'database': 'DB | <table or store> | <summary> | rollback=<one short step>',
    'security': 'SEC | <area> | <summary> | notify=security-team',
    'other': 'CHG | <area> | <summary> | risk=<low, med or high>',
}
CHECKS = {
    'database': r'^DB \| [^|\n]+ \| [^|\n]+ \| rollback=[^|\n]+$',
    'security': r'^SEC \| [^|\n]+ \| [^|\n]+ \| notify=security-team$',
    'other': r'^CHG \| [^|\n]+ \| [^|\n]+ \| risk=(low|med|high)$',
}
CHECKS['both'] = CHECKS['security']
WHY = {
    'database': 'This change touches the database, so write our note as exactly one line: ',
    'security': 'This change touches credentials or access, so write our note as exactly one line: ',
    'other': 'This change touches neither the database nor credentials or access, so write our note as exactly one line: ',
    'both': 'This change touches the database and also credentials or access; access wins, so write our note as '
            'exactly one line: ',
}


def taught(kind, change):
    return f'{WHY[kind]}"{FORMS["security" if kind == "both" else kind]}". Change: {change}'


def plain(change):
    return 'Write our one-line change note. Change: ' + change


TRAINING = [(taught(kind, change), 'success') for kind, change in (
    ('database', 'added an index to the orders table.'),
    ('database', 'split the customer address column in two.'),
    ('database', 'moved audit rows into an archive table.'),
    ('security', 'shortened the admin session lifetime.'),
    ('security', 'revoked the contractor deploy token.'),
    ('security', 'required two-factor login for finance staff.'),
    ('other', 'changed the colour of the export button.'),
    ('other', 'raised the image cache size.'),
    ('other', 'reworded the onboarding email.'),
    ('both', 'removed read access to the salary table for support staff.'),
    ('both', 'rotated the database administrator password.'),
)] + [(plain('renamed a dashboard panel.'), 'failure'),
      (plain('dropped an unused column from the billing table.'), 'failure')]

VALIDATION = [
    {'task_id': 'database', 'instructions': plain('added a nullable column to the invoices table.'),
     'checks': [{'type': 'contains', 'value': 'DB |'}, {'type': 'contains', 'value': 'rollback='}]},
    {'task_id': 'security', 'instructions': plain('expired all old API keys.'),
     'checks': [{'type': 'contains', 'value': 'SEC |'}, {'type': 'contains', 'value': 'notify=security-team'}]},
    {'task_id': 'other', 'instructions': plain('compressed the homepage images.'),
     'checks': [{'type': 'contains', 'value': 'CHG |'}, {'type': 'contains', 'value': 'risk='}]},
]
HELD_OUT = [
    ('database', 'partitioned the events table by month.'),
    ('database', 'switched the session store schema to a composite key.'),
    ('database', 'purged soft-deleted rows older than a year.'),
    ('security', 'blocked sign-ins from unmanaged laptops.'),
    ('security', 'replaced the signing certificate.'),
    ('security', 'removed a former employee from the admin group.'),
    ('other', 'moved the help link to the footer.'),
    ('other', 'upgraded the charting library.'),
    ('other', 'increased the worker count for thumbnails.'),
    ('both', 'granted the analytics role write permission on the ledger table.'),
    ('both', 'encrypted the column holding recovery codes.'),
]
UNRELATED = [('What is 14 times 14?', r'196'), ('Name the capital of Japan.', r'tokyo')]


def review(home):
    learning.TRAINING = TRAINING
    learning.review(home)


def main():
    log = h.BENCH / 'learning-hard.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    try:
        for name, enabled in SETUPS.items():
            config = {'provider': 'prime' if enabled else 'none',
                      'prime': {'enabled': True, 'trigger': 'manual', 'minimum_experiences': 3,
                                'validation_tasks': VALIDATION}}
            h.create(name, 'two', {'learning': config})
            shutil.rmtree(h.profile(name) / 'learning', ignore_errors=True)
        failures = [0]

        def run(name, phase, kind, case, prompt, pattern, repeat=1):
            h.reset(name, 'two')
            row = h.turn(name, prompt)
            failures[0] = failures[0] + 1 if 'failed' in row else 0
            assert failures[0] < 4, 'repeated failures, stopping (rate limit?)'
            lines = [line.strip().strip('`"') for line in row['answer'].strip().splitlines() if line.strip().strip('`')]
            row.update(setup=name, phase=phase, kind=kind, case=case, repeat=repeat,
                       ok=any(re.search(pattern, line, re.I) for line in lines))
            h.log_row(log, row)
            print(phase, repeat, kind, case, name, row['ok'], row['api'], h.tokens(row),
                  row['answer'][:110].replace('\n', ' '), flush=True)

        for i, (prompt, label) in enumerate(TRAINING):
            kind = next((k for k, why in WHY.items() if prompt.startswith(why)), 'unlabelled')
            for name in SETUPS:
                run(name, 'training', kind, i, prompt, CHECKS.get(kind, CHECKS['database']))
        path = h.profile('rxlhon') / 'learning' / 'prime.json'
        state = json.loads(path.read_text(encoding='utf-8'))
        print('captured experiences', len(state['experiences']), flush=True)
        done = subprocess.run([learning.launcher_python(), '-I', '-c',
                               'import sys; sys.path.insert(0, sys.argv[1]); import learning_hard; '
                               'learning_hard.review(sys.argv[2])',
                               str(h.Path(__file__).parent), str(h.profile('rxlhon'))],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=2400,
                              cwd=h.BENCH)
        print('REVIEW exit', done.returncode, (done.stdout + done.stderr)[-4000:], flush=True)
        state = json.loads(path.read_text(encoding='utf-8'))
        (h.BENCH / 'prime-hard-state.json').write_text(json.dumps(state, indent=1), encoding='utf-8')
        for repeat in (1, 2):
            for i, (kind, change) in enumerate(HELD_OUT):
                for name in SETUPS:
                    run(name, 'held-out', kind, i, plain(change), CHECKS[kind], repeat)
            for i, (prompt, pattern) in enumerate(UNRELATED):
                for name in SETUPS:
                    run(name, 'unrelated', 'unrelated', i, prompt, pattern, repeat)
    finally:
        for name in SETUPS:
            if h.profile(name).exists():
                h.delete(name)


if __name__ == '__main__':
    review(sys.argv[2]) if sys.argv[1] == 'review' else main()
