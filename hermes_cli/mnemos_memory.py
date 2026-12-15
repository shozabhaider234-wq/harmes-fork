"""Provision and check the installed Mnemos provider for the selected profile."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from hermes_cli.mnemos import PRODUCT


def _fill_missing(mapping, defaults):
    for key, value in defaults.items():
        if key not in mapping:
            mapping[key] = value
        elif isinstance(value, dict) and isinstance(mapping[key], dict):
            _fill_missing(mapping[key], value)


def prepare():
    from hermes_constants import get_hermes_home
    from pm.filesystem import lock_fd
    from scripts.mnemos_assets import verify_runtime

    source = Path(__file__).resolve().parents[1]
    runtime = source / "mnemos-runtime"
    root = Path(os.environ["MNEMOS_HOME"])
    home = get_hermes_home().resolve()
    if not home.is_relative_to(root):
        raise ValueError("The selected profile is outside MNEMOS_HOME.")
    verify_runtime(runtime)
    home.mkdir(parents=True, exist_ok=True)
    # A second process must attach after the first has published all profile files.
    with (home / ".mnemos-runtime.lock").open("a+b") as lock:
        if not lock_fd(lock.fileno(), wait=True, timeout=60):
            raise TimeoutError("Another process is preparing this profile's memory runtime.")
        _prepare_locked(source, runtime, home)


def _stop_windows_profile_daemon(binary):
    """Release files held by this profile's detached daemon during an upgrade."""
    import psutil

    executable = os.path.normcase(str(binary.resolve()))
    stopped = False
    for process in psutil.process_iter(["exe"]):
        try:
            path = process.info["exe"]
            if not path or os.path.normcase(str(Path(path).resolve())) != executable:
                continue
            process.terminate()
            process.wait(timeout=10)
            stopped = True
        except psutil.NoSuchProcess:
            continue
    return stopped


def _copy_runtime(source, target):
    from scripts.mnemos_assets import copy_if_changed

    files = [(file, target / file.name) for file in (source / "bin").iterdir()]
    files.extend((file, target / "lib" / file.name) for file in (source / "lib").iterdir())
    for bundled, installed in files:
        try:
            copy_if_changed(bundled, installed)
        except PermissionError as exc:
            if (os.name != "nt" or exc.winerror not in (5, 32)
                    or not _stop_windows_profile_daemon(target / "memd.exe")):
                raise
            copy_if_changed(bundled, installed)


def _prepare_locked(source, runtime, home):
    from hermes_cli.config import atomic_config_write, read_user_config_raw
    from memd.clients.python.hermes_bridge import MemdMemoryProvider
    from memd.clients.python.profile_storage import runtime_paths
    from scripts.mnemos_assets import MODEL_REVISION, copy_if_changed
    from utils import atomic_json_write
    import hermes_yaml as yaml

    plugin = home / "plugins" / "hermes-memd"
    for file in sorted((source / "memd/clients/python").iterdir()):
        if file.suffix in {".py", ".yaml"}:
            copy_if_changed(file, plugin / file.name)

    target = home / "memd"
    _copy_runtime(runtime, target)

    pointer = target / "model.json"
    bundled_model = f"models/{MODEL_REVISION}"
    installed_model = json.loads(pointer.read_text(encoding="utf-8")) if pointer.exists() else {}
    if installed_model.get("model_dir", bundled_model) == bundled_model:
        for file in (runtime / "model").iterdir():
            copy_if_changed(file, target / bundled_model / file.name)
    if not pointer.exists():
        atomic_json_write(pointer, {
            "model_dir": bundled_model, "revision": MODEL_REVISION,
            "store": "memories.db",
        })
    paths = runtime_paths(home)
    if not paths["ort_dylib"].is_file() or not (paths["model_dir"] / "model.onnx").is_file():
        raise ValueError("The active embedding installation is incomplete.")

    service_config = home / "memd.json"
    settings = json.loads(service_config.read_text(encoding="utf-8-sig")) if service_config.exists() else {}
    previous = settings.copy()
    defaults = json.loads((source / "memd/optimized/memd.json").read_text(encoding="utf-8"))
    _fill_missing(settings, defaults)
    if settings != previous:
        atomic_json_write(service_config, settings)

    defaults = yaml.safe_load((source / "memd/optimized/config.yaml").read_text(encoding="utf-8"))
    defaults["auth"] = {"adopt_external_logins": False}
    config_path = home / "config.yaml"
    config = read_user_config_raw(config_path)
    previous = copy.deepcopy(config)
    _fill_missing(config, defaults)
    if config["memory"]["provider"] != "hermes-memd":
        raise ValueError("Set memory.provider to hermes-memd in the active profile's config.yaml.")
    if config != previous:
        atomic_config_write(config_path, config)
    provider = MemdMemoryProvider()
    provider._ensure_daemon(home, provider._config(home))


def require_memory():
    try:
        prepare()
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        raise SystemExit(
            f"{PRODUCT} could not start persistent memory: {exc}\n"
            "Check the profile's logs/memd.log and reinstall the verified runtime if files are missing."
        ) from None
