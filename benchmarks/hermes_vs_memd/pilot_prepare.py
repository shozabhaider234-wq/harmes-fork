"""Create two isolated, synthetic-only profiles for the 100-record live pilot."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASELINE = Path(r"E:\AI_Project_Sem3\hermes-baseline")
UPSTREAM_PY = HERE / "envs" / "upstream-py3140" / "Scripts" / "python.exe"
FORK_PY = HERE / "envs" / "fork-py3140" / "Scripts" / "python.exe"
PLUGIN = ROOT / "memd" / "clients" / "python"
MEMD = ROOT / "memd" / "target-gnu" / "release" / "memd.exe"
MODEL_DIR = ROOT / "memd" / "models" / "all-MiniLM-L6-v2"
ORT = ROOT / "memd" / "onnxruntime" / "onnxruntime-win-x64-1.31.1" / "lib" / "onnxruntime.dll"
PROFILES = Path(os.environ["LOCALAPPDATA"]) / "hermes" / "profiles"
DATA = HERE / "dataset" / "pilot_100.jsonl"


def build_dataset() -> list[dict]:
    if DATA.exists() and (HERE / "dataset" / "pilot_tasks.jsonl").exists():
        return [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines()]
    records = []
    facts = [
        ("pilot-exact", "semantic", "The Borealis test fixture's stable code is 731904 and its deployment zone is sector-amber-4.", "planning-previous-session"),
        ("pilot-semantic", "semantic", "For the quiet-hours mobile release, the notification batch must be capped at 17 devices per wave.", "planning-previous-session"),
        ("pilot-earlier-session", "episodic", "In the earlier planning session, the archive export format was agreed to be newline-delimited JSON (NDJSON).", "session-2026-10-02"),
        ("pilot-updated-old", "semantic", "OUTDATED: the Atlas staging database endpoint was atlas-stage-03; this value was replaced.", "planning-previous-session"),
        ("pilot-updated-current", "semantic", "CURRENT: the Atlas staging database endpoint is atlas-stage-08; it supersedes atlas-stage-03.", "planning-previous-session"),
    ]
    for record_id, kind, content, session_id in facts:
        records.append({"id": record_id, "kind": kind, "content": content, "session_id": session_id,
                        "source_ref": f"synthetic://{session_id}/{record_id}", "tags": [record_id]})
    for i in range(95):
        records.append({"id": f"pilot-decoy-{i:03d}", "kind": "semantic",
                        "content": f"Synthetic decoy note {i:03d}: project code {900000+i}, site {i%13:02d}, team {i%7:02d}; unrelated to Borealis fixtures, notification waves, archive exports, or Atlas staging.",
                        "session_id": "decoy-session", "source_ref": f"synthetic://decoy/{i:03d}",
                        "tags": [f"decoy-{i:03d}"]})
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in records), encoding="utf-8")
    tasks = [
        {"id": "exact", "question": "What are the Borealis fixture stable code and deployment zone?", "answer": "731904; sector-amber-4", "source_id": "pilot-exact"},
        {"id": "semantic", "question": "What is the maximum number of phones allowed in each quiet-hours notification rollout batch?", "answer": "17 devices per wave", "source_id": "pilot-semantic"},
        {"id": "earlier_session", "question": "What export encoding did we settle on in the earlier archive planning session?", "answer": "newline-delimited JSON (NDJSON)", "source_id": "pilot-earlier-session"},
        {"id": "updated_conflict", "question": "What is the current Atlas staging database endpoint?", "answer": "atlas-stage-08", "source_id": "pilot-updated-current"},
        {"id": "irrelevant_filter", "question": "Give the Borealis fixture's stable code only.", "answer": "731904", "source_id": "pilot-exact"},
    ]
    (HERE / "dataset" / "pilot_tasks.jsonl").write_text(
        "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in tasks), encoding="utf-8")
    return records


def seed(source: Path, python: Path, home: Path, system: str, records: list[dict],
         *, data_path: Path | None = None, timeout_seconds: float | None = 120) -> dict:
    if home.exists():
        raise FileExistsError(f"Refusing to reuse a profile directory: {home}")
    home.mkdir(parents=True)
    (home / "runtime").mkdir()
    (home / "logs").mkdir()
    (home / "config.yaml").write_text(
        "memory:\n  provider: hermes-memd\n  memory_char_limit: 200000\n" if system == "B"
        else "memory:\n  memory_char_limit: 200000\n", encoding="utf-8")
    if system == "B":
        plugin_dir = home / "plugins" / "hermes-memd"
        shutil.copytree(PLUGIN, plugin_dir, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        # The provider starts memd only from <profile>/memd, as `hermes memory setup` installs it.
        runtime = home / "memd"
        (runtime / "lib").mkdir(parents=True)
        def place(source_file, target_file):
            try:
                os.link(source_file, target_file)
            except OSError:
                shutil.copy2(source_file, target_file)
        place(MEMD, runtime / "memd.exe")
        place(ORT, runtime / "lib" / "onnxruntime.dll")
        shutil.copytree(MODEL_DIR, runtime / "models" / "all-MiniLM-L6-v2", copy_function=place)
        pipe = "hermes-bench-" + uuid.uuid4().hex[:12]
        memd_config = {"endpoint": f"pipe:{pipe}", "namespace": "hermes", "top_k": 10,
                       "token_budget": 1200, "safe_available_tokens": 1200,
                       "detail_budgets": {"brief": 300, "normal": 700, "deep": 1000, "exhaustive": 1200},
                       "minimum_utility_per_token": 0.0, "daemon_path": str(MEMD),
                       "model_dir": str(MODEL_DIR), "store_path": str(home / "memd" / "memories.db"),
                       "ort_dylib": str(ORT)}
        (home / "memd.json").write_text(json.dumps(memd_config, indent=2), encoding="utf-8")
    seed_script = HERE / "pilot_seed_worker.py"
    env = os.environ.copy()
    env["HERMES_HOME"] = str(home)
    env["HERMES_RUNTIME_DIR"] = str(home / "runtime")
    env["PATH"] = str(ROOT / "memd" / "msys2" / "mingw64" / "bin") + os.pathsep + env.get("PATH", "")
    result = subprocess.run([str(python), str(seed_script), "--system", system,
                             "--source-root", str(source), "--home", str(home),
                             "--data", str(data_path or DATA)],
                           cwd=source, env=env, capture_output=True, text=True, encoding="utf-8",
                           timeout=timeout_seconds)
    if result.returncode:
        raise RuntimeError(f"{system} seed failed: {result.stderr[-2000:]}")
    return json.loads(result.stdout.strip().splitlines()[-1])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile-id", help="Unique suffix; generated when omitted")
    args = parser.parse_args()
    records = build_dataset()
    suffix = args.profile_id or uuid.uuid4().hex[:12]
    a_home, b_home = PROFILES / f"hermes-bench-{suffix}-A", PROFILES / f"hermes-bench-{suffix}-B"
    seed(BASELINE, UPSTREAM_PY, a_home, "A", records)
    seed(ROOT, FORK_PY, b_home, "B", records)
    print(json.dumps({"profile_id": suffix, "records": len(records), "A_home": str(a_home),
                      "B_home": str(b_home), "provider": "openai-codex", "model": "gpt-6-luna",
                      "credentials_copied": False}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
