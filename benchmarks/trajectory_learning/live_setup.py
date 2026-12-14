"""Create an isolated Hermes profile for the live test (fork venv, hermes-memd plugin, trajectory learning on).

usage: python live_setup.py <home> [learn|control]
The Codex login is copied into the throwaway home for the run and must be deleted afterwards (live_cleanup).
"""
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "memd" / "clients" / "python"
MEMD = ROOT / "memd" / "target-gnu" / "release" / "memd.exe"
MODEL_DIR = ROOT / "memd" / "models" / "all-MiniLM-L6-v2"
ORT = ROOT / "memd" / "onnxruntime" / "onnxruntime-win-x64-1.31.1" / "lib" / "onnxruntime.dll"
REAL_HOME = Path(os.environ["LOCALAPPDATA"]) / "hermes"


def config(mode):
    if mode == "baseline":
        return "model:\n  provider: openai-codex\n  default: gpt-6-luna\nagent:\n  max_turns: 30\n"
    traj = ("    trajectory:\n      enabled: true\n      triggers:\n        periodic_turns: 2\n        session_end: true\n"
            + ("      single_turn_signal_gate: false\n" if mode == "learn_nogate" else "")
            if mode in ("learn", "learn_nogate") else "")
    head = ("model:\n  provider: openai-codex\n  default: gpt-6-luna\nagent:\n  max_turns: 30\n"
            "memory:\n  provider: hermes-memd\n  memory_char_limit: 200000\n")
    if mode in ("learn", "learn_nogate"):
        return head + "learning:\n  provider: prime\n  prime:\n    enabled: true\n    scope: global\n" + traj
    return head + "learning:\n  provider: none\n"


def main(home, mode):
    home = Path(home)
    home.mkdir(parents=True)
    for sub in ("runtime", "logs"):
        (home / sub).mkdir()
    (home / "config.yaml").write_text(config(mode), encoding="utf-8")
    if mode == "baseline":
        shutil.copy2(REAL_HOME / "auth.json", home / "auth.json")
        print("ready", home)
        return
    shutil.copytree(PLUGIN, home / "plugins" / "hermes-memd", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    runtime = home / "memd"
    (runtime / "lib").mkdir(parents=True)
    shutil.copy2(MEMD, runtime / "memd.exe")
    shutil.copy2(ORT, runtime / "lib" / "onnxruntime.dll")
    shutil.copytree(MODEL_DIR, runtime / "models" / "all-MiniLM-L6-v2")
    memd = {"endpoint": f"pipe:hermes-live-{uuid.uuid4().hex[:10]}", "namespace": "hermes", "top_k": 10, "token_budget": 1200,
            "safe_available_tokens": 1200, "detail_budgets": {"brief": 300, "normal": 700, "deep": 1000, "exhaustive": 1200},
            "minimum_utility_per_token": 0.0, "daemon_path": str(runtime / "memd.exe"), "model_dir": str(runtime / "models" / "all-MiniLM-L6-v2"),
            "store_path": str(runtime / "memories.db"), "ort_dylib": str(runtime / "lib" / "onnxruntime.dll")}
    (home / "memd.json").write_text(json.dumps(memd, indent=2), encoding="utf-8")
    shutil.copy2(REAL_HOME / "auth.json", home / "auth.json")
    print("ready", home)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "learn")
