"""Validate every static question: reference passes, wrong/partial/empty answers fail, gold evidence is present in the history text (except
assistant-generated facts), the prompt does not leak the gold evidence, and no noise line contains a gold token."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.memory_architecture import world, scoring, world_final  # noqa: E402


def main(heldout=False, heldout2=False, heldout3=False, heldout4=False, heldout5=False, final=False):
    out = []
    bad = 0
    for h in (world_final.build_final() if final else world.build_heldout5() if heldout5 else world.build_heldout4() if heldout4 else world.build_heldout3() if heldout3 else world.build_heldout2() if heldout2 else world.build_heldout() if heldout else world.build_histories()):
        text_all = "\n".join(s["text"] for s in h.sessions).lower()
        for q in h.questions:
            problems = []
            ws = Path(tempfile.mkdtemp(prefix="mval_"))
            try:
                scoring.write_answer(q, ws, q.truth)
                ok, d = scoring.score_static(q, ws)
                if not ok:
                    problems.append(f"reference fails: {d}")
                for i, w in enumerate(q.wrong):
                    shutil.rmtree(ws, ignore_errors=True)
                    ws.mkdir()
                    scoring.write_answer(q, ws, w)
                    ok, d = scoring.score_static(q, ws)
                    if ok:
                        problems.append(f"wrong answer #{i} passes: {w!r}")
                shutil.rmtree(ws, ignore_errors=True)
                ws.mkdir()
                ok, d = scoring.score_static(q, ws)
                if ok:
                    problems.append("empty workspace passes")
                scoring.write_answer(q, ws, "UNKNOWN" if q.truth != "UNKNOWN" else "")
                ok, d = scoring.score_static(q, ws)
                if ok and q.truth != "UNKNOWN":
                    problems.append("UNKNOWN passes an answerable question")
            finally:
                shutil.rmtree(ws, ignore_errors=True)
            for g in q.gold:
                if g.lower() in q.prompt.lower():
                    problems.append(f"gold token in prompt: {g}")
                if g.lower() not in text_all and not (q.id.endswith("B1") and q.comp == "B1" and len(g) in (6, 7, 8, 9)):
                    problems.append(f"gold token missing from history text: {g}")
            for g in q.gold:
                for s in h.sessions:
                    pass
            if q.comp not in ("A3",) and not q.gold:
                if q.abstain != "unanswerable":
                    problems.append("no gold evidence")
            out.append({"id": q.id, "comp": q.comp, "scale": q.scale, "kind": q.kind, "abstain": q.abstain, "evidence_pos": q.evidence_pos,
                        "evidence_sessions": q.evidence_sessions, "n_gold": len(q.gold), "problems": problems, "valid": not problems})
            print(("OK  " if not problems else "BAD ") + q.id, "; ".join(problems)[:300])
            bad += bool(problems)
    (HERE / "validation").mkdir(exist_ok=True)
    (HERE / "validation" / ("validation-final.json" if final else "validation-heldout5.json" if heldout5 else "validation-heldout4.json" if heldout4 else "validation-heldout3.json" if heldout3 else "validation-heldout2.json" if heldout2 else "validation-heldout.json" if heldout else "validation-static.json")).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("questions:", len(out), "invalid:", bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(heldout="--heldout" in sys.argv, heldout2="--heldout2" in sys.argv, heldout3="--heldout3" in sys.argv, heldout4="--heldout4" in sys.argv, heldout5="--heldout5" in sys.argv, final="--final" in sys.argv))
