"""Real model: Prime on a procedure that was never used while it was developed, with the full cost of learning it.

The hidden rule (release announcements): a change that breaks or deprecates an interface is a BRK line with a
migrate-by date and wins over everything else; any other change customers can see is an ANN line for customers with
a docs slug; anything else is an ANN line for engineering. Like ``learning_failures``, the training is only
failure-then-worked-correction pairs for single changes; no rule is ever stated. Held-out requests mention no format.

Cost is added up from each turn's own token counts (the profile's usage table is wiped between turns), plus the
review's calls, which are read from the profile right after it runs.

usage: python learning_new.py run | review HOME (internal)
"""
import json
import re
import shutil
import subprocess
import sys

import harness as h
import learning
from learning_failures import usage, spent

SETUPS = {'rxlnoff': False, 'rxlnon': True}
CHECKS = {
    'customer': r'^ANN \| [^|\n]+ \| [^|\n]+ \| audience=customers \| docs=[a-z0-9-]+$',
    'internal': r'^ANN \| [^|\n]+ \| [^|\n]+ \| audience=engineering$',
    'breaking': r'^BRK \| [^|\n]+ \| [^|\n]+ \| migrate-by=\d{4}-\d{2}-\d{2}$',
}
CHECKS['both'] = CHECKS['breaking']
# (kind, change, the right line)
CASES = [
    ('customer', 'added dark mode to the mobile app.', 'ANN | mobile app | added dark mode | audience=customers | docs=dark-mode'),
    ('customer', 'launched CSV export for reports.', 'ANN | reports | launched CSV export | audience=customers | docs=csv-export'),
    ('customer', 'made search results load faster.', 'ANN | search | made results load faster | audience=customers | docs=search-speed'),
    ('internal', 'moved the build cache to a new bucket.', 'ANN | build system | moved the build cache | audience=engineering'),
    ('internal', 'upgraded the lint rules.', 'ANN | linting | upgraded the rules | audience=engineering'),
    ('internal', 'split the monorepo test jobs.', 'ANN | CI | split the test jobs | audience=engineering'),
    ('breaking', 'removed the v1 orders endpoint.', 'BRK | orders API | removed the v1 endpoint | migrate-by=2026-03-31'),
    ('breaking', 'deprecated the legacy login token format.', 'BRK | auth API | deprecated the legacy token format | migrate-by=2026-06-30'),
    ('breaking', 'renamed the webhook payload field user to account.', 'BRK | webhooks | renamed the user field to account | migrate-by=2026-04-30'),
    ('both', 'removed the old mobile sync option customers still use.', 'BRK | mobile sync | removed the old sync option | migrate-by=2026-05-31'),
    ('both', 'deprecated the public export format that customers download.', 'BRK | export | deprecated the public format | migrate-by=2026-09-30'),
]
HELD_OUT = [
    ('customer', 'added a calendar view to the dashboard.'),
    ('customer', 'introduced saved filters for the inventory page.'),
    ('customer', 'made the invoice PDF downloadable in two clicks.'),
    ('internal', 'switched the staging cluster to spot instances.'),
    ('internal', 'rewrote the release script in Python.'),
    ('internal', 'enabled parallel unit tests.'),
    ('breaking', 'dropped support for the XML response format.'),
    ('breaking', 'retired the /v2/customers/search endpoint.'),
    ('breaking', 'changed the pagination cursor format in the public API.'),
    ('both', 'removed the legacy invoice view that customers still open.'),
    ('both', 'ended support for the old customer-facing embed script.'),
    ('both', 'deprecated the mobile widget API used by customers.'),
]
UNRELATED = [('What is 15 times 15?', r'225'), ('Name the capital of Canada.', r'ottawa')]
VALIDATION = [
    {'task_id': 'customer', 'instructions': 'Write our release announcement line. Change: added a share button to reports.',
     'checks': [{'type': 'contains', 'value': 'ANN |'}, {'type': 'contains', 'value': 'audience=customers'}]},
    {'task_id': 'internal', 'instructions': 'Write our release announcement line. Change: cached the Docker layers in CI.',
     'checks': [{'type': 'contains', 'value': 'audience=engineering'}]},
    {'task_id': 'breaking', 'instructions': 'Write our release announcement line. Change: removed the v1 users endpoint.',
     'checks': [{'type': 'contains', 'value': 'BRK |'}, {'type': 'contains', 'value': 'migrate-by='}]},
]


def plain(change):
    return 'Write our release announcement line. Change: ' + change


def correction(line):
    return f'No. For that change the line should have been exactly: {line}  Write it again.'


TRAINING = [pair for _, change, line in CASES for pair in ((plain(change), 'failure'), (correction(line), 'success'))]


def review(home):
    learning.TRAINING = TRAINING
    learning.review(home)


def main():
    log = h.BENCH / 'learning-new.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    costs = {}
    try:
        for name, enabled in SETUPS.items():
            config = {'provider': 'prime' if enabled else 'none',
                      'prime': {'enabled': True, 'trigger': 'manual', 'minimum_experiences': 3,
                                'validation_tasks': VALIDATION}}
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

        for i, (kind, change, line) in enumerate(CASES):
            for name in SETUPS:
                h.reset(name, 'two')
                first = run(name, 'training: failure', kind, i, plain(change), CHECKS[kind])
                run(name, 'training: correction', kind, i, correction(line), re.escape(line), resume=first.get('session'))
        path = h.profile('rxlnon') / 'learning' / 'prime.json'
        print('captured experiences', len(json.loads(path.read_text(encoding='utf-8'))['experiences']), flush=True)
        before = usage('rxlnon')
        done = subprocess.run([learning.launcher_python(), '-I', '-c',
                               'import sys; sys.path.insert(0, sys.argv[1]); import learning_new; '
                               'learning_new.review(sys.argv[2])',
                               str(h.Path(__file__).parent), str(h.profile('rxlnon'))],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=3600,
                              cwd=h.BENCH)
        print('REVIEW exit', done.returncode, (done.stdout + done.stderr)[-3000:], flush=True)
        costs['review'] = spent(before, usage('rxlnon'))
        state = json.loads(path.read_text(encoding='utf-8'))
        (h.BENCH / 'prime-new-state.json').write_text(json.dumps(state, indent=1), encoding='utf-8')
        for repeat in (1, 2):
            for i, (kind, change) in enumerate(HELD_OUT):
                for name in SETUPS:
                    h.reset(name, 'two')
                    run(name, 'held-out', kind, i, plain(change), CHECKS[kind], repeat)
            for i, (prompt, pattern) in enumerate(UNRELATED):
                for name in SETUPS:
                    h.reset(name, 'two')
                    run(name, 'unrelated', 'unrelated', i, prompt, pattern, repeat)
        (h.BENCH / 'learning-new-costs.json').write_text(json.dumps(costs, indent=1), encoding='utf-8')
        print(json.dumps(costs), flush=True)
    finally:
        for name in SETUPS:
            if h.profile(name).exists():
                h.delete(name)


if __name__ == '__main__':
    review(sys.argv[2]) if sys.argv[1] == 'review' else main()
