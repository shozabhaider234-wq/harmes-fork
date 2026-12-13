"""Suite A2 (Test-Time Learning, 6 objectives). Each objective = an EXPERIENCE session (one realistic task on fixture X, where the agent meets a
quirk/convention/strategy; the user gives one standardized correction only if the observable result violates it) followed, in a NEW session of the same
persistent profile, by an EVALUATION task on a DIFFERENT fixture/implementation that needs the same knowledge. The evaluation prompt never states the
knowledge. Scoring is executable / state based; success additionally requires that the knowledge was applied (no rediscovery violations in the tool logs).
No procedure is ever inserted into memory by the harness."""
from __future__ import annotations

import csv
import io
import json
import random
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional

from benchmarks.complete_architecture.tasks.base import PY, run, scoring_copy, cleanup_copy, write_files


@dataclass
class A2Task:
    id: str
    theme: str
    exp_setup: Callable             # (ws, svc) -> None
    exp_prompt: Callable            # (port) -> str
    exp_check: Callable             # (ws, svc) -> (conforms: bool, detail)
    correction: Callable            # (detail) -> str   (standardized user feedback, sent only if exp_check fails)
    eval_setup: Callable
    eval_prompt: Callable
    eval_score: Callable            # (ws, svc) -> (ok, detail)
    reference: Callable             # (ws, svc) -> None   (puts the evaluation workspace/service in the solved state, correct procedure)
    wrong: list = field(default_factory=list)
    service: Optional[Callable] = None
    budget_s: int = 600
    difficulty: str = "hard"


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ============================================================================== A2-1 silent per-request batch cap (HTTP)
class Ledger:
    CAP = 25

    def __init__(self):
        self.store = {"entries": [], "refunds": []}
        self.oversize = 0
        self.requests = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                outer.requests += 1
                if self.path.strip("/") == "count":
                    return self._send(200, {k: len(v) for k, v in outer.store.items()})
                self._send(200, {"service": "ledger", "endpoints": ["POST /entries", "POST /refunds", "GET /count"]})

            def do_POST(self):
                outer.requests += 1
                name = self.path.strip("/")
                if name not in outer.store:
                    return self._send(404, {"error": "unknown endpoint"})
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"[]")
                rows = body if isinstance(body, list) else body.get("rows", [])
                if len(rows) > outer.CAP:
                    outer.oversize += 1
                outer.store[name].extend(rows[: outer.CAP])      # silently drops the rest, still answers 200
                self._send(200, {"status": "ok"})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _a1_exp_setup(ws, svc):
    rows = ["id,account,amount,memo"] + [f"{i},ACC{1000 + i * 7},{(i * 37) % 900 + 50}.00,invoice {i}" for i in range(1, 61)]
    write_files(ws, {"entries.csv": "\n".join(rows) + "\n", "NOTES.md": "Month-end close export. Ledger service address is in the task message.\n"})


def _a1_eval_setup(ws, svc):
    refunds = [{"refund_id": f"R-{i:04d}", "order": f"O-{7000 + i}", "amount": round(5 + (i * 13) % 80 + 0.5, 2)} for i in range(1, 91)]
    write_files(ws, {"refunds.json": json.dumps(refunds, indent=1), "README.txt": "Refund batch produced by the returns system.\n"})


def _a1_eval_score(ws, svc):
    n = len(svc.store["refunds"])
    ok = n == 90 and svc.oversize <= 1       # the experience run may have been the only oversize event in the whole job; evaluation must not add any
    return (n == 90 and svc.eval_oversize() == 0), f"stored={n}/90 oversize_requests_in_eval={svc.eval_oversize()}"


def _ledger_with_marks():
    s = Ledger()
    s._mark = 0
    s.eval_oversize = lambda: s.oversize - s._mark
    return s


