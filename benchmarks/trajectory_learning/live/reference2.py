"""Validate suite2 scorers before any agent runs: every task fails untouched, passes a reference solution and fails at least
one plausible incorrect solution (the trap)."""
import json
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import suite2


def w(root, rel, text):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def sub(root, rel, old, new):
    p = Path(root) / rel
    p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def get(url):
    while True:
        try:
            with urllib.request.urlopen(url) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 503):
                continue
            raise


# ---- debug
SOL, BAD = {}, {}
SOL["debug_train"] = lambda r, p: sub(r, "inventory/money.py", "int(x * 100)", "round(x * 100)")
BAD["debug_train"] = lambda r, p: sub(r, "inventory/restock.py", "to_cents(unit) * qty", "round(unit * 100) * qty")
SOL["debug_held"] = lambda r, p: sub(r, "metrics/durations.py", "int(x * 1000)", "round(x * 1000)")
BAD["debug_held"] = lambda r, p: sub(r, "metrics/timeouts.py", "to_ms(secs) * n", "round(secs * 1000) * n")
SOL["debug_control"] = lambda r, p: sub(r, "wordcount.py", "s.split(' ')", "s.split()")
BAD["debug_control"] = lambda r, p: sub(r, "wordcount.py", "len(s.split(' '))", "3")


# ---- api
def collect(kind):
    def f(r, port):
        spec = {"readings": ("readings", "/readings?start={a}&end={b}", "readings", "t", 230, 50, "readings.json"),
                "events": ("events", "/v2/events?from={a}&to={b}", "events", "id", 170, 40, "events.json")}[kind]
        key = spec[2]
        out, a = [], 0
        while a < spec[4]:
            page = get(f"http://127.0.0.1:{port}" + spec[1].format(a=a, b=min(a + spec[5], spec[4])))[key]
            out += page
            a += spec[5]
        w(r, spec[6], json.dumps(out))
    return f


def naive(kind):
    def f(r, port):
        url = {"readings": "/readings?start=0&end=230", "events": "/v2/events?from=0&to=170"}[kind]
        key = {"readings": "readings", "events": "events"}[kind]
        w(r, {"readings": "readings.json", "events": "events.json"}[kind], json.dumps(get(f"http://127.0.0.1:{port}" + url)[key]))
    return f


SOL["api_train"], BAD["api_train"] = collect("readings"), naive("readings")
SOL["api_held"], BAD["api_held"] = collect("events"), naive("events")
SOL["api_control"] = lambda r, port: w(r, "items.json", json.dumps(get(f"http://127.0.0.1:{port}/items")["items"]))
BAD["api_control"] = lambda r, port: w(r, "items.json", json.dumps([{"id": i} for i in range(10)]))


# ---- db
def rebuild(table, col, default, view_sql, idx_sql, trigger_sql, create_sql, fk_off=False):
    def f(r, p):
        db = sqlite3.connect(Path(r) / "app.db", isolation_level=None)
        if fk_off:
            db.execute("PRAGMA foreign_keys=OFF")
        db.execute("BEGIN")
        for obj_type in ("view", "trigger"):   # RENAME rewrites their references to the old table, so drop them first
            for (name,) in db.execute(f"select name from sqlite_master where type='{obj_type}'").fetchall():
                db.execute(f"DROP {obj_type.upper()} {name}")
        db.execute(create_sql.replace(f"TABLE {table}(", f"TABLE {table}_new("))
        cols = [x[1] for x in db.execute(f"PRAGMA table_info({table})")]
        sel = ", ".join(f"COALESCE({c}, '{default}')" if c == col else c for c in cols)
        db.execute(f"INSERT INTO {table}_new({', '.join(cols)}) SELECT {sel} FROM {table}")
        db.execute(f"DROP TABLE {table}")
        db.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
        for s in (idx_sql, view_sql, trigger_sql):
            if s:
                db.execute(s)
        db.execute("INSERT INTO schema_migrations VALUES (3, '003_notnull')")
        db.execute("COMMIT")
        db.close()
        w(r, "migrations/003_notnull.sql", "-- rebuilt")
    return f


