"""A complete Prime review, manual and automatic, with only the model faked (HER-27).

Real memory-provider loader, installed plugin copy, parent ``AIAgent``, CLI slash dispatch,
auxiliary LLM route and subagent lifecycle. The model is a loopback OpenAI-compatible server.
No memd daemon runs: the endpoint is a closed loopback port.
"""

import json
import re
import shutil
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

_MEMD_PLUGIN = Path(__file__).resolve().parents[3] / "memd" / "clients" / "python"
_RULE = "RULE-VERIFY"


def _answer(body: dict) -> str:
    text = json.dumps(body["messages"])
    if "Review labeled Hermes task experiences" in text:
        refs = sorted(set(re.findall(r'experience_id\W+([0-9a-f]{32})', text)))
        return json.dumps({"should_refine": True, "body": f"{_RULE}: end deploy answers with VERIFIED.",
                           "evidence_refs": refs})
    if "[Prime validation run " in text:
        return "VERIFIED" if _RULE in text else "plain"
    return "done"


class _FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, payload: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        self._send(json.dumps({"object": "list", "data": [
            {"id": "fake-model", "object": "model", "context_length": 128000}]}).encode(), "application/json")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self.path.endswith("/chat/completions"):
            self.send_error(404)
            return
        self.server.requests.append(body)
        message = {"role": "assistant", "content": _answer(body)}
        usage = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
        base = {"id": "chatcmpl-fake", "created": 0, "model": "fake-model"}
        if not body.get("stream"):
            self._send(json.dumps({**base, "object": "chat.completion", "usage": usage, "choices": [
                {"index": 0, "finish_reason": "stop", "message": message}]}).encode(), "application/json")
            return
        chunks = [
            {**base, "object": "chat.completion.chunk",
             "choices": [{"index": 0, "delta": message, "finish_reason": None}]},
            {**base, "object": "chat.completion.chunk", "usage": usage,
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        ]
        stream = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        self._send(stream.encode(), "text/event-stream")


@pytest.fixture
def model_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeModel)
    server.daemon_threads = True
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def _write_config(home: Path, url: str, trigger: str) -> None:
    (home / "config.yaml").write_text(
        f"model:\n  default: fake-model\n  provider: custom\n  base_url: {url}\n"
        "  api_key: local-fake-key\n  context_length: 128000\n"
        "memory:\n  provider: hermes-memd\n"
        f"learning:\n  provider: prime\n  prime:\n    trigger: {trigger}\n    minimum_experiences: 3\n"
        "    validation_tasks:\n      - task_id: deploy\n        instructions: How do you finish a deploy?\n"
        "        checks:\n          - {type: contains, value: VERIFIED}\n",
        encoding="utf-8",
    )


@pytest.fixture
def home(tmp_path, monkeypatch):
    from hermes_cli.plugins import get_plugin_manager

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.delenv("HERMES_ENABLE_PROJECT_PLUGINS", raising=False)
    # Hermetic: nothing in this test may leave the machine.
    connect = socket.socket.connect

    def loopback_only(sock, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise OSError(f"non-loopback connection blocked: {address[0]}")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", loopback_only)
    shutil.copytree(_MEMD_PLUGIN, tmp_path / "plugins" / "hermes-memd",
                    ignore=shutil.ignore_patterns("__pycache__"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
    (tmp_path / "memd.json").write_text(json.dumps({"endpoint": f"tcp:127.0.0.1:{closed_port}"}))
    yield tmp_path
    get_plugin_manager().unload()


def test_manual_and_automatic_reviews_record_decisions(home, model_server, capsys):
    from cli import HermesCLI
    from run_agent import AIAgent

    url = f"http://127.0.0.1:{model_server.server_port}/v1"
    _write_config(home, url, "manual")
    agent = AIAgent(model="fake-model", provider="custom", base_url=url, api_key="local-fake-key",
                    enabled_toolsets=["todo"], quiet_mode=True, skip_context_files=True, platform="cli")
    cli = SimpleNamespace(agent=agent)

    def command(args):
        capsys.readouterr()
        HermesCLI._run_plugin_slash_command(cli, "/memd-learn", args)
        return capsys.readouterr().out

    def store():
        for _ in range(50):
            try:
                return json.loads((home / "learning" / "prime.json").read_text(encoding="utf-8"))
            except PermissionError:  # Windows: the review thread is atomically replacing it
                time.sleep(0.05)
        raise AssertionError("prime.json stayed locked")

    def turns(count):
        history = []
        for number in range(count):
            result = agent.run_conversation(f"deploy request {len(store_ids()) + 1}", conversation_history=history)
            history = result["messages"]
            assert result["final_response"] == "done", result

    def store_ids():
        return list(store()["experiences"]) if (home / "learning" / "prime.json").exists() else []

    try:
        turns(3)
        manual_ids = store_ids()
        assert len(manual_ids) == 3
        for experience_id in manual_ids:
            command(f"label {experience_id} success")
        reply = command("review")

        assert "accepted as version 1" in reply, (reply, store())
        # Validation subagents are not experiences of their own.
        assert store_ids() == manual_ids

        _write_config(home, url, "after_objective")
        turns(1)
        (new_id,) = set(store_ids()) - set(manual_ids)
        reply = command(f"label {new_id} success")
        assert "automatic Prime review queued" in reply, reply
        deadline = time.monotonic() + 240  # generous: loaded Windows runners build agents slowly
        while (trigger := next(iter(store()["automatic_triggers"].values())))["status"] == "queued":
            assert time.monotonic() < deadline, store()
            time.sleep(0.1)

        state = store()
        assert trigger["status"] == "completed", state
        assert sorted(item["status"] for item in state["proposals"].values()) == ["accepted", "rejected"], state
        assert state["scopes"]["global"]["active_version"] == 1

        # Each run compares its own guidance only: the baseline of the first review had none.
        children = [json.dumps(r["messages"]) for r in model_server.requests
                    if "[Prime validation run " in json.dumps(r["messages"])
                    and "Review labeled" not in json.dumps(r["messages"])]
        assert len(children) == 4
        assert [("## Evaluated procedural guidance" in text) for text in children] == [False] * 4
    finally:
        agent.close()
