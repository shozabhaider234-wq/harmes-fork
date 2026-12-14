"""Native Hermes memory semantics with Rust inventory/transaction persistence."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import threading
from uuid import uuid4

from tools.memory_tool_store import MemoryStore
from . import tier_policy, write_checks
from .memory_client import MemdClient, MemoryServiceError

# The daemon refuses an edit that no longer applies; the current entries then say why. If they
# say it does apply, another writer changed them in between, and the edit is sent again.
EDIT_ATTEMPTS = 5
_CONFLICT = "Memory changed concurrently; retry against the current inventory."
# Past events accumulate and are searched, never injected, so they get their own, much larger room.
EPISODIC_CHAR_LIMIT = 100_000


def _kind(record):
    return record.get("kind", "semantic")


def _not_among(result):
    """The refusal that means the entry is not among the entries just read (it may be of the other kind)."""
    error = str(result.get("error", "")) if isinstance(result, dict) else ""
    return "No entry matched" in error or "Entry changed since it was staged" in error


class RustMemoryStore(MemoryStore):
    uses_markdown = False

    def __init__(self, *, endpoint, scope, home, episodic_char_limit=EPISODIC_CHAR_LIMIT, write_checks=True,
                 semantic_storage_limit=None, user_storage_limit=None, **kwargs):
        super().__init__(**kwargs)
        # Decoupled storage: with these set, the standing limits (memory_char_limit / user_char_limit) bound only what the
        # startup snapshot may list, and a fact that does not fit is kept as a retrievable memory up to this much storage.
        self.storage_limits = {"memory": semantic_storage_limit, "user": user_storage_limit}
        self.tiered = semantic_storage_limit is not None or user_storage_limit is not None
        self._tier_override = ContextVar("memd_tier_override", default=None)
        self._tier_view = ContextVar("memd_tier_view", default=None)
        self.endpoint, self.scope, self.home = endpoint, scope, home
        self.write_checks = write_checks
        self.episodic_char_limit = episodic_char_limit
        # Standing memory is the semantic records; only remembering an event works on the others.
        self._working_kind = ContextVar("memd_working_kind", default="semantic")
        self._view_all = ContextVar("memd_view_all", default=False)
        self._lock = threading.RLock()
        self._provenance = ContextVar("memd_native_provenance", default={})
        self._explicit_record = ContextVar("memd_explicit_record", default={})
        self._written = ContextVar("memd_written_ids", default=None)

    def _scope(self, target):
        return {**self.scope, "namespace": self.scope["namespace"] + (":user" if target == "user" else "")}

    @contextmanager
    def write_context(self, metadata):
        token = self._provenance.set(metadata)
        try:
            yield
        finally:
            self._provenance.reset(token)

    def _char_limit(self, target):
        return self.episodic_char_limit if self._working_kind.get() == "episodic" else super()._char_limit(target)

    def _other_char_limit(self, target):
        return super()._char_limit(target) if self._working_kind.get() == "episodic" else self.episodic_char_limit

    def resolve_entry(self, target, old_text, verb):
        """Standing entries first, then past events, as the daemon locates them."""
        result = super().resolve_entry(target, old_text, verb)
        if result.get("success") or not _not_among(result):
            return result
        for kind, view in self._other_views():
            with self._view(kind, view):
                result = super().resolve_entry(target, old_text, verb)
            if result.get("success") or not _not_among(result):
                break
        return result

    @contextmanager
    def _view(self, kind, tier):
        """Look at one kind (and, for standing memory under decoupled storage, one tier)."""
        kinds, tiers = self._working_kind.set(kind), self._tier_view.set(tier)
        try:
            yield
        finally:
            self._tier_view.reset(tiers)
            self._working_kind.reset(kinds)

    def _other_views(self):
        """What to look at when the entry is not among the current entries: standing, then retrievable, then past events."""
        kind = self._working_kind.get()
        if not self.tiered:
            return [("episodic" if kind == "semantic" else "semantic", None)]
        if kind == "episodic":
            return [("semantic", tier_policy.STANDING), ("semantic", tier_policy.RETRIEVABLE)]
        current = self._tier_view.get() or tier_policy.STANDING
        other = tier_policy.RETRIEVABLE if current == tier_policy.STANDING else tier_policy.STANDING
        return [("semantic", other), ("episodic", None)]

    def resolve_batch_entries(self, target, operations):
        """A batch may reach into past events, so both kinds are in view."""
        token = self._view_all.set(True)
        try:
            return super().resolve_batch_entries(target, operations)
        finally:
            self._view_all.reset(token)

    def _read_file(self, path):
        # The inherited loader supplies native threat scanning and a frozen snapshot.
        # No Markdown content is read, imported or written.
        target = "user" if path.name == "USER.md" else "memory"
        with MemdClient(**self.endpoint) as client:
            return [r["content"] for r in client.inventory_records(self._scope(target)) if _kind(r) == "semantic"]

    def _path_for(self, target):
        return self.home / "memories" / ("USER.md" if target == "user" else "MEMORY.md")

    def _changes(self, target, content):
        """The record fields this write sets, for a new entry or on top of the one it replaces."""
        metadata = {k:str(v) for k,v in self._provenance.get().items() if v is not None}
        explicit = self._explicit_record.get()
        changes = {**explicit, "content":content, "updated_at":datetime.now(timezone.utc).isoformat()}
        changes["metadata"] = {**explicit.get("metadata",{}), **metadata, "hermes_target":target}
        if metadata.get("session_id"):
            from .hermes_bridge import source_reference
            changes["session_id"] = metadata["session_id"]
            changes["source_ref"] = metadata.get("source_ref") or source_reference(self.home, metadata["session_id"])
        elif metadata.get("source_ref"):
            changes["source_ref"] = metadata["source_ref"]
        return changes

    def _wire(self, target, op):
        action = op["action"]
        if action == "clear":
            return {"action":action}
        wire = {"action":action}
        if action != "add":
            wire.update(old_text=op.get("old_text") or "", matched_entry=op.get("matched_entry"))
        if action != "remove":
            changes = self._changes(target, op["content"])
            if action == "add" and self.tiered and changes.get("kind", "semantic") != "episodic":
                tier = self._tier_override.get() or tier_policy.tier_for(
                    target, op["content"], changes["metadata"], changes)
                changes["metadata"] = {**changes["metadata"], "tier":tier}
            elif action == "replace" and self.tiered and self._tier_override.get():
                changes["metadata"] = {**changes["metadata"], "tier":self._tier_override.get()}
            if action == "add":
                changes = {"id":"mem_" + uuid4().hex, "created_at":changes["updated_at"],
                           "category":"preference" if target == "user" else "fact", "tags":[], "kind":"semantic",
                           "search_text":"", **self._scope(target), **changes}
            wire["record"] = changes
        return wire

    def remember(self, record, metadata, target="memory"):
        record = {**record, "content":record["content"].strip()}
        token = self._explicit_record.set(record)
        written = []
        collect = self._written.set(written)
        working = self._working_kind.set(_kind(record))
        try:
            with self.write_context(metadata):
                result = self.add(target, record["content"])
            if not result.get("success"):
                raise RuntimeError(result.get("error", "memory write failed"))
            if not written or not written[-1]:
                raise RuntimeError("memory write failed: the daemon returned no record ID")
            return written[-1]
        finally:
            self._working_kind.reset(working)
            self._written.reset(collect)
            self._explicit_record.reset(token)

    def _read_entries(self, client, target):
        kind, everything = self._working_kind.get(), self._view_all.get()
        view = self._tier_view.get() if self.tiered else None
        self._set_entries(target, list(dict.fromkeys(
            r["content"] for r in client.inventory_records(self._scope(target))
            if everything or (_kind(r) == kind and (view is None or kind != "semantic"
                                                    or tier_policy.is_retrievable(r) == (view == tier_policy.RETRIEVABLE))))))
        return self._entries_for(target)

    def _send(self, client, target, ops, *, limit, batch=False, dry_run=False):
        edit = {"ops":[self._wire(target, op) for op in ops], "limit":limit, "batch":batch, "dry_run":dry_run,
                "kind":self._working_kind.get(), "other_limit":None if limit is None else self._other_char_limit(target),
                "operation_id":self._provenance.get().get("review_operation_id")}
        if self.tiered and self.storage_limits.get(target) and limit is not None:
            edit["total_limit"] = self.storage_limits[target]
        return client.edit_native(self._scope(target), edit)

    def _saved(self, target, outcome, message, extra):
        response = self._success_response(target, message, **extra)
        # Counted by the daemon: the entries held here may be older than the store.
        response["usage"] = self._usage_pct(target, outcome["chars"])
        response["entry_count"] = outcome["count"]
        if outcome.get("overflow"):
            response["stored_as"] = "retrievable"
            response["message"] = (f"{response.get('message') or 'Entry saved.'} Standing memory is full, so it is kept as a "
                                   "retrievable memory: searchable with recall, not listed at startup.")
        return response

    def _committed(self, target, ops, outcome, batch):
        written = self._written.get()
        if written is not None:
            written.extend(outcome["ids"])
        status, previous = outcome["status"], outcome["previous"]
        entries = list(self._entries_for(target))
        for op, old in zip(ops, previous):
            new = None if op["action"] == "remove" else op["content"]
            if old in entries:
                entries[entries.index(old):entries.index(old) + 1] = [] if new is None else [new]
            elif op["action"] == "add" and new not in entries and status == "committed":
                entries.append(new)
        self._set_entries(target, entries)
        if status == "replayed":
            # The receipt was committed in the SAME transaction as the memory. A lost
            # response or process crash cannot replay an already committed operation.
            return self._saved(target, outcome, None, {})
        if batch:
            return self._saved(target, outcome, f"Applied {len(ops)} operation(s).", self._batch_fields(ops, previous))
        action = ops[0]["action"]
        if action == "add":
            message = "Entry added." if status == "committed" else "Entry already exists (no duplicate added)."
            return self._saved(target, outcome, message, {})
        verb = "removed" if action == "remove" else "replaced"
        return self._saved(target, outcome, f"Entry {verb}.", {f"{verb}_entry":previous[0]})

    def _commit(self, target, mutate, ops, *, batch=False, skip_drift=False):
        """Check a single new memory against the most similar stored one, then apply it (see ``write_checks``):
        a repeat is not stored again, a correction replaces what it corrects, a conflict is stored with a
        warning, and a dated incident is recorded as an event."""
        if self.write_checks and batch and all(op["action"] == "add" and op.get("content") for op in ops):
            return self._add_each(target, [op["content"] for op in ops])
        explicit = self._explicit_record.get()  # set by memd_memory remember (the review's route too)
        label = None
        if len(ops) == 1 and ops[0]["action"] == "add" and ops[0].get("content"):
            label, text = write_checks.split_class(ops[0]["content"])
            if label and text.strip():
                ops = [{**ops[0], "content":text.strip()}]
            else:
                label = None
        if not (self.write_checks and explicit.get("kind") != "episodic" and not batch and len(ops) == 1
                and ops[0]["action"] == "add" and ops[0].get("content")):
            return self._apply(target, mutate, ops, batch=batch)
        content = ops[0]["content"]
        event = (self._working_kind.get() == "semantic" and not explicit.get("kind")
                 and (label == "event" or (label is None and write_checks.is_event(content))))
        tokens = []
        if event:
            tokens = [(self._working_kind, self._working_kind.set("episodic")),
                      (self._explicit_record, self._explicit_record.set({**explicit, "kind":"episodic"}))]
        try:
            near, near_target = None, target
            try:
                with self._lock, MemdClient(**self.endpoint) as client:
                    # The same fact may sit under the other target (user / memory): look at both.
                    for each in dict.fromkeys((target, "memory" if target == "user" else "user")):
                        outcome = self._send(client, each, ops, limit=self._char_limit(each), dry_run=True)
                        if outcome["status"] != "checked":  # a daemon that does not know dry runs wrote it
                            return self._committed(target, ops, outcome, False)
                        found = (outcome.get("near") or [None])[0]
                        if found and (near is None or found["distance"] < near["distance"]):
                            near, near_target = found, each
            except Exception:
                near = None  # the check is advisory: without it the memory is simply stored
            if not near:
                return self._apply(target, mutate, ops, batch=False)
            verdict = write_checks.decide(near["content"], content, near["distance"])
            if verdict == "duplicate":
                if self._written.get() is not None:
                    self._written.get().append(near["id"])
                return self._saved(target, outcome, f"Not added: already stored as \"{near['content']}\".", {})
            if verdict in ("correction", "enrichment") and not event:
                changed = {**self._explicit_record.get()}
                changed["metadata"] = {**changed.get("metadata", {}), "previous_content":near["content"]}
                token = self._explicit_record.set(changed)
                try:
                    if near_target != target:  # the old value sits under the other target: drop it, add this one
                        gone = {"action":"remove", "old_text":near["content"], "matched_entry":near["content"]}
                        if self._apply(near_target, mutate, [gone], batch=False).get("success"):
                            return self._apply(target, mutate, ops, batch=False)
                        return self._apply(target, mutate, ops, batch=False)
                    replace = {"action":"replace", "old_text":near["content"], "matched_entry":near["content"], "content":content}
                    return self._apply(target, mutate, [replace], batch=False)
                finally:
                    self._explicit_record.reset(token)
            result = self._apply(target, mutate, ops, batch=False)
            if verdict == "conflict" and result.get("success"):
                result["warning"] = f"This may disagree with the stored memory \"{near['content']}\"; replace it if it is out of date."
            return result
        finally:
            for variable, token in reversed(tokens):
                variable.reset(token)

    def _add_each(self, target, contents):
        """Adds sent together are checked one by one, as each may repeat or correct a stored entry. A review's
        receipt is per entry, or the daemon would take the second entry for a replay of the first."""
        provenance = self._provenance.get()
        receipt = provenance.get("review_operation_id")
        results = []
        for index, content in enumerate(contents):
            token = self._provenance.set({**provenance, "review_operation_id":f"{receipt}:{index}"} if receipt
                                         else provenance)
            try:
                results.append(self.add(target, content))
            finally:
                self._provenance.reset(token)
        failed = [r for r in results if not r.get("success")]
        if failed:
            saved = len(results) - len(failed)
            return {**failed[0], "error":f"{failed[0].get('error', '')} {saved} of {len(results)} entries were saved."}
        replaced = {i:r["replaced_entry"] for i, r in enumerate(results, 1) if r.get("replaced_entry")}
        return {**results[-1], "message":f"Applied {len(results)} operation(s).",
                **({"replaced_entries":replaced} if replaced else {})}

    def _apply(self, target, mutate, ops, *, batch=False):
        """Send the operations themselves: the daemon applies them atomically, so a save costs
        the same however large the inventory is, and writers never overwrite each other."""
        valid = all(op["action"] in ("add", "replace", "remove")
                    and (op["action"] == "remove" or op.get("content"))
                    and (op["action"] == "add" or op.get("old_text")) for op in ops)
        with self._lock:
            try:
                with MemdClient(**self.endpoint) as client:
                    for _attempt in range(EDIT_ATTEMPTS):
                        if valid:
                            outcome = self._send(client, target, ops, limit=self._char_limit(target), batch=batch)
                            if outcome["status"] != "rejected":
                                return self._committed(target, ops, outcome, batch)
                            if (self.tiered and not batch and self._tier_override.get() is None
                                    and self._working_kind.get() == "semantic"
                                    and any(op["action"] in ("add", "replace") for op in ops)):
                                # Standing memory has no room: keep it searchable instead of refusing it.
                                token = self._tier_override.set(tier_policy.RETRIEVABLE)
                                try:
                                    outcome = self._send(client, target, ops, limit=self._char_limit(target))
                                finally:
                                    self._tier_override.reset(token)
                                if outcome["status"] != "rejected":
                                    outcome["overflow"] = True
                                    return self._committed(target, ops, outcome, batch)
                        # Refused: the inherited operation explains why against the current entries; an
                        # entry the standing ones do not hold is looked for among the past events.
                        result = mutate(self._read_entries(client, target), self._char_limit(target))
                        if _not_among(result):
                            for kind, view in self._other_views():
                                with self._view(kind, view):
                                    second = mutate(self._read_entries(client, target), self._char_limit(target))
                                if isinstance(second, dict) and not _not_among(second):
                                    return second
                        if isinstance(result, dict):
                            return result
                    return {"success":False, "error":_CONFLICT}
            except Exception as error:
                return {"success":False, "error":f"Rust memory persistence failed: {error}"}

    def reconcile_candidates(self, queries, *, per_query=None, recent=8, recent_days=14):
        """Stored records a review of these messages may repeat or change, from every enabled target and both
        kinds, best first: each query's first hit before any query's second, then the latest writes (a
        correction often concerns something said recently in words no search matches)."""
        targets = [t for t in ("user", "memory") if self.target_enabled(t)]
        # A single search goes deeper, or it would leave most of the reviewer's candidate room unused
        # (candidate_recall.py: 14 of 20 targets at 6 hits per store, 20 of 20 at 20).
        per_query = per_query or max(10, 20 // max(len(queries), 1))
        ranked, latest = {}, []

        def record(target, entry, identifier):
            return {"id":identifier, "target":target, "kind":_kind(entry), "content":entry.get("content", ""),
                    "metadata":entry.get("metadata") or {}, "updated_at":entry.get("updated_at", "")}

        def consider(rank, found):
            if found["content"] and (found["id"] not in ranked or rank < ranked[found["id"]][0]):
                ranked[found["id"]] = (rank, found)

        since = datetime.now(timezone.utc).timestamp() - recent_days * 86400
        with MemdClient(**self.endpoint) as client:
            for target in targets:
                for number, query in enumerate(queries):
                    hits = client.retrieve(query, k=per_query, scope=self._scope(target), mode="hybrid")
                    for place, hit in enumerate(hits):
                        consider((0, place, number), record(target, hit.get("entry") or {}, hit["id"]))
                latest += [record(target, entry, entry["id"])
                           for entry in client.inventory_records(self._scope(target), since=since)
                           if not entry.get("superseded_by")]
        latest.sort(key=lambda found: found["updated_at"], reverse=True)
        for place, found in enumerate(latest[:recent]):
            consider((1, place, 0), found)
        return [found for _, found in sorted(ranked.values(), key=lambda item: item[0])]

    def _send_tiered_write(self, client, send_one, write, operation):
        """One write; a standing add or replace the standing budget refuses is retried as retrievable."""
        status = send_one(client, [write], operation)["status"]
        if status == "rejected" and self.tiered and write["action"] in ("add", "replace") and write.get("kind") != "episodic":
            token = self._tier_override.set(tier_policy.RETRIEVABLE)
            try:
                status = send_one(client, [write], operation)["status"]
            finally:
                self._tier_override.reset(token)
        return status

    def reconcile_apply(self, target, writes, receipt):
        """Apply a review's checked writes to *target* as they are (no ``write_checks``): all in one
        transaction, or, if the daemon refuses that, one by one. Returns a status per write: ``committed``,
        ``unchanged`` or ``replayed``; ``stale`` when the entry to replace changed since the review saw it;
        ``full``; ``duplicate`` when the new text is already another entry."""
        def send(client, group, operation):
            token = self._provenance.set({**self._provenance.get(), "review_operation_id":operation})
            try:
                wire = []
                for write in group:
                    extra = {"metadata":write["metadata"]}
                    if write["action"] == "add":
                        extra["kind"] = write["kind"]
                    explicit = self._explicit_record.set(extra)
                    try:
                        wire.append(self._wire(target, write))
                    finally:
                        self._explicit_record.reset(explicit)
                edit = {"ops":wire, "kind":"semantic", "limit":MemoryStore._char_limit(self, target),
                        "other_limit":self.episodic_char_limit, "operation_id":operation}
                if self.tiered and self.storage_limits.get(target):
                    edit["total_limit"] = self.storage_limits[target]
                return client.edit_native(self._scope(target), edit)
            finally:
                self._provenance.reset(token)

        with self._lock, MemdClient(**self.endpoint) as client:
            try:
                outcome = send(client, writes, receipt)
                if outcome["status"] != "rejected":
                    return [outcome["status"]] * len(writes)
            except MemoryServiceError as error:
                if "duplicate" not in str(error):
                    raise
            statuses = []
            for number, write in enumerate(writes):
                try:
                    status = self._send_tiered_write(client, send, write, f"{receipt}:{number}")
                except MemoryServiceError as error:
                    if "duplicate" not in str(error):
                        raise
                    status = "duplicate"
                if status == "rejected":
                    entries = {entry["content"] for entry in client.inventory_records(self._scope(target))}
                    gone = write["action"] == "replace" and write["matched_entry"] not in entries
                    status = "stale" if gone else "full"
                statuses.append(status)
            return statuses

    @staticmethod
    def _difference(old, new):
        """Operations that turn *old* into *new*, for callers that hand over a whole list."""
        gone = [entry for entry in old if entry not in new]
        came = [entry for entry in new if entry not in old]
        ops = [{"action":"replace", "old_text":a, "matched_entry":a, "content":b} for a, b in zip(gone, came)]
        ops += [{"action":"remove", "old_text":a, "matched_entry":a} for a in gone[len(came):]]
        return ops + [{"action":"add", "content":b} for b in came[len(gone):]]

    def clear(self, target):
        """Erase everything stored for *target*, past events included."""
        with self._lock:
            try:
                with MemdClient(**self.endpoint) as client:
                    outcome = self._send(client, target, [{"action":"clear"}], limit=None)
                self._set_entries(target, [])
                return self._saved(target, outcome, "Memory cleared.", {})
            except Exception as error:
                return {"success":False, "error":f"Rust memory persistence failed: {error}"}

    def export_entries(self, target):
        """Every stored text of *target*, past events included, for a copy kept outside memd."""
        with MemdClient(**self.endpoint) as client:
            return list(dict.fromkeys(r["content"] for r in client.inventory_records(self._scope(target))))

    def _mutate(self, target, mutate, *, skip_drift=False):
        """Read the whole inventory and run *mutate* on it: dry runs, exports, resets and
        edits from outside the memory tool. Whatever it changes is applied as operations."""
        with self._lock:
            try:
                with MemdClient(**self.endpoint) as client:
                    for _attempt in range(EDIT_ATTEMPTS):
                        entries = self._read_entries(client, target)
                        result = mutate(list(entries), self._char_limit(target))
                        if isinstance(result, dict):
                            return result
                        extra = result[2] if len(result) > 2 else {}
                        ops = self._difference(entries, result[0])
                        if ops:
                            outcome = self._send(client, target, ops, limit=None)
                            if outcome["status"] == "rejected":
                                continue
                        self._set_entries(target, result[0])
                        return self._success_response(target, result[1], **extra)
                    return {"success":False, "error":_CONFLICT}
            except Exception as error:
                return {"success":False, "error":f"Rust memory persistence failed: {error}"}
