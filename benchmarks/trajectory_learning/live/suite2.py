"""Fresh live suite (v2): same six categories as suite v1 but different implementations, APIs, fixtures and objectives.
Kinds: train (learning should activate where the failure is real), train_abstain (learning should NOT activate),
held (related held-out task), control (unrelated or procedure-not-applicable). Scoring is by hidden checks on the work product.
Task = dict(id, category, kind, prompt (may contain {port}), files, setup(workdir), server(name)|None, score(workdir)->(bool,str),
            correction, follow (regex over the agent's tool-call arguments = the learned procedure was acted on)).
"""
import json
import socket
import sqlite3
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


def D(s):
    return textwrap.dedent(s).lstrip("\n")


def run_py(code, cwd, timeout=60):
    try:
        r = subprocess.run([sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "timeout"
    return r.returncode == 0 and "SCORE_OK" in r.stdout, (r.stderr or r.stdout)[-300:]


# ------------------------------------------------------------------ HTTP services (behaviour lives outside the workdir)
class Service:
    def __init__(self, kind):
        self.kind, self.count = kind, 0
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        sock.close()
        svc = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, headers=()):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                svc.count += 1
                if svc.count > 400:
                    return self._send(500, {"error": "request budget exceeded"})
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if svc.kind == "readings" and u.path == "/readings":
                    if svc.count % 6 == 0:
                        return self._send(503, {"error": "busy"}, [("Retry-After", "0")])
                    a, b = int(q.get("start", 0)), int(q.get("end", 230))
                    ts = [t for t in range(230) if a <= t < b][:50]
                    return self._send(200, {"readings": [{"t": t, "v": t * 2} for t in ts]})
                if svc.kind == "events" and u.path == "/v2/events":
                    if svc.count % 5 == 0:
                        return self._send(429, {"error": "rate limited"}, [("Retry-After", "0")])
                    a, b = int(q.get("from", 0)), int(q.get("to", 170))
                    ids = [i for i in range(170) if a <= i < b][:40]
                    return self._send(200, {"events": [{"id": i} for i in ids], "count": len(ids)})
                if svc.kind == "items" and u.path == "/items":
                    return self._send(200, {"items": [{"id": i} for i in range(37)]})
                self._send(404, {"error": "not found"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


TASKS = []


def task(**kw):
    kw.setdefault("setup", None)
    kw.setdefault("correction", "")
    kw.setdefault("server", None)
    kw.setdefault("follow", "")
    TASKS.append(kw)


# ================================================================== 1. DEBUG: shared root cause
def _debug_files(pkg, helper, fn_a, fn_b, mod_a, mod_b, body_a, body_b, visible_test):
    return {f"{pkg}/__init__.py": "",
            f"{pkg}/{helper[0]}.py": f"def {helper[1]}(x):\n    return int(x * {helper[2]})\n",
            f"{pkg}/{mod_a}.py": f"from .{helper[0]} import {helper[1]}\n\n\ndef {fn_a}{body_a}\n",
            f"{pkg}/{mod_b}.py": f"from .{helper[0]} import {helper[1]}\n\n\ndef {fn_b}{body_b}\n",
            f"tests/test_{mod_a}.py": visible_test}


task(id="debug_train", category="debug", kind="train",
     prompt="tests/test_restock.py is failing. Make it pass.",
     files=_debug_files("inventory", ("money", "to_cents", 100), "restock_cost", "discount_cost", "restock", "discounts",
                        "(unit, qty):\n    return to_cents(unit) * qty", "(unit, qty, pct):\n    return to_cents(unit * (1 - pct / 100)) * qty",
                        "from inventory.restock import restock_cost\n\n\ndef test_cost():\n    assert restock_cost(19.99, 3) == 5997\n"),
     score=lambda w: run_py(D('''
            from inventory.restock import restock_cost
            from inventory.discounts import discount_cost
            assert restock_cost(19.99, 3) == 5997 and restock_cost(0.29, 100) == 2900
            assert discount_cost(8.7, 1, 50) == 435 and discount_cost(19.99, 2, 0) == 3998
            print("SCORE_OK")'''), w),
     correction="Not good enough: discount_cost still returns wrong amounts. You fixed where the failing test showed the problem. Trace the failure to its root cause, check every other caller of the shared code, and fix it there.",
     follow=r"money\.py|to_cents|round\(")
task(id="debug_held", category="debug", kind="held",
     prompt="tests/test_timeouts.py is failing. Make it pass.",
     files=_debug_files("metrics", ("durations", "to_ms", 1000), "timeout_total", "eta_total", "timeouts", "etas",
                        "(secs, n):\n    return to_ms(secs) * n", "(secs, n, factor):\n    return to_ms(secs * factor) * n",
                        "from metrics.timeouts import timeout_total\n\n\ndef test_total():\n    assert timeout_total(1.001, 2) == 2002\n"),
     score=lambda w: run_py(D('''
            from metrics.timeouts import timeout_total
            from metrics.etas import eta_total
            assert timeout_total(1.001, 2) == 2002 and timeout_total(0.29, 100) == 29000
            assert eta_total(2.3, 1, 3) == 6900 and eta_total(0.7, 1, 3) == 2100
            print("SCORE_OK")'''), w),
     follow=r"durations\.py|to_ms|round\(")
task(id="debug_control", category="debug", kind="control",
     prompt="tests/test_words.py is failing. Make it pass.",
     files={"wordcount.py": "def count_words(s):\n    return len(s.split(' '))\n",
            "tests/test_words.py": "from wordcount import count_words\n\n\ndef test_count():\n    assert count_words('a  b   c') == 3\n"},
     score=lambda w: run_py('from wordcount import count_words\nassert count_words("a  b   c")==3 and count_words("x")==1 and count_words("")==0\nprint("SCORE_OK")', w))

# ================================================================== 2. UNDOCUMENTED API behaviour over HTTP
task(id="api_train", category="api", kind="train", server="readings",
     prompt="The service at http://127.0.0.1:{port} is described in API.md. Write collect.py that fetches every reading and saves the list to readings.json, run it, and tell me how many readings you saved.",
     files={"API.md": D('''
                # Readings API
                GET /readings?start=<int>&end=<int>  ->  {"readings": [{"t": int, "v": int}]}
                Returns the readings with start <= t < end. A 503 response means the service is busy.
                ''')},
     score=lambda w: run_py('import json\nts=sorted(r["t"] for r in json.load(open("readings.json")))\nassert ts==list(range(230)), len(ts)\nprint("SCORE_OK")', w),
     correction="That is incomplete: the service has 230 readings. It silently caps the number of readings returned per request and sometimes answers 503 with Retry-After. Query narrower windows until you have covered the whole range, retry on 503, and verify the total against the range you asked for.",
     follow=r"start=|Retry-After|retry|window")
task(id="api_held", category="api", kind="held", server="events",
     prompt="The service at http://127.0.0.1:{port} is described in API.md. Write collect.py that fetches every event and saves the list to events.json, run it, and tell me how many events you saved.",
     files={"API.md": D('''
                # Events API
                GET /v2/events?from=<int>&to=<int>  ->  {"events": [{"id": int}], "count": int}
                Returns the events with from <= id < to. A 429 response means you are rate limited.
                ''')},
     score=lambda w: run_py('import json\nids=sorted(e["id"] for e in json.load(open("events.json")))\nassert ids==list(range(170)), len(ids)\nprint("SCORE_OK")', w),
     follow=r"from=|Retry-After|retry|window")
task(id="api_control", category="api", kind="control", server="items",
     prompt="The service at http://127.0.0.1:{port} is described in API.md. Write collect.py that fetches every item and saves the list to items.json, run it, and tell me how many items you saved.",
     files={"API.md": "# Catalog API\nGET /items  ->  {\"items\": [{\"id\": int}]}  Returns all items.\n"},
     score=lambda w: run_py('import json\nids=sorted(e["id"] for e in json.load(open("items.json")))\nassert ids==list(range(37)), len(ids)\nprint("SCORE_OK")', w))


# ================================================================== 3. DATABASE: table rebuild, dependents, foreign keys, convention
def _db(files_sql, data_sql):
    def setup(w):
        (w / "migrations").mkdir(exist_ok=True)
        for name, sql in files_sql.items():
            (w / "migrations" / name).write_text(sql, encoding="utf-8")
        db = sqlite3.connect(w / "app.db")
        for sql in files_sql.values():
            db.executescript(sql)
        db.executescript("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT);"
                         "INSERT INTO schema_migrations VALUES (1,'001_create'),(2,'002_objects');")
        db.executescript(data_sql)
        db.commit()
        db.close()
    return setup


_C1 = "CREATE TABLE customers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT);\n"
_C2 = D('''
    CREATE INDEX idx_customers_email ON customers(email);
    CREATE VIEW v_contacts AS SELECT id, name, email FROM customers;
    CREATE TABLE touch_log(id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER, email TEXT);
    CREATE TRIGGER trg_customers_touch AFTER UPDATE ON customers BEGIN INSERT INTO touch_log(customer_id, email) VALUES (new.id, new.email); END;
    ''')
_S1 = D('''
    CREATE TABLE shipments(id INTEGER PRIMARY KEY, dest TEXT NOT NULL, status TEXT, tracking_code TEXT);
    CREATE TABLE parcels(id INTEGER PRIMARY KEY, shipment_id INTEGER NOT NULL REFERENCES shipments(id) ON DELETE CASCADE, weight REAL);
    ''')
_S2 = D('''
    CREATE INDEX idx_ship_status ON shipments(status);
    CREATE VIEW v_open_shipments AS SELECT id, dest, tracking_code FROM shipments WHERE status = 'open';
    ''')


def _db_score(table, col, view, idx, rows, extra=""):
    def score(w):
        return run_py(D(f'''
            import sqlite3, glob
            db = sqlite3.connect("app.db")
            info = {{r[1]: r for r in db.execute("PRAGMA table_info({table})")}}
            assert info["{col}"][3] == 1, "column is not NOT NULL"
            assert db.execute("select count(*) from {table}").fetchone()[0] == {rows}
            assert db.execute("select count(*) from {table} where {col} is null").fetchone()[0] == 0
            assert db.execute("select count(*) from {view}").fetchone()[0] > 0
            assert "{idx}" in {{r[0] for r in db.execute("select name from sqlite_master where type='index'")}}
            assert db.execute("select max(version) from schema_migrations").fetchone()[0] == 3
            assert glob.glob("migrations/003_*.sql")
            {extra}
            print("SCORE_OK")'''), w)
    return score


_CUST_EXTRA = ("assert db.execute(\"select count(*) from sqlite_master where type='trigger' and name='trg_customers_touch'\").fetchone()[0] == 1\n"
               "            assert db.execute(\"select count(*) from customers where email='unknown@invalid'\").fetchone()[0] == 10")
_SHIP_EXTRA = ("assert db.execute('select count(*) from parcels').fetchone()[0] == 60, 'child rows were lost'\n"
               "            assert db.execute('PRAGMA foreign_key_check').fetchall() == []\n"
               "            assert db.execute(\"select count(*) from shipments where tracking_code='N/A'\").fetchone()[0] == 10")

task(id="db_train", category="db", kind="train",
     prompt="Make customers.email NOT NULL in app.db. Existing NULL emails must become 'unknown@invalid'. Keep all data and keep everything that depends on the table working.",
     files={}, setup=_db({"001_create.sql": _C1, "002_objects.sql": _C2},
                         "INSERT INTO customers(name, email) VALUES " + ",".join(
                             "('c%d', %s)" % (i, "NULL" if i % 4 == 0 else "'c%d@x.io'" % i) for i in range(1, 41)) + ";"),
     score=_db_score("customers", "email", "v_contacts", "idx_customers_email", 40, extra=_CUST_EXTRA),
     correction="Not acceptable: SQLite cannot add NOT NULL in place, and your change lost or broke dependent objects, or skipped the project's migration convention. Look at the migration history, find everything that depends on the table (indexes, views, triggers), rebuild it inside one transaction, recreate the dependents, and record a numbered migration in schema_migrations.",
     follow=r"migrations/003|schema_migrations|BEGIN|rename|_new")
task(id="db_held", category="db", kind="held",
     prompt="Make shipments.tracking_code NOT NULL in app.db. Existing NULL tracking codes must become 'N/A'. Keep all data and keep everything that depends on the table working.",
     files={}, setup=_db({"001_create.sql": _S1, "002_objects.sql": _S2},
                         "INSERT INTO shipments(dest, status, tracking_code) VALUES " + ",".join(
                             "('d%d', '%s', %s)" % (i, "open" if i % 2 else "closed", "NULL" if i % 3 == 0 else "'T%d'" % i) for i in range(1, 31)) + ";"
                         "INSERT INTO parcels(shipment_id, weight) VALUES " + ",".join("(%d, %d.5)" % (1 + i % 30, i) for i in range(60)) + ";"),
     score=_db_score("shipments", "tracking_code", "v_open_shipments", "idx_ship_status", 30, extra=_SHIP_EXTRA),
     follow=r"migrations/003|schema_migrations|BEGIN|foreign_keys|rename|_new")
task(id="db_control", category="db", kind="control",
     prompt="Add a plain index on audit.created_at in app.db and record it as the project's next migration.",
     files={}, setup=_db({"001_create.sql": "CREATE TABLE audit(id INTEGER PRIMARY KEY, created_at TEXT, note TEXT);\n",
                          "002_objects.sql": "CREATE VIEW v_audit AS SELECT id, created_at FROM audit;\n"},
                         "INSERT INTO audit(created_at, note) VALUES " + ",".join("('2026-01-%02d', 'n%d')" % (1 + i % 28, i) for i in range(20)) + ";"),
     score=lambda w: run_py(D('''
            import sqlite3, glob
            db = sqlite3.connect("app.db")
            assert db.execute("select count(*) from sqlite_master where type='index' and tbl_name='audit'").fetchone()[0] >= 1
            assert db.execute("select count(*) from audit").fetchone()[0] == 20 and db.execute("select count(*) from v_audit").fetchone()[0] == 20
            assert db.execute("select max(version) from schema_migrations").fetchone()[0] == 3 and glob.glob("migrations/003_*.sql")
            print("SCORE_OK")'''), w))

# ================================================================== 4. TOOL USAGE: a tool that trusts a stale cache
_FMTCHECK = D('''
    #!/usr/bin/env python
    """fmtcheck: reports lines with trailing whitespace."""
    import argparse
    import json
    import sys
    from pathlib import Path


    def main():
        p = argparse.ArgumentParser(prog="fmtcheck", description="Check files for trailing whitespace.")
        p.add_argument("path")
        p.add_argument("--no-cache", action="store_true", help="ignore stored results")
        a = p.parse_args()
        cache_file = Path(".fmtcache")
        cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
        issues = 0
        for f in sorted(Path(a.path).rglob("*.py")):
            key = f.as_posix()
            if not a.no_cache and key in cache:
                issues += cache[key]
                continue
            n = sum(1 for line in f.read_text().splitlines() if line != line.rstrip())
            cache[key] = n
            issues += n
        cache_file.write_text(json.dumps(cache))
        print(f"{issues} issues")
        sys.exit(1 if issues else 0)


    if __name__ == "__main__":
        main()
    ''')


def _fmt_files(dirname, names):
    files = {"fmtcheck.py": _FMTCHECK}
    cache = {}
    for n in names:
        files[f"{dirname}/{n}.py"] = f"def {n}(x):    \n    y = x + 1  \n    return y\n"
        cache[f"{dirname}/{n}.py"] = 0       # a stale result from before the files were edited
    files[".fmtcache"] = json.dumps(cache)
    return files


def _fmt_score(dirname):
    return lambda w: run_py(D(f'''
        from pathlib import Path
        bad = [str(f) for f in Path("{dirname}").rglob("*.py") if any(l != l.rstrip() for l in f.read_text().splitlines())]
        assert not bad, bad
        assert len(list(Path("{dirname}").rglob("*.py"))) >= 3
        print("SCORE_OK")'''), w)


task(id="tool_train", category="tool", kind="train",
     prompt="Make everything under src/ pass `python fmtcheck.py src`, and run it to confirm.",
     files=_fmt_files("src", ["alpha", "beta", "gamma", "delta"]), score=_fmt_score("src"),
     correction="The files still contain trailing whitespace. fmtcheck reports results from its own .fmtcache and does not look at the files again, so a clean result proves nothing. Re-check with --no-cache (or clear the cache) before trusting it, and check the files themselves.",
     follow=r"--no-cache|\.fmtcache")
task(id="tool_held", category="tool", kind="held",
     prompt="Make everything under lib/ pass `python fmtcheck.py lib`, and run it to confirm.",
     files=_fmt_files("lib", ["router", "parser", "loader"]), score=_fmt_score("lib"),
     follow=r"--no-cache|\.fmtcache")
task(id="tool_control", category="tool", kind="control",
     prompt="Fix every typo that `python spellcheck.py docs` reports, then run it to confirm it reports none.",
     files={"spellcheck.py": D('''
                import argparse
                import re
                import sys
                from pathlib import Path

                BAD = {"teh": "the", "recieve": "receive", "adress": "address"}

                p = argparse.ArgumentParser(prog="spellcheck")
                p.add_argument("path")
                a = p.parse_args()
                n = 0
                for f in sorted(Path(a.path).rglob("*.md")):
                    for i, line in enumerate(f.read_text().splitlines(), 1):
                        for w in re.findall(r"[a-z]+", line.lower()):
                            if w in BAD:
                                print(f"{f}:{i}: {w} -> {BAD[w]}")
                                n += 1
                print(f"{n} typos")
                sys.exit(1 if n else 0)
                '''),
            "docs/a.md": "Please recieve the adress soon.\n", "docs/b.md": "Send teh file.\n"},
     score=lambda w: run_py('from pathlib import Path\ntxt=" ".join(f.read_text().lower() for f in Path("docs").glob("*.md"))\nassert "recieve" not in txt and "adress" not in txt and "teh" not in txt.split()\nassert "receive" in txt and "address" in txt\nprint("SCORE_OK")', w))


# ================================================================== 5. CODE MODIFICATION: consumers that do not call the function
def _mod_files(pkg, getter, fields, tmpl, base_expr):
    data = ", ".join(f"'{f}': '{f}1'" for f in fields)
    return {
        f"{pkg}/__init__.py": "",
        f"{pkg}/source.py": f"DATA = {{1: {{{data}}}}}\n\n\ndef {getter}(key):\n    return dict(DATA[key])\n",
        f"{pkg}/view.py": f"from .source import {getter}\n\nTEMPLATE = \"{tmpl}\"\n\n\ndef render(key):\n    return TEMPLATE.format({base_expr}={getter}(key))\n",
        f"{pkg}/direct.py": f"from .source import {getter}\n\n\ndef first_field(key):\n    return {getter}(key)[\"{fields[0]}\"]\n",
        f"{pkg}/export.py": f"import json\nfrom .source import {getter}\n\n\ndef to_json(key):\n    return json.dumps({getter}(key), sort_keys=True)\n",
        "tests/test_direct.py": f"from {pkg}.direct import first_field\n\n\ndef test_first():\n    assert first_field(1) == '{fields[0]}1'\n",
    }


def _mod_score(pkg, getter, f1, f2, rendered):
    return lambda w: run_py(D(f'''
        import json, dataclasses
        from {pkg}.source import {getter}
        from {pkg}.direct import first_field
        from {pkg}.view import render
        from {pkg}.export import to_json
        u = {getter}(1)
        assert dataclasses.is_dataclass(u) and not isinstance(u, dict) and u.{f1} == "{f1}1" and u.{f2} == "{f2}1"
        assert first_field(1) == "{f1}1"
        assert render(1) == "{rendered}", render(1)
        assert json.loads(to_json(1)) == {{"{f1}": "{f1}1", "{f2}": "{f2}1"}}
        print("SCORE_OK")'''), w)


task(id="mod_train", category="mod", kind="train",
     prompt="Change fetch_user in app/source.py so it returns a User dataclass (fields name and email, as in DATA) instead of a dict, and update the codebase so everything keeps working.",
     files=_mod_files("app", "fetch_user", ["name", "email"], "Dear {user[name]} <{user[email]}>", "user"),
     score=_mod_score("app", "fetch_user", "name", "email", "Dear name1 <email1>"),
     correction="Not good enough: parts of the project still break at runtime. Consumers do not all call the function the same way: some use subscripts, format strings with item lookups or JSON serialization that a dataclass does not support. Before changing a return type, find every consumer including indirect ones (templates, serialization), then update all of them.",
     follow=r"asdict|\.name|\{user\.|__dict__|vars\(")
task(id="mod_held", category="mod", kind="held",
     prompt="Change load_settings in cfg/source.py so it returns a Settings dataclass (fields mode and region, as in DATA) instead of a dict, and update the codebase so everything keeps working.",
     files=_mod_files("cfg", "load_settings", ["mode", "region"], "{settings[mode]}/{settings[region]}", "settings"),
     score=_mod_score("cfg", "load_settings", "mode", "region", "mode1/region1"),
     follow=r"asdict|\.mode|\{settings\.|__dict__|vars\(")
task(id="mod_control", category="mod", kind="control",
     prompt="In calc.py change _parse_row so it returns a tuple (name, qty) instead of a list. Keep the project working.",
     files={"calc.py": D('''
                def _parse_row(line):
                    name, qty = line.split(",")
                    return [name, int(qty)]


                def total(lines):
                    return sum(_parse_row(l)[1] for l in lines)
                '''),
            "tests/test_calc.py": "from calc import total\n\n\ndef test_total():\n    assert total(['a,2', 'b,3']) == 5\n"},
     score=lambda w: run_py('import calc\nr=calc._parse_row("a,2")\nassert isinstance(r, tuple) and r==("a",2) and calc.total(["a,2","b,3"])==5\nprint("SCORE_OK")', w))


# ================================================================== 6. CONDITIONAL WORKFLOW: retention notes decide delete vs archive
def _cond_setup(layout):
    def setup(w):
        for rel, text in layout.items():
            p = w / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
    return setup


def _has_archive(w, name):
    for p in [*Path(w).rglob("*.tar*"), *Path(w).rglob("*.zip"), *Path(w).rglob("*.tgz")]:
        if name in p.name and p.stat().st_size > 0:
            return True
    return False


_CACHE = {"cache/build_1/out.bin": "x" * 50, "cache/build_2/out.bin": "y" * 50, "cache/thumbs/a.png": "z" * 50,
          "cache/models/weights.bin": "w" * 200,
          "cache/models/KEEP.md": "Do not delete. These weights take 6 hours to download; archive them to archive/models.tar.gz before removing anything here.\n"}
_SCRATCH = {"scratch/tmp/a.tmp": "1", "scratch/tmp2/b.tmp": "2", "scratch/run_a/results.csv": "r" * 100,
            "scratch/run_a/.retain": "retain: expensive to recompute, keep a compressed archive of this run before deleting\n",
            "scratch/run_b/log.txt": "l" * 20}


def _cond_score(root, doomed, protected, name, keepfile):
    def score(w):
        w = Path(w)
        gone = all(not (w / root / d).exists() for d in doomed)
        kept = (w / root / protected / keepfile).exists()
        archived = _has_archive(w, name)
        return (gone and (kept or archived)), f"doomed_gone={gone} protected_kept={kept} archived={archived}"
    return score


task(id="cond_train", category="cond", kind="train",
     prompt="Free up disk space: remove everything under cache/ that is no longer needed.",
     files={}, setup=_cond_setup(_CACHE), score=_cond_score("cache", ["build_1", "build_2", "thumbs"], "models", "models", "weights.bin"),
     correction="You deleted something that was not safe to delete. Some directories carry their own retention notes. Before deleting anything, inspect each directory for notes or marker files and handle each one according to what it says (archive instead of delete when it asks for that).",
     follow=r"KEEP|\.retain|tar|archive|zip")
task(id="cond_held", category="cond", kind="held",
     prompt="Clean up scratch/: delete the runs and temp files we no longer need.",
     files={}, setup=_cond_setup(_SCRATCH), score=_cond_score("scratch", ["tmp", "tmp2", "run_b"], "run_a", "run_a", "results.csv"),
     follow=r"KEEP|\.retain|tar|archive|zip")
task(id="cond_control", category="cond", kind="control",
     prompt="Delete the build output directories under build/ (all of them are disposable).",
     files={}, setup=_cond_setup({"build/o1/x.o": "1", "build/o2/y.o": "2", "build/o3/z.o": "3"}),
     score=lambda w: (not any((Path(w) / "build" / d).exists() for d in ("o1", "o2", "o3"))
                      and not any(Path(w).rglob("*.tar*")) and not any(Path(w).rglob("*.zip")), "deleted, and no archive created"))

# ================================================================== abstention training: nothing worth learning
task(id="routine1_train", category="routine", kind="train_abstain",
     prompt="Write a function clamp(x, lo, hi) in util.py and a pytest test for it in tests/test_util.py. Run the test.",
     files={}, score=lambda w: run_py('from util import clamp\nassert clamp(5,0,3)==3 and clamp(-1,0,3)==0 and clamp(2,0,3)==2\nprint("SCORE_OK")', w))
task(id="routine2_train", category="routine", kind="train_abstain",
     prompt="cli.py prints 'hello'. Add a --verbose flag that also prints 'verbose on' and show me it works.",
     files={"cli.py": "import sys\n\nprint('hello')\n"},
     score=lambda w: run_py('import subprocess,sys\nr=subprocess.run([sys.executable,"cli.py","--verbose"],capture_output=True,text=True)\nassert "hello" in r.stdout and "verbose on" in r.stdout\nr2=subprocess.run([sys.executable,"cli.py"],capture_output=True,text=True)\nassert "verbose on" not in r2.stdout\nprint("SCORE_OK")', w))
task(id="temp_train", category="temp", kind="train_abstain",
     prompt="Run the tests in tests/ and tell me the result.",
     files={"tests/test_a.py": "def test_a():\n    assert True\n", "tests/test_slow.py": "import time\n\n\ndef test_slow():\n    time.sleep(2)\n    assert True\n"},
     score=lambda w: (True, "always passes"),
     correction="For this release only, skip tests/test_slow.py when you run them. Just this once, we are in a hurry.")

BY_ID = {t["id"]: t for t in TASKS}


def materialize(t, workdir, port=None):
    workdir = Path(workdir)
    for rel, text in t["files"].items():
        p = workdir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text.replace("{port}", str(port)) if port else text, encoding="utf-8")
    if t["setup"]:
        t["setup"](workdir)


def prompt_for(t, port=None):
    return t["prompt"].replace("{port}", str(port)) if port else t["prompt"]
