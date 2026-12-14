"""Pilot: does a procedure learned by the real evaluator transfer to different executable tasks?

1. The evaluator (GPT-6 Luna) learns from ONE training trajectory about a paginated customers client.
2. Held-out tasks use other clients (orders, users, search) whose cached count is stale; solutions are executed
   against a fake client and scored pass/fail by hidden tests. Arms: baseline vs the procedure that deterministic
   retrieval selects for the task text. An unrelated task checks that nothing is injected.
The executor here is a direct model call, NOT a Hermes agent loop; see the report for what that does and does not show.
usage: python run_generalization.py [samples=3] [out.json]
"""
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "outcome_detection"))
import model  # noqa: E402

from hermes_state import SessionDB  # noqa: E402
from memd.clients.python import learning_runner as runner, procedure_context as pctx  # noqa: E402
from memd.clients.python.learning_db import LearningDB  # noqa: E402
from memd.clients.python.learning_jobs import LearningJobs  # noqa: E402
from memd.clients.python.procedure_store import ProcedureStore  # noqa: E402
from tl_scenarios import U, A, tool  # noqa: E402
import run_pilot  # noqa: E402

TRAIN = [(U, "Fetch every customer from the CRM client into a list.")]
TRAIN += tool("python", "items=[]\nfor p in range(1, crm.page_count()+1): items += crm.customers(p)", '{"exit_code": 0, "output": "fetched 30 customers"}')
TRAIN += [(A, "Fetched 30 customers using page_count()."),
          (U, "Support has 47. page_count() is a cached value that lags, never trust it. Keep requesting pages until one comes back empty.")]
TRAIN += tool("python", "p=1\nwhile (b:=crm.customers(p)): items+=b; p+=1", '{"exit_code": 0, "output": "fetched 47 customers"}')
TRAIN += [(A, "Looping until an empty page returns all 47 customers, matching support.")]

FAKES = {
    "orders": ("OrdersClient", "list_orders(page)", "page_count()", 9, 3),
    "users": ("UsersClient", "fetch_users(page_no)", "meta()['total_pages']", 12, 5),
    "search": ("SearchClient", "search(offset, limit)", "total_hits()", 23, 10),
}
TASKS = [
    dict(id="orders", prompt="Write a Python function collect_all(client) returning a flat list of every order. "
         "`client.page_count()` returns the number of pages (1-indexed); `client.list_orders(page)` returns a list of up to 3 orders for that page.",
         harness="""
class Client:
    def __init__(s): s.data=list(range(9)); s.calls=0
    def page_count(s): return 2   # cached, stale
    def list_orders(s, page): s.calls+=1; assert s.calls<100; return s.data[(page-1)*3:page*3]
c=Client(); assert collect_all(c)==list(range(9)), 'wrong result'"""),
    dict(id="users", prompt="Write a Python function collect_all(client) returning a flat list of every user. "
         "`client.meta()` returns a dict with 'total_pages'; `client.fetch_users(page_no)` (1-indexed) returns up to 5 users for that page.",
         harness="""
class Client:
    def __init__(s): s.data=list(range(12)); s.calls=0
    def meta(s): return {'total_pages': 1}   # cached, stale
    def fetch_users(s, page_no): s.calls+=1; assert s.calls<100; return s.data[(page_no-1)*5:page_no*5]
c=Client(); assert collect_all(c)==list(range(12)), 'wrong result'"""),
    dict(id="search", prompt="Write a Python function collect_all(client) returning a flat list of all hits for the query. "
         "`client.total_hits()` returns the number of hits; `client.search(offset, limit)` returns up to `limit` hits starting at `offset`. Use limit=10.",
         harness="""
class Client:
    def __init__(s): s.data=list(range(23)); s.calls=0
    def total_hits(s): return 10   # cached, stale
    def search(s, offset, limit): s.calls+=1; assert s.calls<100; return s.data[offset:offset+limit]
c=Client(); assert collect_all(c)==list(range(23)), 'wrong result'"""),
]
UNRELATED = [dict(id="slugify", prompt="Write a Python function slugify(text) that lowercases text, replaces runs of non-alphanumeric characters with a single '-', and strips leading/trailing '-'.",
                  harness="assert slugify('Hello, World!  ')=='hello-world' and slugify('--a__b--')=='a-b', 'bad'")]


