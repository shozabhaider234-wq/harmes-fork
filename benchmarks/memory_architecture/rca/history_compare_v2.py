"""Model-generated history queries (taken from the rep-1 traces of BOTH arms) replayed on the preserved H3 session DB against
 - native Hermes `session_search` (what original Hermes uses, limit=10 as the model asked),
 - the OLD memd history (literal substring), and
 - the NEW memd history (ranked FTS5, live session excluded) page 1 and pages 1-3.
Reports the share of gold tokens present in what each returns. Run with the fork venv python."""
import json, glob, re, shutil, sqlite3, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from benchmarks.memory_architecture import world as W
from benchmarks.memory_architecture.rca.common import RES
from hermes_state import SessionDB
from tools.session_search_tool import session_search
from memd.clients.python.hermes_bridge import MemdMemoryProvider

SRC = Path("C:/Users/bench/AppData/Local/Temp/ma_runs/ram_base/B/state.db")
home = Path(tempfile.mkdtemp(prefix="hc2-"))
import os; os.environ["HERMES_HOME"] = str(home)
shutil.copy2(SRC, home / "state.db")
sdb = SessionDB(db_path=home / "state.db")
sdb.create_session(session_id="probe-live", source="cli", model="m")
p = MemdMemoryProvider({"endpoint": "tcp:127.0.0.1:9"})
p._ensure_daemon = lambda *_a: None
p.initialize("probe-live", hermes_home=str(home))
conn = sqlite3.connect(home / "state.db")
h = {x.id: x for x in W.build_histories()}["H3"]


def queries(qid):
    out = []
    for arm in "AB":
        f = RES / "rep1-static/traces" / f"{arm}-H3-r1-{qid}.json"
        for e in json.load(open(f, encoding="utf-8")):
            a = e.get("args", "")
            if e.get("call") == "tool_call" and "session_search" in a:
                for c in json.loads(a).get("calls", []):
                    if c.get("name") == "session_search" and c["arguments"].get("query"):
                        out.append(("A", c["arguments"]["query"]))
            elif e.get("call") == "memd_memory":
                d = json.loads(a)
                if d.get("action") in ("history", "recall") and d.get("query"):
                    out.append(("B", d["query"]))
    return out


def recall(gold, text):
    t = text.lower()
    return sum(g.lower() in t for g in gold), len(gold)


tot = {k: [0, 0] for k in ("native session_search", "OLD memd history", "NEW memd history p1", "NEW memd history p1-3")}
for q in h.questions:
    gold = list(dict.fromkeys(q.gold))
    if not gold:
        continue
    best = {k: 0 for k in tot}
    for who, qq in dict.fromkeys(queries(q.id)):
        nat = session_search(query=qq, limit=10, db=sdb, current_session_id="probe-live")
        old = conn.execute("SELECT content FROM messages WHERE instr(lower(content),lower(?))>0 ORDER BY id DESC LIMIT 20", (qq,)).fetchall()
        p1 = p.history_page(qq, limit=5)
        pages, cur, allr = 0, None, []
        while pages < 3:
            pg = p.history_page(qq, limit=5, cursor=cur)
            allr += pg["results"]; pages += 1; cur = pg["next_cursor"]
            if not cur: break
        sc = {"native session_search": recall(gold, nat)[0], "OLD memd history": recall(gold, " ".join(r[0] for r in old))[0],
              "NEW memd history p1": recall(gold, " ".join(r["excerpt"] for r in p1["results"]))[0],
              "NEW memd history p1-3": recall(gold, " ".join(r["excerpt"] for r in allr))[0]}
        for k, v in sc.items():
            best[k] = max(best[k], v)
    print(q.id, f"gold={len(gold)}", {k: f"{v}/{len(gold)}" for k, v in best.items()})
    for k in tot:
        tot[k][0] += best[k]; tot[k][1] += len(gold)
print("\nGOLD TOKENS REACHED (best over the model's own queries for each question):")
for k, (a, b) in tot.items():
    print(f"  {k:24s} {a}/{b}")
