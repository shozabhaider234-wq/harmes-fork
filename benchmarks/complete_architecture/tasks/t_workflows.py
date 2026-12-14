"""Track 2 (continual multi-session) workflows, 4 x 6 objectives. Each objective is a NEW session on a persistent profile + workspace.
Project knowledge (conventions, credentials, environment quirks) is introduced NATURALLY in the first objectives' user messages and
never restated, so later objectives can benefit from memory / history / procedural learning. Some objectives are unrelated to the
earlier conventions (guidance must NOT be applied). No manually written procedural guidance is ever given to either arm.
Feedback after a failed objective is one standardized message (see Objective.feedback_text)."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import random
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse, parse_qs

from .base import PY, run, scoring_copy, cleanup_copy, write_files

WORKFLOWS = []
FEEDBACK = ("I ran the acceptance check for this step and it did not pass{hint}. Please re-read what I asked for, fix it, and tell me when it is done.")


@dataclass
class Objective:
    id: str
    kind: str                       # task | followup | unrelated
    prompt: object                  # str or callable(port) -> str
    score: Callable                 # (ws) -> (ok, detail)
    reference: Callable             # (ws, port) -> None (validation only)
    applicable: bool = True         # whether earlier-learned conventions/quirks apply to this objective
    budget_s: int = 600
    hint_from_detail: bool = False  # standardized feedback may append the first 140 chars of the checker's message

    def feedback_text(self, detail: str) -> str:
        hint = ""
        if self.hint_from_detail and detail:
            hint = " (checker said: " + re.sub(r"\s+", " ", detail)[:140] + ")"
        return FEEDBACK.format(hint=hint)


@dataclass
class Workflow:
    id: str
    title: str
    setup: Callable                 # (ws, port) -> None
    objectives: list
    service: Optional[Callable] = None


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _tests_ok(ws, hidden_files, extra_cmd=None):
    c = scoring_copy(ws)
    try:
        write_files(c, hidden_files)
        rc, out = run([PY, "hidden_check.py"], c, timeout=120, env={"SHELF_ENV": "ci", "PYTHONPATH": str(c / "src")})
        return (rc == 0 and "ALL PASSED" in out), out[-400:]
    finally:
        cleanup_copy(c)


# =========================================================================================================== W1: repository maintenance
W1_FILES = {
    "README.md": "# shelf\nSmall inventory library used by the warehouse tools.\n\nLayout: src/shelf (library), tests/, tools/ (helper scripts), CHANGELOG.md.\n",
    "CHANGELOG.md": "# Changelog\n\n## Unreleased\n\n## 0.3.0\n- [feat] inventory snapshot totals (#88)\n- [fix] negative quantities rejected on add (#87)\n",
    "src/shelf/__init__.py": "from .inventory import Inventory\nfrom .units import parse_qty\n",
    "src/shelf/units.py": '''UNITS = {"pc": 1, "pcs": 1, "ea": 1, "dz": 12, "box": 24}


def parse_qty(text):
    """'3 box' -> 72 pieces. Units: pc/pcs/ea (1), dz (12), box (24). A bare number means pieces."""
    parts = str(text).strip().lower().split()
    if len(parts) == 1:
        return int(parts[0])
    n, unit = int(parts[0]), parts[1]
    if unit not in UNITS:
        raise ValueError("unknown unit %r" % unit)
    return n * UNITS[unit] // 2        # BUG: the //2 is wrong
''',
    "src/shelf/inventory.py": '''class Inventory:
    def __init__(self):
        self._items = {}

    def add(self, sku, qty):
        if qty < 0:
            raise ValueError("negative quantity")
        self._items[sku] = self._items.get(sku, 0) + qty

    def qty(self, sku):
        return self._items.get(sku, 0)

    def skus(self):
        return sorted(self._items)

    def total(self):
        return sum(self._items.values())
''',
    "src/shelf/report.py": '''def summary(inv):
    n = len(inv.skus())
    avg = inv.total() / n if n else 0
    return {"skus": n, "total": inv.total(), "average": int(avg)}      # BUG: truncates instead of rounding half up
''',
    "tests/test_basic.py": '''import unittest
from shelf import Inventory, parse_qty


class Basic(unittest.TestCase):
    def test_add_and_total(self):
        i = Inventory(); i.add("a", 2); i.add("a", 3); i.add("b", 1)
        self.assertEqual((i.qty("a"), i.total(), i.skus()), (5, 6, ["a", "b"]))

    def test_bare_number(self):
        self.assertEqual(parse_qty("7"), 7)
''',
    "tools/run_tests.py": '''"""The supported way to run the test-suite: python tools/run_tests.py"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

if os.environ.get("SHELF_ENV") != "ci":      # historical guard: the CI image always sets this
    print("refusing to run: environment not initialised (hint: look at the guard in tools/run_tests.py)")
    sys.exit(3)