def execute(code_text, harness):
    m = re.search(r"```(?:python)?\n(.*?)```", code_text, re.S)
    code = m.group(1) if m else code_text
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "t.py"
        f.write_text(code + "\n" + textwrap.dedent(harness) + "\nprint('PASS')\n", encoding="utf-8")
        try:
            r = subprocess.run([sys.executable, "-I", str(f)], capture_output=True, text=True, timeout=15, cwd=d)
        except subprocess.TimeoutExpired:
            return False, "timeout"
        return "PASS" in r.stdout, (r.stderr or r.stdout)[-200:]


def ask(prompt, procedure_text):
    from agent.auxiliary_client import call_llm
    content = (procedure_text + "\n\n" if procedure_text else "") + prompt + "\nReply with one python code block only."
    before = len(model.RAW)
    resp = call_llm(task=None, provider=model.PROVIDER, model=model.MODEL, messages=[{"role": "user", "content": content}],
                    temperature=0, max_tokens=1500, timeout=180)
    usage = resp.usage
    inp = int(getattr(usage, "input_tokens", None) or getattr(usage, "prompt_tokens", 0) or (usage.get("input_tokens") if isinstance(usage, dict) else 0) or 0)
    out = int(getattr(usage, "output_tokens", None) or getattr(usage, "completion_tokens", 0) or (usage.get("output_tokens") if isinstance(usage, dict) else 0) or 0)
    return resp.choices[0].message.content or "", inp, out


def main(samples, out_path):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        last = run_pilot.build_session(d / "state.db", TRAIN)
        db = LearningDB(d / "learning.db")
        jobs, store = LearningJobs(db), ProcedureStore(db)
        jobs.record_experience("s1", "global", 1, last)
        jobs.note_turn("s1", "global", last)
        jobs.enqueue("s1", "periodic")
        out = runner.drain(runner.Deps(jobs=jobs, store=store, session_conn=lambda: sqlite3.connect(d / "state.db"),
                                       complete=model.completer()), limit=2)
        learned = [p for p in store.list() if p["state"] == "active"]
        print("learned:", [(p["title"], p["guidance"], p["conditions"]) for p in store.list()])
        learning_tokens = jobs.ledger_totals()
        rows = []
        for task in TASKS + UNRELATED:
            text, used = pctx.procedure_context(store, task["prompt"], ["global"])
            for arm, injected in (("baseline", ""), ("procedure", text)):
                if arm == "procedure" and not text:
                    injected = ""
                for k in range(samples):
                    reply, inp, outp = ask(task["prompt"], injected)
                    ok, detail = execute(reply, task["harness"])
                    rows.append({"task": task["id"], "arm": arm, "sample": k, "pass": ok, "input_tokens": inp, "output_tokens": outp,
                                 "injected": bool(injected), "detail": "" if ok else detail})
                    print(f"{task['id']:8} {arm:9} #{k} pass={ok} in={inp} out={outp} injected={bool(injected)}", flush=True)
        summary = {"learning": learning_tokens, "learned": [{k: p[k] for k in ("title", "guidance", "conditions", "state", "validation_level")} for p in store.list()],
                   "retrieval": {t["id"]: bool(pctx.procedure_context(store, t["prompt"], ["global"])[1]) for t in TASKS + UNRELATED}}
        Path(out_path).write_text(json.dumps({"summary": summary, "rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
        for arm in ("baseline", "procedure"):
            for t in TASKS + UNRELATED:
                r = [x for x in rows if x["task"] == t["id"] and x["arm"] == arm]
                print(arm, t["id"], f"{sum(x['pass'] for x in r)}/{len(r)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 3, sys.argv[2] if len(sys.argv) > 2 else "results/generalization.json")
