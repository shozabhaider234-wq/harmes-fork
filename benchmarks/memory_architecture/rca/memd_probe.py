"""Start a throwaway memd daemon on a COPY of a preserved benchmark profile and expose a client.
Never touches the original profile; stops only the process it started."""
import subprocess, time, json, sys, contextlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "memd"))
from memd.clients.python.memory_client import MemdClient  # noqa: E402

PROFILE = Path("C:/Users/bench/AppData/Local/Temp/rca/Bprof")
PIPE = "rca-probe-1"


@contextlib.contextmanager
def daemon(profile=PROFILE, pipe=PIPE):
    root = profile / "memd"
    cur = json.loads((root / "model.json").read_text())
    args = [str(root / "memd.exe"), "--pipe", pipe, "--store", str(root / cur["store"]),
            "--model-dir", str(root / cur["model_dir"]), "--model-revision", cur["revision"],
            "--ort-dylib", str(root / "lib" / "onnxruntime.dll")]
    p = subprocess.Popen(args, cwd=str(root), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                with MemdClient(pipe_name=pipe, timeout=1) as c:
                    c.ping(); break
            except Exception:
                time.sleep(0.2)
        yield lambda: MemdClient(pipe_name=pipe, timeout=30)
    finally:
        p.terminate()
