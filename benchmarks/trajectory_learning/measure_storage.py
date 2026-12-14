"""Storage and retrieval-latency micro-measurements (no model calls)."""
import json, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from memd.clients.python.prime_learning import PrimeLearner
from memd.clients.python.learning_db import LearningDB
from memd.clients.python.learning_jobs import LearningJobs
from memd.clients.python.procedure_store import ProcedureStore
from memd.clients.python import procedure_context as pctx

N = 200
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    legacy = PrimeLearner(d / "prime.json")
    for i in range(N):  # a turn with a 1.5k-char answer, 1.2k-char task and 3 tool excerpts, as capture_turn stores
        legacy.observe({"experience_id": f"e{i}", "task_id": f"t{i}", "session_id": "s", "task_instructions": "x" * 1200,
                        "final_response": "y" * 1500, "objective_outcome": None,
                        "evidence": {"tools": [{"tool_call_id": f"c{k}", "tool": "terminal", "args": "a" * 160, "status": "ok", "result": "r" * 280} for k in range(3)]}})
    jobs = LearningJobs(LearningDB(d / "learning.db"))
    for i in range(N):
        jobs.record_experience("s", "global", i * 4 + 1, i * 4 + 4, signals={"tool_failures": 0, "tool_calls": 3, "turn_status": "completed"})
    legacy_bytes, refs_bytes = (d / "prime.json").stat().st_size, (d / "learning.db").stat().st_size
    store = ProcedureStore(LearningDB(d / "p.db"))
    for i in range(500):
        store.insert(scope="global", title=f"Procedure {i} topic{i % 40}", guidance=f"Do step{i} carefully with tool{i % 17} and check result{i % 23}.",
                     conditions=[f"task involves topic{i % 40} and tool{i % 17}"], state="active", validation_level=2, confidence=0.8)
    t = time.perf_counter()
    for _ in range(20):
        pctx.procedure_context(store, "please handle topic7 using tool3 and check result4", ["global"])
    latency = (time.perf_counter() - t) / 20 * 1000
    print(json.dumps({"turns": N, "prime_json_bytes": legacy_bytes, "experience_refs_db_bytes": refs_bytes,
                      "bytes_per_turn_legacy": legacy_bytes // N, "bytes_per_turn_refs": refs_bytes // N,
                      "retrieval_ms_500_active_procedures": round(latency, 1)}))
