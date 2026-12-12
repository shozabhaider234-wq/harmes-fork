"""Write results/<stage>/validity.json: which preserved rows are invalid and why. The rows themselves are never edited."""
import json, sys
from benchmarks.memory_architecture.rca.common import RES, rows

out = {"stage": "rep1-static", "note": "Original rows are preserved unchanged. See docs/research/memory-retrieval-root-cause-analysis.md and memory-retrieval-fixes.md.",
       "invalid": []}
for r in rows():
    if r["phase"] != "eval":
        continue
    why = []
    if r["arm"] == "B":
        why.append("D1: question ran on a profile copy at a new path; memd namespace was path-derived so every recall/snapshot was empty (47/47 recalls empty)")
    if r["status"] == "timeout":
        why.append("D7: wall time overlaps a host suspension; infrastructure timeout, not a task failure")
    if r.get("private_path_access") in (True, "True"):
        why.append("flagged private path access")
    if why:
        out["invalid"].append({"arm": r["arm"], "qid": r["qid"], "reasons": why})
# profile-file reads that the old detector missed (found by trace scan)
for arm, qid, why in (("A", "H4-A4", "read request-dump files in its own profile home (undetected by the original private-path markers)"),
                      ("B", "H3-B2", "searched its own profile learning/ directory for gold text (undetected by the original markers)")):
    hit = [x for x in out["invalid"] if x["arm"] == arm and x["qid"] == qid]
    (hit[0]["reasons"] if hit else out["invalid"].append({"arm": arm, "qid": qid, "reasons": []}) or out["invalid"][-1]["reasons"]).append("D8: " + why)
out["counts"] = {"B_static_eval_rows_invalid": sum(1 for x in out["invalid"] if x["arm"] == "B" and any(s.startswith("D1") for s in x["reasons"])),
                 "total_invalid_rows": len(out["invalid"])}
(RES / "rep1-static" / "validity.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print(out["counts"])
