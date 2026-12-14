"""Offline retrieval ranks of gold-bearing memories in the preserved H3 memd store, for the model's own recall queries.
Run with the plain python (no hermes imports). Uses a throwaway daemon on a COPY of the profile."""
import json, sys
from benchmarks.memory_architecture.rca.common import RES, history, memd_db
from benchmarks.memory_architecture.rca.memd_probe import daemon

NS = "hermes:77f5fc49738c8475d915ce67f75c35f360bdcb7e9f8ff7b88399ffaac0669971"
h = history("H3")
rows = memd_db().execute("select id,namespace,kind,normalized_text from memories").fetchall()
res = []
with daemon() as mk, mk() as c:
    for q in h.questions:
        golds = [g for g in q.gold if len(g) > 3]
        if not golds: continue
        gold_ids = {r[0]: r for r in rows if any(g.lower() in r[3] for g in golds)}
        t = json.load(open(RES / "rep1-static/traces" / f"B-H3-r1-{q.id}.json", encoding="utf-8"))
        queries = [json.loads(e["args"])["query"] for e in t if e.get("call") == "memd_memory" and "query" in e.get("args", "")]
        print(f"\n{q.id}: gold tokens {golds}; gold-bearing memory ids in store: {len(gold_ids)} (kinds {sorted(set(r[2] for r in gold_ids.values()))}, namespaces {sorted(set(r[1][-5:] for r in gold_ids.values()))})")
        for qq in queries[:2]:
            for ns in (NS, NS + ":user"):
                for mode in ("hybrid", "keyword", "vector"):
                    hits = c.retrieve(qq, k=100, scope={"namespace": ns, "access_scope": "private", "agent_id": None}, mode=mode)
                    ranks = sorted(i + 1 for i, hh in enumerate(hits) if hh["id"] in gold_ids)
                    if gold_ids and (ranks or ns == NS):
                        print(f"   q={qq[:55]!r} ns=..{ns[-5:]} {mode:7s} n_hits={len(hits):3d} gold ranks={ranks[:8]}")
