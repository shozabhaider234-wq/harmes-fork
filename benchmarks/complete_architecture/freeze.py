"""Write MANIFEST.json: task list + sha256 of every benchmark source file + architecture checkpoints. Run before a scored stage; the
analysis refuses to report if the checksums of the files named in a stage's meta.json no longer match."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from benchmarks.complete_architecture import tasks as T  # noqa: E402


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def head(path):
    return subprocess.run(["git", "-c", f"safe.directory={Path(path).as_posix()}", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def main(which="independent"):
    files = sorted(p for p in HERE.rglob("*.py") if "results" not in p.parts and "__pycache__" not in p.parts)
    man = {"scope": which, "files": {str(p.relative_to(HERE)).replace("\\", "/"): sha(p) for p in files},
           "fork_head": head(HERE.parents[1]), "baseline_head": head(r"E:\AI_Project_Sem3\hermes-baseline"),
           "tasks": [{"id": t.id, "category": t.category, "difficulty": t.difficulty, "budget_s": t.budget_s, "prompt_sha256": hashlib.sha256(t.prompt.encode()).hexdigest(),
                      "prelude_sessions": len(t.prelude)} for t in (T.all_tasks() if which == "independent" else [])]}
    if which == "continual":
        man["workflows"] = [{"id": w.id, "objectives": [{"id": o.id, "kind": o.kind, "budget_s": o.budget_s} for o in w.objectives]} for w in T.workflows()]
    out = HERE / f"MANIFEST-{which}.json"
    out.write_text(json.dumps(man, indent=1), encoding="utf-8")
    print(out, len(man["files"]), "files", len(man.get("tasks", [])), "tasks")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "independent")
