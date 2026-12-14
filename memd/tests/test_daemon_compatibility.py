"""A plugin must refuse a daemon that lacks what it needs, instead of failing later one call at a time."""
import json
import socketserver
import threading

import pytest

import memd.clients.python.hermes_bridge as bridge
from memd.clients.python.memory_client import IncompatibleDaemonError, MemdClient
from memd.tests.test_profile_storage import _Daemon, _record


class _OlderDaemon(socketserver.StreamRequestHandler):
    """Answers as a daemon built before capabilities existed."""

    def handle(self):
        for line in self.rfile:
            request = json.loads(line)
            reply = {"v": 1, "id": request["id"], "ok": True}
            if request["op"] == "ping":
                reply["result"] = {"status": "ok"}
            elif request["op"] == "inventory":
                reply["result"] = {"entries": []}  # ignores the page cursor
            else:
                reply = {**reply, "ok": False, "error": {"code": "unknown_operation", "message": "supported ops: ping"}}
            self.wfile.write(json.dumps(reply).encode() + b"\n")


@pytest.fixture
def older():
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _OlderDaemon)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address
    finally:
        server.shutdown()
        server.server_close()


def test_an_older_daemon_is_refused_with_what_to_do(older, tmp_path):
    endpoint = f"tcp:127.0.0.1:{older[1]}"
    provider = bridge.MemdMemoryProvider({"endpoint": endpoint})
    with pytest.raises(IncompatibleDaemonError, match="older than this plugin.*native_edit"):
        provider.initialize("s", hermes_home=str(tmp_path))
    # Paths that never run the handshake refuse as well, rather than reading a partial answer.
    with MemdClient(tcp_address=older) as client:
        scope = {"namespace": "n", "access_scope": "private", "agent_id": None}
        for call in (lambda: client.inventory(scope), lambda: client.edit_native(scope, {"ops": []})):
            with pytest.raises(IncompatibleDaemonError):
                call()


def test_the_current_daemon_is_accepted(tmp_path):
    daemon = _Daemon(tmp_path / "memories.db")
    try:
        with daemon.client() as client:
            client.require_compatible()
    finally:
        daemon.stop()


def test_listing_since_a_time_returns_only_later_writes(tmp_path):
    """The per-message update check must not read the whole inventory, across pages included."""
    daemon = _Daemon(tmp_path / "memories.db")
    scope = {"namespace": "n", "access_scope": "private", "agent_id": None}
    other = {**scope, "namespace": "m"}
    try:
        with daemon.client() as client:
            old = [_record(scope, f"old-{i}", f"old {i}") for i in range(3)]  # stamped 2020
            new = [{**_record(scope, f"new-{i}", f"new {i} " + "x" * 300_000),
                    "updated_at": "2030-01-01T00:00:00.123456789Z"} for i in range(4)]
            assert client.compare_exchange(scope, [], old + new)
            assert client.compare_exchange(other, [], [{**_record(other, "theirs", "theirs"),
                                                        "updated_at": "2030-01-01T00:00:00Z"}])
            since = 1_800_000_000  # 2027
            assert [r["id"] for r in client.inventory_records(scope, since=since)] == [r["id"] for r in new]
            assert len(client.inventory(scope)) == 7
            assert list(client.inventory_records(scope, since=2_000_000_000)) == []
    finally:
        daemon.stop()
