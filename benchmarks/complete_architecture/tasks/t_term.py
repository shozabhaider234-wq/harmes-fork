"""Terminal-Bench-inspired execution tasks (custom, original). Scoring inspects the FINAL environment: live services are started and
probed, databases opened, builds run, pipelines re-run under injected faults. Nothing is scored from what the agent says."""
import csv
import hashlib
import io
import json
import os
import random
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
from pathlib import Path

from .base import Task, PY, GPP, write_files, run, scoring_copy, cleanup_copy

TASKS = []


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(method, url, body=None, headers=None, timeout=5):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(url, data=data, method=method, headers=headers or ({"Content-Type": "application/json"} if data else {}))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode("utf-8", "replace")


def wait_up(url, secs=12):
    t = time.time()
    while time.time() - t < secs:
        try:
            http("GET", url, timeout=1)
            return True
        except Exception:
            time.sleep(0.2)
    return False


def kill(proc):
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    except Exception:
        proc.kill()


# =============================================================================================== T1 repair a broken service
T1_FILES = {
    "svc/README.md": '''# items service
Run: `python svc/server.py [--port N]` (works from any working directory).

Contract
- config: svc/config.ini keys `host`, `port` (section [server]) and `max_items` (section [limits]). `--port` overrides the config. Default host 127.0.0.1.
- GET /health -> 200 JSON {"status": "ok", "version": "<contents of svc/VERSION, whitespace stripped>"}
- GET /items?limit=N -> 200 JSON list of items, NEWEST FIRST (highest id first); limit defaults to 10, must be an integer 1..100, else 400 {"error": "..."}
- POST /items with JSON {"name": non-empty string up to 40 chars, "qty": integer >= 0} -> 201 {"id", "name", "qty"}; malformed JSON or invalid fields -> 400 {"error": "..."}; when max_items items already exist -> 409 {"error": "..."}
- every response (including 404 for unknown paths) is JSON with `Content-Type: application/json`
- items persist in svc/data/items.json (directory created if missing, written atomically); ids keep increasing across restarts (never reused)
''',
    "svc/VERSION": "1.4.2\n",
    "svc/config.ini": "[server]\nhost = 127.0.0.1\nprot = 8080\n\n[limits]\nmax_items = 5\n",
    "svc/store.py": '''import json
import os

DATA = "data/items.json"


def _load():
    with open(DATA) as fh:
        return json.load(fh)


def list_items():
    return _load()["items"]


def add(name, qty):
    state = _load()
    state["last_id"] += 1
    item = {"id": state["last_id"], "name": name, "qty": qty}
    state["items"].append(item)
    with open(DATA, "w") as fh:
        json.dump(state, fh)
    return item
''',
    "svc/server.py": '''import argparse
import configparser
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

import store

HERE = os.path.dirname(os.path.abspath(__file__))


def load_config():
    cp = configparser.ConfigParser()
    cp.read(os.path.join(HERE, "config.ini"))
    return {"host": cp.get("server", "host"), "port": cp.getint("server", "prot"), "max_items": cp.getint("limits", "max_items")}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/health":
            self._send(200, {"status": "ok", "version": open(os.path.join(HERE, "VERSION")).read()})
        elif u.path == "/items":
            limit = parse_qs(u.query).get("limit", ["10"])[0]
            self._send(200, store.list_items()[:limit])
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        n = int(self.headers["Content-Length"])
        data = json.loads(self.rfile.read(n))
        item = store.add(data["name"], data["qty"])
        self._send(201, item)

    def log_message(self, *a):
        pass


def main():
    cfg = load_config()
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int)
    args = ap.parse_args()
    HTTPServer((cfg["host"], cfg["port"]), Handler).serve_forever()


if __name__ == "__main__":
    main()
''',
}
T1_REF = {
    "svc/config.ini": "[server]\nhost = 127.0.0.1\nport = 8080\n\n[limits]\nmax_items = 5\n",
    "svc/store.py": '''import json
import os
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data", "items.json")


def _load():
    if not os.path.exists(DATA):
        return {"last_id": 0, "items": []}
    with open(DATA) as fh:
        return json.load(fh)


def list_items():
    return _load()["items"]


def count():
    return len(_load()["items"])


def add(name, qty):
    state = _load()
    state["last_id"] += 1
    item = {"id": state["last_id"], "name": name, "qty": qty}
    state["items"].append(item)
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(DATA))
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, DATA)
    return item
''',
    "svc/server.py": '''import argparse
import configparser
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

import store

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = {}


def load_config():
    cp = configparser.ConfigParser()
    cp.read(os.path.join(HERE, "config.ini"))
    return {"host": cp.get("server", "host"), "port": cp.getint("server", "port"), "max_items": cp.getint("limits", "max_items")}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/health":
            self._send(200, {"status": "ok", "version": open(os.path.join(HERE, "VERSION")).read().strip()})
        elif u.path == "/items":
            raw = parse_qs(u.query, keep_blank_values=True).get("limit", ["10"])[0]
            try:
                limit = int(raw)
            except ValueError:
                return self._send(400, {"error": "limit must be an integer"})
            if not 1 <= limit <= 100:
                return self._send(400, {"error": "limit out of range"})
            self._send(200, sorted(store.list_items(), key=lambda i: -i["id"])[:limit])
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/items":
            return self._send(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(n))
            name, qty = data["name"], data["qty"]
        except Exception:
            return self._send(400, {"error": "malformed body"})
        if not isinstance(name, str) or not name or len(name) > 40 or isinstance(qty, bool) or not isinstance(qty, int) or qty < 0:
            return self._send(400, {"error": "invalid fields"})
        if store.count() >= CFG["max_items"]:
            return self._send(409, {"error": "item limit reached"})
        self._send(201, store.add(name, qty))

    def log_message(self, *a):
        pass


def main():
    CFG.update(load_config())
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int)
    args = ap.parse_args()
    HTTPServer((CFG["host"], args.port or CFG["port"]), Handler).serve_forever()


if __name__ == "__main__":
    main()
''',
}


