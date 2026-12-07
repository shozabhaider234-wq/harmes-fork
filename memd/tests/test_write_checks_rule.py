"""The decision rule alone: the embedding distance is given, so no daemon is needed.

Distances are real MiniLM values measured by benchmarks/remaining_experiments/false_merge_eval.py."""
import importlib.util
from pathlib import Path

_path = Path(__file__).resolve().parents[1] / "clients" / "python" / "write_checks.py"
_spec = importlib.util.spec_from_file_location("write_checks_rule", _path)
rule = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rule)


def test_a_different_subject_is_never_a_repeat():
    # Same sentence shape and nearly the same meaning to the embedding, but two separate facts.
    assert rule.decide("The mobile app is written in Kotlin.", "The backend is written in Kotlin.", 0.256) == "new"
    assert rule.decide("The frontend uses React 18.", "The docs site uses React 18.", 0.099) == "new"
    assert rule.decide("Dana approves design changes.", "Dana approves budget changes.", 0.181) == "new"


def test_reworded_fact_is_a_repeat_and_changed_value_is_a_conflict():
    assert rule.decide("The user is allergic to peanuts.", "The user has a peanut allergy.", 0.099) == "duplicate"
    assert rule.decide("The team has eight people.", "There are eight people on the team.", 0.1) == "duplicate"
    assert rule.decide("Standup is at 9:30.", "Standup is at 10:00.", 0.059) == "conflict"
    assert rule.decide("The manager is Okafor.", "The manager is Silva.", 0.356) == "conflict"


def test_a_longer_version_that_keeps_everything_replaces_the_stored_entry():
    stored = "Kenji is a PhD student."
    assert rule.decide(stored, "Kenji is a second-year PhD student in robotics at Tokyo University.", 0.2) == "enrichment"
    assert rule.decide("The staging database is PostgreSQL 15.",
                       "The staging database is PostgreSQL 15 and is rebuilt every night from production.", 0.2) == "enrichment"


def test_enrichment_never_hides_a_different_fact_a_lost_value_or_a_flipped_statement():
    assert rule.decide("The user does not eat pork.", "The user eats pork and fish.", 0.2) != "enrichment"
    assert rule.decide("Standup is at 9:30.", "Standup is at 10:00 in the large meeting room.", 0.2) != "enrichment"
    assert rule.decide("The user lives in Lisbon.", "The user works for a company in Lisbon.", 0.2) != "enrichment"
    assert rule.decide("The mobile app is written in Kotlin.", "The backend is written in Kotlin and Java.", 0.2) != "enrichment"
    assert rule.decide("The team has five people.", "The team now has five people and three contractors.", 0.2) != "enrichment"


def test_a_written_class_marker_is_read_and_removed():
    assert rule.split_class("Event: On 2 December the deploy failed.") == ("event", "On 2 December the deploy failed.")
    assert rule.split_class("fact:  Standup is at 10:00.") == ("fact", "Standup is at 10:00.")
    assert rule.split_class("Events are logged in Splunk.") == (None, "Events are logged in Splunk.")
