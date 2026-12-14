"""``memory.save_mode: background`` swaps the model-facing save guidance; the default keeps it."""
from types import SimpleNamespace

from agent import prompt_builder as pb
from agent.system_prompt import _tool_guidance_block


def _agent(mode):
    return SimpleNamespace(valid_tool_names={"memory"}, _memory_enabled=True, _user_profile_enabled=True,
                           _save_mode=mode)


def test_background_mode_tells_the_model_not_to_save_during_turns():
    text = _tool_guidance_block(_agent("background"))
    assert pb.BACKGROUND_MEMORY_GUIDANCE in text
    assert pb.build_memory_guidance(True, True) not in text


def test_default_mode_keeps_the_save_guidance():
    assert pb.BACKGROUND_MEMORY_GUIDANCE not in _tool_guidance_block(_agent("model"))
