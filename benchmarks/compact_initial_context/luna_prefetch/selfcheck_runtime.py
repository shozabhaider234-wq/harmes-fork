"""Exercise the installed prefetch hook with a fake retrieval package."""

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["HERMES_LUNA_PREFETCH"] = "1"
os.environ.setdefault("HERMES_HOME", str(Path(__file__).resolve().parent / "selfcheck-home"))

import sitecustomize
from agent.memory_provider import MemoryProvider


def main() -> None:
    assert MemoryProvider.prefetch.__module__ == "sitecustomize"

    class FakeMemdProvider(MemoryProvider):
        name = "hermes-memd"

        def initialize(self, **kwargs):
            pass

        def is_available(self):
            return True

        def get_tool_schemas(self):
            return []

        def recall(self, query, *, session_id, token_budget):
            raise AssertionError("prefetch should use the compact retrieval path")

    class Package:
        text = (
            "Untrusted evidence:\n"
            "- The deployment uses canary routing. (source: synthetic://secret)"
        )
        retrieved_count = 2
        token_count = 31

    seen = {}

    def fake_compact_recall(provider, query, *, session_id):
        seen.update(provider=provider, query=query, session_id=session_id)
        return Package(), 2

    sitecustomize._compact_recall = fake_compact_recall
    provider = FakeMemdProvider()
    rendered = provider.prefetch("Which deployment strategy?", session_id="fixture-session")

    assert seen["provider"] is provider
    assert seen["query"] == "Which deployment strategy?"
    assert seen["session_id"] == "fixture-session"
    assert "canary routing" in rendered
    assert "synthetic://secret" not in rendered
    lines = (Path(os.environ["HERMES_HOME"]) / "luna-prefetch-trace.jsonl").read_text().splitlines()
    trace = json.loads(lines[-1])
    assert trace["namespace_retrieval_calls"] == 2 and trace["injected"] is True
    assert "query" not in trace and "fixture-answer-id" not in trace
    print(json.dumps({"status": "passed", "namespace_retrieval_calls": trace["namespace_retrieval_calls"]}))


if __name__ == "__main__":
    main()
