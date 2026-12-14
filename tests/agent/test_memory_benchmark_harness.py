"""Validity fixes of the memory benchmark harness (clone identity, isolation, suspension, scoring, evidence tracking)."""
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

from benchmarks.memory_architecture import runner, scoring, world

TAP = Path(runner.HERE) / "tap" / "sitecustomize.py"


def _tap():
    namespace = {}
    source = TAP.read_text(encoding="utf-8")
    exec("import re, json\n" + source[source.index("def _plain"):source.index("def _req_meta")], namespace)
    return namespace


class _Q:
    kind, truth = "set", ["Yusuf Demir", "Oscar Lindqvist", "Lucas Ferreira"]


@pytest.mark.parametrize("given,expected", [
    ("Yusuf Demir, Oscar Lindqvist, and Lucas Ferreira", True),
    ("Yusuf Demir and Oscar Lindqvist and Lucas Ferreira", True),
    ("Yusuf Demir, Oscar Lindqvist, Lucas Ferreira", True),
    ("Yusuf Demir, Oscar Lindqvist", False),
    ("Yusuf Demir, Oscar Lindqvist, Lucas Ferreira, Anders Ng", False),
    ("Fernando Anderson, Oscar Lindqvist, Lucas Ferreira", False),     # "and" inside a name is not a connective
])
def test_set_scorer_accepts_natural_list_phrasing_and_nothing_else(given, expected):
    assert scoring.compare(given, _Q) is expected


def test_profile_file_access_is_detected_but_the_workspace_is_not():
    home = "C:/Users/x/AppData/Local/Temp/ma_runs/s/B-H3-r1/q-H3-B2/home"
    touch = runner._touches_profile
    assert touch(json.dumps({"path": home + "/learning", "pattern": "Priya"}), home)
    assert touch(json.dumps({"path": "C:\\Users\\x\\AppData\\Local\\Temp\\ma_runs\\s\\B-H3-r1\\base\\pending"}), home)
    assert touch(json.dumps({"command": "sqlite3 /tmp/ma_runs/x/state.db"}), home)
    assert not touch(json.dumps({"path": "C:/Users/x/AppData/Local/Temp/ma_runs/s/B-H3-r1/q-H3-B2/ws/answer.txt"}), home)
    assert not touch(json.dumps({"path": "answer.txt"}), home)


def test_gold_tracking_matches_whole_values_and_plain_text():
    present = _tap()["_present"]
    assert present("7", "replicas: 7, port") and not present("7", "date 2026-07-17 and 17")
    assert present("ap-south-1", "region ap-south-1.") and not present("16", "port 1600")
    assert present("Priya Raman logged 8 hours on Beacon", "so priya raman logged 8 hours on beacon.")
    assert _tap()["_plain"]({"content": [{"text": 'he said "Zoë"'}]}) == 'he said "Zoë"'    # not json-escaped


def test_suspension_overlap_marks_a_timeout_as_infrastructure():
    watch = runner._SuspensionWatch.__new__(runner._SuspensionWatch)
    watch.gaps = [(100.0, 7300.0)]
    assert watch.overlaps(50.0, 200.0) and watch.overlaps(7000.0, 8000.0)
    assert not watch.overlaps(0.0, 99.0) and not watch.overlaps(7400.0, 7500.0)


def test_clone_check_fails_closed_on_identity_mismatch_and_on_a_modified_base(tmp_path):
    from memd.clients.python import profile_ids
    base, clone = tmp_path / "base", tmp_path / "clone"
    (base / "memd").mkdir(parents=True)
    (base / "state.db").write_bytes(b"x")
    profile_ids.ensure(base)
    shutil.copytree(base, clone)
    before = runner.fingerprint(base)
    runner.check_clone("B", base, clone, before)                     # carries the identity, base intact
    (clone / "memd" / "identity.json").write_text(json.dumps({"profile_id": "other"}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="identity"):
        runner.check_clone("B", base, clone, before)
    (base / "state.db").write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="changed since ingestion"):
        runner.check_clone("A", base, clone, before)


def test_heldout_histories_are_new_and_cover_the_requested_categories():
    held = world.build_heldout()
    dev = {h.id for h in world.build_histories()}
    assert not ({h.id for h in held} & dev)
    comps = [q.comp for h in held for q in h.questions]
    for comp, count in (("B1", 4), ("B4", 4), ("B2", 4), ("A3", 4)):
        assert comps.count(comp) == count
    assert comps.count("B5") + comps.count("A4") == 4
    assert all(q.gold or q.abstain for h in held for q in h.questions)
