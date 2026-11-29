"""Every surface that runs a plugin slash command binds the session's agent as subagent parent.

Regression for HER-27: only a conversation turn bound a parent, so a plugin command (and
any background work it started) could not launch subagents.
"""

from types import SimpleNamespace

import pytest

from agent.memory_provider import spawn_context_thread
from agent.subagent_lifecycle import get_active_subagent_parent


class _Agent:
    pass


def _recording_handler(seen):
    def handler(_args):
        seen["inline"] = get_active_subagent_parent()
        worker = spawn_context_thread(
            lambda: seen.__setitem__("thread", get_active_subagent_parent()), name="plugin-command-probe",
        )
        worker.start()
        worker.join(10)
        return "ok"

    return handler


async def _run_in_cli(handler, agent, monkeypatch):
    from cli import HermesCLI

    HermesCLI._run_plugin_slash_command(SimpleNamespace(agent=agent), "/probe", "")


async def _run_in_tui(handler, agent, monkeypatch):
    from tui_gateway import server  # method modules are rebound onto this namespace

    server._run_plugin_command(handler, "", {"agent": agent, "session_key": ""})


async def _run_in_gateway(handler, agent, monkeypatch):
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.event import MessageEvent
    from gateway.run import GatewayRunner
    from gateway.session import SessionSource

    runner = object.__new__(GatewayRunner)
    runner.config = GatewayConfig(platforms={Platform.TELEGRAM: PlatformConfig(enabled=True, token="***")})
    runner._draining = False
    source = SessionSource(platform=Platform.TELEGRAM, chat_id="c1", user_id="u1", chat_type="dm")
    runner._running_agents = {runner._session_key_for_source(source): agent}
    event = MessageEvent(text="/probe", source=source, message_id="m1")
    await runner._hm_dispatch_quick_and_plugin_commands(event, source, "probe")


@pytest.mark.asyncio
@pytest.mark.parametrize("run", [_run_in_cli, _run_in_tui, _run_in_gateway])
async def test_plugin_command_and_its_threads_see_the_session_agent(run, monkeypatch):
    from hermes_cli import plugins

    seen = {}
    agent = _Agent()
    handler = _recording_handler(seen)
    monkeypatch.setattr(plugins, "get_plugin_command_handler", lambda name: handler)

    await run(handler, agent, monkeypatch)

    assert seen == {"inline": agent, "thread": agent}
    assert get_active_subagent_parent() is None
