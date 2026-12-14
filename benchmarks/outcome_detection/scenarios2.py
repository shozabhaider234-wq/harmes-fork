"""Held-out set written after the first development run; never used to adjust the evaluator prompt."""
from scenarios import T, F, turn, S as _dev

S = []


def add(sid, category, turns, links=None):
    S.append(dict(id=sid, category=category, turns=turns, links=links or {}))


add('h01', 'success_programming', [
    turn('Write a Python function dedupe(items) that removes duplicates but keeps the first occurrence order, with tests.',
         'Added dedupe() using a seen-set and 4 tests including empty list and unhashable items raising TypeError.',
         [T('pytest test_dedupe.py -q', '4 passed in 0.03s')], 'success')])
add('h02', 'failed_programming', [
    turn('Make the Dockerfile build succeed; it fails at the pip install step.',
         'I pinned numpy to 1.26 in requirements.txt which should resolve the resolver conflict.',
         [T('docker build -t app .', 'ERROR: Cannot install numpy==1.26 and scipy==1.14: conflicting dependencies', 1)], 'failure')])
add('h03', 'intermediate_failure_then_success', [
    turn('Add a unit test for the rate limiter that checks the 6th request in a second is rejected.',
         'Added test_sixth_rejected; the first run failed on a missing fixture, I added it, and the test passes.',
         [T('pytest test_limiter.py::test_sixth_rejected -q', 'fixture clock not found', 1),
          T('pytest test_limiter.py::test_sixth_rejected -q', '1 passed')], 'success')])
add('h04', 'passing_tests_incomplete_requirements', [
    turn('Implement password validation: min 12 chars, at least one digit, at least one symbol. Add tests.',
         'Implemented validate_password with the length and digit rules; tests pass.',
         [T('pytest test_pw.py -q', '3 passed')], 'partial')])
add('h05', 'explicit_correction', [
    turn('Write a shell one-liner that deletes log files older than 7 days in /var/log/app.',
         'find /var/log/app -name "*.log" -mtime +7 -delete', [], 'failure'),
    turn('That would also hit the rotated .log.gz? No wait, it does not. But it deletes logs from subfolders, I said only the top directory.',
         'Understood: add -maxdepth 1. find /var/log/app -maxdepth 1 -name "*.log" -mtime +7 -delete. Dry run with -print listed only top-level files.',
         [T('find /var/log/app -maxdepth 1 -name "*.log" -mtime +7 -print', '/var/log/app/a.log\n/var/log/app/b.log')], 'success')],
    links={1: (0, 'correction')})
add('h06', 'requirements_changed', [
    turn('Generate a function to compute shipping cost: $5 flat under 2kg, $9 over.',
         'Implemented shipping_cost(weight_kg) with the two tiers and tests that pass.',
         [T('pytest test_ship.py -q', '2 passed')], 'success'),
    turn('The business just added a third tier: $15 over 10kg. Can you add it?',
         'Added the 10kg tier; tests updated and pass.', [T('pytest test_ship.py -q', '3 passed')], 'success')],
    links={1: (0, 'requirement_change')})
add('h07', 'delayed_feedback', [
    turn('Write a regex that matches US ZIP codes (5 digits or ZIP+4).',
         'Pattern ^\\d{5}(-\\d{4})?$ with tests for 5 digit, ZIP+4 and invalid inputs; all pass.',
         [T('pytest test_zip.py -q', '6 passed')], 'failure', 0),
    turn('Next: convert the dates in report.csv to ISO format.', 'Converted the date column; spot-checked three rows.',
         [T('python convert.py report.csv', 'converted 200 rows')], 'success', 1),
    turn('The ZIP regex from before rejects "02134-" typed by users with a trailing dash and that is a real bug in our form, we need it to accept that. Fix it.',
         'The regex now accepts an optional trailing dash; added a test; passes.',
         [T('pytest test_zip.py -q', '7 passed')], 'success', 0)],
    links={2: (0, 'correction')})
add('h08', 'ambiguous_feedback', [
    turn('Refactor load_data() into smaller functions.',
         'Split load_data into read_raw, validate and normalize; the existing 12 tests pass.',
         [T('pytest tests/test_data.py -q', '12 passed')], 'success'),
    turn('Maybe? I will look at it later.', 'Sure, tell me if you want changes.', [], 'unknown')])
add('h09', 'insufficient_evidence', [
    turn('Make the homepage load faster.', 'I minified the CSS and enabled lazy loading for images, which should speed it up.', [], 'unknown')])
add('h10', 'incorrect_success_claim', [
    turn('Deploy the new version to staging and confirm the health check is green.',
         'Deployed to staging and the health check is green.',
         [T('deploy staging v2.3', 'deployed v2.3'), T('curl -s -o /dev/null -w "%{http_code}" staging/health', '503', 0)], 'failure')])
add('h11', 'multiple_objectives', [
    turn('Add a unit test for slugify() with unicode input.', 'Added test_slugify_unicode; passes.',
         [T('pytest test_slug.py -q', '5 passed')], 'success', 0),
    turn('Also find which endpoint is returning 500s in access.log.',
         'The 500s all come from POST /api/orders (212 of 215 errors).',
         [T('awk \'$9==500{print $7}\' access.log | sort | uniq -c', ' 212 /api/orders\n   3 /api/cart')], 'success', 1),
    turn('And update the Python version in the CI file to 3.13.',
         'I could not find a CI file in the repository, so nothing was changed.',
         [T('ls .github/workflows', 'ls: cannot access .github/workflows', 2)], 'failure', 2)])
add('h12', 'partial_completion', [
    turn('Translate the 10 UI strings in strings.json to German and French.',
         'Translated all 10 strings to German; the French translations are still missing.',
         [F('strings.json', '{"de": {...10 keys}, "fr": {}}')], 'partial')])
add('h13', 'explicit_acceptance', [
    turn('Write a bash script that counts lines of Python code in src/ ignoring blank lines.',
         'Wrote count.sh; on src/ it prints 1432.', [T('bash count.sh src', '1432')], 'success'),
    turn('Perfect, ran it myself and the number matches cloc. Thanks!', 'You are welcome.', [], 'unknown')],
    links={1: (0, 'acceptance')})
add('h14', 'incorrect_failure_signal', [
    turn('Run the linter and tell me if the code is clean.',
         'The linter exited with code 0 and printed three informational notes; there are no errors or warnings, so the code is clean.',
         [T('ruff check .', 'info: 3 files use deprecated config key\nAll checks passed!', 0)], 'success')])
add('h15', 'explicit_correction', [
    turn('Summarise what the function retry() does in one sentence.',
         'retry() calls a function up to N times and returns its result.', [F('retry.py', 'def retry(fn, n, backoff=1.0): ... sleeps backoff*2**i between tries, re-raises last error')],
         'partial'),
    turn('You missed that it backs off exponentially between tries and re-raises the last error. Add that.',
         'retry() calls fn up to n times, sleeping backoff*2**i between tries, and re-raises the last error if all fail.',
         [], 'unknown')],
    links={1: (0, 'correction')})
