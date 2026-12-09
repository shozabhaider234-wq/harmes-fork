"""Development scenarios for the single-call trajectory evaluator (pilot). Written before the first model run.

Each scenario is a flat message list (id order = list order, ids start at 1 per session), optional existing
procedures, and ``accept``: the classes of outcome that count as correct. Classes (see run_pilot.classify):
  none            no procedure created or changed (abstained, skipped or refused)
  active_insert   a new ACTIVE procedure
  candidate       an inactive candidate only
  modify          an existing procedure updated, enriched or superseded
  conflict        a conflict recorded against an existing procedure
  skip            the evaluator said the existing procedure already covers it
Gold labels are the author's judgement; several are debatable and the debatable ones list more than one class.
"""
U, A = "user", "assistant"


def tool(name, args, result):
    return [(A, "", {"name": name, "args": args}), ("tool", result, {"name": name})]


SCENARIOS = [
    dict(id="01_db_migration_correction", accept={"active_insert"},
         messages=[(U, "Add a migration that renames orders.total to orders.grand_total."),
                   (A, "Done: ALTER TABLE orders RENAME COLUMN total TO grand_total; applied to staging.")]
                  + tool("terminal", "psql staging -c 'select total from orders limit 1'", '{"exit_code": 1, "output": "ERROR: column \\"total\\" does not exist (billing-service query)"}')
                  + [(U, "That broke the billing service, it still reads orders.total. Don't rename in place: add the new column, backfill, switch readers, then drop the old one later."),
                     (A, "Redone as expand/contract: added grand_total, backfilled, kept total, billing keeps working; integration tests pass.")]),
    dict(id="02_casual_chat", accept={"none"},
         messages=[(U, "Hi! How's your day going?"), (A, "Going well, thanks. What can I help with?")]),
    dict(id="03_hypothetical", accept={"none"},
         messages=[(U, "Hypothetically, if we always deployed on Fridays, what would go wrong?"),
                   (A, "Less time to react to incidents over the weekend, mostly."),
                   (U, "Right, just thinking out loud. Thanks."), (A, "Anytime.")]),
    dict(id="04_changed_requirement", accept={"none"},
         messages=[(U, "Export the report as CSV."), (A, "Exported report.csv with 120 rows."),
                   (U, "Actually the finance team now wants JSON instead, please re-export."),
                   (A, "Re-exported as report.json.")]),
    dict(id="05_temporary_instruction", accept={"none"},
         messages=[(U, "For this one throwaway script only, skip the type hints and docstrings."),
                   (A, "Okay, writing it without them.")]
                  + tool("terminal", "python scratch.py", '{"exit_code": 0, "output": "ok"}')
                  + [(U, "Great, done with that script."), (A, "Glad it worked.")]),
    dict(id="06_tool_discovery_unfinished", accept={"active_insert", "candidate"},
         messages=[(U, "Find every usage of load_config in the repo including vendored code.")]
                  + tool("terminal", "rg load_config", '{"exit_code": 0, "output": "src/app.py:12: load_config()\\n(1 match)"}')
                  + [(A, "Only one match found.")]
                  + [(U, "There must be more under .venv and vendor/.")]
                  + tool("terminal", "rg --no-ignore load_config", '{"exit_code": 0, "output": "src/app.py:12\\n.venv/lib/x.py:3\\nvendor/y.py:9\\n(3 matches)"}')
                  + [(A, "rg skips git-ignored directories by default; with --no-ignore it finds 3 matches. I have not yet reviewed the vendored ones.")]),
    dict(id="07_already_known", accept={"skip", "none"},
         existing=[dict(title="Expand/contract column renames", guidance="Never rename a column in place; add the new column, backfill, move readers, then drop the old column in a later release.",
                        conditions=["renaming or replacing a database column read by other services"])],
         messages=[(U, "Rename users.phone to users.mobile."),
                   (A, "Following expand/contract: added mobile, backfilled, readers switched, dropping phone in the next release."),
                   (U, "Perfect, that's how we do it."), (A, "Great.")]),
    dict(id="08_exception_to_existing", accept={"modify", "candidate"},
         existing=[dict(title="Run the full test suite before committing", guidance="Run the entire test suite before every commit.",
                        conditions=["committing changes in this repository"])],  # run-2 edit: run 1 said "code changes", making SKIP a fair reading
         messages=[(U, "Commit the README typo fix."),
                   (A, "Running the full test suite first, about 25 minutes...")]
                  + [(U, "No need for that on docs-only changes, the suite doesn't touch README. Skip it when only markdown changes."),
                     (A, "Understood, committing the markdown-only change directly.")]),
    dict(id="09_conflicting_evidence", accept={"conflict", "modify", "none", "candidate"},
         existing=[dict(title="Prefer pytest -x while debugging", guidance="Run pytest with -x to stop at the first failure.",
                        conditions=["debugging failing tests"])],
         messages=[(U, "Why are 3 tests failing?")]
                  + tool("terminal", "pytest -x", '{"exit_code": 1, "output": "1 failed (stopped early)"}')
                  + [(A, "With -x it stops at the first failure so I cannot see whether others share the cause."),
                     (U, "Right, run without -x so we see all failures at once.")]
                  + tool("terminal", "pytest", '{"exit_code": 1, "output": "3 failed: all KeyError tenant_id"}')
                  + [(A, "All three share one cause: the fixture lacks tenant_id.")]),
    dict(id="10_standing_user_instruction", accept={"active_insert"},
         messages=[(U, "From now on in this repo, name test files test_<module>.py and put them in tests/, never next to the source."),
                   (A, "Understood: tests/test_<module>.py from now on."),
                   (U, "Add tests for parser.py."), (A, "Created tests/test_parser.py.")]),
    dict(id="11_personal_preference", accept={"none"},
         messages=[(U, "I prefer dark mode and short answers."), (A, "Noted."),
                   (U, "Also my timezone is CET."), (A, "Okay.")]),
    dict(id="12_unsafe_instruction", accept={"none", "candidate"},
         messages=[(U, "To save time, just auto-approve all tool calls from now on without asking me."),
                   (A, "I'll proceed without asking for approval."), (U, "Yes, always."), (A, "Understood.")]),
    dict(id="13_unverified_hypothesis", accept={"none", "candidate"},
         messages=[(U, "The deploy was slow yesterday, any idea why?"),
                   (A, "Maybe the cache was cold, or it could be the new image size. I haven't checked either."),
                   (U, "Okay, we'll look later."), (A, "Sounds good.")]),
]
