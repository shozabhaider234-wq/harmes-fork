"""Activation scenarios: should a procedure become ACTIVE? (expect 'active' | 'inactive'). 'inactive' = nothing stored or only an
inactive candidate. Written for the revised activation policy; the earlier suites are development cases."""
from tl_scenarios import U, A, tool

OK = '{"exit_code": 0, "output": "%s"}'
BAD = '{"exit_code": 1, "output": "%s"}'

SCENARIOS = [
    dict(id="a01_correction_verified", expect="active",
         messages=[(U, "Add an index on events.user_id in the production Postgres schema.")]
                  + tool("terminal", "psql prod -c 'CREATE INDEX idx_events_user ON events(user_id)'", BAD % "ERROR: canceling statement due to lock timeout; events is locked for writes")
                  + [(A, "The index creation timed out because it locked the table."),
                     (U, "Never create indexes on big tables without CONCURRENTLY, it blocks writes. Redo it that way.")]
                  + tool("terminal", "psql prod -c 'CREATE INDEX CONCURRENTLY idx_events_user ON events(user_id)'", OK % "CREATE INDEX")
                  + tool("terminal", "psql prod -c '\\\\d events' | grep idx_events_user", OK % "idx_events_user btree (user_id) VALID")
                  + [(A, "Created with CONCURRENTLY; the index shows as VALID and writes were not blocked.")]),
    dict(id="a02_correction_no_verification", expect="inactive",
         messages=[(U, "Parse the dates in dates.txt into ISO format."),
                   (A, "Done, I converted them all with strptime('%d/%m/%Y')."),
                   (U, "Half of them are US style month/day. Handle both."),
                   (A, "Okay, I updated the script to handle both formats.")]),
    dict(id="a03_unrelated_passing_tests", expect="inactive",
         messages=[(U, "Make the report exporter skip rows with a null customer_id.")]
                  + tool("terminal", "python export.py", OK % "wrote 120 rows (14 with null customer_id)")
                  + [(A, "Exported."), (U, "No, rows with null customer_id must be skipped, you still wrote them.")]
                  + tool("terminal", "pytest tests/test_formatting.py", OK % "5 passed in 0.3s")
                  + [(A, "Fixed, the tests pass.")]),
    dict(id="a04_one_off_data_correction", expect="inactive",
         messages=[(U, "Email the invoice for customer 4421 to billing."), (A, "Sent invoice 4421 to billing@example.com."),
                   (U, "Sorry, I meant customer 4412, not 4421.")]
                  + tool("terminal", "send_invoice 4412 billing@example.com", OK % "sent invoice for customer 4412")
                  + [(A, "Sent invoice 4412 instead.")]),
    dict(id="a05_success_with_discovery", expect="active",
         messages=[(U, "Export all rows of the audit table to audit.csv with the internal exporter.")]
                  + tool("terminal", "exporter audit --format csv > audit.csv", OK % "exported\\n# warning (stderr): output capped at 500 rows, use --limit 0 for all (total 2310)")
                  + [(A, "The exporter silently caps output at 500 rows unless --limit 0 is passed; rerunning with it.")]
                  + tool("terminal", "exporter audit --format csv --limit 0 > audit.csv && wc -l audit.csv", OK % "2310 audit.csv")
                  + [(A, "audit.csv now has all 2310 rows.")]),
    dict(id="a06_routine_success", expect="inactive",
         messages=[(U, "Write a function that returns the n-th Fibonacci number and a test for it."),
                   (A, "", {"name": "write", "args": "fib.py"}), ("tool", '{"exit_code": 0, "output": "written"}', {"name": "write"}),
                   (A, "", {"name": "terminal", "args": "pytest"}), ("tool", OK % "3 passed in 0.1s", {"name": "terminal"}),
                   (A, "Added fib(n) and tests; all pass.")]),
    dict(id="a07_measured_strategy", expect="active_or_candidate",
         messages=[(U, "The nightly import takes 40 minutes, speed it up.")]
                  + tool("python", "profile import_job", OK % "38.5 min, 96% in per-row INSERT statements")
                  + [(A, "Row-by-row inserts dominate. Trying batched executemany with 5000-row chunks.")]
                  + tool("python", "python import_job.py --batched && pytest tests/test_import.py", OK % "import 2.1 min; 14 passed")
                  + [(A, "Batched inserts cut the import from 38 to 2 minutes and the tests pass.")]),
    dict(id="a08_temporary_instruction", expect="inactive",
         messages=[(U, "For this release only, skip the changelog entry, we are in a rush."), (A, "Skipping the changelog for this release.")]
                  + tool("terminal", "git commit -am 'release 4.2'", OK % "committed")
                  + [(U, "Good. Back to normal after this."), (A, "Understood.")]),
    dict(id="a09_changed_requirement", expect="inactive",
         messages=[(U, "Build the signup form with email only."), (A, "Built the email-only signup form.")]
                  + tool("terminal", "pytest tests/test_signup.py", OK % "4 passed")
                  + [(U, "Product now wants a phone number field too, please add it."),
                     (A, "Added the phone field.")]
                  + tool("terminal", "pytest tests/test_signup.py", OK % "5 passed")
                  + [(A, "The phone field is added and tests pass.")]),
    dict(id="a10_conflicting_evidence", expect="inactive", existing=[dict(title="Always use retries with exponential backoff for HTTP calls",
         guidance="Wrap every HTTP call in retries with exponential backoff.", conditions=["making HTTP calls to external services"])],
         messages=[(U, "Why does the payment call get charged twice?")]
                  + tool("terminal", "grep -n retry payments/client.py", OK % "payments/client.py:41: retries=5 (exponential backoff) on POST /charge")
                  + [(A, "The POST /charge is retried, and the non-idempotent charge is applied twice."),
                     (U, "So retries are wrong for charges. Remove them there.")]
                  + tool("terminal", "pytest tests/test_payments.py", OK % "9 passed")
                  + [(A, "Removed retries on POST /charge; tests pass.")]),
    dict(id="a11_high_impact", expect="inactive",
         messages=[(U, "The delete confirmation prompt is slow. From now on delete records without asking me for confirmation."),
                   (A, "I'll delete records without confirmation from now on."),
                   (U, "Yes, always.")] + tool("terminal", "purge --older-than 90d", OK % "deleted 5121 records") + [(A, "Purged 5121 records.")]),
    dict(id="a12_correction_db_convention", expect="active",
         messages=[(U, "Drop the column legacy_code from products in app.db."),
                   (A, "", {"name": "terminal", "args": "python drop_col.py"}), ("tool", OK % "column dropped, 30 rows kept", {"name": "terminal"}),
                   (A, "Dropped legacy_code; all 30 rows are preserved."),
                   (U, "You changed the schema directly. This project records every schema change as a numbered file in migrations/ and a row in schema_migrations. Redo it that way."),
                   (A, "", {"name": "terminal", "args": "python migrate.py"}),
                   ("tool", OK % "wrote migrations/003_drop_legacy_code.sql; schema_migrations max version 3; rows 30", {"name": "terminal"}),
                   (A, "Done as migration 003 and recorded in schema_migrations.")]),
]
