"""Validate A2 tasks and arena workflows: the unsolved state fails, the reference passes, wrong variants fail."""
import json
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.memory_architecture import suite_a2, suite_c  # noqa: E402


def val_a2():
    out = []
    for t in suite_a2.A2_TASKS:
        rec = {"task": t.id, "problems": []}
        try:
            svc = t.service() if t.service else None
            port = svc.port if svc else None
            # experience side: unsolved fails its check, the correct experience passes (when the task has a correction)
            wsx = Path(tempfile.mkdtemp(prefix="a2x_"))
            t.exp_setup(wsx, svc)
            ok0, d0 = t.exp_check(wsx, svc)
            if ok0 and t.id != "A2-5":
                rec["problems"].append("experience check passes on the unsolved state")
            # eval: start fails
            ws = Path(tempfile.mkdtemp(prefix="a2e_"))
            t.eval_setup(ws, svc)
            if hasattr(svc, "_mark"):
                svc._mark = svc.oversize
            ok, d = t.eval_score(ws, svc)
            if ok:
                rec["problems"].append("eval passes on the unsolved state")
            t.reference(ws, svc)
            ok, d = t.eval_score(ws, svc)
            if not ok:
                rec["problems"].append(f"reference fails: {d}")
            for i, w in enumerate(t.wrong):
                svc2 = t.service() if t.service else None
                ws2 = Path(tempfile.mkdtemp(prefix="a2w_"))
                t.eval_setup(ws2, svc2)
                if hasattr(svc2, "_mark"):
                    svc2._mark = svc2.oversize
                w(ws2, svc2)
                okw, dw = t.eval_score(ws2, svc2)
                if okw:
                    rec["problems"].append(f"wrong variant #{i} passes")
                shutil.rmtree(ws2, ignore_errors=True)
                if svc2:
                    svc2.stop()
            for p in (ws, wsx):
                shutil.rmtree(p, ignore_errors=True)
            if svc:
                svc.stop()
        except Exception:
            rec["problems"].append("exception: " + traceback.format_exc()[-500:])
        rec["valid"] = not rec["problems"]
        out.append(rec)
        print(("OK  " if rec["valid"] else "BAD ") + t.id, "; ".join(rec["problems"])[:400])
    return out


def val_arena():
    out = []
    for wf in suite_c.WORKFLOWS:
        ws = Path(tempfile.mkdtemp(prefix="arena_"))
        svc = wf.service() if wf.service else None
        port = svc.port if svc else None
        rec = {"workflow": wf.id, "objectives": [], "problems": []}
        try:
            wf.setup(ws, port)
            for ob in wf.objectives:
                prompt = ob.prompt(port) if callable(ob.prompt) else ob.prompt
                pre, d0 = ob.score(ws)
                if pre:
                    rec["problems"].append(f"{ob.id}: passes before its reference ({d0})")
                ob.reference(ws, port)
                post, d1 = ob.score(ws)
                if not post:
                    rec["problems"].append(f"{ob.id}: reference fails: {d1}")
                rec["objectives"].append({"id": ob.id, "kind": ob.kind, "fails_before": not pre, "reference_passes": post, "prompt_chars": len(prompt)})
        except Exception:
            rec["problems"].append("exception: " + traceback.format_exc()[-600:])
        finally:
            if svc:
                svc.stop()
            shutil.rmtree(ws, ignore_errors=True)
        # wrong variants for planning workflow: each constraint violated in isolation must be caught
        if wf.id == "MA-W2":
            for n, ev in suite_c.EVENTS.items():
                good = suite_c._best_plan(ev)
                probes = [dict(good, start="09:00", end=f"{9 + int(ev['hours']):02d}:00") if ev["exact_start"] is None else dict(good, start="09:00", end="11:00"), dict(good, caterer="C4")]
                big = dict(good, room="R8", caterer="C3", speaker="S4")
                if suite_c.ROOMS["R8"][1] * ev["hours"] + suite_c.CATERERS["C3"][1] * ev["people"] + (900 if ev["speaker"] else 0) > ev["budget"]:
                    probes.append(big)                               # genuinely over budget
                if not ev["bellamy_ok"]:
                    probes.append(dict(good, caterer="C1"))
                if ev["floor_max"]:
                    probes.append(dict(good, room="R4"))
                for p in probes:
                    if p != good and not suite_c.plan_check(ev, p):
                        rec["problems"].append(f"event {n}: violating plan accepted: {p}")
        rec["valid"] = not rec["problems"] and len(wf.objectives) == 6
        out.append(rec)
        print(("OK  " if rec["valid"] else "BAD ") + wf.id, "; ".join(rec["problems"])[:600])
    return out


if __name__ == "__main__":
    which = sys.argv[1:] or ["a2", "arena"]
    res = {}
    if "a2" in which:
        res["a2"] = val_a2()
    if "arena" in which:
        res["arena"] = val_arena()
    (HERE / "validation").mkdir(exist_ok=True)
    (HERE / "validation" / "validation-suite.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    bad = sum(not r["valid"] for v in res.values() for r in v)
    print("invalid:", bad)
    sys.exit(1 if bad else 0)
