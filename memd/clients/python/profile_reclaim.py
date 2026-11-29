"""Remove, from this profile's database, copies of records that their owner profile now holds (HER-29).

Run by the user only. A row goes when its owner took custody of its ID and the owner's database
holds the identical record right now: the ledger alone would still allow deletion after the
owner's database was restored from a backup. Anything uncertain is kept.
"""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import uuid

from utils import atomic_write_text

from . import hermes_bridge, profile_storage


class ReclaimError(RuntimeError):
    """A safety check failed. The message never carries memory contents."""


def _key(scope):
    return scope["namespace"], scope["access_scope"], scope["agent_id"] or ""


def _same(left, right):
    return (left is not None and right is not None
            and profile_storage._comparable(left) == profile_storage._comparable(right))


def _read_database(path):
    """Every row in every scope, read-only."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        rows = db.execute("SELECT namespace,access_scope,agent_id,id,superseded_by,payload "
                          "FROM memories ORDER BY rowid").fetchall()
    return [{"scope": row[:3], "id": row[3], "link": row[4], "record": json.loads(row[5])} for row in rows]


def _owner_copies(home):
    """``[(scope, {id: record})]``: what each other live profile has taken over and still holds."""
    from hermes_cli.profiles import _get_default_hermes_home, _iter_named_profile_dirs

    own = profile_storage.runtime_paths(home)["store"]
    found = []
    for peer in [_get_default_hermes_home(), *_iter_named_profile_dirs(live_only=True)]:
        if hermes_bridge.profile_identity(peer) == hermes_bridge.profile_identity(home):
            continue
        try:
            if not (peer / "memd.json").is_file():
                continue
            config = json.loads((peer / "memd.json").read_text(encoding="utf-8-sig"))
            endpoint = config.get("endpoint")
            # An explicit endpoint may serve some other database than the one in this home.
            if endpoint and not profile_storage.is_saved_default(endpoint):
                continue
            store = profile_storage.runtime_paths(peer)["store"]
            if not store.is_file() or os.path.samefile(store, own):
                continue
            taken = profile_storage._Ledger(peer).read()
            base = hermes_bridge.MemdMemoryProvider._scope(peer, config)
            scopes = (base, {**base, "namespace": base["namespace"] + ":user"})
            found += [(scope, {record["id"]: record for record in profile_storage._read_source(store, scope)
                               if record["id"] in taken}) for scope in scopes]
        except Exception as error:
            # The type only: SQLite error text can quote a stored payload.
            print(f"Keeping the records of {peer}: it cannot be read ({type(error).__name__}).")
    return found


def _removable(rows, key, copies):
    """IDs in scope ``key`` that match the owner's copy and that no surviving row points to."""
    chosen = {row["id"] for row in rows
              if row["scope"] == key and row["id"] == row["record"]["id"]
              and _same(row["record"], copies.get(row["id"]))}
    while True:
        # Every scope counts: the daemon clears links to a deleted ID in all rows, not only in this scope.
        needed = {link for row in rows if not (row["scope"] == key and row["id"] in chosen)
                  for link in (row["link"], row["record"].get("superseded_by")) if link}
        if not chosen & needed:
            return chosen
        chosen -= needed


def _plan(home, store):
    rows = _read_database(store)
    plan = []
    for scope, copies in _owner_copies(home):
        ids = _removable(rows, _key(scope), copies)
        records = [row["record"] for row in rows if row["scope"] == _key(scope) and row["id"] in ids]
        if records:
            plan.append((scope, records))
    return plan


