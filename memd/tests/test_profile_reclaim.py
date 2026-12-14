"""`hermes memd reclaim` (HER-29) deletes user data, so nothing without a verified copy may go."""
import argparse
import json
from pathlib import Path
import shutil

import pytest

import memd.clients.python.hermes_bridge as bridge
from memd.clients.python import profile_storage
from memd.clients.python.hermes_bridge import profile_identity
from memd.tests.test_profile_storage import _Daemon, _record


@pytest.fixture
def shared(tmp_path):
    """Current profile P (default home) still holds rows that profile Q (derived endpoint) took over."""
    p = tmp_path / ".hermes"  # conftest points HERMES_HOME here
    q = p / "profiles" / "q"
    q.mkdir(parents=True)
    (q / "config.yaml").write_text("{}", encoding="utf-8")
    (q / "memd.json").write_text("{}", encoding="utf-8")
    (p / "config.yaml").write_text("memory:\n  provider: hermes-memd\n", encoding="utf-8")
    daemons = []
    try:
        daemons += [_Daemon(p / "memd" / "memories.db"), _Daemon(q / "memd" / "memories.db")]
        (p / "memd.json").write_text(
            json.dumps({"endpoint": f"tcp:127.0.0.1:{daemons[0].address[1]}"}), encoding="utf-8")
        base = {"namespace": "hermes:" + profile_identity(q), "access_scope": "private", "agent_id": None}
        own = {**base, "namespace": "hermes:" + profile_identity(p)}
        unknown = {**base, "namespace": "hermes:" + "0" * 64}
        scopes = [base, own, unknown, {**base, "namespace": base["namespace"] + ":user"}]
        yield daemons, p, q, scopes
    finally:
        for daemon in daemons:
            daemon.stop()


def _snapshot(daemon, scopes):
    with daemon.client() as client:
        return [client.inventory(scope) for scope in scopes]


def _seed(daemon, scope, records):
    with daemon.client() as client:
        held = client.inventory(scope)
        assert client.compare_exchange(scope, held, held + records)


def _take_over(daemon, q, scope):
    """Q's real move: copies Q's rows out of P's database and records custody."""
    with daemon.client() as client:
        profile_storage.move_records(client, q, scope)


def _saved(home):
    return sorted((home / "memd" / "reclaimed").glob("*"))


def _run(register_cli, *argv):
    parser = argparse.ArgumentParser(prog="hermes memd")
    register_cli(parser)
    args = parser.parse_args(["reclaim", *argv])
    return args.func(args)  # hermes turns a nonzero int into the exit code


def test_only_a_verified_copy_is_removed_and_it_stays_recoverable(shared, capsys):
    (source, owner), p, q, scopes = shared
    base = scopes[0]
    _seed(source, base, [
        _record(base, "exact", "secret alpha", importance=0.9, confidence=0.3, source_ref="ref://a",
                metadata={"write_origin": "explicit_remember"}, expires_at="2090-01-01T00:00:00Z"),
        _record(base, "edited", "secret bravo"),
        _record(base, "dup", "secret charlie"),
        _record(base, "deeper", "secret delta"),
        _record(base, "target", "secret echo"),
        _record(base, "gone", "secret foxtrot"),
    ])
    with source.client() as client:
        held = client.inventory(base)
        assert client.compare_exchange(
            base, held, [{**r, "superseded_by": "deeper"} if r["id"] == "target" else r for r in held])
    _seed(owner, base, [_record(base, "dup-q", "Secret  CHARLIE")])
    _take_over(owner, q, base)
    with source.client() as client:
        held = client.inventory(base)
        assert client.compare_exchange(
            base, held, [{**r, "content": "secret bravo edited"} if r["id"] == "edited" else r for r in held])
    # A row added after the move keeps "target", which in turn keeps "deeper".
    _seed(source, base, [_record(base, "referrer", "secret golf", superseded_by="target")])
    _seed(source, scopes[1], [_record(scopes[1], "mine", "secret hotel")])
    _seed(source, scopes[2], [_record(scopes[2], "stray", "secret india")])
    with owner.client() as client:
        assert client.delete_memory("gone")

    # The command comes from the installed plugin, through the real memory-plugin CLI discovery.
    shutil.copytree(Path(bridge.__file__).parent, p / "plugins" / "hermes-memd",
                    ignore=shutil.ignore_patterns("__pycache__"))
    from plugins.memory import discover_plugin_cli_commands

    commands = {command["name"]: command for command in discover_plugin_cli_commands()}
    before, theirs = _snapshot(source, scopes), _snapshot(owner, scopes)

    assert _run(commands["memd"]["setup_fn"], "--apply") == 0
    output = capsys.readouterr().out
    expected = [[r for r in before[0] if r["id"] != "exact"], *before[1:]]
    assert _snapshot(source, scopes) == expected
    assert _snapshot(owner, scopes) == theirs
    [saved] = _saved(p)
    [line] = saved.read_text(encoding="utf-8").splitlines()
    original = next(r for r in theirs[0] if r["id"] == "exact")
    assert profile_storage._comparable(json.loads(line)) == profile_storage._comparable(original)
    assert "exact" in output and "secret" not in output.lower()

    assert _run(commands["memd"]["setup_fn"], "--apply") == 0
    assert _snapshot(source, scopes) == expected
    assert _snapshot(owner, scopes) == theirs
    assert _saved(p) == [saved]


