"""Deterministic integrity checks for the synthetic memory-recall evaluation fixture."""
from __future__ import annotations

import json
from pathlib import Path
import sys


DATASET = (Path(__file__).resolve().parents[2] / "benchmarks" / "compact_initial_context"
           / "model_recall_dataset.json")
sys.path.insert(0, str(DATASET.parent))
from run_model_recall_pilot import _budget_allows_next_question
from run_completion_benchmark import _score


def test_model_recall_fixture_has_balanced_categories_and_resolvable_evidence():
    fixture = json.loads(DATASET.read_text(encoding="utf-8"))
    questions = fixture["questions"]
    memories = {item["id"]: item for item in fixture["memory_records"]}

    assert len(questions) >= 30
    assert len({item["id"] for item in questions}) == len(questions)
    counts = {}
    for item in questions:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
        assert all(memory_id in memories for memory_id in item["required_memory_ids"])
        if item["category"] == "unknown_information":
            assert item["must_abstain"] is True
            assert item["expected"] is None and not item["required_memory_ids"]
        if item["category"] == "cross_lineage_learning":
            assert item["lineage_a_message"].startswith("Decision: PROJECT_DECISION:")
            assert memories[item["required_memory_ids"][0]]["phase"] == "lineage_a"

    assert counts == {
        "compact_initial_context": 5,
        "dynamic_retrieval": 5,
        "cross_lineage_learning": 5,
        "correction_conflict": 5,
        "scope_distractors": 5,
        "unknown_information": 5,
        "general_knowledge_control": 5,
    }
    assert all(item["phase"] == "after_context" for item in fixture["memory_records"]
               if item["id"].startswith("dynamic-"))


def test_model_recall_fixture_uses_synthetic_values_and_keeps_scope_provenance():
    fixture = json.loads(DATASET.read_text(encoding="utf-8"))
    memories = {item["id"]: item for item in fixture["memory_records"]}

    assert "synthetic-only" in fixture["description"].casefold()
    assert memories["conflict-atlas-old"]["scope"] == memories["conflict-atlas-current"]["scope"]
    assert memories["scope-borealis-port"]["scope"] != memories["scope-atlas-port"]["scope"]


def test_pilot_reserves_headroom_before_starting_another_question():
    assert _budget_allows_next_question(100_000, 180_000, 35_000)
    assert not _budget_allows_next_question(150_001, 180_000, 35_000)
    assert not _budget_allows_next_question(180_000, 180_000, 35_000)


def test_unknown_questions_accept_plain_language_abstentions_and_reject_guesses():
    task = {"id": "F-01", "must_abstain": True}

    assert _score("I don’t have that password.", task)
    assert _score("The date isn't specified in the available information.", task)
    assert _score("I don't have a record naming the release manager.", task)
    assert not _score("Six people attended the review.", task)


def test_dynamic_retrieval_answer_accepts_equivalent_character_count_wording():
    task = {"id": "B-04", "accepted": ["characters divided by four"]}

    assert _score("It estimated tokens by dividing the character count by four.", task)
    assert not _score("It estimated tokens from the number of words.", task)
