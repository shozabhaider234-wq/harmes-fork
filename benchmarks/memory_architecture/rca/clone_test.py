"""Reproduce the profile-clone defect: copy a preserved B base profile to a NEW path (exactly what the benchmark
runner does per question) and call the real MemdMemoryProvider.recall from it. Usage (fork venv):
  python -m benchmarks.memory_architecture.rca.clone_test <src_profile> <dst_profile> "<query>"
"""
import os, shutil, sys, json, sqlite3, glob
from pathlib import Path

src, dst, query = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
if dst.resolve() != src.resolve():   # dst == src exercises the un-cloned path (control)
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("*.lock", "auth.json", "auth.lock"))
os.environ["HERMES_HOME"] = str(dst)
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from memd.clients.python.hermes_bridge import MemdMemoryProvider, profile_identity  # noqa: E402

print("identity(copy)=", profile_identity(dst)[:16], " identity(source)=", profile_identity(src)[:16])
db = glob.glob(str(dst / "memd" / "memories-*.db"))[0]
print("namespaces stored:", sqlite3.connect(db).execute("select namespace,count(*) from memories group by 1").fetchall())
p = MemdMemoryProvider()
p.initialize("rca-test-session", hermes_home=str(dst))
import time; time.sleep(3)
out = p.handle_tool_call("memd_memory", {"action": "recall", "query": query, "detail": "normal"})
print("RECALL:", out[:700])
print("namespaces after:", sqlite3.connect(db).execute("select namespace,count(*) from memories group by 1").fetchall())