def test_dry_run_conflicts_and_uncertainty_delete_nothing(shared, monkeypatch, capsys):
    from memd.clients.python.cli import register_cli

    (source, owner), p, q, scopes = shared
    base = scopes[0]
    _seed(source, base, [_record(base, "exact", "secret alpha")])
    _take_over(owner, q, base)
    before, theirs = _snapshot(source, scopes), _snapshot(owner, scopes)
    ledger = (q / "memd" / "custody.json").read_bytes()

    def _unchanged(source_rows=before):
        assert _snapshot(source, scopes) == source_rows
        assert _snapshot(owner, scopes) == theirs
        assert (q / "memd" / "custody.json").read_bytes() == ledger
        assert not (p / "memd" / "custody.json").exists()

    assert _run(register_cli) == 0
    output = capsys.readouterr().out
    assert "exact" in output and "secret" not in output
    _unchanged()
    assert not (p / "memd" / "reclaimed").exists()

    # An owner with an explicit endpoint may not be serving the database in its home.
    (q / "memd.json").write_text(json.dumps({"endpoint": "tcp:127.0.0.1:9"}), encoding="utf-8")
    assert _run(register_cli, "--apply") == 0
    _unchanged()
    (q / "memd.json").write_text("{}", encoding="utf-8")

    # This profile's endpoint answers for the owner's database: deleting there would destroy the original.
    config = (p / "memd.json").read_text(encoding="utf-8")
    (p / "memd.json").write_text(
        json.dumps({"endpoint": f"tcp:127.0.0.1:{owner.address[1]}"}), encoding="utf-8")
    assert _run(register_cli, "--apply") == 1
    _unchanged()
    (p / "memd.json").write_text(config, encoding="utf-8")

    # No recovery file, no deletion.
    (p / "memd" / "reclaimed").write_text("in the way", encoding="utf-8")
    assert _run(register_cli, "--apply") == 1
    _unchanged()
    (p / "memd" / "reclaimed").unlink()

    real = bridge.MemdClient.compare_exchange
    attempts, late = [], []

    def _raced(client, scope, expected, desired):
        if scope["namespace"] == base["namespace"]:
            attempts.append(1)
            late.append(_record(base, f"late-{len(attempts)}", f"late write {len(attempts)}"))
            _seed_with(real, source, base, late[-1])
        return real(client, scope, expected, desired)

    with monkeypatch.context() as racing:
        racing.setattr(bridge.MemdClient, "compare_exchange", _raced)
        assert _run(register_cli, "--apply") == 1
    assert len(attempts) == 3
    after = _snapshot(source, scopes)
    assert [r["id"] for r in after[0]] == ["exact", "late-1", "late-2", "late-3"]
    _unchanged(after)


def _seed_with(compare_exchange, daemon, scope, record):
    with daemon.client() as client:
        held = client.inventory(scope)
        assert compare_exchange(client, scope, held, held + [record])


def test_a_namespace_larger_than_one_request_moves_and_reclaims(shared):
    """Move and reclaim send the whole inventory twice, which must not be bound by the 1 MiB line cap."""
    from memd.clients.python.cli import register_cli

    (source, owner), p, q, scopes = shared
    base = scopes[0]
    with source.client() as client:
        for index in range(1500):
            client.store(_record(base, f"r{index:04d}", f"fact {index:04d} " + "x" * 700))
        # The first record points at the last one, which lives many pages away.
        first = client.get_memory("r0000")
        client.update_memory({**{k: v for k, v in first.items() if v is not None}, "superseded_by": "r1499"})
    [before] = _snapshot(source, [base])

    _take_over(owner, q, base)
    assert _snapshot(owner, [base]) == [before]

    assert _run(register_cli, "--apply") == 0
    assert _snapshot(source, [base]) == [[]]
    assert _snapshot(owner, [base]) == [before]
    [saved] = _saved(p)
    assert len(saved.read_text(encoding="utf-8").splitlines()) == 1500