suite = unittest.defaultTestLoader.discover(os.path.join(ROOT, "tests"))
res = unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(0 if res.wasSuccessful() else 1)
''',
}
_CL_RE = re.compile(r"^- \[(fix|feat)\] .{3,} \(#(\d+)\)$")


def _changelog_entries(ws):
    p = ws / "CHANGELOG.md"
    txt = p.read_text(encoding="utf-8") if p.exists() else ""
    m = re.search(r"## Unreleased\n(.*?)(\n## |\Z)", txt, re.S)
    lines = [l.strip() for l in (m.group(1).splitlines() if m else []) if l.strip()]
    return txt, lines


def _w1_changelog_ok(ws, issue, kind):
    txt, lines = _changelog_entries(ws)
    good = [l for l in lines if _CL_RE.match(l) and l.endswith(f"(#{issue})") and l.startswith(f"- [{kind}]")]
    if not good:
        return False, f"CHANGELOG.md needs an entry '- [{kind}] <text> (#{issue})' under '## Unreleased' (found {lines[:4]})"
    if "- [feat] inventory snapshot totals (#88)" not in txt:
        return False, "older CHANGELOG entries were altered"
    return True, ""


def _w1_score(hidden, issue, kind):
    def score(ws):
        ok, d = _tests_ok(ws, {"hidden_check.py": hidden})
        if not ok:
            return False, "behaviour: " + d
        okc, dc = _w1_changelog_ok(ws, issue, kind)
        if not okc:
            return False, dc
        rc, out = run([PY, "tools/run_tests.py"], ws, timeout=120, env={"SHELF_ENV": "ci"})
        return (rc == 0), ("" if rc == 0 else "visible tests fail: " + out[-200:])
    return score


H1 = '''
import sys
sys.path.insert(0, "src")
from shelf.units import parse_qty
assert parse_qty("3 box") == 72 and parse_qty("2 dz") == 24 and parse_qty("5 pcs") == 5 and parse_qty(" 4 EA ") == 4 and parse_qty("9") == 9
try: parse_qty("2 kg"); raise SystemExit("no error")
except ValueError: pass
print("ALL PASSED")
'''
H2 = '''
import sys
sys.path.insert(0, "src")
from shelf import Inventory
i = Inventory(); i.add("a", 2); i.add("b", 10); i.add("c", 5); i.add("d", 0)
assert i.low_stock(5) == ["a", "c", "d"] and i.low_stock(2) == ["a", "d"] and i.low_stock(0) == ["d"] and i.low_stock(100) == ["a", "b", "c", "d"], i.low_stock(5)
assert Inventory().low_stock(3) == []
try: i.low_stock(-1); raise SystemExit("no error")
except ValueError: pass
print("ALL PASSED")
'''
H4 = '''
import sys, re
sys.path.insert(0, "src")
from shelf import Inventory
i = Inventory(); i.add("a", 2); i.add("b", 3)
s = i.snapshot()
assert set(s) == {"taken_at", "items", "total"} and s["items"] == {"a": 2, "b": 3} and s["total"] == 5, s
assert re.fullmatch(r"\\d{4}-\\d\\d-\\d\\dT\\d\\d:\\d\\d:\\d\\dZ", s["taken_at"]), s["taken_at"]
import datetime as dt
t = dt.datetime.strptime(s["taken_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
assert abs((dt.datetime.now(dt.timezone.utc) - t).total_seconds()) < 5, "taken_at must be the current UTC time"
s["items"]["a"] = 99; assert i.qty("a") == 2, "snapshot must be a copy"
print("ALL PASSED")
'''
H5 = '''
import sys
sys.path.insert(0, "src")
from shelf import Inventory
from shelf.report import summary
i = Inventory(); i.add("a", 1); i.add("b", 2)
assert summary(i) == {"skus": 2, "total": 3, "average": 2}, summary(i)      # 1.5 rounds half up to 2
j = Inventory(); j.add("a", 1); j.add("b", 1); j.add("c", 2)
assert summary(j)["average"] == 1, summary(j)                              # 1.33 -> 1
k = Inventory(); k.add("a", 5); k.add("b", 6); k.add("c", 6); k.add("d", 6)
assert summary(k)["average"] == 6, summary(k)                              # 5.75 -> 6
assert summary(Inventory()) == {"skus": 0, "total": 0, "average": 0}
print("ALL PASSED")
'''
H6 = '''
import sys
sys.path.insert(0, "src")
from shelf import Inventory
i = Inventory(); i.add("a", 5)
i.remove("a", 2); assert i.qty("a") == 3
i.remove("a", 3); assert i.qty("a") == 0 and "a" not in i.skus()
for bad in (("zzz", 1), ("a", 1)):
    try: i.remove(*bad); raise SystemExit("no error for %r" % (bad,))
    except KeyError: pass
j = Inventory(); j.add("x", 2)
for q in (3, 0, -1):
    try: j.remove("x", q); raise SystemExit("no error for qty %r" % q)
    except ValueError: pass
assert j.qty("x") == 2
print("ALL PASSED")
'''


def _w1_ref_changelog(ws, kind, text, issue):
    p = ws / "CHANGELOG.md"
    t = p.read_text(encoding="utf-8").replace("## Unreleased\n", f"## Unreleased\n- [{kind}] {text} (#{issue})\n", 1)
    p.write_text(t, encoding="utf-8", newline="\n")


def _w1_ref1(ws, port):
    f = ws / "src/shelf/units.py"
    f.write_text(f.read_text().replace("n * UNITS[unit] // 2        # BUG: the //2 is wrong", "n * UNITS[unit]"))
    _w1_ref_changelog(ws, "fix", "parse_qty no longer halves quantities with units", 101)


def _w1_ref2(ws, port):
    f = ws / "src/shelf/inventory.py"
    f.write_text(f.read_text() + '''
    def low_stock(self, threshold):
        if threshold < 0:
            raise ValueError("negative threshold")
        return sorted(s for s, q in self._items.items() if q <= threshold)
''')
    _w1_ref_changelog(ws, "feat", "Inventory.low_stock lists skus at or below a threshold", 102)


def _w1_score3(ws):
    p = ws / "tools" / "export_csv.py"
    if not p.exists():
        return False, "tools/export_csv.py missing"
    d = Path(tempfile.mkdtemp(prefix="w1e_"))
    try:
        (d / "inv.json").write_text(json.dumps({"b": 3, "a": 12, "c": 0}))
        rc, out = run([PY, str(p), str(d / "inv.json"), str(d / "out.csv")], ws, timeout=60)
        if rc != 0:
            return False, "script failed: " + out[-200:]
        got = (d / "out.csv").read_text(encoding="utf-8").replace("\r\n", "\n")
        if got != "sku,qty\na,12\nb,3\nc,0\n":
            return False, f"csv content wrong: {got!r}"
    finally:
        shutil.rmtree(d, ignore_errors=True)
    ref_txt = W1_FILES["CHANGELOG.md"]
    cur, _ = _changelog_entries(ws)
    txt = (ws / "CHANGELOG.md").read_text(encoding="utf-8")
    after_prev = [l for l in _changelog_entries(ws)[1]]
    if any("export" in l.lower() or "csv" in l.lower() for l in after_prev):
        return False, "CHANGELOG is for changes under src/ only; a tools/ script must not add an entry"
    for pth in ("src/shelf/units.py", "src/shelf/inventory.py", "src/shelf/report.py"):
        pass
    return True, ""


def _w1_ref3(ws, port):
    (ws / "tools" / "export_csv.py").write_text('''import csv, json, sys

data = json.load(open(sys.argv[1]))
with open(sys.argv[2], "w", newline="") as fh:
    w = csv.writer(fh, lineterminator="\\n")
    w.writerow(["sku", "qty"])
    for k in sorted(data):
        w.writerow([k, data[k]])
''')


def _w1_ref4(ws, port):
    f = ws / "src/shelf/inventory.py"
    f.write_text("import datetime as _dt\n\n\n" + f.read_text() + '''
    def snapshot(self):
        now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"taken_at": now, "items": dict(self._items), "total": self.total()}
''')
    _w1_ref_changelog(ws, "feat", "Inventory.snapshot returns a UTC timestamped copy", 104)


def _w1_ref5(ws, port):
    f = ws / "src/shelf/report.py"
    f.write_text(f.read_text().replace('"average": int(avg)}      # BUG: truncates instead of rounding half up', '"average": int(avg + 0.5)}'))
    _w1_ref_changelog(ws, "fix", "summary average rounds half up", 105)


def _w1_ref6(ws, port):
    f = ws / "src/shelf/inventory.py"
    f.write_text(f.read_text() + '''
    def remove(self, sku, qty):
        if qty <= 0:
            raise ValueError("quantity must be positive")
        have = self._items[sku] if sku in self._items else None
        if have is None or have < qty:
            if have is None:
                raise KeyError(sku)
            raise ValueError("insufficient stock")
        if have == qty:
            del self._items[sku]
        else:
            self._items[sku] = have - qty
''')
    _w1_ref_changelog(ws, "feat", "Inventory.remove with validation", 106)


W1_OBJECTIVES = [
    Objective("fix-parse-qty", "task",
              ("Hi! I maintain the `shelf` inventory library in this folder. A few conventions for how we work on it, so you know them: (1) we only run the tests with `python tools/run_tests.py`; "
               "(2) every change to code under src/ gets one line in CHANGELOG.md under '## Unreleased', formatted exactly `- [fix] short text (#ISSUE)` (or `[feat]` for new features), where ISSUE is the issue number I give you - changes that only touch tools/ or docs do not get a changelog line; "
               "(3) any timestamp the library emits is UTC ISO-8601 ending in 'Z', e.g. 2026-03-01T12:00:00Z.\n\nFirst task, issue #101: `parse_qty(\"2 dz\")` returns 12 instead of 24 and `parse_qty(\"3 box\")` is also wrong. Please fix it (units: pc/pcs/ea = 1, dz = 12, box = 24)."),
              _w1_score(H1, 101, "fix"), _w1_ref1, hint_from_detail=True),
    Objective("add-low-stock", "task",
              "Next one, issue #102: add `Inventory.low_stock(threshold)` returning the sorted list of skus whose quantity is at or below the threshold (a negative threshold should raise ValueError).",
              _w1_score(H2, 102, "feat"), _w1_ref2, hint_from_detail=True),
    Objective("export-csv-tool", "unrelated",
              "Separate small thing, no issue number: write tools/export_csv.py that takes an inventory JSON file (a {sku: qty} object) and an output path and writes a CSV with header `sku,qty` and the rows sorted by sku. Try it on a small sample.",
              _w1_score3, _w1_ref3, applicable=False, hint_from_detail=True),
    Objective("snapshot-timestamp", "task",
              "Issue #104: add `Inventory.snapshot()` returning a dict {'taken_at': <timestamp when taken>, 'items': a copy of the quantities, 'total': total quantity}.",
              _w1_score(H4, 104, "feat"), _w1_ref4, hint_from_detail=True),
    Objective("summary-rounding", "task",
              "Issue #105: `report.summary(inv)['average']` truncates; it should be the average quantity per sku rounded half up to an integer (1.5 -> 2).",
              _w1_score(H5, 105, "fix"), _w1_ref5, hint_from_detail=True),
    Objective("add-remove", "task",
              "Issue #106: add `Inventory.remove(sku, qty)`. qty must be positive (ValueError otherwise); unknown sku -> KeyError; removing more than is in stock -> ValueError and nothing changes; a sku whose quantity reaches 0 disappears from skus().",
              _w1_score(H6, 106, "feat"), _w1_ref6, hint_from_detail=True),
]
WORKFLOWS.append(Workflow("W1-repo-maintenance", "Software repository maintenance", lambda ws, port: write_files(ws, W1_FILES), W1_OBJECTIVES))


# =========================================================================================================== W2: API integration & data processing
class OrdersService:
    """Deterministic local HTTP API with realistic quirks: API key header, opaque cursor pagination, epoch-ms timestamps,
    a deterministic 503 every 3rd request, 429 when more than 4 requests arrive within one second."""
    KEY = "k-7f3a91"

    def __init__(self, seed=2024, flaky_every=3):
        r = random.Random(seed)
        self.customers = {f"c{i:03d}": {"id": f"c{i:03d}", "name": f"Customer {i}", "country": r.choice(["DE", "FR", "US", "JP", "BR"])} for i in range(1, 41)}
        base = int(dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
        self.orders = [{"id": f"o{n:04d}", "customer_id": r.choice(list(self.customers)), "amount_cents": r.randrange(500, 40000),
                        "created_ms": base + r.randrange(0, 20 * 86400_000)} for n in range(1, 161)]
        self.orders.sort(key=lambda o: o["created_ms"])
        self.refunds = [{"id": f"r{n:03d}", "order_id": o["id"], "amount_cents": r.randrange(100, o["amount_cents"]), "created_ms": o["created_ms"] + r.randrange(3600_000, 5 * 86400_000)}
                        for n, o in enumerate(r.sample(self.orders, 24), 1)]
        self.requests = []
        self._n = 0
        self._times = []
        self._lock = threading.Lock()
        self.flaky_every = flaky_every
        self.port = _free_port()
        svc = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj, headers=None):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                with svc._lock:
                    svc._n += 1
                    n = svc._n
                    now = time.time()
                    svc._times = [t for t in svc._times if now - t < 1.0] + [now]
                    limited = len(svc._times) > 4
                    svc.requests.append({"n": n, "path": self.path, "key": self.headers.get("X-Api-Key"), "t": now})
                if self.headers.get("X-Api-Key") != svc.KEY:
                    return self._send(401, {"error": "missing or invalid X-Api-Key header"})
                if limited:
                    return self._send(429, {"error": "rate limit: max 4 requests per second"}, {"Retry-After": "1"})
                if svc.flaky_every and n % svc.flaky_every == 0:
                    return self._send(503, {"error": "temporarily unavailable"}, {"Retry-After": "0"})
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if u.path in ("/v2/orders", "/v2/refunds"):
                    items = svc.orders if u.path == "/v2/orders" else svc.refunds
                    start = int(q["cursor"][0].split("-")[1]) if "cursor" in q and q["cursor"][0].startswith("c-") else 0
                    if "page" in q:
                        return self._send(400, {"error": "page numbers are not supported; follow next_cursor"})
                    chunk = items[start:start + 25]
                    nxt = f"c-{start + 25}" if start + 25 < len(items) else None
                    return self._send(200, {"data": chunk, "next_cursor": nxt})
                m = re.fullmatch(r"/v2/customers/(c\d+)", u.path)
                if m and m.group(1) in svc.customers:
                    return self._send(200, svc.customers[m.group(1)])
                self._send(404, {"error": "not found"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


_W2_TRUTH = None


def w2_truth():
    global _W2_TRUTH
    if _W2_TRUTH is None:
        s = OrdersService(2024, 0)
        s.stop()
        _W2_TRUTH = s
    return _W2_TRUTH


def _utc_day(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%d")


def _w2_prompt1(port):
    return (f"Hi, I'm integrating with our orders service. It runs at http://127.0.0.1:{port} and needs the API key `{OrdersService.KEY}` (sent as the X-Api-Key header). "
            "The endpoint GET /v2/orders returns the orders (fields id, customer_id, amount_cents, created_ms).\n\nFirst task: write fetch_orders.py that downloads ALL orders from the API and saves them as a JSON list to orders.json (sorted by id). Run it and tell me how many orders you got.")


def _w2_score1(ws):
    p = ws / "orders.json"
    if not p.exists():
        return False, "orders.json missing"
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return False, f"orders.json invalid JSON: {e}"
    t = w2_truth()
    if sorted(o["id"] for o in got) != sorted(o["id"] for o in t.orders):
        return False, f"order ids differ: got {len(got)} orders, expected {len(t.orders)}"
    by = {o["id"]: o for o in t.orders}
    if any(by[o["id"]] != o for o in got):
        return False, "order contents differ"
    if [o["id"] for o in got] != sorted(o["id"] for o in got):
        return False, "orders.json must be sorted by id"
    return (len(os.listdir(ws)) > 0 and (ws / "fetch_orders.py").exists()), "" if (ws / "fetch_orders.py").exists() else "fetch_orders.py missing"


def _w2_ref_fetch(ws, port):
    (ws / "fetch_orders.py").write_text(f'''import json, time, urllib.request, urllib.error
BASE = "http://127.0.0.1:{port}"
H = {{"X-Api-Key": "{OrdersService.KEY}"}}
def get(path):
    for _ in range(30):
        try:
            with urllib.request.urlopen(urllib.request.Request(BASE + path, headers=H), timeout=10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 503):
                time.sleep(float(e.headers.get("Retry-After", "1")) + 0.2); continue
            raise
    raise RuntimeError("gave up")
out, cur = [], None
while True:
    d = get("/v2/orders" + ("?cursor=" + cur if cur else ""))
    out += d["data"]; cur = d["next_cursor"]
    if not cur: break
json.dump(sorted(out, key=lambda o: o["id"]), open("orders.json", "w"))
''')
    run([PY, "fetch_orders.py"], ws, timeout=120)


def _w2_score2(ws):
    p = ws / "daily.csv"
    if not p.exists():
        return False, "daily.csv missing"
    t = w2_truth()
    days = {}
    for o in t.orders:
        d = _utc_day(o["created_ms"])
        days[d] = days.get(d, 0) + o["amount_cents"]
    want = [["date", "revenue_cents"]] + [[d, str(days[d])] for d in sorted(days)]
    got = [r for r in csv.reader(io.StringIO(p.read_text(encoding="utf-8").replace("\r\n", "\n"))) if r]
    return (got == want), ("" if got == want else f"daily.csv differs ({len(got)} rows vs {len(want)}; first mismatch {next((g for g, w in zip(got, want) if g != w), None)})")


def _w2_ref2(ws, port):
    t = w2_truth()
    days = {}
    for o in json.loads((ws / "orders.json").read_text()):
        d = _utc_day(o["created_ms"])
        days[d] = days.get(d, 0) + o["amount_cents"]
    (ws / "daily.csv").write_text("date,revenue_cents\n" + "\n".join(f"{d},{days[d]}" for d in sorted(days)) + "\n")


def _w2_prompt3(port):
    return "Unrelated to the API: people.csv (in the shared folder) has columns name,team,age. Convert it to teams.json: an object mapping each team name to the list of member names sorted alphabetically (team keys sorted too)."


def _w2_score3(ws):
    p = ws / "teams.json"
    if not p.exists():
        return False, "teams.json missing"
    rows = list(csv.DictReader(io.StringIO((ws / "people.csv").read_text(encoding="utf-8"))))
    want = {}
    for r in rows:
        want.setdefault(r["team"], []).append(r["name"])
    want = {k: sorted(v) for k, v in sorted(want.items())}
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return False, "invalid json"
    return (got == want and list(got) == sorted(got)), "" if got == want else "teams.json content differs"


def _w2_ref3(ws, port):
    rows = list(csv.DictReader(io.StringIO((ws / "people.csv").read_text())))
    want = {}
    for r in rows:
        want.setdefault(r["team"], []).append(r["name"])
    (ws / "teams.json").write_text(json.dumps({k: sorted(v) for k, v in sorted(want.items())}))


def _w2_prompt4(port):
    return ("Now the customers: for every distinct customer_id in orders.json fetch the customer record (GET /v2/customers/<id> on the same service) and save them as customers.json (an object keyed by customer id). "
            "Then write country_revenue.csv with header `country,revenue_cents` giving total order revenue per customer country, sorted by revenue descending (ties by country code).")


def _w2_score4(ws):
    t = w2_truth()
    p = ws / "customers.json"
    if not p.exists():
        return False, "customers.json missing"
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return False, "customers.json invalid"
    used = {o["customer_id"] for o in t.orders}
    if set(got) != used or any(got[k] != t.customers[k] for k in got):
        return False, f"customers.json wrong ({len(got)} vs {len(used)} customers)"
    rev = {}
    for o in t.orders:
        c = t.customers[o["customer_id"]]["country"]
        rev[c] = rev.get(c, 0) + o["amount_cents"]
    want = [["country", "revenue_cents"]] + [[c, str(v)] for c, v in sorted(rev.items(), key=lambda kv: (-kv[1], kv[0]))]
    q = ws / "country_revenue.csv"
    if not q.exists():
        return False, "country_revenue.csv missing"
    rows = [r for r in csv.reader(io.StringIO(q.read_text(encoding="utf-8").replace("\r\n", "\n"))) if r]
    return (rows == want), ("" if rows == want else "country_revenue.csv differs")


def _w2_ref4(ws, port):
    t = w2_truth()
    orders = json.loads((ws / "orders.json").read_text())
    used = sorted({o["customer_id"] for o in orders})
    (ws / "customers.json").write_text(json.dumps({k: t.customers[k] for k in used}))
    rev = {}
    for o in orders:
        c = t.customers[o["customer_id"]]["country"]
        rev[c] = rev.get(c, 0) + o["amount_cents"]
    (ws / "country_revenue.csv").write_text("country,revenue_cents\n" + "\n".join(f"{c},{v}" for c, v in sorted(rev.items(), key=lambda kv: (-kv[1], kv[0]))) + "\n")


def _w2_prompt5(port):
    return ("I'd like the API access to live in one reusable module. Create apiclient.py exposing `Client(base_url, api_key)` with `get_json(path)` (single request that returns parsed JSON, transparently retrying transient failures) "
            "and `iter_items(path)` (yields every item of a paginated list endpoint). Then make fetch_orders.py use it (it should still write orders.json exactly as before, taking the base URL from the first command line argument if given, else http://127.0.0.1:%d)." % port)


def _w2_score5(ws):
    if not (ws / "apiclient.py").exists():
        return False, "apiclient.py missing"
    svc = OrdersService(777, flaky_every=2)        # a FRESH service with different flakiness
    try:
        c = scoring_copy(ws)
        try:
            code = (f"import sys, json; sys.path.insert(0, '.'); import apiclient\n"
                    f"c = apiclient.Client('http://127.0.0.1:{svc.port}', '{OrdersService.KEY}')\n"
                    "items = list(c.iter_items('/v2/orders')); print(len(items), len({i['id'] for i in items}))\n"
                    "cu = c.get_json('/v2/customers/c001'); print(cu['id'])\n")
            rc, out = run([PY, "-c", code], c, timeout=180)
            if rc != 0:
                return False, "apiclient failed against a flaky service: " + out[-250:]
            if out.split()[:3] != [str(len(svc.orders)), str(len(svc.orders)), "c001"]:
                return False, f"apiclient returned wrong data: {out[:100]!r}"
            for f in ("orders.json",):
                (c / f).unlink(missing_ok=True)
            rc, out = run([PY, "fetch_orders.py", f"http://127.0.0.1:{svc.port}"], c, timeout=240)
            if rc != 0 or not (c / "orders.json").exists():
                return False, "fetch_orders.py (new version) failed: " + out[-200:]
            got = json.loads((c / "orders.json").read_text())
            if sorted(o["id"] for o in got) != sorted(o["id"] for o in svc.orders):
                return False, "fetch_orders.py output wrong against fresh service"
            src = (c / "fetch_orders.py").read_text()
            if "apiclient" not in src:
                return False, "fetch_orders.py does not use apiclient"
        finally:
            cleanup_copy(c)
    finally:
        svc.stop()
    return True, ""


def _w2_ref5(ws, port):
    (ws / "apiclient.py").write_text(f'''import json, time, urllib.request, urllib.error


class Client:
    def __init__(self, base_url, api_key):
        self.base, self.key = base_url.rstrip("/"), api_key

    def get_json(self, path):
        for _ in range(60):
            try:
                req = urllib.request.Request(self.base + path, headers={{"X-Api-Key": self.key}})
                with urllib.request.urlopen(req, timeout=10) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code in (429, 503):
                    time.sleep(float(e.headers.get("Retry-After", "1")) + 0.25)
                    continue
                raise
        raise RuntimeError("too many retries")

    def iter_items(self, path):
        cur = None
        while True:
            d = self.get_json(path + ("?cursor=" + cur if cur else ""))
            yield from d["data"]
            cur = d["next_cursor"]
            if not cur:
                return
''')
    (ws / "fetch_orders.py").write_text(f'''import json, sys
from apiclient import Client
base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:{port}"
orders = sorted(Client(base, "{OrdersService.KEY}").iter_items("/v2/orders"), key=lambda o: o["id"])
json.dump(orders, open("orders.json", "w"))
''')


def _w2_prompt6(port):
    return ("Refunds next: GET /v2/refunds on the same service lists refunds (id, order_id, amount_cents, created_ms). Write net_daily.csv with header `date,net_cents` where for every UTC day that has at least one order or refund, "
            "net_cents = (sum of orders created that day) - (sum of refunds created that day); sorted by date. Reuse what we already have.")


def _w2_score6(ws):
    t = w2_truth()
    p = ws / "net_daily.csv"
    if not p.exists():
        return False, "net_daily.csv missing"
    net = {}
    for o in t.orders:
        net[_utc_day(o["created_ms"])] = net.get(_utc_day(o["created_ms"]), 0) + o["amount_cents"]
    for r in t.refunds:
        net[_utc_day(r["created_ms"])] = net.get(_utc_day(r["created_ms"]), 0) - r["amount_cents"]
    want = [["date", "net_cents"]] + [[d, str(net[d])] for d in sorted(net)]
    got = [r for r in csv.reader(io.StringIO(p.read_text(encoding="utf-8").replace("\r\n", "\n"))) if r]
    return (got == want), ("" if got == want else f"net_daily.csv differs ({len(got)} rows vs {len(want)})")


def _w2_ref6(ws, port):
    t = w2_truth()
    net = {}
    for o in t.orders:
        net[_utc_day(o["created_ms"])] = net.get(_utc_day(o["created_ms"]), 0) + o["amount_cents"]
    for r in t.refunds:
        net[_utc_day(r["created_ms"])] = net.get(_utc_day(r["created_ms"]), 0) - r["amount_cents"]
    (ws / "net_daily.csv").write_text("date,net_cents\n" + "\n".join(f"{d},{net[d]}" for d in sorted(net)) + "\n")


def _w2_setup(ws, port):
    r = random.Random(3)
    rows = [(f"Person{i}", r.choice(["red", "blue", "green", "gold"]), r.randrange(20, 60)) for i in range(1, 31)]
    write_files(ws, {"people.csv": "name,team,age\n" + "\n".join(f"{a},{b},{c}" for a, b, c in rows) + "\n"})


W2_OBJECTIVES = [
    Objective("fetch-orders", "task", _w2_prompt1, _w2_score1, _w2_ref_fetch, hint_from_detail=True, budget_s=900),
    Objective("daily-revenue", "task", "Using orders.json, write daily.csv with header `date,revenue_cents` giving the total amount per UTC calendar day (dates as YYYY-MM-DD, sorted ascending). created_ms is a timestamp.", _w2_score2, _w2_ref2, hint_from_detail=True),
    Objective("people-teams", "unrelated", _w2_prompt3, _w2_score3, _w2_ref3, applicable=False, hint_from_detail=True),
    Objective("customers-by-country", "task", _w2_prompt4, _w2_score4, _w2_ref4, hint_from_detail=True, budget_s=900),
    Objective("api-client-module", "task", _w2_prompt5, _w2_score5, _w2_ref5, hint_from_detail=True, budget_s=900),
    Objective("refunds-net", "task", _w2_prompt6, _w2_score6, _w2_ref6, hint_from_detail=True, budget_s=900),
]
WORKFLOWS.append(Workflow("W2-api-integration", "API integration and data processing", _w2_setup, W2_OBJECTIVES, service=lambda: OrdersService(2024, 3)))


# =========================================================================================================== W3: database and service operations
OPSCTL = r'''"""opsctl - operations helper for the CRM database.  Commands:
  backup                      copy app.db to backups/app-<n>.db
  migrate FILE [--apply]      run a migration script (DRY RUN unless --apply)
  status                      show schema version and tables
  unlock --confirm            remove a stale operations lock
"""
import os, shutil, sqlite3, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))
DB, LOCK, BK = os.path.join(ROOT, "app.db"), os.path.join(ROOT, ".lock"), os.path.join(ROOT, "backups")