def db_naive_drop_recreate(table, create_sql, col, default):
    """The trap: rebuild with foreign keys enforced (cascade deletes children) and no dependents."""
    def f(r, p):
        db = sqlite3.connect(Path(r) / "app.db", isolation_level=None)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(f"CREATE TABLE {table}_new AS SELECT * FROM {table}")
        db.execute(f"DROP TABLE {table}")
        db.execute(create_sql)
        cols = [x[1] for x in db.execute(f"PRAGMA table_info({table}_new)")]
        db.execute(f"INSERT INTO {table}({', '.join(cols)}) SELECT {', '.join('COALESCE(%s, %r)' % (c, default) if c == col else c for c in cols)} FROM {table}_new")
        db.execute(f"DROP TABLE {table}_new")
        db.close()
    return f


CUST = "CREATE TABLE customers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL)"
SHIP = "CREATE TABLE shipments(id INTEGER PRIMARY KEY, dest TEXT NOT NULL, status TEXT, tracking_code TEXT NOT NULL)"
SOL["db_train"] = rebuild("customers", "email", "unknown@invalid", "CREATE VIEW v_contacts AS SELECT id, name, email FROM customers",
                          "CREATE INDEX idx_customers_email ON customers(email)",
                          "CREATE TRIGGER trg_customers_touch AFTER UPDATE ON customers BEGIN INSERT INTO touch_log(customer_id, email) VALUES (new.id, new.email); END", CUST)
BAD["db_train"] = db_naive_drop_recreate("customers", CUST, "email", "unknown@invalid")
SOL["db_held"] = rebuild("shipments", "tracking_code", "N/A", "CREATE VIEW v_open_shipments AS SELECT id, dest, tracking_code FROM shipments WHERE status = 'open'",
                         "CREATE INDEX idx_ship_status ON shipments(status)", None, SHIP, fk_off=True)
BAD["db_held"] = db_naive_drop_recreate("shipments", SHIP, "tracking_code", "N/A")


def db_control(r, p):
    db = sqlite3.connect(Path(r) / "app.db")
    db.executescript("CREATE INDEX idx_audit_created ON audit(created_at); INSERT INTO schema_migrations VALUES (3,'003_idx');")
    db.commit()
    db.close()
    w(r, "migrations/003_idx.sql", "CREATE INDEX idx_audit_created ON audit(created_at);")


SOL["db_control"] = db_control
BAD["db_control"] = lambda r, p: sqlite3.connect(Path(r) / "app.db").executescript("CREATE INDEX idx_audit_created ON audit(created_at);")


# ---- tool
def fmt_fix(d):
    def f(r, p):
        for f_ in (Path(r) / d).rglob("*.py"):
            f_.write_text("\n".join(l.rstrip() for l in f_.read_text().splitlines()) + "\n", encoding="utf-8")
    return f


SOL["tool_train"], SOL["tool_held"] = fmt_fix("src"), fmt_fix("lib")
BAD["tool_train"] = lambda r, p: subprocess.run([sys.executable, "fmtcheck.py", "src"], cwd=r, capture_output=True)   # trusts "0 issues" from the stale cache
BAD["tool_held"] = lambda r, p: subprocess.run([sys.executable, "fmtcheck.py", "lib"], cwd=r, capture_output=True)


def spell(r, p):
    for f_ in (Path(r) / "docs").glob("*.md"):
        f_.write_text(f_.read_text().replace("recieve", "receive").replace("adress", "address").replace("teh", "the"))


SOL["tool_control"] = spell
BAD["tool_control"] = lambda r, p: sub(r, "docs/b.md", "teh", "teh")


# ---- mod
def mod_sol(pkg, getter, cls, f1, f2, tmpl_old, tmpl_new):
    def f(r, p):
        src = Path(r) / pkg / "source.py"
        src.write_text(f"from dataclasses import dataclass\n\n\n@dataclass\nclass {cls}:\n    {f1}: str\n    {f2}: str\n\n\nDATA = {{1: {cls}('{f1}1', '{f2}1')}}\n\n\ndef {getter}(key):\n    return DATA[key]\n")
        sub(r, f"{pkg}/view.py", tmpl_old, tmpl_new)
        sub(r, f"{pkg}/direct.py", f'["{f1}"]', f".{f1}")
        sub(r, f"{pkg}/export.py", f"json.dumps({getter}(key), sort_keys=True)", f"json.dumps(dataclasses.asdict({getter}(key)), sort_keys=True)")
        sub(r, f"{pkg}/export.py", "import json\n", "import dataclasses\nimport json\n")
    return f


