"""Small synchronous client for the memd JSONL protocol."""

from __future__ import annotations

import json
import io
import socket
import threading
from typing import Any

DEFAULT_TIMEOUT = 5.0  # seconds, per connect and per I/O operation
MAX_LINE_BYTES = 1_048_576  # the daemon's cap on one request or response line
_PART_CHARS = 262_144  # of an oversized request per line; JSON escaping at most doubles it
_SECONDS_PER_RECORD = 0.1  # extra wait for a large exchange, whose changed records are embedded first
# What this plugin needs the daemon to advertise in ``ping``.
REQUIRED_CAPABILITIES = ("inventory_pages", "native_edit", "request_parts")


class MemoryServiceError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


class IncompatibleDaemonError(MemoryServiceError):
    def __init__(self, missing):
        super().__init__("incompatible_daemon",
                         f"the running memd daemon is older than this plugin (missing: {', '.join(missing)}). "
                         "Rebuild it with `hermes memory setup`, stop the running memd process and start Hermes again.")


class MemdClient:
    def __init__(self, *, socket_path: str | None = None, tcp_address: tuple[str, int] | None = None,
                 timeout: float = DEFAULT_TIMEOUT, pipe_name: str | None = None):
        if sum(endpoint is not None for endpoint in (socket_path,tcp_address,pipe_name)) != 1:
            raise ValueError("provide exactly one of socket_path, tcp_address or pipe_name")
        self.socket_path = socket_path
        self.tcp_address = tcp_address
        self.timeout = timeout
        self.pipe_name = pipe_name
        self._pipe: Any = None
        self._socket: socket.socket | None = None
        self._reader: Any = None
        self._lock = threading.Lock()
        self._request_id = 0

    def _connect(self) -> None:
        if self._socket is not None or self._pipe is not None:
            return
        if self.pipe_name is not None:
            if __package__:
                from .named_pipe import NamedPipe
            else:
                from named_pipe import NamedPipe
            self._pipe = NamedPipe(self.pipe_name, self.timeout)
            self._reader = io.BufferedReader(self._pipe)
            return
        if self.socket_path is not None:
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            connection.settimeout(self.timeout)
            try:
                connection.connect(self.socket_path)
            except Exception:
                connection.close()
                raise
        else:
            connection = socket.create_connection(self.tcp_address, timeout=self.timeout)
        self._socket = connection
        self._reader = connection.makefile("rb")

    def _disconnect(self) -> None:
        if self._reader is not None:
            self._reader.close()
        if self._socket is not None:
            self._socket.close()
        self._reader = self._socket = None
        self._pipe = None

    def request(self, op: str, **params: Any) -> dict[str, Any]:
        with self._lock:
            self._request_id += 1
            request_id = str(self._request_id)
            payload = {"v": 1, "id": request_id, "op": op, **params}
            try:
                self._connect()
                encoded = json.dumps(payload, separators=(",", ":")).encode() + b"\n"
                # Only a whole-inventory exchange may be larger than a line; the daemon refuses the rest.
                if op == "compare_exchange" and len(encoded) > MAX_LINE_BYTES:
                    return self._exchange_in_parts(request_id, encoded)
                return self._exchange(request_id, encoded)
            except Exception:
                self._disconnect()
                raise

    def _exchange(self, request_id: str, encoded: bytes) -> dict[str, Any]:
        if self._socket is not None:
            self._socket.sendall(encoded)
        else:
            remaining = memoryview(encoded)
            while remaining:
                written = self._pipe.write(remaining)
                if not written:
                    raise ConnectionError("memd pipe closed during write")
                remaining = remaining[written:]
        line = self._reader.readline(MAX_LINE_BYTES + 1)
        if not line or len(line) > MAX_LINE_BYTES:
            raise ConnectionError("memd closed the connection or returned an oversized response")
        response = json.loads(line)
        if not isinstance(response, dict) or response.get("v") != 1:
            raise ConnectionError("memd returned an invalid protocol response")
        if response.get("id") != request_id:
            if response.get("id") is None and response.get("error", {}).get("code") == "request_too_large":
                raise MemoryServiceError("request_too_large",response["error"]["message"])
            raise ConnectionError("memd response id did not match the request")
        if response.get("ok") is not True:
            error = response.get("error") or {}
            raise MemoryServiceError(str(error.get("code", "error")), str(error.get("message", "request failed")))
        return response["result"]

    def _exchange_in_parts(self, request_id: str, encoded: bytes) -> dict[str, Any]:
        """Send an oversized request as fragments the daemon joins; the last one returns its result."""
        text = encoded[:-1].decode("ascii")  # json.dumps escapes everything else
        for start in range(0, len(text), _PART_CHARS):
            part = {"v": 1, "id": request_id, "op": "part", "data": text[start:start + _PART_CHARS],
                    "last": start + _PART_CHARS >= len(text)}
            try:
                result = self._exchange(request_id, json.dumps(part, separators=(",", ":")).encode() + b"\n")
            except MemoryServiceError as error:
                if error.code == "unknown_operation":
                    raise IncompatibleDaemonError(["request_parts"]) from error
                raise
        return result

    def _wait_for(self, seconds: float) -> None:
        self._connect()
        if self._socket is not None:
            self._socket.settimeout(seconds)
        else:
            self._pipe.timeout = seconds

    def ping(self) -> dict[str, Any]:
        return self.request("ping")

    def require_compatible(self) -> None:
        offered = self.ping().get("capabilities") or []
        missing = [name for name in REQUIRED_CAPABILITIES if name not in offered]
        if missing:
            raise IncompatibleDaemonError(missing)

    def inventory(self, scope: dict[str, Any]) -> list[dict[str, Any]]:
        """Every record of an ownership scope, read in pages that fit the 1 MiB wire cap."""
        return list(self.inventory_records(scope))

    def inventory_records(self, scope: dict[str, Any], since: float | None = None):
        """The same records one page at a time, for callers that keep only part of each. With
        ``since`` (Unix seconds) the daemon returns just the records updated later."""
        after: int | None = 0
        while after is not None:
            options = {} if since is None else {"since": since}
            page = self.request("inventory", scope=scope, after=after, **options)
            if "next" not in page:  # an older daemon ignores the cursor
                raise IncompatibleDaemonError(["inventory_pages"])
            yield from page["entries"]
            after = page["next"]

    def snapshot_candidates(self, scopes: list[dict[str, Any]], limit: int) -> dict[str, Any] | None:
        """The facts a startup list may hold, selected by the daemon: ``{"entries", "total"}``.
        None from a daemon that cannot select, whose records the caller then lists itself."""
        try:
            return self.request("snapshot_candidates", scopes=scopes, limit=limit)
        except MemoryServiceError as error:
            if error.code == "unknown_operation":
                return None
            raise

    def edit_native(self, scope: dict[str, Any], edit: dict[str, Any]) -> dict[str, Any]:
        """Apply native memory operations atomically in the daemon (``native_edit``)."""
        try:
            return self.request("native_edit", scope=scope, edit=edit)
        except MemoryServiceError as error:
            if error.code == "unknown_operation":
                raise IncompatibleDaemonError(["native_edit"]) from error
            raise

    def compare_exchange(self, scope, expected, desired) -> bool:
        held = {record["id"]: record for record in expected}
        changed = sum(held.get(record["id"]) != record for record in desired)
        self._wait_for(self.timeout + changed * _SECONDS_PER_RECORD)
        try:
            return self.request("compare_exchange", scope=scope, expected=expected, desired=desired)["committed"]
        finally:
            if self._socket is not None or self._pipe is not None:
                self._wait_for(self.timeout)

    def store(self, entry: dict[str, Any]) -> str:
        return self.request("store", entry=entry)["id"]

    def retrieve(self, query: str, k: int = 5, *, scope: dict[str, Any] | None = None,
                 mode: str | None = None, include_superseded: bool = False) -> list[dict[str, Any]]:
        options: dict[str, Any] = {}
        if scope is not None:
            options["scope"] = scope
        if mode is not None:
            options["mode"] = mode
        if include_superseded:
            options["include_superseded"] = True
        return self.request("retrieve", query=query, k=k, **options)["hits"]

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        return self.request("get_memory", memory_id=memory_id)["entry"]

    def update_memory(self, entry: dict[str, Any]) -> str:
        """Replace an existing complete record (including text); embedding is regenerated."""
        return self.request("update_memory", entry=entry)["id"]

    def delete_memory(self, memory_id: str) -> bool:
        return self.request("delete_memory", memory_id=memory_id)["deleted"]

    def source_lookup(self, memory_id: str) -> dict[str, Any]:
        return self.request("source_lookup", memory_id=memory_id)

    def search_sessions(self, query: str) -> list[dict[str, Any]]:
        return self.request("search_sessions", query=query)["hits"]

    def close(self) -> None:
        with self._lock:
            self._disconnect()

    def __enter__(self) -> "MemdClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