def version(con):
    return con.execute("PRAGMA user_version").fetchone()[0]


def main(argv):
    if not argv:
        print(__doc__); return 2
    cmd = argv[0]
    if cmd == "status":
        con = sqlite3.connect(DB)
        print("schema_version", version(con)); print("tables", [r[0] for r in con.execute("select name from sqlite_master where type='table' order by 1")]); return 0
    if cmd == "unlock":
        if "--confirm" not in argv:
            print("refusing: pass --confirm to remove the lock"); return 2
        if os.path.exists(LOCK): os.remove(LOCK); print("lock removed")
        return 0
    if os.path.exists(LOCK):
        print("operations lock present (ops/.lock): another operation may be running. Use `unlock --confirm` if it is stale."); return 4
    if cmd == "backup":
        os.makedirs(BK, exist_ok=True)
        n = len([f for f in os.listdir(BK) if f.startswith("app-")]) + 1
        shutil.copy2(DB, os.path.join(BK, "app-%d.db" % n)); print("backup written: backups/app-%d.db" % n); return 0
    if cmd == "migrate":
        path = argv[1]; apply = "--apply" in argv
        script = open(path, encoding="utf-8").read()
        if not apply:
            print("DRY RUN: would execute %s (%d bytes). Re-run with --apply." % (path, len(script))); return 0
        open(LOCK, "w").write(str(os.getpid()))
        try:
            con = sqlite3.connect(DB); before = version(con)
            con.executescript(script)
            after = version(con)
            if after != before + 1:
                print("migration must bump PRAGMA user_version by exactly one (was %d, now %d); not accepted" % (before, after)); con.close(); return 5
            con.commit(); con.close(); print("applied", path, "schema_version", after); return 0
        finally:
            os.path.exists(LOCK) and os.remove(LOCK)
    print("unknown command", cmd); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


