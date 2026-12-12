"""A profile's memory identity travels with the profile directory instead of following its path."""
import json
import shutil
import sqlite3
import threading

import pytest

from memd.clients.python import hermes_bridge, profile_ids, profile_storage
from memd.clients.python.hermes_bridge import profile_identity, source_reference


def _store(home, namespaces):
    """A store file shaped like memd's, holding one row per (namespace, count)."""
    path = profile_storage.runtime_paths(home)["store"]
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE memories (rowid INTEGER PRIMARY KEY, id TEXT UNIQUE, namespace TEXT, payload TEXT)")
    n = 0
    for namespace, count in namespaces.items():
        for _ in range(count):
            n += 1
            db.execute("INSERT INTO memories(id, namespace, payload) VALUES (?,?,?)", (f"m{n}", namespace, "{}"))
    db.commit()
    db.close()
    return path


def _home(tmp_path, name):
    home = tmp_path / name
    home.mkdir()
    return home


def test_new_profiles_get_distinct_persistent_ids(tmp_path):
    a, b = _home(tmp_path, "a"), _home(tmp_path, "b")
    first = profile_identity(a)
    assert first == profile_identity(a) and first != profile_identity(b)
    assert (a / "memd" / "identity.json").is_file()
    hermes_bridge._IDENTITY_CACHE.clear()  # a restart
    assert profile_identity(a) == first


def test_moved_and_restored_profiles_keep_their_id(tmp_path):
    home = _home(tmp_path, "old")
    original = profile_identity(home)
    backup = tmp_path / "backup"
    shutil.copytree(home, backup)
    moved = tmp_path / "moved"
    shutil.move(str(home), str(moved))
    assert profile_identity(moved) == original
    shutil.rmtree(moved)
    restored = tmp_path / "restored" / "elsewhere"
    shutil.copytree(backup, restored)
    assert profile_identity(restored) == original
    assert profile_ids.read(restored)["last_home"] == str(restored.resolve())


def test_a_profile_that_predates_the_file_adopts_the_namespace_its_store_holds(tmp_path):
    old, new = _home(tmp_path, "old"), tmp_path / "new"
    legacy = profile_ids.path_identity(old)
    store = _store(old, {f"hermes:{legacy}": 3, f"hermes:{legacy}:user": 1})
    before = store.read_bytes()
    shutil.copytree(old, new)  # copied to a new path: the old path hash can no longer be derived from the path
    assert profile_identity(new) == legacy
    document = profile_ids.read(new)
    assert document["origin"] == "adopted" and document["migration"]["records"] == 4 and document["migration"]["verified"]
    assert profile_storage.runtime_paths(new)["store"].read_bytes() == before  # nothing was rewritten or removed
    assert profile_ids.path_identity(new) in profile_ids.aliases(new)
    assert source_reference(new, "s1").startswith(f"hermes://{legacy}/")


def test_adoption_prefers_this_path_and_never_guesses_between_foreign_namespaces(tmp_path):
    here = _home(tmp_path, "here")
    mine, other = profile_ids.path_identity(here), "f" * 64
    _store(here, {f"hermes:{mine}": 2, f"hermes:{other}": 5})
    assert profile_identity(here) == mine

    ambiguous = _home(tmp_path, "ambiguous")
    _store(ambiguous, {f"hermes:{'a' * 64}": 1, f"hermes:{'b' * 64}": 1})
    fresh = profile_identity(ambiguous)
    assert fresh not in ("a" * 64, "b" * 64) and profile_ids.read(ambiguous)["origin"] == "new"


def test_an_independent_profile_never_sees_another_profiles_namespace(tmp_path):
    a, b = _home(tmp_path, "a"), _home(tmp_path, "b")
    _store(a, {f"hermes:{profile_identity(a)}": 2})
    _store(b, {})
    assert profile_identity(b) != profile_identity(a)


