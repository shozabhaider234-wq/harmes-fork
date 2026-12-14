"""Freeze the final comparison before any scored execution: checksums of every fixture, scorer, harness and instrumentation file, the exact
generated task data (histories, questions, truths, A2 data, arena data), the checkpoints and the binaries. Writes MANIFEST_FINAL.json and
fixtures_final/ (the complete task fixtures, kept for reproduction; they are never shown to an agent).
Usage: MA_FIXTURE_SALT=7000 python -m benchmarks.memory_architecture.freeze_final"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
os.environ["MA_FIXTURE_SALT"] = "7000"
from benchmarks.memory_architecture import final_guard, suite_a2, suite_c, world, world_final  # noqa: E402
from benchmarks.complete_architecture import common as C  # noqa: E402

FILES = ["world.py", "world_final.py", "scoring.py", "suite_a2.py", "suite_c.py", "jobs.py", "runner.py", "final_guard.py", "analyze.py", "validate_static.py", "validate_suite.py",
         "tap/sitecustomize.py", "../complete_architecture/common.py", "../complete_architecture/runner.py", "../complete_architecture/tasks/base.py",
         "../complete_architecture/tasks/t_workflows.py", "../complete_architecture/tap/sitecustomize.py"]


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_json(o) -> str:
    return sha_bytes(json.dumps(o, sort_keys=True, default=str).encode())


def git(*a, cwd=ROOT):
    return subprocess.run(["git", "-c", f"safe.directory={Path(cwd).as_posix()}", "-C", str(cwd), *a], capture_output=True, text=True).stdout.strip()


def main():
    out = HERE / "fixtures_final"
    out.mkdir(exist_ok=True)
    hist = []
    for h in world_final.build_final():
        data = {"id": h.id, "scale": h.scale, "sessions": h.sessions,
                "questions": [{"id": q.id, "comp": q.comp, "suite": q.suite, "kind": q.kind, "prompt": q.prompt, "truth": q.truth, "gold": q.gold, "distract": q.distract,
                               "difficulty": q.difficulty, "abstain": q.abstain, "evidence_pos": q.evidence_pos, "evidence_sessions": q.evidence_sessions} for q in h.questions]}
        (out / f"{h.id}.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
        hist.append({"id": h.id, "scale": h.scale, "sessions": len(h.sessions), "history_tokens_est": h.history_tokens_est, "sha256": sha_json(data),
                     "questions": [{"id": q["id"], "comp": q["comp"], "suite": q["suite"], "prompt_sha256": sha_json(q["prompt"]), "truth_sha256": sha_json(q["truth"])} for q in data["questions"]]})
    arena_data = {"hub": suite_c._hub_data() if hasattr(suite_c, "_hub_data") else None, "wiki": suite_c._wiki_model() if hasattr(suite_c, "_wiki_model") else None,
                  "unrelated": suite_c.c1_unrelated_files() if hasattr(suite_c, "c1_unrelated_files") else None}
    a2_data = {"a4_exp": suite_a2.A4_EXP, "a4_eval": suite_a2.A4_EVAL}
    (out / "a2_arena_generated_data.json").write_text(json.dumps({"a2": a2_data, "arena": arena_data}, indent=1, default=str), encoding="utf-8")
    daemon = C.MEMD_EXE
    manifest = {
        "frozen_at": subprocess.run(["python", "-c", "import datetime;print(datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'))"], capture_output=True, text=True).stdout.strip(),
        "architecture_checkpoint": git("rev-parse", f"{final_guard.TAG}^{{commit}}"), "architecture_tag": final_guard.TAG, "rollback_tag": "team-a-frozen-a59ebfd243",
        "harness_head": git("rev-parse", "HEAD"), "arm_a_source": git("rev-parse", "HEAD", cwd=r"E:\AI_Project_Sem3\hermes-baseline"), "model": C.MODEL, "provider": C.PROVIDER,
        "fixture_salt": int(os.environ["MA_FIXTURE_SALT"]), "environment_required": {"MA_DECOUPLED": "1", "MA_FIXTURE_SALT": "7000", "MA_MAIN_GUARD": "capacity", "MA_REVIEW_REQUEST": "lean"},
        "binaries": {"memd.exe": final_guard.sha(daemon), "memd-frozen.exe (rollback only)": final_guard.sha(C.MEMD_FROZEN_EXE), "onnxruntime.dll": final_guard.sha(C.ORT), "int8 model.onnx": C.INT8_SHA256},
        "files": {f: final_guard.sha(HERE / f) for f in FILES},
        "config_A": C.CONFIG_A, "config_B": C.CONFIG_B, "memd_json": json.loads((ROOT / "memd" / "optimized" / "memd.json").read_text(encoding="utf-8")),
        "static_histories": hist,
        "a2_tasks": [{"id": t.id, "theme": t.theme} for t in suite_a2.A2_TASKS], "a2_generated_data_sha256": sha_json(a2_data),
        "arena_workflows": [{"id": w.id, "title": w.title, "objectives": [{"id": o.id, "kind": o.kind, "applicable": o.applicable} for o in w.objectives]} for w in suite_c.WORKFLOWS],
        "arena_generated_data_sha256": sha_json(arena_data),
        "objectives_per_arm_per_repetition": {"A (MemoryAgentBench-inspired)": "18 static (A1,A3,A4 x 6 histories) + 6 test-time-learning (A2)", "B (LongMemEval-inspired)": "30 static (B1-B5 x 6 histories)",
                                             "C (MemoryArena-inspired)": "24 (4 workflows x 6 objectives)", "total": 78},
        "provenance": {"static": "fresh sealed histories S1-S6 (seeds 3101-3106; generators and variants of the development histories H1-H6, new entities, values and layout)",
                       "a2_and_arena": "development fixtures, re-seeded with MA_FIXTURE_SALT=7000 where the generators take a seed (A2-4 data rows, arena hub/wiki/unrelated-file data); task designs and hidden rules are those of the development tasks",
                       "earlier_results": "never reused: every cell of the final comparison runs on both arms at the final checkpoints"},
    }
    (HERE / "MANIFEST_FINAL.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print("frozen:", len(hist), "histories,", sum(len(h["questions"]) for h in hist), "static objectives,", len(manifest["a2_tasks"]), "A2 tasks,", sum(len(w["objectives"]) for w in manifest["arena_workflows"]), "arena objectives")


main()
