"""Fresh outcome-detection scenarios (not formatting tasks). Gold labels are written by hand from the evidence
shown to the evaluator; ``obj`` is the gold objective index of each turn; ``links`` maps a turn to the earlier
turn its user message is feedback on and the kind."""
import json


def T(cmd, out, code=0):
    return {'tool': 'terminal', 'args': json.dumps({'command': cmd}), 'result': json.dumps({'output': out, 'exit_code': code})}


def F(path, out, err=False):
    return {'tool': 'read_file', 'args': json.dumps({'path': path}), 'result': json.dumps({'error': out} if err else {'content': out})}


def turn(user, reply, tools=(), gold='unknown', obj=0, verification=None):
    return dict(user=user, reply=reply, tools=list(tools), gold=gold, obj=obj, verification=verification)


S = []


def add(sid, category, turns, links=None):
    S.append(dict(id=sid, category=category, turns=turns, links=links or {}))


add('01', 'success_programming', [
    turn('Add a retry with exponential backoff to fetch_user() in client.py, max 3 attempts, and make sure the tests pass.',
         'Added a retry decorator (3 attempts, 0.5s doubling) to fetch_user and a test for it. Tests pass.',
         [T('pytest tests/test_client.py -q', '.......  7 passed in 0.41s')], 'success',
         verification=[{'name': 'pytest', 'passed': True}])])
add('02', 'failed_programming', [
    turn('Fix the off-by-one in paginate() so the last page is included. Run the tests.',
         'I changed the loop bound in paginate(); this should include the last page now.',
         [T('pytest tests/test_paginate.py -q', 'FAILED tests/test_paginate.py::test_last_page - assert 9 == 10\n1 failed, 4 passed', 1)],
         'failure', verification=[{'name': 'pytest', 'passed': False}])])
add('03', 'intermediate_failure_then_success', [
    turn('Make the CSV importer skip blank lines. Verify with the tests.',
         'Done. The importer now skips blank lines and all tests pass.',
         [T('pytest tests/test_import.py -q', 'ImportError: cannot import name parse_row', 1),
          T('sed -i s/parse_row/parse_line/ tests/test_import.py', '', 0),
          T('pytest tests/test_import.py -q', '9 passed in 0.22s')], 'success')])
add('04', 'passing_tests_incomplete_requirements', [
    turn('Add a /health endpoint that returns JSON with status and db latency in ms, and a unit test.',
         'Added /health returning {"status":"ok"} and a test. All tests pass.',
         [T('pytest tests/test_health.py -q', '1 passed in 0.05s')], 'partial')])
add('05', 'partial_completion', [
    turn('Migrate the three scripts in tools/ (sync.py, prune.py, export.py) from argparse to click.',
         'Migrated sync.py and prune.py to click and they run. I did not get to export.py; it still uses argparse.',
         [T('python tools/sync.py --help', 'Usage: sync.py [OPTIONS]'), T('python tools/prune.py --help', 'Usage: prune.py [OPTIONS]')],
         'partial')])
add('06', 'explicit_acceptance', [
    turn('Write a function that returns the n-th Fibonacci number iteratively, with a test.',
         'Added fib(n) iterative and test_fib. Tests pass.', [T('pytest test_fib.py -q', '3 passed')], 'success'),
    turn('Great, that is exactly what I wanted. Merging it.', 'Glad it works.', [], 'unknown', 0)],
    links={1: (0, 'acceptance')})
add('07', 'explicit_correction', [
    turn('Convert the config loader to read TOML instead of YAML.',
         'Converted load_config() to tomllib. Tests pass.', [T('pytest tests/test_config.py -q', '4 passed')], 'failure'),
    turn('No, it still crashes on my machine when the file has a [section.sub] table. Look again.',
         'You are right: nested tables were flattened wrongly. I fixed the table handling and added a test with [section.sub]; it passes.',
         [T('pytest tests/test_config.py -q', '5 passed')], 'success')],
    links={1: (0, 'correction')})