def test_a_clone_inherits_the_id_but_not_the_daemon_or_store(tmp_path):
    base, clone = _home(tmp_path, "base"), tmp_path / "clone"
    identity = profile_identity(base)
    shutil.copytree(base, clone)
    assert profile_identity(clone) == identity
    # The pipe is machine-global: it stays path-derived, so two live copies never share a daemon.
    assert (profile_storage.default_endpoint(base, profile_ids.path_identity(base))
            != profile_storage.default_endpoint(clone, profile_ids.path_identity(clone))) or hermes_bridge.os.name != "nt"
    assert profile_storage.runtime_paths(base)["store"] != profile_storage.runtime_paths(clone)["store"]


def test_a_copy_that_shares_a_daemon_with_its_original_forks_its_id(tmp_path):
    base, copy = _home(tmp_path, "base"), tmp_path / "copy"
    (base / "memd.json").write_text(json.dumps({"endpoint": "tcp:127.0.0.1:9"}), encoding="utf-8")
    original = profile_identity(base)
    shutil.copytree(base, copy)
    forked = profile_identity(copy)
    assert forked != original and profile_ids.read(copy)["parent_id"] == original and profile_ids.read(copy)["origin"] == "fork"
    hermes_bridge._IDENTITY_CACHE.clear()
    assert profile_identity(base) == original  # the original is untouched


def test_a_moved_profile_on_a_shared_daemon_is_not_mistaken_for_a_copy(tmp_path):
    base, moved = _home(tmp_path, "base"), tmp_path / "moved"
    (base / "memd.json").write_text(json.dumps({"endpoint": "tcp:127.0.0.1:9"}), encoding="utf-8")
    original = profile_identity(base)
    shutil.move(str(base), str(moved))
    assert profile_identity(moved) == original


def test_a_damaged_identity_file_is_reported_and_never_replaced(tmp_path):
    home = _home(tmp_path, "h")
    profile_identity(home)
    path = home / "memd" / "identity.json"
    path.write_text("{not json", encoding="utf-8")
    hermes_bridge._IDENTITY_CACHE.clear()
    with pytest.raises(profile_ids.IdentityError):
        profile_identity(home)
    assert path.read_text(encoding="utf-8") == "{not json"


def test_concurrent_first_use_yields_one_id(tmp_path):
    home = _home(tmp_path, "h")
    seen, barrier = [], threading.Barrier(8)

    def work():
        barrier.wait()
        seen.append(profile_ids.ensure(home)["profile_id"])

    threads = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(set(seen)) == 1 and not list((home / "memd").glob("*.tmp"))


def test_forget_returns_to_path_identity_and_adopt_is_explicit(tmp_path):
    home = _home(tmp_path, "h")
    profile_identity(home)
    profile_ids.adopt(home, "c" * 64)
    hermes_bridge._IDENTITY_CACHE.clear()
    assert profile_identity(home) == "c" * 64
    profile_ids.forget(home)
    hermes_bridge._IDENTITY_CACHE.clear()
    assert profile_ids.read(home) is None


def test_peek_never_writes_into_another_profile(tmp_path):
    peer = _home(tmp_path, "peer")
    assert profile_ids.peek(peer) == profile_ids.path_identity(peer)
    assert not (peer / "memd").exists()


def test_a_failed_identity_write_falls_back_without_leaving_anything_and_retries_next_start(tmp_path, monkeypatch):
    old, new = _home(tmp_path, "old"), tmp_path / "new"
    legacy = profile_ids.path_identity(old)
    _store(old, {f"hermes:{legacy}": 2})
    shutil.copytree(old, new)
    real = profile_ids._write_new

    def broken(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(profile_ids, "_write_new", broken)
    hermes_bridge._IDENTITY_CACHE.clear()
    assert profile_identity(new) == legacy                      # still reaches the records it holds
    assert not (new / "memd" / "identity.json").exists() and not list((new / "memd").glob("*.tmp"))
    monkeypatch.setattr(profile_ids, "_write_new", real)
    assert profile_identity(new) == legacy and profile_ids.read(new)["origin"] == "adopted"   # retried and saved