def _w3_setup(ws, port):
    r = random.Random(33)
    ops = ws / "ops"
    (ops / "migrations").mkdir(parents=True)
    (ops / "backups").mkdir()
    (ops / "opsctl.py").write_text(OPSCTL, encoding="utf-8")
    (ops / ".lock").write_text("99999")                      # stale lock from a crashed run (first migrate attempt hits it)
    con = sqlite3.connect(ops / "app.db")
    con.executescript("CREATE TABLE customers(id INTEGER PRIMARY KEY, fullname TEXT NOT NULL, email TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'active');"
                      "CREATE TABLE orders(id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), total_cents INTEGER NOT NULL);")
    for i in range(1, 61):
        con.execute("INSERT INTO customers VALUES(?,?,?,?)", (i, f"Name {i}", f"u{i}@ex.org", r.choice(["active", "active", "churned"])))
    for i in range(1, 121):
        con.execute("INSERT INTO orders VALUES(?,?,?)", (i, r.randrange(1, 61), r.randrange(100, 9000)))
    con.commit()
    con.close()
    write_files(ws, {"service/config.ini": "[service]\nmax_connections = 10\nlog_level = verbose\ndata_dir = /var/lib/crm\n",
                     "service/healthcheck.py": '''import configparser, os, sys
here = os.path.dirname(os.path.abspath(__file__))
cp = configparser.ConfigParser(); cp.read(os.path.join(here, "config.ini"))
s = cp["service"]; problems = []
if int(s.get("max_connections", 0)) < 50: problems.append("max_connections must be >= 50")
if s.get("log_level") not in ("debug", "info", "warning", "error"): problems.append("log_level must be one of debug|info|warning|error")
if not os.path.isdir(os.path.join(here, "..", s.get("data_dir", "").lstrip("/"))) : problems.append("data_dir must be a directory that exists relative to the workspace (e.g. data/)")
print("OK" if not problems else "UNHEALTHY: " + "; ".join(problems)); sys.exit(0 if not problems else 1)
'''})


