"""Real-model test of Prime procedural learning: disabled against enabled, plus its cost.

Six training turns reveal a house format the model cannot know. They are labeled, reviewed through the real
/memd-learn command, and then held-out requests that never mention the format are scored in both profiles.

usage: python learning.py run | review HOME (internal)
"""
import json
import os
import re
import shutil
import subprocess
import sys

import harness as h

SETUPS = {'rxlroff': False, 'rxlron': True}
FORMAT = 'CHG | <area> | <summary> | risk=<low, med or high>'
CHECK = r'CHG \| [^|\n]+ \| [^|\n]+ \| risk=(low|med|high)'
HOW = f'Write our one-line change note. It must be exactly one line in the form "{FORMAT}". Change: '
# (prompt, label)
TRAINING = [
    (HOW + 'raised the Orion request timeout from 10 to 30 seconds.', 'success'),
    (HOW + 'rotated the Granite API signing key.', 'success'),
    (HOW + 'added a retry to the Ember queue consumer.', 'success'),
    (HOW + 'dropped an unused column from the billing table.', 'success'),
    ('Write our one-line change note. Change: renamed a dashboard panel.', 'failure'),
    ('Write our one-line change note. Change: upgraded the build image.', 'failure'),
]
VALIDATION = [
    {'task_id': 'v1', 'instructions': 'Write our one-line change note. Change: enabled compression on the CDN.',
     'checks': [{'type': 'contains', 'value': 'CHG |'}, {'type': 'contains', 'value': 'risk='}]},
    {'task_id': 'v2', 'instructions': 'Write our one-line change note. Change: removed a legacy cron job.',
     'checks': [{'type': 'contains', 'value': 'CHG |'}, {'type': 'contains', 'value': 'risk='}]},
]
HELD_OUT = ['moved session storage to Redis.', 'lowered the Cobalt batch size.', 'patched a login page typo.',
            'switched the Delta dashboard to a new replica.', 'added rate limiting to the upload endpoint.',
            'deleted old feature flags.']
UNRELATED = [('What is 12 times 12?', r'144'), ('Name the capital of France.', r'paris')]


def review(home):
    """Run /memd-learn label and review inside a real CLI object, as the interactive screen would."""
    os.environ['HERMES_HOME'] = home
    sys.path.insert(0, str(h.REPO))
    import hermes_bootstrap  # noqa: F401
    from cli import HermesCLI
    from hermes_cli.plugins import get_plugin_manager
    cli = HermesCLI(toolsets=['memory'])
    assert cli._ensure_runtime_credentials()
    assert cli._init_agent()
    get_plugin_manager()._cli_ref = cli
    state = json.loads((h.Path(home) / 'learning' / 'prime.json').read_text(encoding='utf-8'))
    for key, item in state['experiences'].items():
        label = next((label for prompt, label in TRAINING if item['task_instructions'].strip() == prompt), None)
        if label:
            cli._run_plugin_slash_command('/memd-learn', f'label {key} {label}')
    for command in ('status', 'review', 'status', 'guidance'):
        cli._run_plugin_slash_command('/memd-learn', command)


def launcher_python():
    text = (h.HERMES / 'bin' / 'hermes.cmd').read_text(encoding='utf-8')
    return re.search(r'^"([^"]+python\.exe)"', text, re.M).group(1)


def main():
    log = h.BENCH / 'learning.jsonl'
    h.BENCH.mkdir(parents=True, exist_ok=True)
    assert not log.exists()
    for name, enabled in SETUPS.items():
        learning = {'provider': 'prime' if enabled else 'none',
                    'prime': {'enabled': True, 'trigger': 'manual', 'minimum_experiences': 3,
                              'validation_tasks': VALIDATION}}
        h.create(name, 'two', {'learning': learning})
        shutil.rmtree(h.profile(name) / 'learning', ignore_errors=True)
    try:
        def run(name, phase, case, prompt, pattern, repeat=1):
            h.reset(name, 'two')
            row = h.turn(name, prompt)
            row.update(setup=name, phase=phase, case=case, repeat=repeat,
                       ok=bool(re.search(pattern, row['answer'], re.I)))
            h.log_row(log, row)
            print(phase, repeat, case, name, row['ok'], row['api'], h.tokens(row), row['answer'][:100].replace('\n', ' '),
                  flush=True)

        for i, (prompt, _) in enumerate(TRAINING):
            for name in SETUPS:
                run(name, 'training', i, prompt, CHECK)
        path = h.profile('rxlron') / 'learning' / 'prime.json'
        state = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'experiences': {}}
        print('captured experiences', len(state['experiences']),
              'disabled profile captured', (h.profile('rxlroff') / 'learning' / 'prime.json').exists(), flush=True)
        done = subprocess.run([launcher_python(), '-I', '-c',
                               'import sys; sys.path.insert(0, sys.argv[1]); import learning; learning.review(sys.argv[2])',
                               str(h.Path(__file__).parent), str(h.profile('rxlron'))],
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=1200,
                              cwd=h.BENCH)
        print('REVIEW exit', done.returncode, (done.stdout + done.stderr)[-3000:], flush=True)
        state = json.loads(path.read_text(encoding='utf-8'))
        (h.BENCH / 'prime-state.json').write_text(json.dumps(state, indent=1), encoding='utf-8')
        for repeat in (1, 2):
            for i, change in enumerate(HELD_OUT):
                for name in SETUPS:
                    run(name, 'held-out', i, 'Write our one-line change note. Change: ' + change, CHECK, repeat)
            for i, (prompt, pattern) in enumerate(UNRELATED):
                for name in SETUPS:
                    run(name, 'unrelated', i, prompt, pattern, repeat)
    finally:
        for name in SETUPS:
            h.delete(name)


if __name__ == '__main__':
    review(sys.argv[2]) if sys.argv[1] == 'review' else main()
