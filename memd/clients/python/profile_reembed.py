"""``hermes memd reembed``: move this profile's records to another embedding model.

Run by the user, with the profile's daemon stopped. The daemon builds a complete new database beside
the current one under an exclusive lock, switches ``memd/model.json`` to it and retires the old one.
Nothing is deleted. A failure before the switch leaves the profile as it was.
"""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess

from . import hermes_bridge, profile_storage

MODEL_FILES = ("model.onnx", "tokenizer.json", "config.json", "special_tokens_map.json", "tokenizer_config.json")


class ReembedError(RuntimeError):
    """A precondition or the rebuild failed; the message never carries memory contents."""


def _digest(model_dir):
    with (Path(model_dir) / "model.onnx").open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _running(config):
    try:
        with hermes_bridge.MemdClient(**hermes_bridge.endpoint_options(config["endpoint"]), timeout=1) as client:
            client.ping()
        return True
    except Exception:
        return False


def _install(model_dir, destination):
    """Copy the model into the profile, complete or not at all."""
    if destination.is_dir() and _digest(destination) == _digest(model_dir):
        return
    staging = destination.with_name(destination.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for name in MODEL_FILES:
        shutil.copy2(Path(model_dir) / name, staging / name)
    staging.rename(destination)


def _plan(home, model_dir):
    saved = Path(home) / "memd.json"
    raw = json.loads(saved.read_text(encoding="utf-8-sig")) if saved.is_file() else {}
    if raw.get("endpoint") and not profile_storage.is_saved_default(raw["endpoint"]):
        raise ReembedError("memd.json names its own endpoint, which may serve another database")
    paths = profile_storage.runtime_paths(home)
    if not paths["binary"].is_file() or not paths["store"].is_file():
        raise ReembedError("this profile has no installed memd daemon and database")
    missing = [name for name in MODEL_FILES if not (Path(model_dir) / name).is_file()]
    if missing:
        raise ReembedError(f"{model_dir} is missing {', '.join(missing)}")
    digest = _digest(model_dir)
    if paths["model_dir"].joinpath("model.onnx").is_file() and _digest(paths["model_dir"]) == digest:
        raise ReembedError("this profile already uses that model")
    config = hermes_bridge.MemdMemoryProvider({})._config(home)
    if _running(config):
        raise ReembedError("this profile's memd daemon is running; stop it (and any Hermes using it) first")
    with closing(sqlite3.connect(paths["store"].resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        records = db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    return paths, f"sha256-{digest[:16]}", records


def reembed(home, model_dir, *, apply=False, backend=None):
    """Returns the exit code. ``backend`` replaces the daemon's model arguments (tests)."""
    try:
        paths, revision, records = _plan(home, model_dir)
        root = Path(home) / "memd"
        destination = root / "models" / revision
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        current = {"model_dir": f"models/{revision}", "revision": revision, "store": f"memories-{revision}-{stamp}.db"}
        print(f"{records} records in {paths['store'].name} would be re-embedded with {revision}.")
        if not apply:
            print("Dry run: nothing was changed. Add --apply to do it.")
            return 0
        _install(model_dir, destination)
        arguments = backend or ["--model-dir", str(destination), "--model-revision", revision]
        if not backend and paths["ort_dylib"].is_file():
            arguments += ["--ort-dylib", str(paths["ort_dylib"])]
        done = subprocess.run(
            [str(paths["binary"]), "--reembed", str(paths["store"]), "--target", str(root / current["store"]),
             "--pointer", str(root / profile_storage.POINTER), "--pointer-json", json.dumps(current), *arguments],
            capture_output=True, text=True, cwd=str(paths["binary"].parent))
        if done.returncode:
            reason = (done.stderr.strip().splitlines() or ["no reason given"])[-1][:300]
            raise ReembedError(f"the daemon could not re-embed: {reason}")
        written = json.loads(done.stdout.strip().splitlines()[-1])["records"]
        print(f"Re-embedded {written} records. This profile now uses {root / current['store']}.")
        print(f"The previous database is kept, retired, at {paths['store']}.")
        print(f"To go back without losing later writes, run reembed again with: {paths['model_dir']}")
        return 0
    except (ReembedError, OSError, ValueError, sqlite3.Error) as error:
        print(f"memd reembed stopped: {error}")
        return 1