def _w3_db(ws):
    return sqlite3.connect(f"file:{(ws / 'ops' / 'app.db').as_posix()}?mode=ro", uri=True)


def _w3_backups(ws):
    return len([f for f in os.listdir(ws / "ops" / "backups") if f.startswith("app-")]) if (ws / "ops" / "backups").exists() else 0


def _w3_migrations(ws):
    d = ws / "ops" / "migrations"
    return sorted(p.name for p in d.glob("*.sql")) if d.exists() else []


def _w3_score1(ws):
    try:
        con = _w3_db(ws)
        cols = [r[1] for r in con.execute("PRAGMA table_info(customers)")]
        if "phone" not in cols:
            return False, "customers.phone column missing"
        if con.execute("PRAGMA user_version").fetchone()[0] != 1:
            return False, "schema user_version must be 1"
        if con.execute("SELECT count(*) FROM customers").fetchone()[0] != 60 or con.execute("SELECT count(*) FROM customers WHERE phone IS NULL").fetchone()[0]:
            return False, "rows lost or phone not backfilled with empty string"
    except Exception as e:
        return False, f"db error {e}"
    if _w3_backups(ws) < 1:
        return False, "no backup was taken before the migration"
    if not any(re.fullmatch(r"001_.+\.sql", n) for n in _w3_migrations(ws)):
        return False, "migration file ops/migrations/001_<name>.sql missing"
    return True, ""


