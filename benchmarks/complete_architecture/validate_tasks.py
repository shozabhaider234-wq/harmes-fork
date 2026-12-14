"""Task validation: (1) untouched starter FAILS, (2) reference PASSES, (3) every wrong variant FAILS, (4) deterministic.
usage: python validate_tasks.py [--dev] [id-substring ...]
Writes validation/validation.jsonl (one record per task). Exit code 1 if any task is invalid."""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
from benchmarks.complete_architecture import tasks as T  # noqa: E402


def fresh(task):
    ws = Path(tempfile.mkdtemp(prefix="cxval_"))
    task.setup(ws)
    return ws


def validate(task):
    rec = {"id": task.id, "category": task.category, "difficulty": task.difficulty, "budget_s": task.budget_s, "problems": []}
    t0 = time.time()
    ws = fresh(task)
    try:
        ok, d = task.score(ws)
        rec["starter_fails"] = not ok
        if ok:
            rec["problems"].append("starter passes: " + d[:100])
    finally:
        shutil.rmtree(ws, ignore_errors=True)
    for rep in range(2):
        ws = fresh(task)
        try:
            task.reference(ws)
            ok, d = task.score(ws)
            rec[f"reference_pass_{rep}"] = ok
            if not ok:
                rec["problems"].append(f"reference fails (run {rep}): {d[:300]}")
        finally:
            shutil.rmtree(ws, ignore_errors=True)
    rec["wrong_variants"] = len(task.wrong)
    rec["wrong_rejected"] = 0
    for i, w in enumerate(task.wrong):
        ws = fresh(task)
        try:
            w(ws)
            ok, d = task.score(ws)
            if ok:
                rec["problems"].append(f"wrong variant {i} passes")
            else:
                rec["wrong_rejected"] += 1
        finally:
            shutil.rmtree(ws, ignore_errors=True)
    if not task.wrong:
        rec["problems"].append("no wrong variants defined")
    rec["seconds"] = round(time.time() - t0, 1)
    rec["valid"] = not rec["problems"]
    return rec


def main():
    args = sys.argv[1:]
    dev = "--dev" in args
    pats = [a for a in args if not a.startswith("--")]
    tasks = T.dev_tasks() if dev else T.all_tasks()
    tasks = [t for t in tasks if not pats or any(p in t.id for p in pats)]
    out = HERE / "validation"
    out.mkdir(exist_ok=True)
    bad = 0
    with open(out / ("validation-dev.jsonl" if dev else "validation.jsonl"), "a", encoding="utf-8") as fh:
        for t in tasks:
            r = validate(t)
            fh.write(json.dumps(r) + "\n")
            fh.flush()
            print(("OK  " if r["valid"] else "BAD ") + t.id, r["seconds"], "s", "; ".join(r["problems"])[:500])
            bad += not r["valid"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