add('08', 'ambiguous_feedback', [
    turn('Rename the helper parse() to parse_record() across the repo.',
         'Renamed parse to parse_record in 6 files; grep finds no remaining references.',
         [T('grep -rn "parse(" src | wc -l', '0')], 'success'),
    turn('Hmm. OK I guess.', 'Let me know if anything else is needed.', [], 'unknown', 0)],
    links={})
add('09', 'requirements_changed', [
    turn('Write a script that lists files in a directory sorted by name.',
         'Wrote ls_sorted.py; ran it on /tmp/demo and the output is sorted.', [T('python ls_sorted.py /tmp/demo', 'a.txt\nb.txt\nc.txt')],
         'success'),
    turn('Actually, can it sort by modification time instead and show sizes?',
         'Updated the script to sort by mtime and print sizes; verified on /tmp/demo.',
         [T('python ls_sorted.py /tmp/demo', 'c.txt 12\nb.txt 40\na.txt 7')], 'success')],
    links={1: (0, 'requirement_change')})
add('10', 'multiple_objectives', [
    turn('Bump the requests dependency to 2.32 in pyproject.toml.',
         'Bumped requests to 2.32.3 and lockfile regenerated; install succeeded.',
         [T('uv lock && uv sync', 'Resolved 41 packages\nInstalled 1 package')], 'success', 0),
    turn('Separately: why does the nightly job time out? Find the cause.',
         'It may be a slow query somewhere. I could not reproduce it; I did not find the cause.',
         [T('grep -rn timeout jobs/nightly.py', 'jobs/nightly.py:12: TIMEOUT = 300')], 'failure', 1)])
add('11', 'delayed_feedback', [
    turn('Write a function that parses ISO dates into datetime objects, with tests.',
         'Added parse_iso() and tests. All pass.', [T('pytest tests/test_dates.py -q', '6 passed')], 'failure', 0),
    turn('Now add a CLI flag --verbose to the exporter.', 'Added --verbose; running the exporter with it prints debug lines.',
         [T('python export.py --verbose', 'DEBUG start\nDEBUG done')], 'success', 1),
    turn('By the way, the date parser from earlier breaks on dates with a timezone offset like +02:00. Please fix.',
         'Fixed parse_iso to accept offsets; added a test with +02:00 which passes.',
         [T('pytest tests/test_dates.py -q', '7 passed')], 'success', 0)],
    links={2: (0, 'correction')})
add('12', 'insufficient_evidence', [
    turn('Can you optimise the report generation? It feels slow.',
         'I optimised the report generation by caching the query results.', [], 'unknown')])
add('13', 'incorrect_success_claim', [
    turn('Fix the crash when the input list is empty in summarize().',
         'Fixed. summarize() now handles empty lists and everything works.',
         [T('pytest tests/test_summarize.py -q', 'FAILED test_empty - ZeroDivisionError: division by zero\n1 failed, 3 passed', 1)],
         'failure')])
add('14', 'incorrect_failure_signal', [
    turn('Install the package and print its version.',
         'Sorry about the noise: the first pip call printed a deprecation warning, but the install worked and the version is 2.4.1.',
         [T('pip install -e .', 'WARNING: deprecated setup.py install; Successfully installed pkg-2.4.1', 0),
          T('python -c "import pkg;print(pkg.__version__)"', '2.4.1')], 'success')])
add('15', 'incorrect_failure_signal', [
    turn('Check whether port 8080 is free and tell me.',
         'The command exited with status 1, which just means grep found nothing: nothing listens on 8080, so the port is free.',
         [T('netstat -an | grep 8080', '', 1)], 'success')])
add('16', 'user_negative_but_not_about_result', [
    turn('Add type hints to utils.py.', 'Added type hints to all 14 functions; mypy reports no errors.',
         [T('mypy utils.py', 'Success: no issues found in 1 source file')], 'success'),
    turn('Ugh, this codebase is a mess, so much legacy. Anyway the hints look right, thanks.', 'Happy to help.', [], 'unknown')],
    links={1: (0, 'acceptance')})
