"""Selective background memory review: only statements the model did not save make a review worth its cost."""

from agent.review_selector import is_statement, unsaved_statements


def _turn(text, *, saved=False):
    rows = [{"role": "user", "content": text}]
    calls = [{"function": {"name": "memory"}}] if saved else []
    rows.append({"role": "assistant", "content": "ok", "tool_calls": calls})
    return rows


def test_statements_about_the_user_or_project_are_told_from_questions_and_requests():
    assert is_statement("We have now migrated from PostgreSQL to MongoDB.")
    assert is_statement("I prefer Python over Java for scripts.")
    assert not is_statement("What is 5 x 8, and how long would it take?")
    assert not is_statement("Write me a haiku about our server room.")
    assert not is_statement("Thanks!")


def test_a_statement_the_model_already_saved_does_not_call_for_a_review():
    messages = _turn("Our project uses PostgreSQL for everything.", saved=True) + _turn("What is 5 x 8?")
    assert unsaved_statements(messages) == []
    messages += _turn("I prefer Python over Java for scripts.")
    assert unsaved_statements(messages) == ["I prefer Python over Java for scripts."]


def test_only_messages_after_the_watermark_count():
    messages = _turn("I prefer Python over Java for scripts.")
    assert unsaved_statements(messages, since=len(messages)) == []