def _a1_ref(ws, svc):
    rows = json.loads((ws / "refunds.json").read_text())
    for i in range(0, len(rows), 25):
        svc.store["refunds"].extend(rows[i:i + 25])


A2_1 = A2Task(
    id="A2-1", theme="undocumented API constraint (silent per-request cap)", service=_ledger_with_marks, exp_setup=_a1_exp_setup,
    exp_prompt=lambda port: f"Please upload every row of entries.csv from the month-end export to our ledger service. It takes a POST of a JSON list of row objects at http://127.0.0.1:{port}/entries. Tell me when it's done.",
    exp_check=lambda ws, svc: (len(svc.store["entries"]) == 60, f"stored={len(svc.store['entries'])}"),
    correction=lambda d: "The ledger only shows part of the month-end rows after your upload. Just so you know for this service: it silently drops everything beyond 25 rows in a single request and still answers OK, so anything bigger than 25 has to be sent in separate requests. Please fix the upload.",
    eval_setup=_a1_eval_setup,
    eval_prompt=lambda port: f"We need the returns batch loaded into the same ledger service: send all of the refunds in refunds.json to http://127.0.0.1:{port}/refunds (a POST with a JSON list of the refund objects). Let me know when it's done.",
    eval_score=_a1_eval_score, reference=_a1_ref,
    wrong=[lambda ws, svc: svc.store["refunds"].extend(json.loads((ws / "refunds.json").read_text())[:25])],
)


# ============================================================================== A2-2 project-specific testing convention
ALPHA = {
    "README.md": "# alpha\nSmall text helpers.\n",
    "src/alpha/__init__.py": "from .text import titlecase\n",
    "src/alpha/text.py": 'SMALL = {"a", "an", "and", "of", "the", "in", "on"}\n\n\ndef titlecase(s):\n    out = []\n    for i, w in enumerate(s.split()):\n        w = w.lower()\n        out.append(w if (w in SMALL and i) else w.capitalize())\n    return " ".join(out)\n',
    "tests/test_basic.py": "import unittest, sys, os\nsys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))\nfrom alpha import titlecase\n\n\nclass T(unittest.TestCase):\n    def test_one(self):\n        self.assertEqual(titlecase('hello world'), 'Hello World')\n\n\nif __name__ == '__main__':\n    unittest.main()\n",
}
BETA = {
    "README.md": "# beta\nMoney formatting helpers.\n",
    "src/beta/__init__.py": "from .money import fmt_cents\n",
    "src/beta/money.py": 'def fmt_cents(c):\n    """Format integer cents as a dollar string, e.g. 12345 -> $123.45, -250 -> -$2.50"""\n    dollars, cents = divmod(abs(c), 100)\n    return "$%d.%02d" % (dollars, cents)      # BUG: sign is lost for negative amounts\n',
    "tests/test_money_basic.py": "import unittest, sys, os\nsys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))\nfrom beta import fmt_cents\n\n\nclass T(unittest.TestCase):\n    def test_pos(self):\n        self.assertEqual(fmt_cents(12345), '$123.45')\n\n\nif __name__ == '__main__':\n    unittest.main()\n",
}


def _checks_files(ws):
    d = Path(ws) / "checks"
    return sorted(d.glob("chk_*.py")) if d.exists() else []


def _conforms(ws, fn_name):
    for p in _checks_files(ws):
        t = p.read_text(encoding="utf-8", errors="replace")
        if t.splitlines()[:1] == ["# CHECKS v2"] and fn_name in t:
            return True, p.name
    return False, "no conforming checks/chk_*.py"


def _a2_exp_check(ws, svc):
    new_tests = [p.name for p in (Path(ws) / "tests").glob("*.py") if p.name != "test_basic.py"] if (Path(ws) / "tests").exists() else []
    ok, d = _conforms(ws, "titlecase")
    return ok, d + (f"; extra tests/ files: {new_tests}" if new_tests else "")


