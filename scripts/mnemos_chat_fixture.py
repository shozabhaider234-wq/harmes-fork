"""Local deterministic endpoint for validating an installed terminal and memory tools."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import subprocess
import threading
import time

CANARY = "Cobalt-Badger-742"
MODEL = "mnemos-test"


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _json(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        self._json({"object": "list", "data": [{"id": MODEL, "object": "model"}]})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = req.get("messages", [])
        users = [m.get("content") for m in messages if m.get("role") == "user"]
        last = str(users[-1]) if users else ""
        tools = {t.get("function", {}).get("name") for t in req.get("tools", [])}
        tool_results = [str(m.get("content")) for m in messages if m.get("role") == "tool"]
        tool = None
        response = '{"operations":[]}'
        if "remember the release canary" in last.lower() and "memd_memory" in tools:
            if not tool_results:
                tool = {"action": "remember", "target": "memory",
                        "record": {"content": f"The release canary for the Mnemos install test is {CANARY}.",
                                   "kind": "semantic", "tags": ["release canary"]}}
            else:
                response = "Canary saved." if any('id' in result for result in tool_results) else "Save missing."
        elif "what was the release canary" in last.lower() and "memd_memory" in tools:
            if CANARY in str(messages):
                self.server.memory_observed.set()
                response = f"The release canary was {CANARY}."
            elif not tool_results:
                tool = {"action": "recall", "query": "release canary for the Mnemos install test"}
            else:
                response = "No retrieved canary."
        elif "terminal streaming check" in last.lower():
            response = "Mnemos streaming arrived."

        msg = {"role": "assistant", "content": response}
        finish = "stop"
        if tool:
            call = {"id": "call_mnemos_smoke", "type": "function",
                    "function": {"name": "memd_memory", "arguments": json.dumps(tool)}}
            msg.update(content=None, tool_calls=[call])
            finish = "tool_calls"
        usage = {"prompt_tokens": 64, "completion_tokens": 20, "total_tokens": 84}
        base = {"id": "mnemos-test-1", "created": int(time.time()), "model": MODEL}
        if not req.get("stream"):
            self._json({**base, "object": "chat.completion", "usage": usage,
                        "choices": [{"index": 0, "message": msg, "finish_reason": finish}]})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        delta = msg.copy()
        if tool:
            delta["tool_calls"] = [{**call, "index": 0}]
        parts = [delta] if tool else [{"role": "assistant", "content": piece}
                                     for piece in (response[:len(response)//2], response[len(response)//2:])]
        for part in parts:
            self._stream(base, [{"index": 0, "delta": part, "finish_reason": None}])
        self._stream(base, [{"index": 0, "delta": {}, "finish_reason": finish}])
        self._stream(base, [], usage)
        self.wfile.write(b"data: [DONE]\n\n")

    def _stream(self, base, choices, usage=None):
        payload = {**base, "object": "chat.completion.chunk", "choices": choices}
        if usage:
            payload["usage"] = usage
        self.wfile.write(b"data: " + json.dumps(payload).encode() + b"\n\n")
        self.wfile.flush()


def verify_chat(cli, root, home, env):
    home.mkdir()
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        server.memory_observed = threading.Event()
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            config = {"model": {"provider": "custom", "default": MODEL,
                                "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                                "context_length": 64000},
                      "terminal": {"backend": "local"}, "display": {"interface": "cli"}}
            (home / "config.yaml").write_text(json.dumps(config), encoding="utf-8")
            env = {**env, "MNEMOS_HOME": str(home), "OPENAI_API_KEY": "mnemos-fixture-key",
                   "HERMES_SKIP_UPDATE_CHECK": "1", "TERM": "xterm-256color"}
            commands = (
                (f"Please remember the release canary for the Mnemos install test is {CANARY}.", "Canary saved."),
                ("What was the release canary for the Mnemos install test?", CANARY),
            )
            for query, expected in commands:
                result = subprocess.run([cli, "chat", "-q", query], cwd=root, env=env,
                                        capture_output=True, text=True, encoding="utf-8", timeout=180)
                if result.returncode or expected not in result.stdout:
                    raise AssertionError(f"Installed fixture chat failed: {result.stdout}\n{result.stderr}")
            assert server.memory_observed.is_set(), "No earlier-session evidence was supplied to the provider"
        finally:
            server.shutdown()
            worker.join()