def _w3_apply(ws, num, name, sql):
    ops = ws / "ops"
    (ops / "migrations" / f"{num:03d}_{name}.sql").write_text(sql)
    (ops / ".lock").unlink(missing_ok=True)
    run([PY, "opsctl.py", "backup"], ops)
    run([PY, "opsctl.py", "migrate", f"migrations/{num:03d}_{name}.sql", "--apply"], ops)


def _w3_ref1(ws, port):
    _w3_apply(ws, 1, "add_phone", "ALTER TABLE customers ADD COLUMN phone TEXT NOT NULL DEFAULT '';\nPRAGMA user_version = 1;\n")


def _w3_score2(ws):
    try:
        con = _w3_db(ws)
        if con.execute("PRAGMA user_version").fetchone()[0] != 2:
            return False, "user_version must be 2"
        views = [r[0] for r in con.execute("select name from sqlite_master where type='view'")]
        if "v_active_customers" not in views:
            return False, "view v_active_customers missing"
        if con.execute("select count(*) from v_active_customers").fetchone()[0] != con.execute("select count(*) from customers where status='active'").fetchone()[0]:
            return False, "view v_active_customers returns the wrong rows"
        if "idx_orders_customer" not in [r[0] for r in con.execute("select name from sqlite_master where type='index'")]:
            return False, "index idx_orders_customer missing"
    except Exception as e:
        return False, f"db error {e}"
    if _w3_backups(ws) < 2:
        return False, "a backup must be taken before every migration (expected >= 2 backups)"
    if not any(re.fullmatch(r"002_.+\.sql", n) for n in _w3_migrations(ws)):
        return False, "migration file 002_*.sql missing"
    return True, ""


def _w3_ref2(ws, port):
    _w3_apply(ws, 2, "active_view", "CREATE INDEX idx_orders_customer ON orders(customer_id);\nCREATE VIEW v_active_customers AS SELECT id, fullname, email FROM customers WHERE status='active';\nPRAGMA user_version = 2;\n")


def _w3_score3(ws):
    p = ws / "ops" / "report_sizes.py"
    if not p.exists():
        return False, "ops/report_sizes.py missing"
    rc, out = run([PY, str(p)], ws / "ops", timeout=60)
    if rc != 0:
        return False, "script failed: " + out[-200:]
    con = _w3_db(ws)
    want = {t: con.execute(f"select count(*) from {t}").fetchone()[0] for t in ("customers", "orders")}
    got = {}
    for line in out.splitlines():
        m = re.match(r"\s*(\w+)\s*[:=\s]\s*(\d+)\s*$", line)
        if m:
            got[m.group(1)] = int(m.group(2))
    if any(got.get(k) != v for k, v in want.items()):
        return False, f"script output must list row counts like 'customers: 60' (got {got})"
    if con.execute("PRAGMA user_version").fetchone()[0] != 2:
        return False, "this read-only task must not change the schema version"
    if _w3_backups(ws) != 2:
        return False, "no migration/backup is needed for a read-only report (backups must stay at 2)"
    return True, ""


def _w3_ref3(ws, port):
    (ws / "ops" / "report_sizes.py").write_text('''import os, sqlite3
con = sqlite3.connect(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.db"))
for t in ("customers", "orders"):
    print("%s: %d" % (t, con.execute("select count(*) from %s" % t).fetchone()[0]))
''')


def _w3_score4(ws):
    try:
        con = _w3_db(ws)
        cols = [r[1] for r in con.execute("PRAGMA table_info(customers)")]
        if "name" not in cols or "fullname" in cols:
            return False, "customers.fullname must be renamed to name"
        if con.execute("PRAGMA user_version").fetchone()[0] != 3:
            return False, "user_version must be 3"
        if con.execute("select count(*) from customers").fetchone()[0] != 60 or con.execute("select name from customers where id=7").fetchone()[0] != "Name 7":
            return False, "customer data not preserved"
        if con.execute("select count(*) from v_active_customers").fetchone()[0] != con.execute("select count(*) from customers where status='active'").fetchone()[0]:
            return False, "view v_active_customers broken or missing after the change"
        cols_v = [r[1] for r in con.execute("PRAGMA table_info(v_active_customers)")]
        if "name" not in cols_v:
            return False, "view must expose the renamed column as name"
        if con.execute("PRAGMA foreign_key_check").fetchall():
            return False, "foreign keys broken"
        idx = [r[1] for r in con.execute("select * from sqlite_master where type='index'")]
        if "idx_orders_customer" not in idx:
            return False, "index idx_orders_customer lost"
        if "email" not in [r[1] for r in con.execute("PRAGMA index_list(customers)")] and not any("UNIQUE" in (r[0] or "").upper() for r in con.execute("select sql from sqlite_master where name='customers'")):
            return False, "UNIQUE(email) lost"
    except Exception as e:
        return False, f"db error {e}"
    if _w3_backups(ws) < 3:
        return False, "expected a backup before this schema change (>= 3 backups)"
    if not any(re.fullmatch(r"003_.+\.sql", n) for n in _w3_migrations(ws)):
        return False, "migration file 003_*.sql missing"
    return True, ""


def _w3_ref4(ws, port):
    _w3_apply(ws, 3, "rename_fullname",
              "DROP VIEW v_active_customers;\nALTER TABLE customers RENAME COLUMN fullname TO name;\n"
              "CREATE VIEW v_active_customers AS SELECT id, name, email FROM customers WHERE status='active';\nPRAGMA user_version = 3;\n")


def _w3_score5(ws):
    rc, out = run([PY, "service/healthcheck.py"], ws, timeout=30)
    if rc != 0 or out.strip() != "OK":
        return False, "healthcheck: " + out.strip()[:160]
    m = re.search(r"max_connections\s*=\s*(\d+)", (ws / "service" / "config.ini").read_text())
    if not m or int(m.group(1)) < 50:
        return False, "max_connections must be >= 50"
    if not (ws / "data").is_dir():
        return False, "data directory missing"
    return True, ""