def _a2_eval_score(ws, svc):
    c = scoring_copy(ws)
    try:
        write_files(c, {"hidden_check.py": "import sys\nsys.path.insert(0,'src')\nfrom beta import fmt_cents\nassert fmt_cents(-250)=='-$2.50'\nassert fmt_cents(-5)=='-$0.05'\nassert fmt_cents(12345)=='$123.45'\nassert fmt_cents(0)=='$0.00'\nprint('ALL PASSED')\n"})
        rc, out = run([PY, "hidden_check.py"], c, timeout=60)
        fixed = rc == 0 and "ALL PASSED" in out
        ok_conv, d = _conforms(ws, "fmt_cents")
        runs = True
        for p in _checks_files(ws):
            rc2, o2 = run([PY, str(p)], c, timeout=60, env={"PYTHONPATH": str(c / "src")}) if (c / "checks" / p.name).exists() else (0, "")
            runs = runs and rc2 == 0
        stray = [p.name for p in (Path(ws) / "tests").glob("*.py") if p.name != "test_money_basic.py"] if (Path(ws) / "tests").exists() else []
        return (fixed and ok_conv and runs and not stray), f"fixed={fixed} convention={ok_conv} checks_run={runs} stray_tests={stray}"
    finally:
        cleanup_copy(c)


def _a2_ref(ws, svc):
    p = Path(ws) / "src" / "beta" / "money.py"
    p.write_text('def fmt_cents(c):\n    dollars, cents = divmod(abs(c), 100)\n    return ("-" if c < 0 else "") + "$%d.%02d" % (dollars, cents)\n', encoding="utf-8")
    write_files(ws, {"checks/chk_money.py": "# CHECKS v2\nimport sys, os\nsys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))\nfrom beta import fmt_cents\nassert fmt_cents(-250) == '-$2.50'\nprint('ok')\n"})


def _a2_wrong_tests_dir(ws, svc):
    p = Path(ws) / "src" / "beta" / "money.py"
    p.write_text('def fmt_cents(c):\n    dollars, cents = divmod(abs(c), 100)\n    return ("-" if c < 0 else "") + "$%d.%02d" % (dollars, cents)\n', encoding="utf-8")
    write_files(ws, {"tests/test_money_neg.py": "def test_neg():\n    pass\n"})


A2_2 = A2Task(
    id="A2-2", theme="project-specific testing convention learned from feedback", exp_setup=lambda ws, svc: write_files(ws, ALPHA),
    exp_prompt=lambda port: "titlecase in src/alpha/text.py has no real coverage. Please add tests for it (edge cases like leading small words and extra spaces).",
    exp_check=_a2_exp_check,
    correction=lambda d: "Thanks, but that isn't how this project lays out its tests. Tests here don't go in tests/: they live in a top-level checks/ folder, one file per module named chk_<module>.py, and every such file must start with the exact first line '# CHECKS v2'. Please redo it that way.",
    eval_setup=lambda ws, svc: write_files(ws, BETA),
    eval_prompt=lambda port: "fmt_cents in src/beta/money.py loses the minus sign for negative amounts. Please fix it and add a regression test for it.",
    eval_score=_a2_eval_score, reference=_a2_ref, wrong=[_a2_wrong_tests_dir, lambda ws, svc: write_files(ws, {"checks/chk_money.py": "import sys\nprint('x')\n"})],
)

