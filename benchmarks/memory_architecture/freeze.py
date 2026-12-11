"""Freeze the benchmark: sha256 of every source file that defines fixtures/scorers/runner/instrumentation + a manifest of all objectives
(ids, competency, scale, difficulty, abstention type, gold-token counts, evidence positions). Run once before the scored runs; the
manifest is committed so any later change is detectable."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.memory_architecture import world, suite_a2, suite_c  # noqa: E402

FILES = ["world.py", "scoring.py", "suite_a2.py", "suite_c.py", "jobs.py", "runner.py", "analyze.py", "validate_static.py", "validate_suite.py", "tap/sitecustomize.py",
         "../complete_architecture/common.py", "../complete_architecture/runner.py", "../complete_architecture/tasks/base.py", "../complete_architecture/tasks/t_workflows.py", "../complete_architecture/tap/sitecustomize.py"]


def sha(p):
    return hashlib.sha256((HERE / p).read_bytes()).hexdigest()


def git(*a, cwd):
    return subprocess.run(["git", "-c", f"safe.directory={cwd.as_posix()}", "-C", str(cwd), *a], capture_output=True, text=True).stdout.strip()


def main():
    qs = []
    for h in world.build_histories():
        for q in h.questions:
            qs.append({"id": q.id, "history": h.id, "scale": q.scale, "comp": q.comp, "suite": q.suite, "kind": q.kind, "difficulty": q.difficulty, "abstain": q.abstain, "n_gold_tokens": len(q.gold),
                       "evidence_pos": q.evidence_pos, "evidence_sessions": q.evidence_sessions, "prompt_sha256": hashlib.sha256(q.prompt.encode()).hexdigest(), "truth_sha256": hashlib.sha256(json.dumps(q.truth, sort_keys=True).encode()).hexdigest()})
    hist = [{"id": h.id, "scale": h.scale, "sessions": len(h.sessions), "history_tokens_est": h.history_tokens_est, "text_sha256": hashlib.sha256("\n".join(s["text"] for s in h.sessions).encode()).hexdigest()} for h in world.build_histories()]
    man = {"fork_head": git("rev-parse", "HEAD", cwd=HERE.parents[1]), "baseline_head": git("rev-parse", "HEAD", cwd=Path(r"E:\AI_Project_Sem3\hermes-baseline")),
           "files": {f: sha(f) for f in FILES}, "histories": hist, "static_questions": qs,
           "a2_tasks": [{"id": t.id, "theme": t.theme} for t in suite_a2.A2_TASKS],
           "workflows": [{"id": w.id, "title": w.title, "objectives": [{"id": o.id, "kind": o.kind, "applicable": o.applicable} for o in w.objectives]} for w in suite_c.WORKFLOWS]}
    (HERE / "MANIFEST.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    print("frozen:", len(qs), "static questions,", len(suite_a2.A2_TASKS), "a2 tasks,", len(suite_c.WORKFLOWS), "workflows")


if __name__ == "__main__":
    main()
