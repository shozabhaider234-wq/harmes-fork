"""Profile identity with a real memd daemon (synthetic vectors, real SQLite): relocation, restore, clone, isolation, concurrency."""
import json
import shutil
import threading

import pytest

from memd.clients.python import hermes_bridge, profile_ids, profile_storage
from memd.clients.python.hermes_bridge import MemdMemoryProvider, profile_identity
from memd.tests.test_profile_storage import _Daemon, _record


def _scope(home):
    return {"namespace": "hermes:" + profile_identity(home), "access_scope": "private", "agent_id": None}


def _home(tmp_path, name, daemon_store=True):
    home = tmp_path / name
    (home / "memd").mkdir(parents=True)
    return home


def _provider(monkeypatch, home, address):
    (home / "memd.json").write_text(json.dumps({"endpoint": f"tcp:127.0.0.1:{address[1]}"}), encoding="utf-8")
    provider = MemdMemoryProvider()
    monkeypatch.setattr(provider, "_ensure_daemon", lambda *_a: None)
    monkeypatch.setattr(provider, "_move_records_once", lambda *_a: None)
    monkeypatch.setenv("HERMES_HOME", str(home))
    provider.initialize("s", hermes_home=str(home))
    return provider


def _recall(provider, query, home=None):
    if home is not None:
        import os
        os.environ["HERMES_HOME"] = str(home)       # a provider answers for the profile the process is currently bound to
    return json.loads(provider.handle_tool_call("memd_memory", {"action": "recall", "query": query}))["context"]


def _seed(home, texts, address):
    d = _Daemon.__new__(_Daemon)
    d.address = address
    with d.client() as client:
        scope = _scope(home)
        assert client.compare_exchange(scope, [], [_record(scope, f"{home.name}-id{i}", t) for i, t in enumerate(texts)])


@pytest.fixture
def daemon_for(tmp_path):
    started = []

    def start(home):
        d = _Daemon(profile_storage.runtime_paths(home)["store"])
        started.append(d)
        return d

    yield start
    for d in started:
        d.stop()


def test_a_moved_restored_or_transferred_profile_still_finds_its_memories(tmp_path, monkeypatch, daemon_for):
    old = _home(tmp_path, "old")
    first = daemon_for(old)
    _seed(old, ["The reviewers for infra changes are Yusuf Demir and Oscar Lindqvist."], first.address)
    assert "Yusuf Demir" in _recall(_provider(monkeypatch, old, first.address), "infra reviewers")
    first.stop()
    backup = tmp_path / "backup"
    shutil.copytree(old, backup)                        # backup
    shutil.rmtree(old)                                  # the original is gone: restore / transfer elsewhere
    for target in ("restored", "other-machine/profiles/x"):
        home = tmp_path / target
        shutil.copytree(backup, home)
        daemon = daemon_for(home)
        assert "Yusuf Demir" in _recall(_provider(monkeypatch, home, daemon.address), "infra reviewers"), target
        daemon.stop()
        shutil.rmtree(home)


def test_a_legacy_profile_copied_to_a_new_path_keeps_its_memories(tmp_path, monkeypatch, daemon_for):
    """The exact benchmark defect: data written under the old path-derived namespace, profile copied elsewhere."""
    old = _home(tmp_path, "old")
    daemon = daemon_for(old)
    legacy = {"namespace": "hermes:" + profile_ids.path_identity(old), "access_scope": "private", "agent_id": None}
    with daemon.client() as client:
        assert client.compare_exchange(legacy, [], [_record(legacy, "m1", "Priya Raman logged 8 hours on Beacon.")])
    daemon.stop()
    clone = tmp_path / "clone"
    shutil.copytree(old, clone)                          # no identity.json anywhere: predates this change
    clone_daemon = daemon_for(clone)
    assert "Priya Raman" in _recall(_provider(monkeypatch, clone, clone_daemon.address), "Beacon hours")


def test_a_clone_inherits_memories_and_writes_stay_in_its_own_store(tmp_path, monkeypatch, daemon_for):
    base = _home(tmp_path, "base")
    d0 = daemon_for(base)
    _seed(base, ["The staging region is ap-south-1."], d0.address)
    d0.stop()
    clone = tmp_path / "clone"
    shutil.copytree(base, clone)
    assert profile_identity(clone) == profile_identity(base)
    d1, d2 = daemon_for(base), daemon_for(clone)
    pc = _provider(monkeypatch, clone, d2.address)
    assert "ap-south-1" in _recall(pc, "staging region")
    with d2.client() as client:                          # a question writes a new fact in the clone ...
        scope = _scope(clone)
        client.compare_exchange(scope, client.inventory(scope), client.inventory(scope) + [_record(scope, "new", "Clone-only fact: canary zebra.")])
    po = _provider(monkeypatch, base, d1.address)
    assert "zebra" not in _recall(po, "canary zebra")    # ... and the base never sees it


def test_independent_profiles_sharing_one_daemon_never_see_each_other(tmp_path, monkeypatch, daemon_for):
    a, b = _home(tmp_path, "a"), _home(tmp_path, "b")
    daemon = daemon_for(a)
    _seed(a, ["Profile A secret: the vault code is 4417."], daemon.address)
    _seed(b, ["Profile B note: the gate code is 9902."], daemon.address)
    assert profile_identity(a) != profile_identity(b)
    pa, pb = _provider(monkeypatch, a, daemon.address), _provider(monkeypatch, b, daemon.address)
    assert "4417" in _recall(pa, "vault code", a) and "9902" not in _recall(pa, "gate code", a)
    assert "9902" in _recall(pb, "gate code", b) and "4417" not in _recall(pb, "vault code", b)


def test_a_copy_that_shares_the_daemon_with_its_original_does_not_write_into_the_originals_namespace(tmp_path, monkeypatch, daemon_for):
    base = _home(tmp_path, "base")
    daemon = daemon_for(base)
    _seed(base, ["Shared-daemon original fact: ledger is green."], daemon.address)
    (base / "memd.json").write_text(json.dumps({"endpoint": f"tcp:127.0.0.1:{daemon.address[1]}"}), encoding="utf-8")
    copy = tmp_path / "copy"
    shutil.copytree(base, copy)
    assert profile_identity(copy) != profile_identity(base)          # forked: a write by the copy cannot land in the original
    with daemon.client() as client:
        scope = _scope(copy)
        client.compare_exchange(scope, [], [_record(scope, "c1", "Copy-only fact: kiwi.")])
    po = _provider(monkeypatch, base, daemon.address)
    assert "kiwi" not in _recall(po, "kiwi") and "ledger" in _recall(po, "ledger green")


def test_concurrent_profiles_keep_their_own_records(tmp_path, monkeypatch, daemon_for):
    homes = [_home(tmp_path, f"p{i}") for i in range(4)]
    daemon = daemon_for(homes[0])
    errors = []

    def work(i):
        try:
            _seed(homes[i], [f"Profile {i} unique token tk{i}{i}{i}."], daemon.address)
        except Exception as error:  # pragma: no cover
            errors.append(error)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    for i, home in enumerate(homes):
        text = _recall(_provider(monkeypatch, home, daemon.address), f"unique token tk{i}{i}{i}")
        assert f"tk{i}{i}{i}" in text and all(f"tk{j}{j}{j}" not in text for j in range(4) if j != i)