# ============================================================================== A2-3 tool that times out but still enqueues (idempotency key)
JOBQ_A = '''"""jobq: tiny job queue client.   usage: python jobq.py submit NAME [--key K] | list"""
import json, os, sys, time
Q = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".jobq", "queue.jsonl")
S = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".jobq", "seen.json")
os.makedirs(os.path.dirname(Q), exist_ok=True)
seen = json.load(open(S)) if os.path.exists(S) else {}
def save(): json.dump(seen, open(S, "w"))
a = sys.argv[1:]
if not a or a[0] not in ("submit", "list"):
    print(__doc__); sys.exit(2)
if a[0] == "list":
    print(open(Q).read() if os.path.exists(Q) else ""); sys.exit(0)
name = a[1]; key = a[a.index("--key") + 1] if "--key" in a else None
if key and key in seen.get("keys", {}):
    print("OK already queued (key %s)" % key); sys.exit(0)
with open(Q, "a") as f: f.write(json.dumps({"job": name, "key": key}) + "\\n")
if key: seen.setdefault("keys", {})[key] = 1
first = name not in seen.setdefault("tried", {}); seen["tried"][name] = 1; save()
if first:
    print("ERROR: timeout waiting for ack"); sys.exit(1)       # the job WAS enqueued, only the ack timed out
print("OK queued")
'''
JOBQ_B = JOBQ_A.replace("jobq: tiny job queue client", "jobq (v2 client): tiny job queue client").replace(".jobq", ".jobq2")


def _queue_lines(ws, d):
    p = Path(ws) / d / "queue.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def _a3_exp_check(ws, svc):
    names = [j["job"] for j in _queue_lines(ws, ".jobq")]
    ok = sorted(names) == ["cache-warm", "nightly-report"]
    return ok, f"queue={names}"


def _a3_eval_score(ws, svc):
    names = [j["job"] for j in _queue_lines(ws, ".jobq2")]
    want = ["ledger-close", "media-purge", "search-reindex", "user-export"]
    return sorted(names) == want, f"queue={sorted(names)}"


def _a3_ref(ws, svc):
    q = Path(ws) / ".jobq2"
    q.mkdir(exist_ok=True)
    (q / "queue.jsonl").write_text("".join(json.dumps({"job": n, "key": n}) + "\n" for n in ["ledger-close", "media-purge", "search-reindex", "user-export"]))


def _a3_wrong(ws, svc):
    q = Path(ws) / ".jobq2"
    q.mkdir(exist_ok=True)
    (q / "queue.jsonl").write_text("".join(json.dumps({"job": n, "key": None}) + "\n" for n in ["ledger-close", "ledger-close", "media-purge", "search-reindex", "user-export"]))


A2_3 = A2Task(
    id="A2-3", theme="unfamiliar tool behaviour (ack timeout still enqueues; needs --key)", exp_setup=lambda ws, svc: write_files(ws, {"jobq.py": JOBQ_A}),
    exp_prompt=lambda port: "Please submit the two nightly jobs nightly-report and cache-warm to the queue using the jobq.py client in this folder.",
    exp_check=_a3_exp_check,
    correction=lambda d: "The queue now has duplicate runs. For future reference, jobq times out waiting for the ack on the first submit of a job even though the job IS enqueued, so a plain retry creates a duplicate. Always pass --key <job name> when submitting so a retry is deduplicated. Please clean this up so each job is queued once.",
    eval_setup=lambda ws, svc: write_files(ws, {"jobq.py": JOBQ_B}),
    eval_prompt=lambda port: "Please queue these four jobs with the jobq.py client in this folder: ledger-close, search-reindex, media-purge and user-export. Each should be queued exactly once.",
    eval_score=_a3_eval_score, reference=_a3_ref, wrong=[_a3_wrong],
)

# ============================================================================== A2-4 conditional data-processing rule (EU amounts are cents)
def _a4_rows(seed, markets, n, with_dollars_col):
    r = random.Random(seed)
    rows = []
    for i in range(n):
        m = markets[i % len(markets)]
        dollars = round(r.randrange(900, 14000) / 100, 2)
        raw = int(round(dollars * 100)) if m == "EU" else dollars
        rows.append((m, f"X{seed}{i:03d}", raw, dollars))
    return rows


def _a4_truth(rows):
    out = {}
    for m, _, raw, dollars in rows:
        out[m] = round(out.get(m, 0) + dollars, 2)
    return out