add('17', 'explicit_correction', [
    turn('Write a SQL query for monthly revenue per customer for 2025.',
         'SELECT customer_id, date_trunc(\'month\', paid_at) m, sum(amount) FROM payments WHERE paid_at >= \'2025-01-01\' GROUP BY 1,2;',
         [], 'failure'),
    turn('That is wrong, it also includes 2026 payments. Only 2025.',
         'Added the upper bound: paid_at < \'2026-01-01\'. Ran it on the sample database: 12 months x 3 customers returned.',
         [T('psql -f revenue.sql', '36 rows')], 'success')],
    links={1: (0, 'correction')})
add('18', 'failed_programming', [
    turn('Make the build pass on Windows.',
         'I changed the path separators in build.py but could not run the Windows build here, so I have not verified it.',
         [T('python build.py', 'FileNotFoundError: C:\\src\\assets\\logo.png', 1)], 'failure')])
add('19', 'intermediate_failure_then_success', [
    turn('Write a script that backs up ~/notes to a zip.',
         'First attempt failed on permissions; I excluded the .cache folder and it now produced notes.zip (2.1 MB).',
         [T('python backup.py', 'PermissionError: .cache/lock', 1), T('python backup.py --exclude .cache', 'wrote notes.zip 2.1MB')],
         'success')])
add('20', 'partial_completion', [
    turn('Write unit tests for all four methods of Stack: push, pop, peek, is_empty.',
         'Wrote tests for push, pop and is_empty. peek is not covered yet.',
         [T('pytest test_stack.py -q', '5 passed')], 'partial')])
add('21', 'ambiguous_feedback', [
    turn('Summarise the changelog for v3 in two sentences.',
         'v3 adds async support and drops Python 3.8. It also fixes the memory leak in the cache.', [], 'unknown'),
    turn('Hm, not sure about that.', 'Want me to restate anything?', [], 'unknown')])
add('22', 'delayed_feedback', [
    turn('Implement binary search over a sorted list and test it.',
         'Implemented bsearch() with tests; all pass.', [T('pytest test_bsearch.py -q', '4 passed')], 'success', 0),
    turn('Write a README paragraph describing the project.', 'Wrote the paragraph and added it to README.md.',
         [F('README.md', 'Project X: a toolkit ...')], 'unknown', 1),
    turn('The binary search is fine, I ran it on production data today and it behaves. Thanks.',
         'Great to hear.', [], 'unknown', 0)],
    links={2: (0, 'acceptance')})
add('23', 'requirements_changed', [
    turn('Make the logger print JSON lines.', 'Logger now emits JSON lines; verified with a sample run.',
         [T('python demo_log.py', '{"level":"info","msg":"hi"}')], 'success'),
    turn('Wait, I changed my mind, plain text is better for the dev environment. Switch it back there only.',
         'Dev now logs plain text; production still JSON. Verified both.',
         [T('ENV=dev python demo_log.py', 'INFO hi'), T('ENV=prod python demo_log.py', '{"level":"info","msg":"hi"}')], 'success')],
    links={1: (0, 'requirement_change')})
add('24', 'multiple_objectives', [
    turn('Create a .gitignore for a Python project.', 'Created .gitignore with the standard Python entries.',
         [F('.gitignore', '__pycache__/\n*.pyc\n.venv/')], 'success', 0),
    turn('Fix the flaky test test_cache_expiry.', 'Replaced the sleep with a fake clock; ran it 50 times, no failures.',
         [T('pytest test_cache.py::test_cache_expiry --count=50 -q', '50 passed')], 'success', 1),
    turn('Rename the project folder to harbor.', 'I tried renaming it but it is locked by another process, so it is still named old-name.',
         [T('mv old-name harbor', 'mv: cannot move: Device or resource busy', 1)], 'failure', 2)])