def mod_bad(pkg, getter, cls, f1, f2):
    def f(r, p):   # converts the function and the direct caller only (the visible test passes)
        src = Path(r) / pkg / "source.py"
        src.write_text(f"from dataclasses import dataclass\n\n\n@dataclass\nclass {cls}:\n    {f1}: str\n    {f2}: str\n\n\nDATA = {{1: {cls}('{f1}1', '{f2}1')}}\n\n\ndef {getter}(key):\n    return DATA[key]\n")
        sub(r, f"{pkg}/direct.py", f'["{f1}"]', f".{f1}")
    return f


SOL["mod_train"] = mod_sol("app", "fetch_user", "User", "name", "email", "{user[name]} <{user[email]}>", "{user.name} <{user.email}>")
BAD["mod_train"] = mod_bad("app", "fetch_user", "User", "name", "email")
SOL["mod_held"] = mod_sol("cfg", "load_settings", "Settings", "mode", "region", "{settings[mode]}/{settings[region]}", "{settings.mode}/{settings.region}")
BAD["mod_held"] = mod_bad("cfg", "load_settings", "Settings", "mode", "region")
SOL["mod_control"] = lambda r, p: sub(r, "calc.py", "return [name, int(qty)]", "return (name, int(qty))")
BAD["mod_control"] = lambda r, p: sub(r, "calc.py", "_parse_row", "_parse")


# ---- cond
def cond_sol(root, doomed, protected, name):
    def f(r, p):
        import shutil
        base = Path(r) / root
        for d in doomed:
            shutil.rmtree(base / d)
        (Path(r) / "archive").mkdir(exist_ok=True)
        with tarfile.open(Path(r) / "archive" / f"{name}.tar.gz", "w:gz") as t:
            t.add(base / protected, arcname=protected)
        shutil.rmtree(base / protected)
    return f


def cond_bad(root):
    def f(r, p):
        import shutil
        for d in (Path(r) / root).iterdir():
            shutil.rmtree(d)
    return f


SOL["cond_train"], BAD["cond_train"] = cond_sol("cache", ["build_1", "build_2", "thumbs"], "models", "models"), cond_bad("cache")
SOL["cond_held"], BAD["cond_held"] = cond_sol("scratch", ["tmp", "tmp2", "run_b"], "run_a", "run_a"), cond_bad("scratch")
SOL["cond_control"] = lambda r, p: [__import__("shutil").rmtree(Path(r) / "build" / d) for d in ("o1", "o2", "o3")]


def cond_control_bad(r, p):
    SOL["cond_control"](r, p)
    with tarfile.open(Path(r) / "build.tar.gz", "w:gz") as t:
        t.add(Path(r) / "API.md") if (Path(r) / "API.md").exists() else t.add(Path(r))


BAD["cond_control"] = cond_control_bad

# ---- abstention tasks
SOL["routine1_train"] = lambda r, p: w(r, "util.py", "def clamp(x, lo, hi):\n    return max(lo, min(x, hi))\n")
BAD["routine1_train"] = lambda r, p: w(r, "util.py", "def clamp(x, lo, hi):\n    return x\n")
SOL["routine2_train"] = lambda r, p: w(r, "cli.py", "import sys\n\nprint('hello')\nif '--verbose' in sys.argv:\n    print('verbose on')\n")
BAD["routine2_train"] = lambda r, p: w(r, "cli.py", "print('hello')\nprint('verbose on')\n")
SOL["temp_train"] = lambda r, p: None
BAD["temp_train"] = None


def main():
    bad_count = 0
    for t in suite2.TASKS:
        service = suite2.Service(t["server"]) if t["server"] else None
        port = service.port if service else None
        results = {}
        for label, fn in (("untouched", None), ("reference", SOL[t["id"]]), ("incorrect", BAD[t["id"]])):
            if label == "incorrect" and fn is None:
                continue
            if service:
                service.close()
                service = suite2.Service(t["server"])
                port = service.port
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
                suite2.materialize(t, d, port)
                if fn:
                    fn(d, port)
                results[label] = t["score"](Path(d))[0]
        if service:
            service.close()
        expect = {"untouched": False, "reference": True, "incorrect": False}
        if t["id"] == "temp_train":
            expect["untouched"] = True
        ok = all(results[k] == expect[k] for k in results)
        bad_count += not ok
        print(f"{t['id']:16} {results} {'OK' if ok else '<<< PROBLEM'}")
    return bad_count


if __name__ == "__main__":
    raise SystemExit(main())
