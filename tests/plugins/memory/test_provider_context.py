"""What ``register(ctx)`` hands a memory provider, exercised through the real memory loader."""

import shutil
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.plugin_llm import PluginLlm
from hermes_cli.plugins import get_plugin_command_handler, get_plugin_manager
from plugins.memory import load_memory_provider

_MEMD_PLUGIN = Path(__file__).resolve().parents[3] / "memd" / "clients" / "python"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.delenv("HERMES_ENABLE_PROJECT_PLUGINS", raising=False)
    (tmp_path / "plugins").mkdir()
    yield tmp_path
    get_plugin_manager().unload()


def test_registered_handler_reaches_public_context_members_only(home):
    (home / "config.yaml").write_text("memory:\n  provider: frozen\n")
    plugin = home / "plugins" / "frozen"
    plugin.mkdir()
    (plugin / "__init__.py").write_text(textwrap.dedent('''\
        from agent.memory_provider import MemoryProvider

        class Provider(MemoryProvider):
            name = "frozen"
            def is_available(self): return True
            def initialize(self, session_id, **kwargs): pass
            def get_tool_schemas(self): return []

        def register(ctx):
            ctx.register_memory_provider(Provider())
            def probe(raw):
                return getattr(ctx, raw)
            ctx.register_command("frozen-probe", probe)
    '''))

    assert load_memory_provider("frozen") is not None
    probe = get_plugin_command_handler("frozen-probe")

    assert isinstance(probe("llm"), PluginLlm)
    for name in ("lmm", "_manager"):
        with pytest.raises(AttributeError):
            probe(name)


def test_labeling_an_outcome_queues_the_configured_automatic_review(home, monkeypatch):
    (home / "config.yaml").write_text(
        "memory:\n  provider: hermes-memd\n"
        "learning:\n  provider: prime\n  prime:\n    trigger: after_objective\n"
    )
    shutil.copytree(_MEMD_PLUGIN, home / "plugins" / "hermes-memd",
                    ignore=shutil.ignore_patterns("__pycache__"))
    queued = []
    monkeypatch.setattr("agent.memory_provider.spawn_context_thread",
                        lambda target, **_: SimpleNamespace(start=lambda: queued.append(target)))

    assert load_memory_provider("hermes-memd") is not None
    get_plugin_manager().invoke_hook(
        "on_session_end", session_id="s1", task_id="t1", turn_id="u1", task_instructions="do it")
    command = get_plugin_command_handler("memd-learn")
    experience_id = command("list").splitlines()[1].split()[0]

    reply = command(f"label {experience_id} success")

    assert len(queued) == 1, reply
