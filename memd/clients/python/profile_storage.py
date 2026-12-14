"""Where a profile's memd files live, and the copy of its records out of other databases.

Locations are derived from the profile home at run time and never saved. Earlier setups saved
them (and shared one Windows pipe), so a profile's records can sit in other profiles' files.
The move only copies: no source file is ever written. Purging by ID could delete a newer
version that exists only in the source (edited after a clone, or by an old process after the copy).
"""
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import struct
import sys

logger = logging.getLogger(__name__)

# Written by earlier setups; never read as a live location. store_path stays on disk as a move source.
SAVED_LOCATION_KEYS = ("store_path", "daemon_path", "model_dir", "ort_dylib")
_SAVED_PIPE = re.compile(r"pipe:hermes-memd(-[0-9a-f]{64})?")


def is_saved_default(endpoint):
    """True for an endpoint that some setup derived and saved, as opposed to one a person chose."""
    if not isinstance(endpoint, str):
        return False
    if endpoint.startswith("unix:"):
        return Path(endpoint[5:]).parts[-2:] == ("memd", "memd.sock")
    return _SAVED_PIPE.fullmatch(endpoint) is not None


def default_endpoint(home, identity):
    # The pipe namespace is machine-global, so the name carries the profile; a socket path already does.
    if os.name == "nt":
        return "pipe:hermes-memd-" + identity
    return "unix:" + str(Path(home) / "memd" / "memd.sock")


# Written by ``hermes memd reembed``: which model and database are current, relative to ``memd/``.
POINTER = "model.json"
_ORIGINAL = {"model_dir": "models/all-MiniLM-L6-v2", "revision": "model-v1", "store": "memories.db"}


def runtime_paths(home):
    root = Path(home) / "memd"
    # A damaged pointer raises: falling back would serve the retired database or the wrong model.
    pointer = root / POINTER
    current = json.loads(pointer.read_text(encoding="utf-8")) if pointer.is_file() else _ORIGINAL
    library = {"win32": "onnxruntime.dll", "darwin": "libonnxruntime.dylib"}.get(sys.platform, "libonnxruntime.so")
    return {"binary": root / ("memd.exe" if os.name == "nt" else "memd"),
            "model_dir": root / current["model_dir"], "revision": current["revision"],
            "ort_dylib": root / "lib" / library,
            "store": root / current["store"]}


def saved_store_path(home):
    """The old ``store_path`` in this home's memd.json, or None. Relative paths were relative to the daemon's cwd."""
    path = Path(home) / "memd.json"
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding="utf-8-sig")).get("store_path")
    return Path(home) / "memd" / value if isinstance(value, str) and value else None


def _source_files(home):
    """Every other database that may hold this profile's records."""
    from hermes_cli.profiles import _get_default_hermes_home, _iter_named_profile_dirs

    own = runtime_paths(home)["store"]
    candidates = []
    for peer in [_get_default_hermes_home(), *_iter_named_profile_dirs(live_only=True), Path(home)]:
        try:
            candidates.append(runtime_paths(peer)["store"])
        except Exception as error:
            logger.warning("memd move: cannot locate the database of %s: %s", peer, error)
        try:
            legacy = saved_store_path(peer)
        except Exception as error:
            logger.warning("memd move: cannot read %s: %s", peer / "memd.json", error)
            continue
        if legacy:
            candidates.append(legacy)
    sources = []
    for path in candidates:
        try:
            if path.is_file() and not any(other.is_file() and os.path.samefile(path, other)
                                          for other in (own, *sources)):
                sources.append(path)
        except OSError as error:
            logger.warning("memd move: cannot inspect %s: %s", path, error)
    return sources


def _read_source(path, scope):
    # Read-only and payload-only: works without sqlite-vec, also while a daemon holds the file.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        rows = db.execute("SELECT payload FROM memories WHERE namespace=? AND access_scope=? AND agent_id=? ORDER BY rowid",
                          (scope["namespace"], scope["access_scope"], scope["agent_id"] or "")).fetchall()
    return [json.loads(payload) for payload, in rows]


def _collect(sources, scope):
    """Records by ID in source order; when two files disagree about an ID, the latest update is copied."""
    from datetime import datetime

    def updated(record):
        return datetime.fromisoformat(record["updated_at"].replace("Z", "+00:00"))

    records = {}
    for path in sources:
        try:
            for record in _read_source(path, scope):
                if record["id"] not in records or updated(record) > updated(records[record["id"]]):
                    records[record["id"]] = record
        except Exception as error:
            logger.warning("memd move: cannot read %s, left untouched: %s", path, error)
    return records


def _content_key(record):
    # Mirrors the store's uniqueness rule within one ownership scope.
    return record.get("kind", "semantic"), " ".join(record["content"].split()).lower()


def _comparable(record):
    # The daemon widens its 32-bit floats in responses and omits nothing but nulls and empty metadata.
    result = {key: value for key, value in record.items() if value is not None and value != {}}
    for key in ("importance", "confidence"):
        if key in result:
            result[key] = struct.pack("f", result[key])
    return result


class _Ledger:
    """IDs this profile has taken custody of. They are never copied again, so deletes stay deleted."""

    def __init__(self, home):
        self.path = Path(home) / "memd" / "custody.json"

    def read(self):
        # A damaged ledger raises: treating it as empty would bring deleted records back.
        if not self.path.exists():
            return set()
        return set(json.loads(self.path.read_text(encoding="utf-8"))["ids"])

    def add(self, ids):
        from utils import atomic_json_write

        known, ids = self.read(), set(ids)
        if ids - known:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_json_write(self.path, {"ids": sorted(known | ids)})


def _move_scope(client, ledger, scope, records):
    for _attempt in range(3):
        if records:
            held = client.inventory(scope)
            ids = [record["id"] for record in held]
        else:  # nothing to copy: only custody of what is held needs recording
            held, ids = [], [record["id"] for record in client.inventory_records(scope)]
        ledger.add(ids)  # before copying, so a crash cannot cause a re-import
        taken = ledger.read()
        by_content = {_content_key(record): record["id"] for record in held}
        copies, duplicates = [], {}
        for record in records.values():
            if record["id"] in taken:
                continue
            key = _content_key(record)
            if key in by_content:
                duplicates[record["id"]] = by_content[key]  # duplicates do not merge provenance
            else:
                by_content[key] = record["id"]
                copies.append(record)
        present = {record["id"] for record in held + copies}
        for index, record in enumerate(copies):
            link = record.get("superseded_by")
            if link:
                link = duplicates.get(link, link)
                # A link to an absent record is cleared, as deleting its target does.
                link = link if link in present and link != record["id"] else None
                copies[index] = {**record, "superseded_by": link}
        if copies:
            if not client.compare_exchange(scope, held, held + copies):
                continue
            stored = {record["id"]: record for record in client.inventory(scope)}
            if any(_comparable(stored.get(copy["id"], {})) != _comparable(copy) for copy in copies):
                raise RuntimeError("copied records do not match their source (is this memd build current?)")
        ledger.add([record["id"] for record in copies] + list(duplicates))
        return
    raise RuntimeError(f"{scope['namespace']} kept changing during the move")


def move_records(client, home, scope):
    """Copy this profile's records (``scope`` and its ``:user`` sibling) into the daemon behind ``client``."""
    ledger, sources = _Ledger(home), _source_files(home)
    for namespace in (scope["namespace"], scope["namespace"] + ":user"):
        scoped = {**scope, "namespace": namespace}
        _move_scope(client, ledger, scoped, _collect(sources, scoped))
