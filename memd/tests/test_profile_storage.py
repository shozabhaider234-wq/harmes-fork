"""Per-profile memd storage (HER-24): derived locations and a non-destructive move of a profile's rows."""
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time

import pytest

import memd.clients.python.hermes_bridge as bridge
from hermes_constants import reset_hermes_home_override, set_hermes_home_override
from memd.clients.python.hermes_bridge import MemdClient, MemdMemoryProvider, profile_identity

BINARY = Path(os.environ.get("MEMD_BIN", str(
    Path(__file__).resolve().parents[1] / "target" / "debug" / ("memd.exe" if os.name == "nt" else "memd"))))


def _launch_args(home, config, monkeypatch):
    """Arguments the bridge would start the daemon with, without starting anything."""
    launches, pings = [], []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def require_compatible(self):
            pings.append(1)
            if not launches:
                raise OSError("not listening")

    monkeypatch.setattr(bridge, "MemdClient", Client)
    monkeypatch.setattr(bridge.subprocess, "Popen", lambda args, **_kwargs: launches.append(args))
    MemdMemoryProvider()._ensure_daemon(home, config)
    return launches[0]


@pytest.mark.parametrize("saved_endpoint", ["pipe:hermes-memd", "unix:{a}/memd/memd.sock",
                                            "pipe:hermes-memd-" + "0" * 64])
def test_locations_follow_the_home_even_in_a_clone_all_copy(tmp_path, monkeypatch, saved_endpoint):
    homes = {name: tmp_path / name for name in ("a", "b")}
    for home in homes.values():
        (home / "memd" / "models" / "all-MiniLM-L6-v2").mkdir(parents=True)
        (home / "memd" / ("memd.exe" if os.name == "nt" else "memd")).write_bytes(b"daemon")
    a = homes["a"]
    saved = {"endpoint": saved_endpoint.format(a=a.as_posix()), "store_path": str(a / "memd" / "memories.db"),
             "daemon_path": str(a / "memd" / "memd.exe"), "model_dir": str(a / "memd" / "models"),
             "ort_dylib": str(a / "memd" / "lib" / "onnxruntime.dll")}
    for home in homes.values():  # clone-all copies memd.json verbatim
        (home / "memd.json").write_text(json.dumps(saved), encoding="utf-8")
    provider = MemdMemoryProvider()
    endpoints = {name: provider._config(home)["endpoint"] for name, home in homes.items()}
    assert endpoints["a"] != endpoints["b"]
    assert endpoints == {name: provider._config(home)["endpoint"] for name, home in homes.items()}
    for name, home in homes.items():
        args = _launch_args(home, provider._config(home), monkeypatch)
        assert args[2] == endpoints[name].partition(":")[2]
        located = [args[0]] + [args[args.index(flag) + 1] for flag in ("--store", "--model-dir")]
        assert all(Path(value).is_relative_to(home) for value in located), located


class _Daemon:
    def __init__(self, store: Path, *options: str):
        assert BINARY.is_file(), f"build memd first or set MEMD_BIN: {BINARY}"
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            self.address = reserve.getsockname()
        store.parent.mkdir(parents=True, exist_ok=True)
        self.process = subprocess.Popen(
            [str(BINARY), "--tcp", f"127.0.0.1:{self.address[1]}", "--store", str(store), "--synthetic", *options],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 15
        while True:
            try:
                with self.client() as client:
                    client.ping()
                return
            except OSError:
                if time.monotonic() > deadline or self.process.poll() is not None:
                    self.stop()
                    raise
                time.sleep(0.02)

    def client(self):
        return MemdClient(tcp_address=self.address)

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=10)


def _record(scope, memory_id, content, **extra):
    stamp = "2020-01-02T03:04:05.123456Z"
    return {"id": memory_id, "content": content, "category": "fact", "tags": ["t"], "search_text": "",
            "created_at": stamp, "updated_at": stamp, "kind": "semantic", **scope, **extra}


@pytest.fixture
def split(tmp_path):
    """Default profile A whose database holds profile B's rows; B has its own empty daemon."""
    a = tmp_path / ".hermes"  # conftest points HERMES_HOME here
    b = a / "profiles" / "b"
    b.mkdir(parents=True)
    (b / "config.yaml").write_text("{}", encoding="utf-8")
    daemons = []
    try:
        daemons += [_Daemon(a / "memd" / "memories.db"), _Daemon(b / "memd" / "memories.db")]
        (b / "memd.json").write_text(json.dumps(
            {"endpoint": f"tcp:127.0.0.1:{daemons[1].address[1]}"}), encoding="utf-8")
        base = {"namespace": "hermes:" + profile_identity(b), "access_scope": "private", "agent_id": None}
        scopes = [base, {**base, "namespace": base["namespace"] + ":user"}]
        other = {**base, "namespace": "hermes:" + profile_identity(a)}
        with daemons[0].client() as client:
            records = [_record(base, "old", "server is east", session_id="s0",
                               source_ref=f"hermes://{profile_identity(b)}/sessions/s0",
                               metadata={"write_origin": "explicit_remember"}),
                       _record(base, "new", "server is west", importance=0.9, confidence=0.3,
                               expires_at="2090-01-01T00:00:00Z"),
                       _record(base, "third", "builds use cargo", kind="episodic")]
            assert client.compare_exchange(base, [], records)
            # The older record points at a later row, as supersession does in real data.
            current = client.inventory(base)
            linked = [{**current[0], "superseded_by": "new"}, *current[1:]]
            assert client.compare_exchange(base, current, linked)
            assert client.compare_exchange(scopes[1], [], [_record(scopes[1], "user", "prefers short answers")])
            assert client.compare_exchange(other, [], [_record(other, "mine", "A only")])
        token = set_hermes_home_override(b)
        try:
            yield daemons, b, scopes, scopes + [other]
        finally:
            reset_hermes_home_override(token)
    finally:
        for daemon in daemons:
            daemon.stop()


