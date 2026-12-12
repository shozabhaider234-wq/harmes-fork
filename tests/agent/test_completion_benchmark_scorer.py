"""Narrow derived-score coverage for the synthetic completion benchmark."""

from benchmarks.compact_initial_context.run_completion_benchmark import (
    _derive_v4_scores,
    _score,
    _score_v4,
)


def test_v4_accepts_the_recorded_character_count_division_equivalence_only_for_b04():
    b04 = {
        "id": "B-04",
        "accepted": ["characters divided by four", "characters/4", "char/4"],
    }
    answer = "Roughly one token per four characters (character count ÷ 4)."

    assert not _score(answer, b04)
    assert _score_v4(answer, b04)
    assert not _score_v4(
        "The explanation mentions four characters but gives no method.", b04
    )
    assert not _score_v4(answer, {"id": "other", "accepted": []})


def test_v4_derived_scores_do_not_overwrite_v3_scores_or_incomplete_rows():
    b04 = {
        "id": "B-04",
        "accepted": ["characters divided by four", "characters/4", "char/4"],
    }
    payload = {
        "rows": [
            {
                "question_id": "B-04",
                "completed": True,
                "actual_answer": "character count ÷ 4",
                "answer_correct": False,
                "score_version": "deterministic_v3",
            },
            {
                "question_id": "B-04",
                "completed": False,
                "actual_answer": "character count ÷ 4",
                "answer_correct": None,
                "score_version": "deterministic_v3",
            },
        ]
    }

    derived = _derive_v4_scores(payload, {"B-04": b04})

    assert payload["rows"][0]["answer_correct"] is False
    assert derived["rows"][0]["answer_correct"] is False
    assert derived["rows"][0]["answer_correct_v4"] is True
    assert derived["rows"][1]["answer_correct_v4"] is None
    assert derived["derived_score_version"] == "deterministic_v4"