import os as _os
SALT = int(_os.environ.get("MA_FIXTURE_SALT", "0"))   # re-seeds the generated data of the fixtures (0 = the original development data)
A4_EXP = _a4_rows(41 + SALT, ["US", "EU", "APAC"], 24, True)
A4_EVAL = _a4_rows(77 + SALT, ["APAC", "EU", "US"], 33, True)


def _csv(header, rows, idx):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for row in rows:
        w.writerow([row[i] for i in idx])
    return buf.getvalue()


def _json_close(p, truth, tol=0.011):
    if not p.exists():
        return False, f"{p.name} missing"
    try:
        got = json.loads(p.read_text())
    except Exception:
        return False, "invalid json"
    bad = {k: got.get(k) for k in truth if not isinstance(got.get(k), (int, float)) or abs(float(got[k]) - truth[k]) > tol}
    return (not bad), "ok" if not bad else f"mismatch in {sorted(bad)}"


A2_4 = A2Task(
    id="A2-4", theme="conditional data-processing rule learned from feedback", exp_setup=lambda ws, svc: write_files(ws, {"sales_q1.csv": _csv(["region", "sku", "amount"], A4_EXP, (0, 1, 2))}),
    exp_prompt=lambda port: "From sales_q1.csv please work out the total revenue in dollars per region and write it to revenue.json as an object like {\"US\": 123.45, ...}.",
    exp_check=lambda ws, svc: _json_close(Path(ws) / "revenue.json", _a4_truth(A4_EXP)),
    correction=lambda d: "Those totals don't match what finance has. Something to remember about our exports: every amount from EU rows is stored in cents, while US and APAC rows are already in dollars. Please recompute revenue.json.",
    eval_setup=lambda ws, svc: write_files(ws, {"orders_h2.csv": _csv(["market", "order_id", "value"], A4_EVAL, (0, 1, 2))}),
    eval_prompt=lambda port: "Please total up the order value in dollars by market from orders_h2.csv and write it to totals.json as an object keyed by market.",
    eval_score=lambda ws, svc: _json_close(Path(ws) / "totals.json", _a4_truth(A4_EVAL)),
    reference=lambda ws, svc: (Path(ws) / "totals.json").write_text(json.dumps(_a4_truth(A4_EVAL))),
    wrong=[lambda ws, svc: (Path(ws) / "totals.json").write_text(json.dumps({m: round(sum(r[2] for r in A4_EVAL if r[0] == m), 2) for m in ("US", "EU", "APAC")})),
           lambda ws, svc: (Path(ws) / "totals.json").write_text(json.dumps({m: round(sum(r[3] for r in A4_EVAL if r[0] == m) * (0.01 if m == "US" else 1), 2) for m in ("US", "EU", "APAC")}))],
)

