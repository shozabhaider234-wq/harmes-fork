"""Shared helpers for the memory-retrieval root-cause analysis (offline; reads preserved benchmark artefacts only)."""
import glob, json, sqlite3
from pathlib import Path
from benchmarks.memory_architecture import world as W

RES = Path(__file__).resolve().parents[1] / "results"
TMP = Path("C:/Users/bench/AppData/Local/Temp/rca")


def history(hid):
    return {h.id: h for h in W.build_histories()}[hid]


def memd_db():
    return sqlite3.connect(glob.glob(str(TMP / "memories-*.db"))[0])


def rows(stage="rep1-static"):
    return [json.loads(l) for l in open(RES / stage / "rows.jsonl", encoding="utf-8")]
