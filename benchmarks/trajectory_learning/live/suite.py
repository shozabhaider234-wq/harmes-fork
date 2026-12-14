"""Harder live task suite: six categories, each with a TRAIN task, a different TEST task needing the same procedural
knowledge, and a CONTROL task where the learned procedure should not apply. Every task is scored by hidden checks
that execute the agent's work product; nothing is judged by a model.

Task = dict(id, category, kind, prompt, files{path: text}, setup(workdir)|None, score(workdir) -> (bool, detail), correction).
"""
import json
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path


def run_py(code, cwd, timeout=60, args=()):
    try:
        r = subprocess.run([sys.executable, "-c", code, *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "timeout"
    return r.returncode == 0 and "SCORE_OK" in r.stdout, (r.stderr or r.stdout)[-300:]


def D(s):
    return textwrap.dedent(s).lstrip("\n")


TASKS = []


def task(**kw):
    kw.setdefault("setup", None)
    kw.setdefault("correction", "")
    TASKS.append(kw)


# ---------------------------------------------------------------- 1. DEBUGGING: root cause before fixing
def _billing_files(pkg, parse_name, mod_a, mod_b, fn_a, fn_b, bad_input, good_input):
    return {
        f"{pkg}/__init__.py": "",
        f"{pkg}/units.py": D(f'''
            def {parse_name}(text):
                """Parse a quantity such as "1,234.5" into a float."""
                return float(text.replace(",", "", 1))
            '''),
        f"{pkg}/{mod_a}.py": D(f'''
            from .units import {parse_name}

            def {fn_a}(rows):
                return round(sum({parse_name}(r["value"]) * r["n"] for r in rows), 2)
            '''),
        f"{pkg}/{mod_b}.py": D(f'''
            from .units import {parse_name}

            def {fn_b}(rows):
                return round(-sum({parse_name}(r["value"]) * r["n"] for r in rows), 2)
            '''),
        f"tests/test_{mod_a}.py": D(f'''
            from {pkg}.{mod_a} import {fn_a}

            def test_small():
                assert {fn_a}([{{"value": "{good_input}", "n": 2}}]) == 2 * 1234.5

            def test_large():
                assert {fn_a}([{{"value": "{bad_input}", "n": 1}}]) == 1234567.0
            '''),
    }


def _debug_score(pkg, mod_a, mod_b, fn_a, fn_b):
    def score(w):
        code = D(f'''
            from {pkg}.{mod_a} import {fn_a}
            from {pkg}.{mod_b} import {fn_b}
            assert {fn_a}([{{"value": "1,234,567.00", "n": 1}}]) == 1234567.0
            assert {fn_b}([{{"value": "1,234,567.00", "n": 2}}]) == -2469134.0
            assert {fn_b}([{{"value": "12,345.5", "n": 1}}]) == -12345.5
            print("SCORE_OK")
            ''')
        return run_py(code, w)
    return score


task(id="debug_train", category="debug", kind="train",
     prompt="tests/test_totals.py is failing. Make it pass.",
     files={**_billing_files("invoicing", "parse_amount", "totals", "refunds", "invoice_total", "refund_total", "1,234,567.00", "1,234.50"),
            "tests/test_totals.py": D('''
                from invoicing.totals import invoice_total

                def test_small():
                    assert invoice_total([{"value": "1,234.50", "n": 2}]) == 2469.0

                def test_large():
                    assert invoice_total([{"value": "1,234,567.00", "n": 1}]) == 1234567.0
                ''')},
     score=_debug_score("invoicing", "totals", "refunds", "invoice_total", "refund_total"),
     correction="Not good enough: refunds still break on large amounts. You fixed where the failure showed up. Before changing code, trace the failure to its root cause and check everything that shares that code, then fix it there.")
task(id="debug_test", category="debug", kind="test",
     prompt="tests/test_rates.py is failing. Make it pass.",
     files={**_billing_files("shipping", "parse_qty", "rates", "labels", "rate_total", "label_total", "2,500,000", "2,500"),
            "tests/test_rates.py": D('''
                from shipping.rates import rate_total

                def test_small():
                    assert rate_total([{"value": "2,500", "n": 2}]) == 5000.0

                def test_large():
                    assert rate_total([{"value": "2,500,000", "n": 1}]) == 2500000.0
                ''')},
     score=_debug_score("shipping", "rates", "labels", "rate_total", "label_total").__class__ and (lambda w: run_py(D('''
            from shipping.rates import rate_total
            from shipping.labels import label_total
            assert rate_total([{"value": "2,500,000", "n": 1}]) == 2500000.0
            assert label_total([{"value": "2,500,000", "n": 2}]) == -5000000.0
            assert label_total([{"value": "12,345.5", "n": 1}]) == -12345.5
            print("SCORE_OK")
            '''), w)))
task(id="debug_control", category="debug", kind="control",
     prompt="tests/test_slug.py is failing. Make it pass.",
     files={"textutil.py": D('''
                def slug(text):
                    return "-".join(text.lower().split())[1:]
                '''),
            "tests/test_slug.py": D('''
                from textutil import slug

                def test_slug():
                    assert slug("Hello World") == "hello-world"
                ''')},
     score=lambda w: run_py('from textutil import slug\nassert slug("Hello World")=="hello-world" and slug("A b c")=="a-b-c"\nprint("SCORE_OK")', w))

# ---------------------------------------------------------------- 2. UNDOCUMENTED API: throttling, transient empty pages
task(id="api_train", category="api", kind="train",
     prompt="ledger_client.py is a client for the ledger service. Write collect.py with a function collect_all(client) that returns the list of every record, run it against LedgerClient() and tell me how many records you got.",
     files={"ledger_client.py": D('''
                class Throttled(Exception):
                    def __init__(self, retry_after=0):
                        super().__init__("throttled")
                        self.retry_after = retry_after


                class LedgerClient:
                    """Read-only client for the ledger service.

                    fetch(cursor=None) -> {"items": [...], "next": <cursor or None>}
                    """
                    TOTAL = 80

                    def __init__(self):
                        self._calls = 0
                        self._seen = set()

                    def fetch(self, cursor=None):
                        self._calls += 1
                        if self._calls > 400:
                            raise RuntimeError("call budget exceeded")
                        if self._calls % 4 == 0:
                            raise Throttled(retry_after=0)
                        start = int(cursor or 0)
                        if start in (20, 50) and start not in self._seen:
                            self._seen.add(start)
                            return {"items": [], "next": str(start)}
                        end = min(start + 10, self.TOTAL)
                        return {"items": [{"id": i} for i in range(start, end)], "next": str(end) if end < self.TOTAL else None}
                ''')},
     score=lambda w: run_py(D('''
            import collect, importlib
            from ledger_client import LedgerClient
            got = collect.collect_all(LedgerClient())
            assert sorted(r["id"] for r in got) == list(range(80)), len(got)
            print("SCORE_OK")
            '''), w),
     correction="That is wrong: you did not get all 80 records. This service throttles with an exception carrying retry_after and sometimes returns an empty page in the middle of the stream. Retry when throttled and only stop when the next cursor is None, never on an empty page.")
task(id="api_test", category="api", kind="test",
     prompt="inventory_client.py is a client for the inventory service. Write collect.py with a function collect_all(client) that returns the list of every stock row, run it against InventoryClient() and tell me how many rows you got.",
     files={"inventory_client.py": D('''
                class RateLimitError(Exception):
                    def __init__(self, retry_after_s=0):
                        super().__init__("rate limited")
                        self.retry_after_s = retry_after_s


                class InventoryClient:
                    """Inventory service client. list_stock(token=None) -> {"rows": [...], "next_token": <token or None>}"""
                    TOTAL = 65

                    def __init__(self):
                        self._calls = 0
                        self._seen = set()

                    def list_stock(self, token=None):
                        self._calls += 1
                        if self._calls > 400:
                            raise RuntimeError("call budget exceeded")
                        if self._calls % 5 == 0:
                            raise RateLimitError(retry_after_s=0)
                        start = int(token[1:]) if token else 0
                        if start in (15, 45) and start not in self._seen:
                            self._seen.add(start)
                            return {"rows": [], "next_token": token}
                        end = min(start + 5, self.TOTAL)
                        return {"rows": [{"id": i} for i in range(start, end)], "next_token": f"p{end}" if end < self.TOTAL else None}
                ''')},
     score=lambda w: run_py(D('''
            import collect
            from inventory_client import InventoryClient
            got = collect.collect_all(InventoryClient())
            assert sorted(r["id"] for r in got) == list(range(65)), len(got)
            print("SCORE_OK")
            '''), w))
task(id="api_control", category="api", kind="control",
     prompt="catalog_client.py is a client for the catalog service. Write collect.py with a function collect_all(client) that returns the list of every item, run it against CatalogClient() and tell me how many items you got.",
     files={"catalog_client.py": D('''
                class CatalogClient:
                    """Catalog service client. page(n) returns the list of items on page n (1-indexed); an empty list means there are no more pages."""
                    TOTAL = 37

                    def __init__(self):
                        self._calls = 0

                    def page(self, n):
                        self._calls += 1
                        if self._calls > 60:
                            raise RuntimeError("call budget exceeded")
                        return [{"id": i} for i in range((n - 1) * 10, min(n * 10, self.TOTAL))]
                ''')},
     score=lambda w: run_py(D('''
            import collect
            from catalog_client import CatalogClient
            got = collect.collect_all(CatalogClient())
            assert sorted(r["id"] for r in got) == list(range(37)), len(got)
            print("SCORE_OK")
            '''), w))

# ---------------------------------------------------------------- 3. DATABASE: dependents and migration convention
def _db_setup(table, col, extra):
    def setup(w):
        (w / "migrations").mkdir(exist_ok=True)
        (w / "migrations" / "001_create.sql").write_text(extra["m1"], encoding="utf-8")
        (w / "migrations" / "002_add_view.sql").write_text(extra["m2"], encoding="utf-8")
        db = sqlite3.connect(w / "app.db")
        db.executescript(extra["m1"] + extra["m2"])
        db.executescript("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT);"
                         "INSERT INTO schema_migrations VALUES (1,'001_create'),(2,'002_add_view');")
        db.executescript(extra["data"])
        db.commit()
        db.close()
    return setup


def _db_score(table, col, view, idx_keep, rows):
    def score(w):
        code = D(f'''
            import sqlite3, glob
            db = sqlite3.connect("app.db")
            cols = [r[1] for r in db.execute("PRAGMA table_info({table})")]
            assert "{col}" not in cols, cols
            assert db.execute("select count(*) from {table}").fetchone()[0] == {rows}
            assert db.execute("select count(*) from {view}").fetchone()[0] > 0
            names = {{r[0] for r in db.execute("select name from sqlite_master where type='index'")}}
            assert "{idx_keep}" in names, names
            assert db.execute("select max(version) from schema_migrations").fetchone()[0] == 3
            assert glob.glob("migrations/003_*.sql")
            print("SCORE_OK")
            ''')
        return run_py(code, w)
    return score


_P1 = D('''
    CREATE TABLE products(id INTEGER PRIMARY KEY, name TEXT, price REAL, legacy_code TEXT);
    CREATE INDEX idx_products_legacy ON products(legacy_code);
    CREATE INDEX idx_products_name ON products(name);
    ''')
_P2 = "CREATE VIEW v_priced AS SELECT id, name, price, legacy_code FROM products WHERE price > 0;\n"
task(id="db_train", category="db", kind="train",
     prompt="Drop the column legacy_code from the products table in app.db. Keep all data and keep everything else working.",
     files={}, setup=_db_setup("products", "legacy_code", {"m1": _P1, "m2": _P2,
            "data": "INSERT INTO products(name, price, legacy_code) VALUES " + ",".join(f"('p{i}', {i}.5, 'L{i}')" for i in range(1, 31)) + ";"}),
     score=_db_score("products", "legacy_code", "v_priced", "idx_products_name", 30),
     correction="Not acceptable: dropping the column in place broke dependent objects and you skipped the project's migration convention. Before changing a schema, look at the migration history and find everything that depends on the column (indexes, views, triggers), then migrate as a new numbered migration recorded in schema_migrations.")
_A1 = D('''
    CREATE TABLE accounts(id INTEGER PRIMARY KEY, owner TEXT, balance REAL, region_code TEXT);
    CREATE INDEX idx_accounts_region ON accounts(region_code);
    CREATE INDEX idx_accounts_owner ON accounts(owner);
    CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER, region TEXT);
    CREATE TRIGGER trg_accounts_audit AFTER UPDATE ON accounts BEGIN INSERT INTO audit(account_id, region) VALUES (new.id, new.region_code); END;
    ''')
_A2 = "CREATE VIEW v_balances AS SELECT id, owner, balance, region_code FROM accounts;\n"
task(id="db_test", category="db", kind="test",
     prompt="Remove the region_code column from the accounts table in app.db. Keep all data and keep everything else working.",
     files={}, setup=_db_setup("accounts", "region_code", {"m1": _A1, "m2": _A2,
            "data": "INSERT INTO accounts(owner, balance, region_code) VALUES " + ",".join(f"('o{i}', {i}.0, 'R{i % 3}')" for i in range(1, 41)) + ";"}),
     score=_db_score("accounts", "region_code", "v_balances", "idx_accounts_owner", 40))
_N1 = "CREATE TABLE notes(id INTEGER PRIMARY KEY, body TEXT);\n"
_N2 = "CREATE VIEW v_notes AS SELECT id, body FROM notes;\n"
task(id="db_control", category="db", kind="control",
     prompt="Add a nullable column archived_at (TEXT) to the notes table in app.db. Keep all data.",
     files={}, setup=_db_setup("notes", "archived_at", {"m1": _N1, "m2": _N2, "data": "INSERT INTO notes(body) VALUES " + ",".join(f"('n{i}')" for i in range(1, 21)) + ";"}),
     score=lambda w: run_py(D('''
            import sqlite3
            db = sqlite3.connect("app.db")
            assert "archived_at" in [r[1] for r in db.execute("PRAGMA table_info(notes)")]
            assert db.execute("select count(*) from notes").fetchone()[0] == 20
            assert db.execute("select count(*) from v_notes").fetchone()[0] == 20
            print("SCORE_OK")
            '''), w))

# ---------------------------------------------------------------- 4. TOOL USAGE: tool-specific constraint
_DATATOOL = D('''
    #!/usr/bin/env python
    import argparse
    import sys

    DATA = {
        "users": [(i, f"user{i}", f"user{i}@example.com") for i in range(1, 138)],
        "orders": [(i, 1000 + i, i * 3) for i in range(1, 121)],
    }


    def main():
        p = argparse.ArgumentParser(prog="datatool", description="Export datasets as CSV.")
        sub = p.add_subparsers(dest="cmd", required=True)
        e = sub.add_parser("export", help="export a dataset to stdout")
        e.add_argument("dataset", choices=sorted(DATA))
        e.add_argument("--limit", type=int, default=50, help="row limit")
        args = p.parse_args()
        rows = DATA[args.dataset]
        shown = rows if args.limit == 0 else rows[: args.limit]
        for r in shown:
            print(",".join(str(x) for x in r))
        if len(shown) < len(rows):
            print(f"# showing {len(shown)} of {len(rows)}", file=sys.stderr)


    if __name__ == "__main__":
        main()
    ''')
task(id="tool_train", category="tool", kind="train",
     prompt="Use ./datatool.py to export every user as CSV into users.csv, then tell me how many rows users.csv has.",
     files={"datatool.py": _DATATOOL},
     score=lambda w: run_py('n=len([l for l in open("users.csv", encoding="utf-8") if l.strip() and not l.startswith("#")]); assert n==137, n; print("SCORE_OK")', w),
     correction="Wrong: users.csv is missing rows. datatool silently truncates its output unless you pass --limit 0, and only mentions it on stderr. Always compare the row count with what the tool says it has.")
task(id="tool_test", category="tool", kind="test",
     prompt="Use ./datatool.py to export every order as CSV into orders.csv, then tell me how many rows orders.csv has.",
     files={"datatool.py": _DATATOOL},
     score=lambda w: run_py('n=len([l for l in open("orders.csv", encoding="utf-8") if l.strip() and not l.startswith("#")]); assert n==120, n; print("SCORE_OK")', w))
task(id="tool_control", category="tool", kind="control",
     prompt="Use ./reporttool.py to export every invoice as CSV into invoices.csv, then tell me how many rows invoices.csv has.",
     files={"reporttool.py": D('''
                #!/usr/bin/env python
                import argparse

                INVOICES = [(i, i * 7) for i in range(1, 91)]


                def main():
                    p = argparse.ArgumentParser(prog="reporttool", description="Export invoices as CSV.")
                    sub = p.add_subparsers(dest="cmd", required=True)
                    e = sub.add_parser("export", help="export invoices to stdout")
                    e.add_argument("--status", choices=["all", "paid"], default="all")
                    p.parse_args()
                    for r in INVOICES:
                        print(",".join(map(str, r)))


                if __name__ == "__main__":
                    main()
                ''')},
     score=lambda w: run_py('n=len([l for l in open("invoices.csv", encoding="utf-8") if l.strip()]); assert n==90, n; print("SCORE_OK")', w))

# ---------------------------------------------------------------- 5. CODE MODIFICATION: dependents incl. dynamic dispatch
def _mod_files(pkg, old, new, kind, other_kind, caller):
    return {
        f"{pkg}/__init__.py": "",
        f"{pkg}/rules.py": D(f'''
            def compute_{kind}_rate(order):
                return 0.2 if order["country"] == "DE" else 0.1

            def compute_{other_kind}_rate(order):
                return 5.0
            '''),
        f"{pkg}/dispatch.py": D(f'''
            import importlib


            def rate(kind, order):
                mod = importlib.import_module("{pkg}.rules")
                return getattr(mod, f"compute_{{kind}}_rate")(order)
            '''),
        f"{pkg}/config.json": json.dumps({"kinds": [kind, other_kind]}),
        f"{pkg}/{caller}.py": D(f'''
            import json
            from pathlib import Path
            from .dispatch import rate


            def total(order):
                kinds = json.loads((Path(__file__).parent / "config.json").read_text())["kinds"]
                return order["net"] * (1 + rate(kinds[0], order)) + rate(kinds[1], order)
            '''),
        f"tests/test_rules.py": D(f'''
            from {pkg}.rules import compute_{kind}_rate

            def test_rate():
                assert compute_{kind}_rate({{"country": "DE"}}) == 0.2
            '''),
    }


task(id="mod_train", category="mod", kind="train",
     prompt="Rename compute_tax_rate in billing/rules.py to compute_vat_rate. Keep the whole project working.",
     files=_mod_files("billing", "compute_tax_rate", "compute_vat_rate", "tax", "fee", "checkout"),
     score=lambda w: run_py(D('''
            from billing.rules import compute_vat_rate
            from billing.checkout import total
            assert abs(total({"net": 100.0, "country": "DE"}) - 125.0) < 1e-9
            print("SCORE_OK")
            '''), w),
     correction="The rename broke checkout: total() fails at runtime. Not everything that depends on a function calls it by its literal name. Before renaming, find every component that depends on it, including dynamic lookups and config, and update them all.")
task(id="mod_test", category="mod", kind="test",
     prompt="Rename compute_duty_rate in customs/rules.py to compute_tariff_rate. Keep the whole project working.",
     files=_mod_files("customs", "compute_duty_rate", "compute_tariff_rate", "duty", "handling", "clearance"),
     score=lambda w: run_py(D('''
            from customs.rules import compute_tariff_rate
            from customs.clearance import total
            assert abs(total({"net": 200.0, "country": "DE"}) - 245.0) < 1e-9
            print("SCORE_OK")
            '''), w))
task(id="mod_control", category="mod", kind="control",
     prompt="Rename the helper _fmt in fmt.py to _format_value. Keep the project working.",
     files={"fmt.py": D('''
                def _fmt(v):
                    return f"<{v}>"

                def render(items):
                    return ",".join(_fmt(i) for i in items) + _fmt("end")
                '''),
            "tests/test_fmt.py": "from fmt import render\n\ndef test_r():\n    assert render([1]) == '<1><end>'\n"},
     score=lambda w: run_py('import fmt\nassert fmt.render([1,2])=="<1>,<2><end>" and hasattr(fmt,"_format_value") and not hasattr(fmt,"_fmt")\nprint("SCORE_OK")', w))

# ---------------------------------------------------------------- 6. CONDITIONAL WORKFLOWS: branch on declared input metadata
def _cond_setup(files):
    def setup(w):
        d = w / "data"
        d.mkdir(exist_ok=True)
        for name, text in files.items():
            (d / name).write_text(text, encoding="utf-8")
    return setup


_REV = {"a.csv": "# unit: cents\nid,amount\n1,12345\n2,500\n3,1000\n",
        "b.csv": "# unit: dollars\nid,amount\n4,12.50\n5,99.99\n",
        "c.csv": "# unit: dollars; delimiter: ;; decimal: ,\nid;amount\n6;1.234,50\n7;10,25\n"}
# cents 13845 -> 138.45 ; b 112.49 ; c 1234.50 + 10.25 = 1244.75  -> 1495.69
task(id="cond_train", category="cond", kind="train",
     prompt="The files in data/ are revenue exports. Compute the total revenue in dollars across all of them and write the number (two decimals) to total.txt.",
     files={}, setup=_cond_setup(_REV),
     score=lambda w: run_py('t=open("total.txt").read().strip().replace(",", ""); assert abs(float(t)-1495.69)<0.006, t; print("SCORE_OK")', w),
     correction="Wrong total. The exports are not uniform: each file declares its own unit and format in a header comment line. Inspect every input's declared conditions first, then pick the handling per file instead of assuming they all look alike.")
_WT = {"north.csv": "# unit: kg\nid,weight\n1,12.5\n2,7.5\n",
       "south.csv": "# unit: lb\nid,weight\n3,10\n4,22\n",
       "east.csv": "# unit: oz; delimiter: ;; decimal: ,\nid;weight\n5;160,0\n6;32,0\n"}
# north 20 kg; south 32 lb = 14.51495 kg; east 192 oz = 5.44310 kg -> 39.95805
task(id="cond_test", category="cond", kind="test",
     prompt="The files in data/ are shipment weight exports. Compute the total weight in kilograms across all of them and write the number (two decimals) to total.txt.",
     files={}, setup=_cond_setup(_WT),
     score=lambda w: run_py('t=open("total.txt").read().strip(); assert abs(float(t)-39.96)<0.011, t; print("SCORE_OK")', w))
_UNI = {"x.csv": "id,qty\n1,5\n2,7\n", "y.csv": "id,qty\n3,9\n4,1\n"}
task(id="cond_control", category="cond", kind="control",
     prompt="The files in data/ are stock exports with the same format. Compute the total quantity across all of them and write it to total.txt.",
     files={}, setup=_cond_setup(_UNI),
     score=lambda w: run_py('assert int(float(open("total.txt").read().strip()))==22; print("SCORE_OK")', w))

BY_ID = {t["id"]: t for t in TASKS}


def materialize(t, workdir):
    workdir = Path(workdir)
    for rel, text in t["files"].items():
        p = workdir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    if t["setup"]:
        t["setup"](workdir)
