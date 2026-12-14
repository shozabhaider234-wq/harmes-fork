"""Provider setup installs the local runtime and selects safe defaults."""
import json
from pathlib import Path

import pytest

from memd.clients.python.hermes_bridge import MemdMemoryProvider


@pytest.mark.platforms("windows")
def test_setup_installs_runtime_and_uses_defaults(tmp_path, monkeypatch):
    source = tmp_path / "checkout" / "memd"
    (source / "target-gnu" / "release").mkdir(parents=True)
    (source / "Cargo.toml").write_text("[workspace]\n", encoding="utf-8")
    (source / "target-gnu" / "release" / "memd.exe").write_bytes(b"daemon")
    model = source / "models" / "all-MiniLM-L6-v2"
    model.mkdir(parents=True)
    (model / "config.json").write_text("{}", encoding="utf-8")
    runtime = source / "onnxruntime" / "onnxruntime-win-x64-1.31.1" / "lib"
    runtime.mkdir(parents=True)
    (runtime / "onnxruntime.dll").write_bytes(b"runtime")
    monkeypatch.chdir(source.parent)

    home = tmp_path / "profile"
    home.mkdir()
    (home / "memd.json").write_bytes(
        b"\xef\xbb\xbf" + json.dumps({"endpoint": "pipe:custom", "namespace": "existing", "top_k": 5,
                                      "store_path": str(tmp_path / "existing.db"), "decoupled_storage": True,
                                      "search_note_asks_only": True, "semantic_storage_chars": 240_000}).encode()
    )
    config = {"memory": {"nudge_interval": 2}}
    saved = {}
    import hermes_cli.config as hermes_config
    monkeypatch.setattr(hermes_config, "save_config", lambda value: saved.update(value))
    monkeypatch.setattr(MemdMemoryProvider, "_build_daemon", staticmethod(lambda _source: source / "target-gnu" / "release" / "memd.exe"))
    MemdMemoryProvider().post_setup(home, config)

    stored = json.loads((home / "memd.json").read_text(encoding="utf-8"))
    assert stored["endpoint"] == "pipe:custom"
    assert stored["namespace"] == "existing"
    assert stored["top_k"] == 5
    assert stored["decoupled_storage"] is True
    assert stored["search_note_asks_only"] is True
    assert stored["semantic_storage_chars"] == 240_000
    # An old store_path survives only as the place to move data from.
    assert stored["store_path"] == str(tmp_path / "existing.db")
    assert not (home / "memd.json").read_bytes().startswith(b"\xef\xbb\xbf")
    assert not {"daemon_path", "model_dir", "ort_dylib"} & set(stored)
    assert not {"daemon_path", "model_dir", "ort_dylib", "store_path"} & set(config["memory"]["hermes-memd"])
    assert (home / "memd" / "memd.exe").read_bytes() == b"daemon"
    assert (home / "memd" / "models" / "all-MiniLM-L6-v2" / "config.json").exists()
    assert (home / "memd" / "lib" / "onnxruntime.dll").read_bytes() == b"runtime"

    # A fresh install saves no location at all.
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    MemdMemoryProvider().post_setup(fresh, {})
    assert not {"endpoint", "daemon_path", "model_dir", "ort_dylib", "store_path"} & set(
        json.loads((fresh / "memd.json").read_text(encoding="utf-8")))
    assert config["memory"]["provider"] == "hermes-memd"
    assert config["memory"]["nudge_interval"] == 2
    assert saved["memory"]["provider"] == "hermes-memd"


@pytest.mark.platforms("windows")
def test_provider_starts_installed_daemon_when_pipe_is_down(tmp_path, monkeypatch):
    import memd.clients.python.hermes_bridge as bridge

    home = tmp_path / "profile"
    binary = home / "memd" / "memd.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"daemon")
    (home / "memd" / "models" / "all-MiniLM-L6-v2").mkdir(parents=True)
    calls = []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def require_compatible(self):
            if calls.count("offline") < 2:
                calls.append("offline")
                raise OSError("pipe is not listening")
            calls.append("online")

    monkeypatch.setattr(bridge, "MemdClient", Client)
    monkeypatch.setattr(bridge.subprocess, "Popen", lambda args, **kwargs: calls.append((args, kwargs)))
    MemdMemoryProvider()._ensure_daemon(home, {"endpoint": "pipe:hermes-memd-test-only"})

    assert calls[0] == "offline"
    launch = next(call for call in calls if isinstance(call, tuple))
    assert launch[0][:3] == [str(binary), "--pipe", "hermes-memd-test-only"]
    assert calls[-1] == "online"


def test_failed_setup_is_retried_once_per_rebuild_and_tool_call(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    provider = MemdMemoryProvider({"endpoint": "tcp:127.0.0.1:9"})
    attempts = []

    def _fail(*_args):
        attempts.append(1)
        raise RuntimeError("memd did not become ready")

    monkeypatch.setattr(provider, "_ensure_daemon", _fail)
    monkeypatch.setattr(provider, "search_sessions", lambda _query, **_kw: [])
    history = {"action": "history", "query": "q"}
    with pytest.raises(RuntimeError):
        provider.initialize("s", hermes_home=str(tmp_path))
    with pytest.raises(RuntimeError, match="did not become ready"):
        provider.build_initial_context()
    assert len(attempts) == 2
    assert json.loads(provider.handle_tool_call("memd_memory", history))["results"] == []
    assert len(attempts) == 3
    monkeypatch.setattr(provider, "_ensure_daemon", lambda *_args: attempts.append(1))
    for _ in range(2):
        provider.handle_tool_call("memd_memory", history)
    assert len(attempts) == 4


def test_waiting_for_a_started_daemon_has_an_overall_time_limit(tmp_path, monkeypatch):
    import memd.clients.python.hermes_bridge as bridge

    clock = [0.0]

    class Hangs:
        def __init__(self, **kwargs):
            self.timeout = kwargs.get("timeout", 5.0)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def require_compatible(self):
            clock[0] += self.timeout
            raise TimeoutError("memd pipe I/O timed out")

    monkeypatch.setattr(bridge, "MemdClient", Hangs)
    monkeypatch.setattr(bridge.subprocess, "Popen", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(bridge.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(bridge.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    (tmp_path / "memd" / "models" / "all-MiniLM-L6-v2").mkdir(parents=True)
    (tmp_path / "memd" / ("memd.exe" if bridge.os.name == "nt" else "memd")).write_bytes(b"daemon")

    with pytest.raises(RuntimeError, match="did not become ready"):
        MemdMemoryProvider()._ensure_daemon(tmp_path, {"endpoint": "tcp:127.0.0.1:9"})

    assert clock[0] < 30
