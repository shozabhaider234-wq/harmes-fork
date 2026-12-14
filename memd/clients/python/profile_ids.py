"""A profile's persistent memory identity.

memd records are stored under ``<namespace>:<profile identity>``. Deriving that identity from the profile's absolute
path made every move, restore, transfer or copy of a profile lose sight of its own records. The identity now lives in
``<home>/memd/identity.json`` and travels with the profile directory.

* new profile            -> a fresh random id.
* moved / restored / transferred profile, restart -> the file travels, the id is unchanged.
* copy or clone          -> the copy inherits the id (it inherits the records, which sit in its own store file next to
                            the file) and keeps writing to its own store through its own daemon, so the original is not
                            touched. A copy that is served by a SHARED daemon (explicit non-default endpoint) while the
                            original still exists would write into the original's namespace; it is given a new id instead
                            (``fork``) and starts without the inherited records (adopt explicitly with ``adopt``).
* profile that predates this file -> the namespace its own store already holds is pinned as its id (no record is
  rewritten, moved or deleted), so nothing changes for existing data; the old path hash stays accepted in source refs.

``identity.json`` is the only thing written. Removing it before the profile moves again restores the old behaviour.
"""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import uuid

from hermes_constants import hermes_home_key

logger = logging.getLogger(__name__)

FILE = "identity.json"
_LEGACY = re.compile(r"[0-9a-f]{64}")


class IdentityError(RuntimeError):
    pass


def path_identity(home):
    """The old path-derived id. Still names the default pipe (a machine-global resource) and old source refs."""
    return hashlib.sha256(hermes_home_key(home).encode()).hexdigest()


def _file(home):
    return Path(home) / "memd" / FILE


def read(home):
    """The identity document, or None when this profile has none yet. A damaged file raises: minting a new id over it
    would orphan every record this profile holds."""
    path = _file(home)
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(document.get("profile_id"), str) or not document["profile_id"]:
            raise ValueError("missing profile_id")
        return document
    except (OSError, ValueError) as error:
        raise IdentityError(f"{path} is damaged ({error}); restore it from a backup or delete it to adopt the "
                            f"namespace this profile's store holds") from error


def peek(home):
    """The id without creating anything (for looking at other profiles); path hash when none is saved."""
    try:
        document = read(home)
    except IdentityError:
        return path_identity(home)
    return document["profile_id"] if document else path_identity(home)


def aliases(home):
    """Earlier ids whose source refs still point into this profile."""
    try:
        document = read(home)
    except IdentityError:
        return {path_identity(home)}
    return {path_identity(home), *(document or {}).get("aliases", [])}


def store_namespaces(store, prefix):
    """``{base id: record count}`` for ``<prefix>:<64 hex>[:user]`` namespaces held by a store file; read-only."""
    if not store or not Path(store).is_file():
        return {}
    found = {}
    try:
        db = sqlite3.connect(Path(store).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            for namespace, count in db.execute("SELECT namespace, COUNT(*) FROM memories GROUP BY namespace"):
                head, _, rest = namespace.partition(":")
                base = rest.removesuffix(":user")
                if head == prefix and _LEGACY.fullmatch(base):
                    found[base] = found.get(base, 0) + count
        finally:
            db.close()
    except sqlite3.Error:
        return {}
    return found


def _write_new(path, document):
    """Create the file unless another process just did (hard link fails on an existing target)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    temporary.write_text(json.dumps(document, indent=2), encoding="utf-8")
    try:
        os.link(temporary, path)
        return True
    except FileExistsError:
        return False
    finally:
        temporary.unlink(missing_ok=True)


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def ensure(home, *, store=None, prefix="hermes", shared_endpoint=False):
    """The identity document, created on first use. ``store`` is this profile's own database file."""
    document = read(home)
    here = str(Path(home).resolve())
    if document is not None:
        if shared_endpoint and document.get("last_home") not in (None, here) and Path(document["last_home"]).is_dir() \
                and (Path(document["last_home"]) / "memd" / FILE).is_file():
            return _fork(home, document, here)
        if document.get("last_home") != here:
            document["last_home"] = here
            _replace(home, document)
        return document
    held = store_namespaces(store, prefix)
    legacy, own = path_identity(home), None
    if legacy in held:
        own, why = legacy, "records under this path's namespace"
    elif len(held) == 1:
        own, why = next(iter(held)), "the only namespace this profile's store holds"
    elif held:
        logger.warning("memd: store holds several namespaces (%s) and none is this path's; starting a new identity. "
                       "Adopt one with `hermes memd identity --adopt <id>`.", ", ".join(sorted(held)))
    if own is not None:
        document = {"schema": 1, "profile_id": own, "created_at": _now(), "last_home": here, "origin": "adopted",
                    "aliases": sorted({legacy, own}), "migration": {"reason": why, "records": held[own], "rewritten": 0,
                                                                     "verified": True}}
    else:
        document = {"schema": 1, "profile_id": uuid.uuid4().hex, "created_at": _now(), "last_home": here,
                    "origin": "new", "aliases": [legacy]}
    if not _write_new(_file(home), document):
        document = read(home)  # another process won the race
    return document


def _replace(home, document):
    from utils import atomic_json_write
    atomic_json_write(_file(home), document)


def _fork(home, parent, here):
    document = {"schema": 1, "profile_id": uuid.uuid4().hex, "created_at": _now(), "last_home": here, "origin": "fork",
                "parent_id": parent["profile_id"], "aliases": [path_identity(home)]}
    _replace(home, document)
    logger.warning("memd: %s is a copy of %s sharing a daemon; it gets its own identity and starts without the "
                   "inherited records (`hermes memd identity --adopt %s` inherits them).", here, parent.get("last_home"),
                   parent["profile_id"])
    return document


def adopt(home, namespace_id):
    """Make an existing namespace this profile's identity (explicit; the previous id stays an alias)."""
    document = read(home) or {"schema": 1, "created_at": _now(), "aliases": [path_identity(home)]}
    previous = document.get("profile_id")
    document.update(profile_id=namespace_id, last_home=str(Path(home).resolve()), origin="adopted")
    document["aliases"] = sorted({*document.get("aliases", []), *([previous] if previous else []), namespace_id})
    _replace(home, document)
    return document


def forget(home):
    """Roll back to path-derived identity: remove the file. Only safe while the profile sits where it was created."""
    _file(home).unlink(missing_ok=True)