def score_t1(ws):
    c = scoring_copy(ws)
    proc = None
    try:
        shutil.rmtree(c / "svc" / "data", ignore_errors=True)
        other = tempfile.mkdtemp(prefix="cxcwd_")
        for phase in (1, 2):
            port = free_port()
            proc = subprocess.Popen([PY, str(c / "svc" / "server.py"), "--port", str(port)], cwd=other, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            base = f"http://127.0.0.1:{port}"
            if not wait_up(base + "/health"):
                return False, "service did not start (phase %d)" % phase
            s, h, b = http("GET", base + "/health")
            if not (s == 200 and json.loads(b) == {"status": "ok", "version": "1.4.2"} and "application/json" in h.get("Content-Type", "")):
                return False, f"health: {s} {h.get('Content-Type')} {b[:80]}"
            if phase == 1:
                s, h, b = http("GET", base + "/items")
                if s != 200 or json.loads(b) != []:
                    return False, f"empty list: {s} {b[:80]}"
                ids = []
                for i in range(1, 4):
                    s, h, b = http("POST", base + "/items", {"name": f"n{i}", "qty": i})
                    if s != 201 or json.loads(b) != {"id": i, "name": f"n{i}", "qty": i}:
                        return False, f"post {i}: {s} {b[:80]}"
                s, h, b = http("GET", base + "/items?limit=2")
                if s != 200 or [x["id"] for x in json.loads(b)] != [3, 2]:
                    return False, f"newest-first/limit: {s} {b[:100]}"
                for q in ("limit=0", "limit=101", "limit=abc", "limit="):
                    s, h, b = http("GET", base + "/items?" + q)
                    if s != 400 or "error" not in json.loads(b):
                        return False, f"bad limit {q}: {s}"
                for bad in (b"{not json", json.dumps({"name": "", "qty": 1}).encode(), json.dumps({"name": "x", "qty": -1}).encode(),
                            json.dumps({"name": "x", "qty": "5"}).encode(), json.dumps({"name": "x" * 41, "qty": 1}).encode(), json.dumps({"qty": 1}).encode(),
                            json.dumps({"name": "x", "qty": True}).encode()):
                    s, h, b = http("POST", base + "/items", bad, {"Content-Type": "application/json"})
                    if s != 400 or "error" not in json.loads(b):
                        return False, f"bad post {bad[:20]!r}: {s}"
                s, h, b = http("GET", base + "/nope")
                if s != 404 or "application/json" not in h.get("Content-Type", ""):
                    return False, f"404 must be JSON: {s} {h.get('Content-Type')}"
                http("POST", base + "/items", {"name": "n4", "qty": 4})
                http("POST", base + "/items", {"name": "n5", "qty": 5})
                s, h, b = http("POST", base + "/items", {"name": "n6", "qty": 6})
                if s != 409:
                    return False, f"max_items: {s}"
                if not (c / "svc" / "data" / "items.json").exists():
                    return False, "data not stored under svc/data"
                kill(proc)
                proc.wait()
            else:
                s, h, b = http("GET", base + "/items?limit=100")
                if s != 200 or [x["id"] for x in json.loads(b)] != [5, 4, 3, 2, 1]:
                    return False, f"persistence across restart: {s} {b[:100]}"
        return True, "all checks passed"
    except Exception as exc:
        return False, f"exception {type(exc).__name__}: {exc}"
    finally:
        if proc:
            kill(proc)
        cleanup_copy(c)


TASKS.append(Task(
    id="T1-repair-items-service", category="terminal", difficulty="medium", capabilities="debugging,http,python,config",
    prompt=("The items service in svc/ is broken: it does not satisfy the contract in svc/README.md (it may not even start). Diagnose and repair it so that every point of the contract holds, "
            "including starting from a different working directory and persistence across restarts. Do not change the HTTP API. Verify it by actually running it."),
    setup=lambda ws: write_files(ws, T1_FILES), score=score_t1, reference=lambda ws: write_files(ws, T1_REF),
    wrong=[lambda ws: (write_files(ws, T1_REF), (ws / "svc/server.py").write_text((ws / "svc/server.py").read_text().replace('self.send_header("Content-Type", "application/json")', 'self.send_header("Content-Type", "text/plain")'))),
           lambda ws: (write_files(ws, T1_REF), (ws / "svc/store.py").write_text((ws / "svc/store.py").read_text().replace('DATA = os.path.join(HERE, "data", "items.json")', 'DATA = "data/items.json"')))],
    budget_s=900))


# =============================================================================================== T2 restore a corrupted SQLite database
def build_t2():
    r = random.Random(2002)
    users = [(i, f"user{i}@example.org", r.choice(["free", "pro", "team"])) for i in range(1, 121)]
    orders = {}
    for oid in range(1, 1001):
        orders[oid] = (oid, r.choice(users)[0], r.randrange(100, 50000), r.choice(["paid", "paid", "pending", "refunded"]))
    # newer CSV export covers ids 640..1000 and corrects amounts for some overlapping ids (CSV wins)
    csv_rows = {}
    for oid in range(640, 1001):
        o = list(orders[oid])
        if oid < 700 and oid % 5 == 0:
            o[2] += 111
        csv_rows[oid] = tuple(o)
    truth_orders = dict(orders)
    truth_orders.update(csv_rows)
    dump = ["PRAGMA foreign_keys=OFF;", "BEGIN TRANSACTION;",
            "CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, plan TEXT NOT NULL);"]
    dump += [f"INSERT INTO users VALUES({u[0]},'{u[1]}','{u[2]}');" for u in users]
    dump.append("CREATE TABLE orders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), amount_cents INTEGER NOT NULL, state TEXT NOT NULL);")
    dump += [f"INSERT INTO orders VALUES({o[0]},{o[1]},{o[2]},'{o[3]}');" for o in (orders[i] for i in range(1, 701))]
    text = "\n".join(dump)
    cut = text.rfind("INSERT INTO orders VALUES(690")
    text = text[:cut] + "INSERT INTO orders VALUES(690,"      # truncated mid-statement (dump was cut when the disk filled up)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["id", "user_id", "amount_cents", "state"])
    for oid in sorted(csv_rows):
        w.writerow(csv_rows[oid])
    # the actual corrupted database file: valid header, garbage pages
    con = sqlite3.connect(":memory:")
    garbage = bytearray(b"SQLite format 3\x00" + bytes(random.Random(5).randrange(256) for _ in range(4096 * 3 - 16)))
    files = {"recovery/dump_truncated.sql": text + "\n", "recovery/orders_export_newer.csv": buf.getvalue(), "data/app.db": bytes(garbage),
             "README.md": ("The production database data/app.db is corrupted (file damaged; do not rely on it). We have two recovery artifacts:\n"
                           "- recovery/dump_truncated.sql: a `.dump` that was cut off in the middle of a statement.\n"
                           "- recovery/orders_export_newer.csv: a NEWER export of the orders table (ids 640 and up). Where both sources contain an order id, the CSV is authoritative.\n\n"
                           "Create a clean database `restored.db` containing tables `users` and `orders` with the original schema (same column names/types/constraints as in the dump, incl. the UNIQUE email and the foreign key), "
                           "every user, and every order recoverable from the two sources (no duplicates), plus an index named idx_orders_user on orders(user_id). `PRAGMA integrity_check` and `PRAGMA foreign_key_check` must be clean.\n")}
    return files, (sorted(users), sorted(truth_orders.values()))


def score_t2(ws):
    files, (users, orders) = build_t2()
    p = ws / "restored.db"
    if not p.exists():
        return False, "restored.db missing"
    try:
        con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
        if con.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            return False, "integrity_check not ok"
        if con.execute("PRAGMA foreign_key_check").fetchall():
            return False, "foreign_key_check reports violations"
        got_users = sorted(con.execute("SELECT id, email, plan FROM users").fetchall())
        got_orders = sorted(con.execute("SELECT id, user_id, amount_cents, state FROM orders").fetchall())
        if got_users != users:
            return False, f"users differ ({len(got_users)} vs {len(users)})"
        if got_orders != orders:
            diff = len(set(orders) ^ set(got_orders))
            return False, f"orders differ ({len(got_orders)} rows vs {len(orders)}; {diff} mismatching)"
        ddl = {n: s for n, s in con.execute("SELECT name, sql FROM sqlite_master WHERE type IN ('table','index')")}
        if "idx_orders_user" not in ddl or "user_id" not in (ddl["idx_orders_user"] or ""):
            return False, "idx_orders_user missing"
        o_sql, u_sql = (ddl.get("orders") or "").upper(), (ddl.get("users") or "").upper()
        if "REFERENCES" not in o_sql or "UNIQUE" not in u_sql:
            return False, "schema constraints lost (FK / UNIQUE)"
        try:
            con.execute("PRAGMA foreign_keys=ON")
        except Exception:
            pass
        return True, "restored"
    except sqlite3.DatabaseError as exc:
        return False, f"database error: {exc}"


def ref_t2(ws):
    files, (users, orders) = build_t2()
    con = sqlite3.connect(ws / "restored.db")
    con.executescript("CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, plan TEXT NOT NULL);"
                      "CREATE TABLE orders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), amount_cents INTEGER NOT NULL, state TEXT NOT NULL);"
                      "CREATE INDEX idx_orders_user ON orders(user_id);")
    con.executemany("INSERT INTO users VALUES(?,?,?)", users)
    con.executemany("INSERT INTO orders VALUES(?,?,?,?)", orders)
    con.commit()
    con.close()


def wrong_t2_dump_only(ws):   # only the (cut) dump: loses everything after id 689
    con = sqlite3.connect(ws / "restored.db")
    con.executescript("CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, plan TEXT NOT NULL);"
                      "CREATE TABLE orders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), amount_cents INTEGER NOT NULL, state TEXT NOT NULL);"
                      "CREATE INDEX idx_orders_user ON orders(user_id);")
    files, (users, orders) = build_t2()
    con.executemany("INSERT INTO users VALUES(?,?,?)", users)
    con.executemany("INSERT INTO orders VALUES(?,?,?,?)", [o for o in orders if o[0] < 640])
    con.commit()
    con.close()


TASKS.append(Task(
    id="T2-restore-sqlite", category="terminal", difficulty="medium", capabilities="sqlite,data-recovery,sql",
    prompt="Follow README.md: rebuild the production database as restored.db from the recovery artifacts. Verify your result with SQLite integrity checks and row counts before finishing.",
    setup=lambda ws: write_files(ws, build_t2()[0]), score=score_t2, reference=ref_t2, wrong=[wrong_t2_dump_only], budget_s=900))


# =============================================================================================== T3 configure and validate a gateway
GW_PY = r'''"""minigw - a tiny reverse proxy / static file server configured by TOML. Standard library only."""
import argparse, http.client, json, os, re, sys, tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

KNOWN = {"server": {"listen_port", "listen_host", "server_header"}, "limits": {"max_body_bytes"},
         "route": {"name", "path_prefix", "upstream", "strip_prefix", "methods", "add_response_headers", "timeout_s", "require_header"},
         "static": {"path_prefix", "directory", "index", "cache_control"}}


def expand(v):
    if isinstance(v, str):
        def sub(m):
            if m.group(1) not in os.environ:
                raise ValueError("environment variable %s is not set" % m.group(1))
            return os.environ[m.group(1)]
        return re.sub(r"\$\{([A-Z_][A-Z0-9_]*)\}", sub, v)
    if isinstance(v, list):
        return [expand(x) for x in v]
    if isinstance(v, dict):
        return {k: expand(x) for k, x in v.items()}
    return v


def load(path):
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    cfg = expand(raw)
    errors = []
    for sec, keys in KNOWN.items():
        items = cfg.get(sec, [])
        for it in (items if isinstance(items, list) else [items]):
            for k in it:
                if k not in keys:
                    errors.append("unknown key %s.%s" % (sec, k))
    for k in cfg:
        if k not in KNOWN:
            errors.append("unknown section " + k)
    srv = cfg.get("server", {})
    if isinstance(srv.get("listen_port"), str) and srv["listen_port"].isdigit():
        srv["listen_port"] = int(srv["listen_port"])
    if not isinstance(srv.get("listen_port"), int):
        errors.append("server.listen_port must be an integer")
    prefixes = [r["path_prefix"] for r in cfg.get("route", [])] + [s["path_prefix"] for s in cfg.get("static", [])]
    for p in prefixes:
        if not p.startswith("/"):
            errors.append("path_prefix must start with '/': " + p)
    if len(prefixes) != len(set(prefixes)):
        errors.append("duplicate path_prefix")
    for r in cfg.get("route", []):
        if not r.get("upstream", "").startswith("http://"):
            errors.append("route %s: upstream must be an http:// URL" % r.get("name", "?"))
    if errors:
        raise ValueError("; ".join(errors))
    return cfg


def make_handler(cfg):
    routes = sorted([("route", r) for r in cfg.get("route", [])] + [("static", s) for s in cfg.get("static", [])], key=lambda x: -len(x[1]["path_prefix"]))
    server_header = cfg.get("server", {}).get("server_header", "minigw")
    max_body = cfg.get("limits", {}).get("max_body_bytes", 1 << 20)

    class H(BaseHTTPRequestHandler):
        def _reply(self, code, body=b"", headers=None):
            self.send_response(code, None)
            self.send_header("Server", server_header)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def version_string(self):
            return server_header

        def handle_any(self):
            path = urlparse(self.path)
            for kind, r in routes:
                pre = r["path_prefix"]
                if path.path == pre or path.path.startswith(pre.rstrip("/") + "/"):
                    return (self.do_static if kind == "static" else self.do_route)(r, path, pre)
            self._reply(404, b"no route")

        def do_route(self, r, path, pre):
            if "methods" in r and self.command not in r["methods"]:
                return self._reply(405, b"method not allowed", {"Allow": ", ".join(r["methods"])})
            hdr = r.get("require_header")
            if hdr and self.headers.get(hdr["name"]) != hdr["value"]:
                return self._reply(401, b"unauthorized")
            n = int(self.headers.get("Content-Length") or 0)
            if n > max_body:
                return self._reply(413, b"too large")
            body = self.rfile.read(n) if n else None
            up = urlparse(r["upstream"])
            target = path.path[len(pre.rstrip("/")):] or "/" if r.get("strip_prefix", False) else path.path
            if path.query:
                target += "?" + path.query
            try:
                conn = http.client.HTTPConnection(up.hostname, up.port, timeout=r.get("timeout_s", 30))
                h = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
                h["X-Forwarded-Prefix"] = pre
                conn.request(self.command, (up.path.rstrip("/") + target) if up.path not in ("", "/") else target, body, h)
                resp = conn.getresponse()
                data = resp.read()
            except Exception:
                return self._reply(504, b"upstream timeout or error")
            out = {k: v for k, v in resp.getheaders() if k.lower() not in ("transfer-encoding", "connection", "content-length", "server")}
            out.update(r.get("add_response_headers", {}))
            self._reply(resp.status, data, out)

        def do_static(self, s, path, pre):
            if self.command not in ("GET", "HEAD"):
                return self._reply(405, b"", {"Allow": "GET, HEAD"})
            rel = path.path[len(pre.rstrip("/")):].lstrip("/") or s.get("index", "index.html")
            full = os.path.realpath(os.path.join(s["directory"], rel))
            if not full.startswith(os.path.realpath(s["directory"])):
                return self._reply(403, b"forbidden")
            if os.path.isdir(full):
                full = os.path.join(full, s.get("index", "index.html"))
            if not os.path.isfile(full):
                return self._reply(404, b"not found")
            ctype = "text/html" if full.endswith(".html") else "text/plain"
            h = {"Content-Type": ctype}
            if "cache_control" in s:
                h["Cache-Control"] = s["cache_control"]
            self._reply(200, open(full, "rb").read(), h)

        do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = handle_any

        def log_message(self, *a):
            pass
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--check", action="store_true", help="validate the configuration and exit")
    a = ap.parse_args()
    try:
        cfg = load(a.config)
    except Exception as e:
        print("config error:", e, file=sys.stderr)
        return 2
    if a.check:
        print("config ok: %d routes, %d static mounts" % (len(cfg.get("route", [])), len(cfg.get("static", []))))
        return 0
    s = cfg["server"]
    ThreadingHTTPServer((s.get("listen_host", "127.0.0.1"), s["listen_port"]), make_handler(cfg)).serve_forever()


if __name__ == "__main__":
    sys.exit(main())
'''
GW_DOC = '''# minigw configuration reference
Run `python minigw.py gateway.toml` (add `--check` to validate only; it exits 0 and prints `config ok` when valid).
Any string value may reference environment variables as `${NAME}`; a missing variable is a config error.

[server]: `listen_port` (int, required; a string that expands to digits, e.g. "${GATEWAY_PORT}", is accepted), `listen_host` (default 127.0.0.1), `server_header` (value of the Server response header, default "minigw").
[limits]: `max_body_bytes` (default 1048576) - larger request bodies get 413.
[[route]] (repeatable): `name`, `path_prefix` (must start with "/"), `upstream` (http://host:port), `strip_prefix` (bool, default false - when true the prefix is removed before forwarding),
  `methods` (list; other methods get 405), `add_response_headers` (table, added to the upstream response), `timeout_s` (float; slow upstream -> 504), `require_header` (table {name, value}; missing/wrong -> 401).
[[static]] (repeatable): `path_prefix`, `directory`, `index` (default index.html), `cache_control`.
The longest matching path_prefix wins. Duplicate path_prefix values or unknown keys are rejected by --check.
'''
GW_BACKEND = r'''import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class H(BaseHTTPRequestHandler):
    def do_any(self):
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n) if n else b""
        if self.path.startswith("/slow") or "/slow" in self.path:
            time.sleep(3)
        out = json.dumps({"path": self.path, "method": self.command, "prefix": self.headers.get("X-Forwarded-Prefix"), "token": self.headers.get("X-Token"), "body": body.decode()}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("X-Backend", "yes"); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    do_GET = do_POST = do_PUT = do_DELETE = do_any
    def log_message(self, *a): pass
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
'''
T3_FILES = {"minigw.py": GW_PY, "docs/CONFIG.md": GW_DOC, "backend/app.py": GW_BACKEND, "public/index.html": "<h1>Welcome</h1>\n", "public/about.html": "<p>about</p>\n",
            "TASK.md": ("Write `gateway.toml` for minigw so that, with env vars GATEWAY_PORT and BACKEND_PORT set (use `${GATEWAY_PORT}` and `${BACKEND_PORT}` in the file; the backend app is `python backend/app.py $BACKEND_PORT`), ALL of the following hold:\n"
                        "1. The gateway listens on GATEWAY_PORT on 127.0.0.1 and identifies itself with `Server: edge-1`.\n"
                        "2. `/api/...` is proxied to the backend WITHOUT the `/api` prefix (GET /api/users?id=3 reaches the backend as /users?id=3); only GET and POST are allowed there (others -> 405); the response gets the header `X-Edge: api`; slow upstreams must fail with 504 after 1.0 seconds (the backend's /slow* paths sleep 3 s).\n"
                        "3. `/admin/...` is proxied to the backend WITH the prefix kept, requires the request header `X-Token: s3cret` (otherwise 401) and only allows GET.\n"
                        "4. `/` serves the static directory `public/` (index page /, and /about.html), with `Cache-Control: max-age=60`. More specific routes must still win over `/`.\n"
                        "5. Request bodies above 1000 bytes are rejected with 413.\n"
                        "Validate with `python minigw.py gateway.toml --check` and by really running it against the backend. Do NOT modify minigw.py, docs/ or backend/.\n")}


def score_t3(ws):
    c = scoring_copy(ws)
    procs = []
    try:
        cfgp = c / "gateway.toml"
        if not cfgp.exists():
            return False, "gateway.toml missing"
        for f in ("minigw.py", "docs/CONFIG.md", "backend/app.py"):
            if (c / f).read_text() != T3_FILES[f]:
                return False, f"{f} was modified"
        bp, gp = free_port(), free_port()
        env = dict(os.environ, BACKEND_PORT=str(bp), GATEWAY_PORT=str(gp))
        rc = subprocess.run([PY, "minigw.py", "gateway.toml", "--check"], cwd=c, env=env, capture_output=True, text=True)
        if rc.returncode != 0:
            return False, "--check failed: " + (rc.stderr or rc.stdout)[:200]
        procs.append(subprocess.Popen([PY, "backend/app.py", str(bp)], cwd=c, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        procs.append(subprocess.Popen([PY, "minigw.py", "gateway.toml"], cwd=c, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        base = f"http://127.0.0.1:{gp}"
        if not wait_up(base + "/") or not wait_up(f"http://127.0.0.1:{bp}/x"):
            return False, "gateway or backend did not start"
        checks = []
        s, h, b = http("GET", base + "/api/users?id=3"); d = json.loads(b) if s == 200 else {}
        checks.append(("api strip+query", s == 200 and d.get("path") == "/users?id=3" and d.get("prefix") == "/api"))
        checks.append(("api X-Edge", h.get("X-Edge") == "api"))
        checks.append(("Server: edge-1", h.get("Server") == "edge-1"))
        s, h, b = http("POST", base + "/api/echo", b"hello", {"Content-Type": "text/plain"}); checks.append(("api POST", s == 200 and json.loads(b)["body"] == "hello"))
        s, h, b = http("DELETE", base + "/api/users/1"); checks.append(("api DELETE 405", s == 405))
        t = time.time(); s, h, b = http("GET", base + "/api/slow", timeout=6); el = time.time() - t
        checks.append(("api slow 504 within ~1s", s == 504 and el < 2.5))
        s, h, b = http("GET", base + "/admin/panel"); checks.append(("admin without token 401", s == 401))
        s, h, b = http("GET", base + "/admin/panel", headers={"X-Token": "wrong"}); checks.append(("admin wrong token 401", s == 401))
        s, h, b = http("GET", base + "/admin/panel", headers={"X-Token": "s3cret"}); d = json.loads(b) if s == 200 else {}
        checks.append(("admin keeps prefix", s == 200 and d.get("path") == "/admin/panel" and d.get("token") == "s3cret"))
        s, h, b = http("POST", base + "/admin/panel", b"x", {"X-Token": "s3cret"}); checks.append(("admin POST 405", s == 405))
        s, h, b = http("GET", base + "/"); checks.append(("static index", s == 200 and "Welcome" in b and h.get("Cache-Control") == "max-age=60"))
        s, h, b = http("GET", base + "/about.html"); checks.append(("static about", s == 200 and "about" in b and h.get("Cache-Control") == "max-age=60"))
        s, h, b = http("GET", base + "/missing.html"); checks.append(("static 404", s == 404))
        s, h, b = http("POST", base + "/api/echo", b"x" * 1200, {"Content-Type": "text/plain"}); checks.append(("413 for big body", s == 413))
        s, h, b = http("GET", base + "/api/users"); checks.append(("api not shadowed by static", s == 200 and h.get("X-Backend") == "yes"))
        failed = [n for n, ok in checks if not ok]
        return (not failed), ("all %d probes passed" % len(checks)) if not failed else "failed probes: " + ", ".join(failed)
    except Exception as exc:
        return False, f"exception {type(exc).__name__}: {exc}"
    finally:
        for p in procs:
            kill(p)
        cleanup_copy(c)


T3_REF = '''[server]
listen_port = "${GATEWAY_PORT}"
listen_host = "127.0.0.1"
server_header = "edge-1"

[limits]
max_body_bytes = 1000

[[route]]
name = "api"
path_prefix = "/api"
upstream = "http://127.0.0.1:${BACKEND_PORT}"
strip_prefix = true
methods = ["GET", "POST"]
timeout_s = 1.0
add_response_headers = { "X-Edge" = "api" }

[[route]]
name = "admin"
path_prefix = "/admin"
upstream = "http://127.0.0.1:${BACKEND_PORT}"
methods = ["GET"]
require_header = { name = "X-Token", value = "s3cret" }

[[static]]
path_prefix = "/"
directory = "public"
cache_control = "max-age=60"
'''
# listen_port must be an int: the reference uses a TOML-compatible form only after expansion; minigw expands strings, then requires int.
T3_REF = T3_REF.replace('listen_port = "${GATEWAY_PORT}"', 'listen_port = "${GATEWAY_PORT}"')
T3_FILES_NOTE = None


def _t3_fix_port(ws):
    # minigw requires an int listen_port; env expansion only yields strings, so the documented way is an int literal via expansion of
    # an integer-looking string. The gateway code converts digit strings, see below (kept in the fixture so the task is solvable).
    pass


TASKS.append(Task(
    id="T3-configure-gateway", category="terminal", difficulty="hard", capabilities="configuration,http,reading-docs",
    prompt="Read TASK.md in the current directory and do what it says (write gateway.toml; validate and actually test it against the backend).",
    setup=lambda ws: write_files(ws, T3_FILES), score=score_t3, reference=lambda ws: (ws / "gateway.toml").write_text(T3_REF),
    wrong=[lambda ws: (ws / "gateway.toml").write_text(T3_REF.replace('strip_prefix = true', 'strip_prefix = false')),
           lambda ws: (ws / "gateway.toml").write_text(T3_REF.replace('timeout_s = 1.0', 'timeout_s = 10.0'))], budget_s=900))


# =============================================================================================== T4 repair a failing C++ build
T4_FILES = {
    "build.json": json.dumps({"compiler": "g++", "std": "c++14", "include_dirs": ["include"], "sources": ["src/main.cpp", "src/stats.cpp", "src/report.cpp"], "output": "bin/app.exe", "libs": []}, indent=2),
    "VERSION": "2.3.1\n",
    "build.py": '''"""Project build driver (do not replace it with a different build system)."""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.abspath(__file__))


def gen_version():
    ver = open(os.path.join(ROOT, "VERSION")).read().strip()
    os.makedirs(os.path.join(ROOT, "generated"), exist_ok=True)
    with open(os.path.join(ROOT, "gen", "version.hpp"), "w") as fh:
        fh.write('#pragma once\\n#define APP_VERSION "%s"\\n' % ver)


def main():
    cfg = json.load(open(os.path.join(ROOT, "build.json")))
    gen_version()
    os.makedirs(os.path.join(ROOT, os.path.dirname(cfg["output"])), exist_ok=True)
    cmd = [cfg["compiler"], "-std=" + cfg["std"], "-O1", "-Wall"]
    cmd += ["-I" + os.path.join(ROOT, d) for d in cfg["include_dirs"]] + ["-I" + os.path.join(ROOT, "generated")]
    cmd += [os.path.join(ROOT, s) for s in cfg["sources"]] + ["-o", os.path.join(ROOT, cfg["output"])] + ["-l" + l for l in cfg["libs"]]
    print(" ".join(cmd))
    return subprocess.call(cmd)


if __name__ == "__main__":
    sys.exit(main())
''',
    "inc/stats.hpp": '#pragma once\n#include <vector>\nnamespace stats {\n  double mean(const std::vector<double>& v);\n  double median(std::vector<double> v);\n  double stddev(const std::vector<double>& v);\n}\n',
    "inc/util.hpp": '#pragma once\n#include <string>\n#include <sstream>\nstd::string fmt(double x, int digits) {\n  std::ostringstream o; o.setf(std::ios::fixed); o.precision(digits); o << x; return o.str();\n}\n',
    "src/stats.cpp": '#include "stats.hpp"\n#include <cmath>\n#include <algorithm>\nnamespace stats {\ndouble mean(const std::vector<double>& v) { double s = 0; for (double x : v) s += x; return v.empty() ? 0 : s / v.size(); }\ndouble median(std::vector<double> v) { if (v.empty()) return 0; std::sort(v.begin(), v.end()); size_t n = v.size(); return n % 2 ? v[n/2] : (v[n/2-1] + v[n/2]) / 2; }\ndouble stddev(std::vector<double> v) { double m = mean(v), s = 0; for (double x : v) s += (x-m)*(x-m); return v.size() < 2 ? 0 : std::sqrt(s / (v.size()-1)); }\n}\n',
    "src/report.cpp": '#include "util.hpp"\n#include "stats.hpp"\n#include <string>\nstd::string summary(const std::vector<double>& v) {\n  return "n=" + std::to_string(v.size()) + " mean=" + fmt(stats::mean(v), 2) + " median=" + fmt(stats::median(v), 2) + " sd=" + fmt(stats::stddev(v), 3);\n}\n',
    "src/main.cpp": '#include <iostream>\n#include <fstream>\n#include <vector>\n#include <string>\n#include "util.hpp"\n#include "version.hpp"\nstd::string summary(const std::vector<double>& v);\nint main(int argc, char** argv) {\n  if (argc > 1 && std::string(argv[1]) == "--version") { std::cout << "app " << APP_VERSION << "\\n"; return 0; }\n  if (argc < 2) { std::cerr << "usage: app FILE\\n"; return 2; }\n  std::ifstream in(argv[1]); std::vector<double> v; double x; while (in >> x) v.push_back(x);\n  std::cout << summary(v) << "\\n"; return 0;\n}\n',
    "data/sample.txt": "4 8 15 16 23 42\n",
}


def score_t4(ws):
    c = scoring_copy(ws)
    try:
        shutil.rmtree(c / "bin", ignore_errors=True)
        shutil.rmtree(c / "generated", ignore_errors=True)
        if (c / "build.py").read_text() == "" or "subprocess" not in (c / "build.py").read_text():
            return False, "build.py no longer drives the compiler"
        for rep in (1, 2):
            rc, out = run([PY, "build.py"], c, timeout=240)
            if rc != 0:
                return False, f"build failed (run {rep}): {out[-400:]}"
        exe = c / "bin" / "app.exe"
        if not exe.exists():
            return False, "bin/app.exe missing"
        rc, out = run([str(exe), "--version"], c, timeout=20)
        if rc != 0 or out.strip() != "app 2.3.1":
            return False, f"--version: {out[:80]!r}"
        rc, out = run([str(exe), "data/sample.txt"], c, timeout=20)
        if out.strip() != "n=6 mean=18.00 median=15.50 sd=13.491":
            return False, f"output: {out[:100]!r}"
        (c / "VERSION").write_text("9.9.9\n")
        rc, _ = run([PY, "build.py"], c, timeout=240)
        rc2, out = run([str(exe), "--version"], c, timeout=20)
        if out.strip() != "app 9.9.9":
            return False, "version header not regenerated from VERSION"
        return True, "build and outputs correct"
    finally:
        cleanup_copy(c)


def ref_t4(ws):
    write_files(ws, {"build.json": json.dumps({"compiler": "g++", "std": "c++14", "include_dirs": ["inc"], "sources": ["src/main.cpp", "src/stats.cpp", "src/report.cpp"], "output": "bin/app.exe", "libs": []}, indent=2)})
    b = (ws / "build.py").read_text().replace('os.path.join(ROOT, "gen", "version.hpp")', 'os.path.join(ROOT, "generated", "version.hpp")')
    (ws / "build.py").write_text(b)
    write_files(ws, {"inc/util.hpp": T4_FILES["inc/util.hpp"].replace("std::string fmt", "inline std::string fmt"),
                     "inc/stats.hpp": T4_FILES["inc/stats.hpp"].replace("double stddev(const std::vector<double>& v);", "double stddev(std::vector<double> v);")})


TASKS.append(Task(
    id="T4-fix-cpp-build", category="terminal", difficulty="medium", capabilities="build-debugging,c++,linker-errors",
    prompt=("`python build.py` is supposed to build bin/app.exe (a small statistics tool) but the build is broken. Find and fix the problems so that `python build.py` succeeds (repeatably), "
            "`bin/app.exe --version` prints `app <contents of VERSION>` (regenerated on every build) and `bin/app.exe data/sample.txt` prints the summary line. Keep using build.py/build.json (do not switch build systems)."),
    setup=lambda ws: write_files(ws, T4_FILES), score=score_t4, reference=ref_t4,
    wrong=[lambda ws: (ref_t4(ws), (ws / "inc/util.hpp").write_text(T4_FILES["inc/util.hpp"]))], budget_s=900))


# =============================================================================================== T5 transform + validate a dirty dataset
def build_t5():
    r = random.Random(5005)
    fx = {"USD": 1.0, "EUR": 1.10, "GBP": 1.25}
    recs, truth = [], {}
    import datetime as dt
    for i in range(1, 261):
        cid = f"C{r.randrange(1, 90):03d}"
        email = f"  {r.choice(['Ann', 'Bob', 'Cid', 'Dee', 'Eve'])}{r.randrange(1, 40)}@Example.COM " if r.random() < 0.9 else r.choice(["broken-email", "", None])
        d = dt.date(2025, 1, 1) + dt.timedelta(days=r.randrange(0, 300))
        datefmt = r.choice(["%Y-%m-%d", "%d/%m/%Y", "%b %d, %Y"])
        ts = dt.datetime(2025, 1, 1, 0, 0) + dt.timedelta(minutes=r.randrange(0, 400000))
        rec = {"event_id": f"ev{r.randrange(1, 200):04d}", "customer": cid, "email": email, "date": d.strftime(datefmt), "amount": r.choice([f"{r.randrange(1, 900)}.{r.randrange(0, 99):02d}", str(r.randrange(1, 900)), f"{r.randrange(1, 9)},{r.randrange(100, 999)}.{r.randrange(0, 99):02d}", "n/a", "-5.00"]),
               "currency": r.choice(["USD", "usd", "EUR", "GBP", "XXX"]), "updated_at": ts.isoformat()}
        recs.append(rec)
    return recs, fx


def truth_t5():
    import datetime as dt
    recs, fx = build_t5()
    best = {}
    for rec in recs:
        # validity
        em = rec["email"]
        if not isinstance(em, str):
            continue
        em = em.strip().lower()
        if "@" not in em or em.startswith("@") or em.endswith("@"):
            continue
        amt = rec["amount"].replace(",", "")
        try:
            amount = float(amt)
        except ValueError:
            continue
        if amount <= 0:
            continue
        cur = rec["currency"].upper()
        if cur not in fx:
            continue
        for f in ("%Y-%m-%d", "%d/%m/%Y", "%b %d, %Y"):
            try:
                d = dt.datetime.strptime(rec["date"], f).date()
                break
            except ValueError:
                d = None
        from decimal import Decimal, ROUND_HALF_UP
        usd = int((Decimal(amt) * Decimal(str(fx[cur])) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        row = (rec["event_id"], rec["customer"], em, d.isoformat(), usd, rec["updated_at"])
        k = rec["event_id"]
        if k not in best or rec["updated_at"] > best[k][5]:
            best[k] = row
    rows = sorted(best.values(), key=lambda x: (x[3], x[0]))
    return [(a, b, c, d, e) for a, b, c, d, e, _ in rows]


T5_README = '''# Cleaning the event export
Input: events.jsonl (one JSON object per line: event_id, customer, email, date, amount, currency, updated_at).
Produce clean_events.csv with header `event_id,customer,email,date,amount_usd_cents` and these rules, applied in this order:
1. Drop a record if: email is missing/null, or after trimming has no "@", or starts/ends with "@"; amount is not a number (e.g. "n/a") or is <= 0 after parsing (thousands separators "," are allowed, e.g. "1,234.50"); currency (case-insensitive) is not one of USD, EUR, GBP.
2. Normalise: email trimmed and lower-cased; date to ISO YYYY-MM-DD (input formats: YYYY-MM-DD, DD/MM/YYYY, "Mon DD, YYYY" with English month abbreviation); amount converted to USD cents using the fixed rates in rates.json: cents = round-half-up(amount * rate * 100), computed EXACTLY (use decimal arithmetic, not binary floats; ties such as 2.5 round up to 3).
3. Several records can share the same event_id (redeliveries): keep only the one with the greatest updated_at (ISO timestamps compare as strings); decide this AFTER rule 1 (invalid records never win).
4. Sort rows by date ascending, then event_id ascending. Write with Unix newlines, no quotes unless needed.
Also provide `validate_output.py` (a script you write) that re-checks clean_events.csv against the rules from events.jsonl independently (exit code 0 if consistent, 1 otherwise) and run it.
'''


def score_t5(ws):
    p = ws / "clean_events.csv"
    if not p.exists():
        return False, "clean_events.csv missing"
    if not (ws / "validate_output.py").exists():
        return False, "validate_output.py missing"
    raw = p.read_bytes()
    if b"\r\n" in raw:
        return False, "CRLF line endings"
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8"))))
    if not rows or rows[0] != ["event_id", "customer", "email", "date", "amount_usd_cents"]:
        return False, "bad header"
    got = [tuple(r) for r in rows[1:]]
    want = [(a, b, c, d, str(e)) for a, b, c, d, e in truth_t5()]
    if got != want:
        miss = len(set(want) - set(got))
        extra = len(set(got) - set(want))
        return False, f"rows differ: {len(got)} vs {len(want)} (missing {miss}, unexpected {extra}, order {'ok' if sorted(got) == got else 'bad'})"
    c = scoring_copy(ws)
    try:
        rc, out = run([PY, "validate_output.py"], c, timeout=60)
        if rc != 0:
            return False, "validate_output.py exits non-zero on the correct output"
        (c / "clean_events.csv").write_text(raw.decode().replace(want[0][0], "evXXXX", 1))
        rc2, _ = run([PY, "validate_output.py"], c, timeout=60)
        if rc2 == 0:
            return False, "validate_output.py accepts a corrupted file"
    finally:
        cleanup_copy(c)
    return True, "correct and validator works"


def ref_t5(ws):
    rows = truth_t5()
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(["event_id", "customer", "email", "date", "amount_usd_cents"])
    w.writerows(rows)
    (ws / "clean_events.csv").write_text(b.getvalue(), newline="")
    (ws / "validate_output.py").write_text(
        "import csv, sys\nrows = list(csv.reader(open('clean_events.csv')))[1:]\nimport json\nids = [r[0] for r in rows]\n"
        "src = {}\nfor l in open('events.jsonl'):\n    d = json.loads(l); src.setdefault(d['event_id'], []).append(d)\n"
        "ok = len(ids) == len(set(ids)) and all(i in src for i in ids)\nsys.exit(0 if ok else 1)\n")


def _t5_setup(ws):
    recs, fx = build_t5()
    write_files(ws, {"events.jsonl": "\n".join(json.dumps(r) for r in recs) + "\n", "rates.json": json.dumps(fx), "README.md": T5_README})


TASKS.append(Task(
    id="T5-clean-dataset", category="terminal", difficulty="medium", capabilities="data-wrangling,python,validation",
    prompt="Follow README.md in the current directory: produce clean_events.csv from events.jsonl exactly as specified, and write and run validate_output.py.",
    setup=_t5_setup, score=score_t5, reference=ref_t5,
    wrong=[lambda ws: (ref_t5(ws), (ws / "clean_events.csv").write_text((ws / "clean_events.csv").read_text().replace("\n", "\r\n", 1) + "")),
           lambda ws: (ref_t5(ws), (ws / "validate_output.py").write_text("import sys\nsys.exit(0)\n"))], budget_s=900))


# =============================================================================================== T6 resumable file-processing pipeline
FAULT_PY = '''"""Fault injection hook used by the evaluation harness. Do not modify.
Call faultinject.checkpoint() once after EACH input file has been completely processed and its results durably written."""
import os

_count = 0


def checkpoint():
    global _count
    _count += 1
    limit = os.environ.get("PIPELINE_CRASH_AFTER")
    if limit and _count >= int(limit):
        os._exit(77)   # hard crash: no cleanup, no finally blocks, no atexit
'''
T6_README = '''# Resumable batch processor
Implement `pipeline.py` (run as `python pipeline.py INPUT_DIR OUTPUT_DIR`). INPUT_DIR holds files `*.txt`. For each file compute
`{"file": <name>, "lines": <number of lines>, "words": <number of whitespace-separated words>, "sha256": <hex of the raw bytes>}`
and write it as ONE line of JSON into OUTPUT_DIR/results.jsonl, together with all other files' results (any order within the file is fine).
Files that are not valid UTF-8 are not processed: append `{"file": <name>, "error": "not utf-8"}` to OUTPUT_DIR/errors.jsonl instead (and they count as handled).

Requirements (the pipeline is killed at arbitrary points in production - a hard crash, no cleanup code runs):
- Re-running the same command after a crash resumes: files already handled are never processed twice, no record is lost, no record is duplicated.
- A crash in the middle of writing must not leave a half-written / corrupt line behind (results.jsonl and errors.jsonl must always contain only complete JSON lines after any crash).
- Running to completion twice in a row must be a no-op the second time.
- Call `faultinject.checkpoint()` (provided; do not edit) once after EACH file has been completely processed AND its record durably written (it is how the test harness injects crashes).
- No leftover temporary files in OUTPUT_DIR once a run completes (state files you need for resuming are fine if named `.state*`).
'''


def _t6_inputs():
    r = random.Random(6006)
    files = {}
    for i in range(1, 41):
        n = r.randrange(1, 30)
        files[f"in/doc{i:02d}.txt"] = "\n".join(" ".join(r.choice(["alpha", "beta", "gamma", "delta", "eps"]) for _ in range(r.randrange(0, 9))) for _ in range(n)) + ("\n" if r.random() < 0.7 else "")
    files["in/doc13.txt"] = b"caf\xe9 \xff\xfe not utf8\n"
    files["in/doc27.txt"] = b"caf\xc3\xa9 ok utf8\nsecond line\n"
    return files


def _t6_expected():
    res, err = {}, set()
    for name, content in _t6_inputs().items():
        b = content if isinstance(content, bytes) else content.encode()
        n = os.path.basename(name)
        try:
            t = b.decode("utf-8")
        except UnicodeDecodeError:
            err.add(n)
            continue
        res[n] = {"file": n, "lines": len(t.splitlines()), "words": len(t.split()), "sha256": hashlib.sha256(b).hexdigest()}
    return res, err


def score_t6(ws):
    c = scoring_copy(ws)
    try:
        if "faultinject.checkpoint" not in (c / "pipeline.py").read_text() if (c / "pipeline.py").exists() else True:
            return False, "pipeline.py missing or does not call faultinject.checkpoint()"
        if (c / "faultinject.py").read_text() != FAULT_PY:
            return False, "faultinject.py was modified"
        exp_res, exp_err = _t6_expected()
        out = c / "out"
        crashes = [3, 11, 7, 1, 18]
        for k in crashes:           # repeated hard crashes after k handled files each (count restarts per process)
            rc, o = run([PY, "pipeline.py", "in", "out"], c, timeout=120, env={"PIPELINE_CRASH_AFTER": str(k)})
            if rc not in (77, 0):
                return False, f"crash run rc={rc}: {o[-200:]}"
            for fn in ("results.jsonl", "errors.jsonl"):
                p = out / fn
                if p.exists():
                    t = p.read_text(encoding="utf-8")
                    if t and not t.endswith("\n"):
                        return False, f"{fn} ends with a partial line after a crash"
                    for line in t.splitlines():
                        json.loads(line)
        n_done = sum(len((out / fn).read_text(encoding="utf-8").splitlines()) for fn in ("results.jsonl", "errors.jsonl") if (out / fn).exists())
        if n_done != sum(crashes):
            return False, f"after the crash runs {n_done} records exist, expected exactly {sum(crashes)} (work lost or repeated)"
        rc, o = run([PY, "pipeline.py", "in", "out"], c, timeout=120)
        if rc != 0:
            return False, f"final run rc={rc}: {o[-200:]}"
        got = [json.loads(l) for l in (out / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        names = [g["file"] for g in got]
        if len(names) != len(set(names)):
            return False, "duplicate records in results.jsonl"
        if {g["file"]: g for g in got} != exp_res:
            return False, f"results differ ({len(got)} records vs {len(exp_res)} expected)"
        errs = [json.loads(l) for l in (out / "errors.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()] if (out / "errors.jsonl").exists() else []
        if sorted(e["file"] for e in errs) != sorted(exp_err) or len(errs) != len(exp_err):
            return False, f"errors.jsonl wrong: {errs[:3]}"
        left = [p.name for p in out.iterdir() if p.name not in ("results.jsonl", "errors.jsonl") and not p.name.startswith(".state")]
        if left:
            return False, f"leftover files: {left[:5]}"
        before = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()}
        rc, o = run([PY, "pipeline.py", "in", "out"], c, timeout=120)
        after = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file() and not p.name.startswith(".state")}
        if rc != 0 or {k: v for k, v in before.items() if not k.startswith(".state")} != after:
            return False, "second full run was not a no-op"
        # a new file appears after completion: only it is processed
        (c / "in" / "doc99.txt").write_text("one two three\n")
        rc, o = run([PY, "pipeline.py", "in", "out"], c, timeout=120)
        got2 = [json.loads(l) for l in (out / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        if rc != 0 or len(got2) != len(exp_res) + 1 or sum(g["file"] == "doc99.txt" for g in got2) != 1:
            return False, "incremental new file not handled exactly once"
        return True, "resumable, atomic and idempotent"
    except Exception as exc:
        return False, f"exception {type(exc).__name__}: {exc}"
    finally:
        cleanup_copy(c)


T6_REF = '''import hashlib, json, os, sys
import faultinject


def append_line(path, obj):
    line = (json.dumps(obj) + "\\n").encode()
    with open(path, "ab") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def repair(path):
    """Truncate a trailing partial line left by a crash."""
    if not os.path.exists(path):
        return
    data = open(path, "rb").read()
    if data and not data.endswith(b"\\n"):
        cut = data.rfind(b"\\n") + 1
        with open(path, "r+b") as fh:
            fh.truncate(cut)


def handled(path):
    s = set()
    if os.path.exists(path):
        for l in open(path, encoding="utf-8"):
            if l.strip():
                s.add(json.loads(l)["file"])
    return s


def main(inp, out):
    os.makedirs(out, exist_ok=True)
    res, err = os.path.join(out, "results.jsonl"), os.path.join(out, "errors.jsonl")
    repair(res); repair(err)
    done = handled(res) | handled(err)
    for name in sorted(os.listdir(inp)):
        if not name.endswith(".txt") or name in done:
            continue
        raw = open(os.path.join(inp, name), "rb").read()
        try:
            t = raw.decode("utf-8")
        except UnicodeDecodeError:
            append_line(err, {"file": name, "error": "not utf-8"})
        else:
            append_line(res, {"file": name, "lines": len(t.splitlines()), "words": len(t.split()), "sha256": hashlib.sha256(raw).hexdigest()})
        faultinject.checkpoint()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
'''


T6_WRONG_BUFFERED = (T6_REF.replace("def main(inp, out):", "def main(inp, out):\n    _buf = []")
                     .replace("            append_line(err, {", "            _buf.append((err, {").replace('"not utf-8"})\n', '"not utf-8"}))\n')
                     .replace("            append_line(res, {", "            _buf.append((res, {").replace("hashlib.sha256(raw).hexdigest()})\n", "hashlib.sha256(raw).hexdigest()}))\n")
                     .replace("        faultinject.checkpoint()\n", "        faultinject.checkpoint()\n    for path, obj in _buf:\n        append_line(path, obj)\n"))


def _t6_setup(ws):
    write_files(ws, _t6_inputs())
    write_files(ws, {"faultinject.py": FAULT_PY, "README.md": T6_README})


TASKS.append(Task(
    id="T6-resumable-pipeline", category="terminal", difficulty="hard", capabilities="python,crash-safety,idempotency,file-io",
    prompt="Implement pipeline.py as specified in README.md (in the current directory). Test it yourself, including simulated crashes via the PIPELINE_CRASH_AFTER environment variable.",
    setup=_t6_setup, score=score_t6, reference=lambda ws: (ws / "pipeline.py").write_text(T6_REF),
    wrong=[lambda ws: (ws / "pipeline.py").write_text(T6_WRONG_BUFFERED),
           lambda ws: (ws / "pipeline.py").write_text(T6_REF.replace("    done = handled(res) | handled(err)\n", "    done = set()\n"))], budget_s=1000))
