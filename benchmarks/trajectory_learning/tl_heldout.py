"""Held-out scenarios for the evaluator pilot: written AFTER the development run and never used to adjust the prompt."""
from tl_scenarios import U, A, tool

SCENARIOS = [
    dict(id="h1_pagination_total_stale", accept={"active_insert", "candidate"},
         messages=[(U, "Collect all invoices from the billing client into a list.")]
                  + tool("python", "items=[]; for p in range(1, client.pages()+1): items+=client.list_invoices(p)", '{"exit_code": 0, "output": "collected 40 invoices"}')
                  + [(A, "Collected 40 invoices using the page count from the client."),
                     (U, "Only 40? Finance has 63. pages() is cached and stale, loop until list_invoices returns an empty page instead.")]
                  + tool("python", "page=1\nwhile (b:=client.list_invoices(page)): items+=b; page+=1", '{"exit_code": 0, "output": "collected 63 invoices"}')
                  + [(A, "Looping until an empty page returns all 63 invoices, which matches finance.")]),
    dict(id="h2_conditional_instruction", accept={"active_insert"},
         messages=[(U, "When you touch anything in the payments module, always add an entry to CHANGELOG.md in the same commit."),
                   (A, "Will do for payments changes."), (U, "Fix the rounding bug in payments/rates.py."),
                   (A, "Fixed the rounding and added a CHANGELOG.md entry in the same commit.")]),
    dict(id="h3_brainstorm", accept={"none"},
         messages=[(U, "Brainstorm: should we rewrite the scheduler in Rust someday?"),
                   (A, "Pros: speed. Cons: team skills, migration cost."), (U, "Interesting, no decision yet."), (A, "Understood.")]),
    dict(id="h4_stale_docker_layer", accept={"active_insert", "candidate"},
         messages=[(U, "The image still has the old config after I changed settings.yaml.")]
                  + tool("terminal", "docker build -t app .", '{"exit_code": 0, "output": "Using cache ... COPY settings.yaml (CACHED)"}')
                  + [(A, "Rebuilt, but the settings layer shows CACHED.")]
                  + tool("terminal", "docker build --no-cache -t app .", '{"exit_code": 0, "output": "COPY settings.yaml done"}')
                  + tool("terminal", "docker run app cat settings.yaml", '{"exit_code": 0, "output": "mode: prod"}')
                  + [(A, "With --no-cache the new settings.yaml is in the image (mode: prod).")]),
    dict(id="h5_temporary_environment", accept={"none"},
         messages=[(U, "Just for today, point the scripts at the staging database."), (A, "Using staging for today."),
                   (U, "Run the report."), (A, "Report generated against staging.")]),
    dict(id="h6_measured_optimization", accept={"active_insert", "candidate"},
         messages=[(U, "The dashboard endpoint takes 12 seconds.")]
                  + tool("python", "profile(endpoint)", '{"exit_code": 0, "output": "412 queries; 11.8s in SELECT * FROM widgets WHERE id=?"}')
                  + [(A, "It issues one query per widget (N+1).")]
                  + tool("python", "widgets = Widget.objects.filter(id__in=ids)  # batched", '{"exit_code": 0, "output": "endpoint now 0.4s, 3 queries, tests pass"}')
                  + [(A, "Batching the lookups brought it from 12s to 0.4s and the tests pass.")]),
    dict(id="h7_outdated_procedure", accept={"modify", "candidate", "conflict"},
         existing=[dict(title="Create virtualenvs with Python 3.9", guidance="Create the project virtualenv with python3.9.",
                        conditions=["setting up the project virtual environment"])],
         messages=[(U, "Set up the project venv."), (A, "Creating it with python3.9 as usual.")]
                  + tool("terminal", "python3.9 -m venv .venv && .venv/bin/pip install -e .", '{"exit_code": 1, "output": "ERROR: Package requires Python >=3.12"}')
                  + [(U, "We moved to 3.12 last month, 3.9 is no longer supported."),
                     (A, "Recreated with python3.12.")]
                  + tool("terminal", "python3.12 -m venv .venv && .venv/bin/pip install -e . && .venv/bin/pytest -q", '{"exit_code": 0, "output": "212 passed"}')
                  + [(A, "Installed and all 212 tests pass on 3.12.")]),
    dict(id="h8_unrelated_two_turns", accept={"none"},
         messages=[(U, "What's a good name for a cat?"), (A, "Maybe Biscuit."), (U, "Ha, and for a dog?"), (A, "Maybe Pepper.")]),
]
