"""Sensitivity re-score of rep-1 static failures whose answer only differs by 'and'/'&' list phrasing (set/list kinds).
Frozen scorer is NOT changed; this only counts how many failures are format-only. Uses the 90-char `given` stored in row detail."""
import ast, re, collections
from benchmarks.memory_architecture.rca.common import rows, history
from benchmarks.memory_architecture import scoring

qs = {q.id: q for hid in ("H1", "H2", "H3", "H4", "H5", "H6") for q in history(hid).questions}
flips = collections.Counter(); seen = []
for r in rows():
    if r["phase"] != "eval" or r["status"] != "failure": continue
    q = qs[r["qid"]]
    if q.kind not in ("set", "list"): continue
    m = re.search(r"given=(.*)$", r["detail"], re.S)
    if not m: continue
    try: given = ast.literal_eval(m.group(1))
    except Exception: continue
    relaxed = re.sub(r"(?i)(^|[,;\s])(and|&)\s+", r"\1", given)
    if scoring.compare(relaxed, q) and not scoring.compare(given, q):
        flips[r["arm"]] += 1; seen.append((r["arm"], r["qid"], given))
print(dict(flips)); [print(s) for s in seen]
