"""Run the SAME queries the B arm's model issued against the preserved H3 session DB with
 (1) memd's `history` implementation (literal full-query substring) and (2) Hermes SessionDB FTS5 search_messages.
Run with the fork venv python. Prints hit counts and whether gold tokens occur in the hits."""
import sqlite3, sys, json, glob, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from benchmarks.memory_architecture import world as W
from benchmarks.memory_architecture.rca.common import RES
from hermes_state import SessionDB

DB = Path("C:/Users/bench/AppData/Local/Temp/rca/Bprof/state.db")
h = {x.id: x for x in W.build_histories()}["H3"]
conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
sdb = SessionDB(db_path=DB)
print("messages in DB:", conn.execute("select count(*) from messages").fetchone()[0])

def memd_history(q, k=20):
    return conn.execute("SELECT session_id, substr(content,1,400) FROM messages WHERE instr(lower(content),lower(?))>0 ORDER BY id DESC LIMIT ?", (q, k)).fetchall()

for q in h.questions:
    f = RES / "rep1-static/traces" / f"B-H3-r1-{q.id}.json"
    t = json.load(open(f, encoding="utf-8"))
    qs = [json.loads(e["args"])["query"] for e in t if e.get("call") == "memd_memory" and '"history"' in e.get("args", "")]
    gold = [g for g in q.gold]
    if not qs:   # model never tried history; use the recall query as a proxy for "what it would have searched"
        qs = [json.loads(e["args"])["query"] for e in t if e.get("call") == "memd_memory"][:1]
        tag = "(recall query used as proxy)"
    else:
        tag = ""
    for qq in qs:
        a = memd_history(qq)
        try:
            b = sdb.search_messages(qq, limit=20)
        except Exception as ex:
            b = []; print("fts error", ex)
        def has_gold(rows, getter):
            txt = " ".join(getter(r) for r in rows).lower()
            return sum(g.lower() in txt for g in gold), len(gold)
        print(q.id, tag, repr(qq[:70]), "| memd-history hits", len(a), has_gold(a, lambda r: r[1]),
              "| FTS5 hits", len(b), has_gold(b, lambda r: (r.get("snippet") or "") + (r.get("content") or "")))