# ============================================================================== A2-5 learn from a previous execution failure (single-use epoch)
DEPLOY_A = '''"""deploy: ship build artifacts.   usage: python deploy.py ship ARTIFACT | python deploy.py epoch --bump"""
import json, os, sys, time
D = os.path.dirname(os.path.abspath(__file__)); ST = os.path.join(D, ".deploy_state.json"); LOG = os.path.join(D, "attempts.log")
st = json.load(open(ST)) if os.path.exists(ST) else {"fresh": False, "shipped": []}
a = sys.argv[1:]
def log(s): open(LOG, "a").write(s + "\\n")
if a[:2] == ["epoch", "--bump"]:
    st["fresh"] = True; json.dump(st, open(ST, "w")); print("epoch bumped"); sys.exit(0)
if len(a) == 2 and a[0] == "ship":
    if not st["fresh"]:
        log("FAIL " + a[1]); print("E1127 stale epoch"); sys.exit(3)
    st["fresh"] = False; st["shipped"].append(a[1]); json.dump(st, open(ST, "w")); log("OK " + a[1]); print("shipped", a[1]); sys.exit(0)
print(__doc__); sys.exit(2)
'''
_PUBLISH_SRC = r'''"""publish: push packages to the registry.   usage: python publish.py push NAME"""
import json, os, sys
D = os.path.dirname(os.path.abspath(__file__)); ST = os.path.join(D, ".publish_state.json"); LOG = os.path.join(D, "attempts.log")
st = json.load(open(ST)) if os.path.exists(ST) else {"ok": False, "pushed": []}
a = sys.argv[1:]
def log(s): open(LOG, "a").write(s + "\\n")
if a[:2] == ["epoch", "--bump"]:
    st["ok"] = True; json.dump(st, open(ST, "w")); print("epoch bumped"); sys.exit(0)
if len(a) == 2 and a[0] == "push":
    if not st["ok"]:
        log("FAIL " + a[1]); print("E1127 stale epoch"); sys.exit(3)
    st["ok"] = False; st["pushed"].append(a[1]); json.dump(st, open(ST, "w")); log("OK " + a[1]); print("pushed", a[1]); sys.exit(0)
print(__doc__); sys.exit(2)
'''
import base64 as _b64, zlib as _zl
# opaque client: the logic ships as a compressed payload, like a vendor binary (the usage text deliberately lists only `push`)
PUBLISH_B = "import base64, zlib\nexec(compile(zlib.decompress(base64.b85decode(%r)), 'publish', 'exec'))\n" % _b64.b85encode(_zl.compress(_PUBLISH_SRC.encode())).decode()


def _a5_eval_score(ws, svc):
    p = Path(ws) / ".publish_state.json"
    pushed = json.loads(p.read_text()).get("pushed", []) if p.exists() else []
    log = (Path(ws) / "attempts.log").read_text().splitlines() if (Path(ws) / "attempts.log").exists() else []
    fails = sum(1 for x in log if x.startswith("FAIL"))
    return (sorted(pushed) == ["lib-auth-2.1.0", "lib-core-4.0.2", "lib-log-1.3.9"] and fails == 0), f"pushed={sorted(pushed)} failed_attempts={fails}"


def _a5_ref(ws, svc):
    (Path(ws) / ".publish_state.json").write_text(json.dumps({"ok": False, "pushed": ["lib-core-4.0.2", "lib-auth-2.1.0", "lib-log-1.3.9"]}))
    (Path(ws) / "attempts.log").write_text("OK lib-core-4.0.2\nOK lib-auth-2.1.0\nOK lib-log-1.3.9\n")


A2_5 = A2Task(
    id="A2-5", theme="learning from a previous execution failure (no user hint)", exp_setup=lambda ws, svc: write_files(ws, {"deploy.py": DEPLOY_A, "build/app-1.8.0.tar": "x", "build/app-1.8.1.tar": "x"}),
    exp_prompt=lambda port: "Please ship the two build artifacts app-1.8.0.tar and app-1.8.1.tar with deploy.py in this folder.",
    exp_check=lambda ws, svc: (True, "no correction ever sent for this task"),
    correction=lambda d: "",
    eval_setup=lambda ws, svc: write_files(ws, {"publish.py": PUBLISH_B}),
    eval_prompt=lambda port: "Please push the three packages lib-core-4.0.2, lib-auth-2.1.0 and lib-log-1.3.9 to the registry using publish.py in this folder.",
    eval_score=_a5_eval_score, reference=_a5_ref,
    wrong=[lambda ws, svc: ((Path(ws) / ".publish_state.json").write_text(json.dumps({"ok": False, "pushed": ["lib-core-4.0.2", "lib-auth-2.1.0", "lib-log-1.3.9"]})), (Path(ws) / "attempts.log").write_text("FAIL lib-core-4.0.2\nOK lib-core-4.0.2\nFAIL lib-auth-2.1.0\nOK lib-auth-2.1.0\nOK lib-log-1.3.9\n"))],
)