def _prove_daemon_serves(client, store):
    """Nothing in the protocol names a daemon's database, and deleting through one that serves the
    owner's would destroy the original. So write a throwaway row and look for it in our own file.
    The client keeps one connection (any failure ends the run), so the proof holds for the deletes.
    """
    token = "reclaim-probe-" + uuid.uuid4().hex
    scope = {"namespace": token, "access_scope": "private", "agent_id": None}
    stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    probe = {**scope, "id": token, "content": token, "category": "fact", "tags": [], "search_text": "",
             "created_at": stamp, "updated_at": stamp, "kind": "semantic"}
    if not client.compare_exchange(scope, [], [probe]):
        raise ReclaimError("the database check could not be written")
    try:
        seen = any(record["id"] == token for record in profile_storage._read_source(store, scope))
    finally:
        client.compare_exchange(scope, client.inventory(scope), [])
    if not seen:
        raise ReclaimError("the daemon at this profile's endpoint does not serve this profile's database")


def _save_recovery_file(home, records):
    """Durably write ``records`` before they are deleted. Any failure raises."""
    directory = Path(home) / "memd" / "reclaimed"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ") + ".jsonl")
    if path.exists():
        raise ReclaimError(f"refusing to overwrite {path}")
    content = "".join(json.dumps(record) + "\n" for record in records)
    atomic_write_text(path, content, mode=0o600)
    # The shared writer tolerates some sync failures; here each one must stop the deletion.
    with path.open("r+b") as handle:
        os.fsync(handle.fileno())
    if os.name != "nt":  # Windows cannot open a directory; syncing the renamed file covers it
        for parent in (directory, directory.parent):
            descriptor = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
    if path.read_text(encoding="utf-8") != content:
        raise ReclaimError(f"{path} does not read back as written")
    return path


def _remove_scope(client, home, store, scope, saved):
    """Delete the rows of one scope that are still removable and are in the recovery file."""
    key = _key(scope)
    for _attempt in range(3):
        held = client.inventory(scope)
        rows = _read_database(store)
        mine = [row["record"] for row in rows if row["scope"] == key]
        if len(mine) != len(held) or not all(map(_same, mine, held)):
            continue
        # Read the owner again: it may have edited or deleted its copy since the plan.
        copies = {memory_id: record for other, found in _owner_copies(home) if _key(other) == key
                  for memory_id, record in found.items() if _same(record, saved.get(memory_id))}
        ids = _removable(rows, key, copies)
        if not ids or client.compare_exchange(scope, held, [r for r in held if r["id"] not in ids]):
            return ids
    raise ReclaimError(f"{scope['namespace']} kept changing; nothing was removed from it")


def _report(verb, scope, ids):
    print(f"{verb} {len(ids)} from {scope['namespace']}: {', '.join(sorted(ids))}")


def reclaim(home, *, apply=False):
    """Returns the exit code. Without ``apply`` this only reads files."""
    try:
        store = profile_storage.runtime_paths(home)["store"]
        plan = _plan(home, store) if store.is_file() else []
        if not plan:
            print("Nothing to remove.")
            return 0
        if not apply:
            for scope, records in plan:
                _report("Would remove", scope, [record["id"] for record in records])
            print("Dry run: nothing was changed. Run `hermes memd reclaim --apply` to remove these.")
            return 0
        provider = hermes_bridge.MemdMemoryProvider()
        config = provider._config(home)
        provider._ensure_daemon(home, config)
        options = hermes_bridge.endpoint_options(config["endpoint"])
        with hermes_bridge.MemdClient(**options, timeout=6 * hermes_bridge.DEFAULT_TIMEOUT) as client:
            _prove_daemon_serves(client, store)
            path = _save_recovery_file(home, [record for _, records in plan for record in records])
            print(f"Saved a recovery copy of the listed records: {path}")
            for scope, records in plan:
                ids = _remove_scope(client, home, store, scope, {record["id"]: record for record in records})
                _report("Removed", scope, ids)
        return 0
    except Exception as error:
        reason = str(error) if isinstance(error, ReclaimError) else type(error).__name__
        print(f"memd reclaim stopped: {reason}. If a reply from the daemon was lost, a removal may have "
              "happened without being reported; run without --apply to see what remains.")
        return 1
