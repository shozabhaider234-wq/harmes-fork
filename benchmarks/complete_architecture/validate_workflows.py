"""Validate continual workflows: for every objective in order, the CURRENT state must fail it, and applying its reference must pass it
(the reference of objective k is applied on top of the state left by objectives 1..k-1, exactly as an agent's work accumulates)."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.complete_architecture import tasks as T  # noqa: E402


def main():
    pats = sys.argv[1:]
    bad = 0
    out = HERE / "validation"
    out.mkdir(exist_ok=True)
    with open(out / "validation-workflows.jsonl", "a", encoding="utf-8") as fh:
        for wf in T.workflows():
            if pats and not any(p in wf.id for p in pats):
                continue
            ws = Path(tempfile.mkdtemp(prefix="cxwf_"))
            svc = wf.service() if wf.service else None
            port = svc.port if svc else None
            rec = {"workflow": wf.id, "objectives": [], "problems": []}
            try:
                wf.setup(ws, port)
                for ob in wf.objectives:
                    pre, d0 = ob.score(ws)
                    if pre:
                        rec["problems"].append(f"{ob.id}: passes before its reference is applied ({d0})")
                    ob.reference(ws, port)
                    post, d1 = ob.score(ws)
                    if not post:
                        rec["problems"].append(f"{ob.id}: reference fails: {d1}")
                    rec["objectives"].append({"id": ob.id, "kind": ob.kind, "fails_before": not pre, "reference_passes": post})
                    prompt = ob.prompt(port) if callable(ob.prompt) else ob.prompt
                    rec["objectives"][-1]["prompt_chars"] = len(prompt)
            except Exception as exc:
                import traceback
                rec["problems"].append("exception: " + traceback.format_exc()[-500:])
            finally:
                if svc:
                    svc.stop()
                shutil.rmtree(ws, ignore_errors=True)
            rec["valid"] = not rec["problems"] and len(wf.objectives) == 6
            fh.write(json.dumps(rec) + "\n")
            print(("OK  " if rec["valid"] else "BAD ") + wf.id, "; ".join(rec["problems"])[:600])
            bad += not rec["valid"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