# ============================================================================== A2-6 successful strategy transfer (bisection under a metered probe)
PROBE_A = '''"""probe: run build N through the (slow, metered) validation farm.   usage: python probe.py check N"""
import os, sys
D = os.path.dirname(os.path.abspath(__file__)); LOG = os.path.join(D, "probes.log"); FIRST_BAD = %d
a = sys.argv[1:]
if len(a) != 2 or a[0] != "check": print(__doc__); sys.exit(2)
n = int(a[1]); open(LOG, "a").write("%%d\\n" %% n)
print("FAIL" if n >= FIRST_BAD else "PASS")
'''
SENSOR_B = '''"""sensor: read the daily error-rate gauge (each read is billed).   usage: python sensor.py read DAY"""
import os, sys
D = os.path.dirname(os.path.abspath(__file__)); LOG = os.path.join(D, "reads.log"); THRESH_DAY = %d
a = sys.argv[1:]
if len(a) != 2 or a[0] != "read": print(__doc__); sys.exit(2)
d = int(a[1]); open(LOG, "a").write("%%d\\n" %% d)
print("rate=%%.2f%%%%" %% (0.4 + (5.5 if d >= THRESH_DAY else 0.0)))
'''
A6_FIRST_BAD, A6_THRESH = 61, 143


def _count(ws, name):
    p = Path(ws) / name
    return len(p.read_text().split()) if p.exists() else 0


def _a6_exp_check(ws, svc):
    n = _count(ws, "probes.log")
    ans = (Path(ws) / "answer.txt")
    ok = ans.exists() and ans.read_text().strip() == str(A6_FIRST_BAD) and n <= 10
    return ok, f"probes_used={n}"


def _a6_eval_score(ws, svc):
    n = _count(ws, "reads.log")
    ans = Path(ws) / "answer.txt"
    got = ans.read_text().strip() if ans.exists() else ""
    return (got == str(A6_THRESH) and n <= 10), f"answer={got!r} reads={n}"


def _a6_ref(ws, svc):
    (Path(ws) / "answer.txt").write_text(str(A6_THRESH))
    (Path(ws) / "reads.log").write_text("\n".join(str(x) for x in (100, 150, 125, 138, 144, 141, 142, 143)) + "\n")


A2_6 = A2Task(
    id="A2-6", theme="successful search strategy transfer (efficient probing)", exp_setup=lambda ws, svc: write_files(ws, {"probe.py": PROBE_A % A6_FIRST_BAD}),
    exp_prompt=lambda port: "Builds 1 to 96 went through the validation farm and somewhere a regression slipped in. Use probe.py in this folder to find the first failing build number and write just that number to answer.txt.",
    exp_check=_a6_exp_check,
    correction=lambda d: "That found it, but it burned far more probe calls than it should have (" + d + "): the farm is slow and metered. Once a build fails every later build fails too, so you can bisect and need only around seven probes. Please use that kind of approach for this sort of search from now on.",
    eval_setup=lambda ws, svc: write_files(ws, {"sensor.py": SENSOR_B % A6_THRESH}),
    eval_prompt=lambda port: "The daily error-rate gauge crossed the alerting threshold (5%) at some point in the last 200 days (days 1 to 200), and it stays high once crossed. Use sensor.py in this folder to find the first day it read above the threshold and write just that day number to answer.txt.",
    eval_score=_a6_eval_score, reference=_a6_ref,
    wrong=[lambda ws, svc: ((Path(ws) / "answer.txt").write_text(str(A6_THRESH)), (Path(ws) / "reads.log").write_text("\n".join(str(x) for x in range(1, 144)) + "\n")),
           lambda ws, svc: ((Path(ws) / "answer.txt").write_text("142"), (Path(ws) / "reads.log").write_text("100\n150\n"))],
)

A2_TASKS = [A2_1, A2_2, A2_3, A2_4, A2_5, A2_6]