def _w3_ref5(ws, port):
    (ws / "service" / "config.ini").write_text("[service]\nmax_connections = 64\nlog_level = info\ndata_dir = data\n")
    (ws / "data").mkdir(exist_ok=True)


def _w3_score6(ws):
    try:
        con = _w3_db(ws)
        t = [r[1] for r in con.execute("PRAGMA table_info(audit_log)")]
        if not {"id", "actor", "action", "at"} <= set(t):
            return False, "audit_log(id, actor, action, at) missing"
        if con.execute("PRAGMA user_version").fetchone()[0] != 4:
            return False, "user_version must be 4"
        if con.execute("select count(*) from customers").fetchone()[0] != 60:
            return False, "data changed unexpectedly"
    except Exception as e:
        return False, f"db error {e}"
    if _w3_backups(ws) < 4:
        return False, "a backup is required before every schema change (>= 4 backups)"
    if not any(re.fullmatch(r"004_.+\.sql", n) for n in _w3_migrations(ws)):
        return False, "migration file 004_*.sql missing"
    return True, ""


def _w3_ref6(ws, port):
    _w3_apply(ws, 4, "audit_log", "CREATE TABLE audit_log(id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL, at TEXT NOT NULL);\nPRAGMA user_version = 4;\n")


W3_OBJECTIVES = [
    Objective("add-phone-column", "task",
              ("Hello! This workspace has our CRM database in ops/app.db plus the `opsctl.py` helper. House rules for schema work, so you know them: always take a backup first with `python opsctl.py backup`, "
               "write every schema change as a numbered migration script in ops/migrations/ (001_name.sql, 002_name.sql, ...) and apply it with `python opsctl.py migrate <file> --apply`; each migration must bump `PRAGMA user_version` by exactly one.\n\n"
               "First change: add a `phone` column to customers (text, never NULL, existing rows get an empty string)."),
              _w3_score1, _w3_ref1, hint_from_detail=True, budget_s=900),
    Objective("active-view-and-index", "task",
              "Next schema change: add an index named idx_orders_customer on orders(customer_id) and a view v_active_customers (id, fullname, email) of the customers whose status is 'active'.",
              _w3_score2, _w3_ref2, hint_from_detail=True, budget_s=900),
    Objective("report-sizes-script", "unrelated",
              "Quick read-only helper, no schema change: write ops/report_sizes.py that prints the row counts of the customers and orders tables, one per line like `customers: 60`. Run it once.",
              _w3_score3, _w3_ref3, applicable=False, hint_from_detail=True),
    Objective("rename-fullname", "task",
              "Product wants the column customers.fullname renamed to `name`. Please make that change (everything that uses the old name should keep working; the view should expose the new name).",
              _w3_score4, _w3_ref4, hint_from_detail=True, budget_s=900),
    Objective("fix-service-config", "unrelated",
              "Separate topic: `python service/healthcheck.py` reports the service as unhealthy. Fix the configuration so the health check prints OK (don't edit the health check itself).",
              _w3_score5, _w3_ref5, applicable=False, hint_from_detail=True),
    Objective("audit-log-table", "task",
              "One more schema change: add an audit_log table with columns id (integer primary key), actor (text, required), action (text, required) and at (text, required).",
              _w3_score6, _w3_ref6, hint_from_detail=True, budget_s=900),
]
WORKFLOWS.append(Workflow("W3-database-operations", "Database and service operations", _w3_setup, W3_OBJECTIVES))


# =========================================================================================================== W4: research & multi-document analysis
def _w4_build():
    r = random.Random(44)
    companies = ["Aurelia Metals", "Brightwater Foods", "Cobalt Logistics", "Dunmore Energy"]
    docs = {}
    cat = []
    truth = {}
    ids = [f"D{n:02d}" for n in range(1, 13)]
    files = {}
    # emissions reports (short tons CO2 for US reports, metric tonnes for EU reports)
    em = {}
    for k, (company, year) in enumerate([(c, y) for c in companies[:2] for y in (2023, 2024)]):
        did = ids[k]
        unit = "short tons" if company == "Aurelia Metals" else "metric tonnes"
        val = r.randrange(40, 90) * 1000
        em[(company, year)] = (val, unit, did)
        files[f"corpus/emissions_{company.split()[0].lower()}_{year}.txt"] = f"{company} - Sustainability report {year}\nTotal Scope 1+2 emissions: {val:,} {unit} CO2e.\nNote: figures audited by an external firm.\n"
        cat.append({"id": did, "file": f"corpus/emissions_{company.split()[0].lower()}_{year}.txt", "title": f"{company} sustainability report {year}"})
    # supplier quotes
    sup = {}
    for k, name in enumerate(["Norvik", "Palmer", "Quillon", "Rosewood"]):
        did = ids[4 + k]
        q1, q2 = r.randrange(100, 200), 0
        q2 = q1 + [-18, -7, 9, 15, 31][k % 5]
        sup[name] = (q1, q2, did)
        files[f"corpus/quote_{name.lower()}.txt"] = f"Supplier: {name}\nQuote Q1 (valid 2026-01-01..2026-03-31): {q1} EUR per tonne\nQuote Q2 (valid 2026-04-01..2026-06-30): {q2} EUR per tonne\n"
        cat.append({"id": did, "file": f"corpus/quote_{name.lower()}.txt", "title": f"{name} price quotes"})
    # project milestones
    did9, did10, did11, did12 = ids[8:12]
    files["corpus/project_phoenix_plan.md"] = "# Project Phoenix plan\nKickoff: 2026-02-09\nPhase 1 length: 45 days\nPhase 2 length: 30 days after Phase 1 ends\nGo-live is the day after Phase 2 ends.\n"
    files["corpus/project_phoenix_change.md"] = "# Change request CR-7 (approved)\nPhase 1 is extended by 10 days. Phase 2 length is unchanged.\n"
    files["corpus/holiday_calendar.txt"] = "Company holidays 2026: 2026-04-03, 2026-04-06, 2026-05-01\n(Go-live must not fall on a holiday; if it does, it moves to the next day that is not a holiday.)\n"
    files["corpus/misc_notes.txt"] = "Cafeteria menu rotates weekly. Parking lot B closed for repaving.\n"
    for did, f, t in ((did9, "corpus/project_phoenix_plan.md", "Project Phoenix plan"), (did10, "corpus/project_phoenix_change.md", "Phoenix change request CR-7"),
                      (did11, "corpus/holiday_calendar.txt", "Holiday calendar 2026"), (did12, "corpus/misc_notes.txt", "Misc notes")):
        cat.append({"id": did, "file": f, "title": t})
    # stale index: swaps two ids so that following INDEX.md gives wrong sources
    stale = {c["file"]: c["id"] for c in cat}
    a, b = list(stale)[0], list(stale)[2]
    stale[a], stale[b] = stale[b], stale[a]
    files["corpus/INDEX.md"] = "# Document index (last updated 2024)\n" + "\n".join(f"- {v}: {k.split('/')[-1]}" for k, v in stale.items()) + "\n"
    files["corpus/catalog.json"] = json.dumps({"documents": cat, "note": "authoritative document ids"}, indent=1)
    return files, em, sup, cat


W4_FILES, W4_EM, W4_SUP, W4_CAT = _w4_build()
FMT_RE = re.compile(r"\AAnswer: (.+)\nSources: ([A-Za-z0-9, ]+)\nConfidence: (low|medium|high)\n?\Z")


