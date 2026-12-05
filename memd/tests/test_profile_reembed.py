"""`hermes memd reembed` rewrites every vector: records survive exactly, and two models never mix."""
import argparse
import shutil

import pytest

from memd.clients.python import profile_storage
from memd.clients.python.cli import register_cli
from memd.clients.python.profile_reembed import MODEL_FILES, reembed
from memd.tests.test_profile_storage import BINARY, _Daemon, _record

OTHER = ["--synthetic", "--dimension", "64"]  # stands in for the new model


def test_records_survive_a_model_change_and_the_old_database_cannot_return(tmp_path, capsys):
    home = tmp_path / ".hermes"
    root = home / "memd"
    root.mkdir(parents=True)
    shutil.copy2(BINARY, root / profile_storage.runtime_paths(home)["binary"].name)
    model = tmp_path / "new-model"
    model.mkdir()
    for name in MODEL_FILES:
        (model / name).write_text(name, encoding="utf-8")
    scope = {"namespace": "n", "access_scope": "private", "agent_id": None}
    daemon = _Daemon(root / "memories.db")
    try:
        with daemon.client() as client:
            for record in (_record(scope, "old", "the server was east"),
                           _record(scope, "new", "the server is west", importance=0.9),
                           _record(scope, "event", "builds use cargo", kind="episodic")):
                client.store(record)
            first = client.get_memory("old")
            client.update_memory({**{k: v for k, v in first.items() if v is not None}, "superseded_by": "new"})
            before = client.inventory(scope)
        # In use: even a daemon the command cannot reach by its endpoint keeps it from switching.
        assert reembed(home, model, apply=True, backend=OTHER) == 1
        assert "in use" in capsys.readouterr().out
        assert not (root / profile_storage.POINTER).exists()
    finally:
        daemon.stop()

    assert reembed(home, model) == 0  # a preview changes nothing
    assert not (root / profile_storage.POINTER).exists()
    assert reembed(home, model, apply=True, backend=OTHER) == 0
    paths = profile_storage.runtime_paths(home)
    assert paths["store"].name != "memories.db" and paths["revision"].startswith("sha256-")
    assert (paths["model_dir"] / "model.onnx").read_text(encoding="utf-8") == "model.onnx"

    daemon = _Daemon(paths["store"], "--dimension", "64")
    try:
        with daemon.client() as client:
            assert client.inventory(scope) == before
            assert client.retrieve("builds use cargo", k=1, scope=scope, mode="vector")[0]["id"] == "event"
            client.store(_record(scope, "later", "a write after the switch"))
    finally:
        daemon.stop()
    with pytest.raises(OSError):  # the retired database refuses the model it was built with
        _Daemon(root / "memories.db")

    parser = argparse.ArgumentParser(prog="hermes memd")
    register_cli(parser)
    assert parser.parse_args(["reembed", "--model-dir", str(model)]).apply is False
    assert reembed(home, model, apply=True, backend=OTHER) == 1  # already on that model
