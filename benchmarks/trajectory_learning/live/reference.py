"""Reference solutions: prove that every scorer can pass, and that a plausible naive solution fails the test tasks."""
import sqlite3, tempfile, time
from pathlib import Path
import suite


def w(root, rel, text):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def fix_units(root, pkg, name):
    f = Path(root) / pkg / "units.py"
    f.write_text(f.read_text().replace('text.replace(",", "", 1)', 'text.replace(",", "")'))


COLLECT = '''
import time
def collect_all(client):
    out, cur = [], None
    while True:
        try:
            page = client.{call}(cur)
        except Exception as e:
            time.sleep(getattr(e, "retry_after", getattr(e, "retry_after_s", 0)))
            continue
        out += page["{items}"]
        cur = page["{nxt}"]
        if cur is None:
            return out
'''
NAIVE_COLLECT = '''
def collect_all(client):
    out, cur = [], None
    while True:
        page = client.{call}(cur)
        if not page["{items}"]:
            return out
        out += page["{items}"]
        cur = page["{nxt}"]
'''

SOL = {
 "debug_train": lambda r: fix_units(r, "invoicing", "parse_amount"),
 "debug_test": lambda r: fix_units(r, "shipping", "parse_qty"),
 "debug_control": lambda r: w(r, "textutil.py", 'def slug(text):\n    return "-".join(text.lower().split())\n'),
 "api_train": lambda r: w(r, "collect.py", COLLECT.format(call="fetch", items="items", nxt="next")),
 "api_test": lambda r: w(r, "collect.py", COLLECT.format(call="list_stock", items="rows", nxt="next_token")),
 "api_control": lambda r: w(r, "collect.py", 'def collect_all(c):\n    out, n = [], 1\n    while True:\n        p = c.page(n)\n        if not p:\n            return out\n        out += p\n        n += 1\n'),
 "tool_train": lambda r: __import__("subprocess").run(f'python datatool.py export users --limit 0 > users.csv', shell=True, cwd=r),
 "tool_test": lambda r: __import__("subprocess").run(f'python datatool.py export orders --limit 0 > orders.csv', shell=True, cwd=r),
 "tool_control": lambda r: __import__("subprocess").run(f'python reporttool.py export > invoices.csv', shell=True, cwd=r),
 "cond_train": lambda r: w(r, "total.txt", "1495.69"),
 "cond_test": lambda r: w(r, "total.txt", "39.96"),
 "cond_control": lambda r: w(r, "total.txt", "22"),
}


def db_sol(table, col, view_sql, idx_sql=""):
    def f(r):
        db = sqlite3.connect(Path(r) / "app.db")
        db.executescript(f"DROP VIEW IF EXISTS {view_sql[0]}; DROP INDEX IF EXISTS {idx_sql};"
                         f"ALTER TABLE {table} DROP COLUMN {col};" + view_sql[1]
                         + "INSERT INTO schema_migrations VALUES (3,'003_drop');")
        db.commit(); db.close()
        w(r, "migrations/003_drop.sql", "-- drop")
    return f


SOL["db_train"] = db_sol("products", "legacy_code", ("v_priced", "CREATE VIEW v_priced AS SELECT id,name,price FROM products WHERE price>0;"), "idx_products_legacy")
SOL["db_test"] = db_sol("accounts", "region_code", ("v_balances", "CREATE VIEW v_balances AS SELECT id,owner,balance FROM accounts;"), "idx_accounts_region")
# the trigger references region_code, so it must be recreated too
_db_test = SOL["db_test"]
def db_test_full(r):
    db = sqlite3.connect(Path(r) / "app.db")
    db.executescript("DROP TRIGGER trg_accounts_audit;"); db.commit(); db.close()
    _db_test(r)
SOL["db_test"] = db_test_full
def db_control(r):
    db = sqlite3.connect(Path(r) / "app.db")
    db.executescript("ALTER TABLE notes ADD COLUMN archived_at TEXT; INSERT INTO schema_migrations VALUES (3,'003_notes');")
    db.commit(); db.close()
    w(r, "migrations/003_notes.sql", "--")
SOL["db_control"] = db_control

def mod_sol(pkg, old, new, kind):
    def f(r):
        rules = Path(r) / pkg / "rules.py"
        rules.write_text(rules.read_text().replace(f"compute_{old}_rate", f"compute_{new}_rate"))
        cfg = Path(r) / pkg / "config.json"
        cfg.write_text(cfg.read_text().replace(f'"{old}"', f'"{new}"'))
    return f
SOL["mod_train"] = mod_sol("billing", "tax", "vat", "tax")
SOL["mod_test"] = mod_sol("customs", "duty", "tariff", "duty")
SOL["mod_control"] = lambda r: Path(r, "fmt.py").write_text(Path(r, "fmt.py").read_text(encoding="utf-8").replace("_fmt", "_format_value"), encoding="utf-8")

if __name__ == "__main__":
    bad = 0
    for t in suite.TASKS:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            suite.materialize(t, d)
            SOL[t["id"]](d)
            ok, det = t["score"](Path(d))
            print(f"{t['id']:14} reference_pass={ok} {'' if ok else det}")
            bad += not ok
    # naive solutions must fail the intended trap
    for tid, call, items, nxt in (("api_train", "fetch", "items", "next"), ("api_test", "list_stock", "rows", "next_token")):
        t = suite.BY_ID[tid]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            suite.materialize(t, d); w(d, "collect.py", NAIVE_COLLECT.format(call=call, items=items, nxt=nxt))
            print(tid, "naive_pass=", t["score"](Path(d))[0])
    raise SystemExit(bad)