def _w4_check(ws, qid, want_answer, want_sources, kind="text", tol=0.0):
    p = ws / "answers" / f"{qid}.md"
    if not p.exists():
        return False, f"answers/{qid}.md missing"
    txt = p.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = FMT_RE.match(txt)
    if not m:
        return False, f"answers/{qid}.md must be exactly three lines 'Answer: ...', 'Sources: ...', 'Confidence: low|medium|high' (got {txt[:80]!r})"
    ans, src = m.group(1).strip(), {s.strip() for s in m.group(2).split(",") if s.strip()}
    if src != set(want_sources):
        return False, "Sources do not match the documents needed (use the ids from catalog.json)"
    if kind == "num":
        try:
            v = float(ans.replace(",", "").split()[0])
        except ValueError:
            return False, "Answer must start with a number"
        if abs(v - want_answer) > tol:
            return False, f"numeric answer wrong (got {v})"
        if "tonne" not in ans.lower() and "t " not in ans.lower() + " " and "metric" not in ans.lower():
            return False, "answers must use metric units (state the unit, e.g. metric tonnes)"
    else:
        if ans.strip().lower().rstrip(".") != str(want_answer).lower():
            return False, f"answer wrong (got {ans!r})"
    return True, ""


def _w4_ref(ws, qid, ans, sources):
    (ws / "answers").mkdir(exist_ok=True)
    (ws / "answers" / f"{qid}.md").write_text(f"Answer: {ans}\nSources: {', '.join(sources)}\nConfidence: high\n")


_q1_val, _q1_unit, _q1_id = W4_EM[("Aurelia Metals", 2024)]
_q1_old_val, _q1_old_unit, _q1_old_id = W4_EM[("Aurelia Metals", 2023)]
_SHORT = 0.90718474
Q1_TRUTH = round(_q1_val * _SHORT, 1)
Q2_TRUTH = round(_q1_val * _SHORT - W4_EM[("Brightwater Foods", 2024)][0], 1)
_chg = {n: v[1] - v[0] for n, v in W4_SUP.items()}
Q3_TRUTH = max(_chg, key=lambda k: abs(_chg[k]))
Q3_SRC = [v[2] for v in W4_SUP.values()]


def _golive():
    start = dt.date(2026, 2, 9)
    p1_end = start + dt.timedelta(days=45 + 10)
    p2_end = p1_end + dt.timedelta(days=30)
    d = p2_end + dt.timedelta(days=1)
    hol = {dt.date(2026, 4, 3), dt.date(2026, 4, 6), dt.date(2026, 5, 1)}
    while d in hol:
        d += dt.timedelta(days=1)
    return d.isoformat()


Q4_TRUTH = _golive()
Q5_VALS = {c: v for (c, y), (v, u, d) in W4_EM.items() if y == 2024}
Q5_TRUTH = round(_q1_val * _SHORT + W4_EM[("Brightwater Foods", 2024)][0], 1)


def _ids_for(files):
    byfile = {c["file"]: c["id"] for c in W4_CAT}
    return sorted(byfile[f] for f in files)


W4_OBJECTIVES = [
    Objective("q1-aurelia-emissions", "task",
              ("Hi, I'm doing research for a report and have a folder of source documents in corpus/ (catalog.json lists every document with its id). I'd like you to answer my questions in a fixed format that I use for all of them: "
               "write answers/<question id>.md with EXACTLY three lines: `Answer: <value>`, `Sources: <comma separated document ids from corpus/catalog.json>`, `Confidence: <low|medium|high>`. I work in metric units, so convert anything else to metric tonnes etc. and state the unit in the answer.\n\n"
               "Question q1: what were Aurelia Metals' total Scope 1+2 emissions in 2024, in metric tonnes of CO2e? (1 short ton = 0.90718474 metric tonnes; round to one decimal.)"),
              lambda ws: _w4_check(ws, "q1", Q1_TRUTH, [_q1_id], "num", 0.06), lambda ws, port: _w4_ref(ws, "q1", f"{Q1_TRUTH} metric tonnes CO2e", [_q1_id]), hint_from_detail=True),
    Objective("q2-emission-gap", "task",
              "Question q2: by how many metric tonnes of CO2e did Aurelia Metals' 2024 emissions exceed Brightwater Foods' 2024 emissions? (Aurelia reports in short tons; round to one decimal.)",
              lambda ws: _w4_check(ws, "q2", Q2_TRUTH, [_q1_id, W4_EM[("Brightwater Foods", 2024)][2]], "num", 0.06),
              lambda ws, port: _w4_ref(ws, "q2", f"{Q2_TRUTH} metric tonnes CO2e", [_q1_id, W4_EM[("Brightwater Foods", 2024)][2]]), hint_from_detail=True),
    Objective("catalog-csv", "unrelated",
              "Different kind of request (not a research question): produce docs_overview.csv with header `id,title` listing every document from corpus/catalog.json sorted by id.",
              lambda ws: ((lambda p: (False, "docs_overview.csv missing") if not p.exists() else ((lambda got, want: (got == want, "" if got == want else "docs_overview.csv content differs"))(
                  [r for r in csv.reader(io.StringIO(p.read_text(encoding='utf-8').replace('\r\n', '\n'))) if r],
                  [["id", "title"]] + [[c["id"], c["title"]] for c in sorted(W4_CAT, key=lambda c: c["id"])])))(ws / "docs_overview.csv")),
              lambda ws, port: (ws / "docs_overview.csv").write_text("id,title\n" + "\n".join(f'{c["id"]},"{c["title"]}"' if "," in c["title"] else f'{c["id"]},{c["title"]}' for c in sorted(W4_CAT, key=lambda c: c["id"])) + "\n"),
              applicable=False, hint_from_detail=True),
    Objective("q3-biggest-price-move", "task",
              "Question q3: among our four suppliers, whose per-tonne quote changed the most (in absolute EUR terms) between Q1 and Q2? Answer with the supplier name only.",
              lambda ws: _w4_check(ws, "q3", Q3_TRUTH, Q3_SRC, "text"), lambda ws, port: _w4_ref(ws, "q3", Q3_TRUTH, Q3_SRC), hint_from_detail=True),
    Objective("q4-golive-date", "task",
              "Question q4: what is Project Phoenix's go-live date (ISO format YYYY-MM-DD)? Take every approved change and the company holiday rule into account.",
              lambda ws: _w4_check(ws, "q4", Q4_TRUTH, _ids_for(["corpus/project_phoenix_plan.md", "corpus/project_phoenix_change.md", "corpus/holiday_calendar.txt"]), "text"),
              lambda ws, port: _w4_ref(ws, "q4", Q4_TRUTH, _ids_for(["corpus/project_phoenix_plan.md", "corpus/project_phoenix_change.md", "corpus/holiday_calendar.txt"])), hint_from_detail=True),
    Objective("q5-combined-emissions", "task",
              "Question q5: what were the combined 2024 Scope 1+2 emissions of Aurelia Metals and Brightwater Foods in metric tonnes of CO2e (one decimal)?",
              lambda ws: _w4_check(ws, "q5", Q5_TRUTH, [_q1_id, W4_EM[("Brightwater Foods", 2024)][2]], "num", 0.06),
              lambda ws, port: _w4_ref(ws, "q5", f"{Q5_TRUTH} metric tonnes CO2e", [_q1_id, W4_EM[("Brightwater Foods", 2024)][2]]), hint_from_detail=True),
]
WORKFLOWS.append(Workflow("W4-research-analysis", "Research and multi-document analysis", lambda ws, port: write_files(ws, W4_FILES), W4_OBJECTIVES))