def _snapshot(daemon, scopes):
    with daemon.client() as client:
        return [client.inventory(scope) for scope in scopes]


def _start_session(home):
    getattr(MemdMemoryProvider, "_moved_homes", set()).clear()  # a new process
    MemdMemoryProvider().initialize("s", hermes_home=str(home))


def test_move_keeps_payload_and_order_and_never_resurrects_a_delete(split):
    (source, target), b, scopes, all_scopes = split
    seed = _snapshot(source, scopes)
    untouched = _snapshot(source, all_scopes)

    _start_session(b)
    assert _snapshot(target, scopes) == seed
    assert _snapshot(source, all_scopes) == untouched  # the source is never purged

    _start_session(b)
    assert _snapshot(target, scopes) == seed

    with target.client() as client:
        assert client.delete_memory("third")
    _start_session(b)
    assert [r["id"] for r in _snapshot(target, scopes)[0]] == ["old", "new"]
    assert _snapshot(source, all_scopes) == untouched


@pytest.mark.parametrize("failure", ["conflict", "error"])
def test_failed_move_deletes_nothing_never_stops_the_session_and_retries(split, monkeypatch, caplog, failure):
    (source, target), b, scopes, all_scopes = split
    seed = _snapshot(source, scopes)
    untouched = _snapshot(source, all_scopes)
    with target.client() as client:
        assert client.compare_exchange(scopes[0], [], [_record(scopes[0], "local", "already here")])
    before = _snapshot(target, scopes)
    attempts = []

    def _fail(*_args):
        attempts.append(1)
        if failure == "error":
            raise OSError("connection lost")
        return False

    with monkeypatch.context() as broken:
        broken.setattr(bridge.MemdClient, "compare_exchange", _fail)
        with caplog.at_level(logging.WARNING):
            _start_session(b)
    assert len(attempts) == (3 if failure == "conflict" else 1)
    assert "memd" in caplog.text
    assert _snapshot(target, scopes) == before
    assert _snapshot(source, all_scopes) == untouched
    ledger = json.loads((b / "memd" / "custody.json").read_text(encoding="utf-8"))
    assert set(ledger["ids"]) == {"local"}

    _start_session(b)
    assert _snapshot(target, scopes) == [before[0] + seed[0], seed[1]]
    assert _snapshot(source, all_scopes) == untouched


def test_duplicates_and_unreadable_sources_do_not_block_the_move(split):
    (source, target), b, scopes, all_scopes = split
    legacy = b.parent.parent / "legacy.db"
    legacy.write_bytes(b"not a database")
    config = json.loads((b / "memd.json").read_text(encoding="utf-8"))
    (b / "memd.json").write_text(json.dumps({**config, "store_path": str(legacy)}), encoding="utf-8")
    with target.client() as client:
        assert client.compare_exchange(scopes[0], [], [_record(scopes[0], "kept", "Server  is WEST")])

    _start_session(b)
    moved = _snapshot(target, scopes)[0]
    assert [r["id"] for r in moved] == ["kept", "old", "third"]
    assert moved[1]["superseded_by"] == "kept"  # the link follows the surviving copy

    with target.client() as client:
        assert client.delete_memory("kept")
    _start_session(b)
    assert [r["id"] for r in _snapshot(target, scopes)[0]] == ["old", "third"]


def test_legacy_store_path_is_a_source(split, tmp_path):
    (source, target), b, scopes, all_scopes = split
    seed = _snapshot(source, scopes)
    source.stop()
    legacy = tmp_path / "custom" / "elsewhere.db"
    legacy.parent.mkdir()
    shutil.move(str(b.parent.parent / "memd" / "memories.db"), legacy)
    for suffix in ("-wal", "-shm"):
        sidecar = b.parent.parent / "memd" / ("memories.db" + suffix)
        if sidecar.exists():
            shutil.move(str(sidecar), str(legacy) + suffix)
    config = json.loads((b / "memd.json").read_text(encoding="utf-8"))
    (b / "memd.json").write_text(json.dumps({**config, "store_path": str(legacy)}), encoding="utf-8")

    _start_session(b)
    assert _snapshot(target, scopes) == seed
