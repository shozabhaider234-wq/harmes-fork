"""Behaviour contracts for automatic outcome detection (Prime roadmap phase 2).

The model is scripted: these tests check what the detector does with a verdict (gating, validation, revision,
linking, never overriding a human label, cost ledger), not how good a real model's verdicts are; the real-model
quality is measured by benchmarks/outcome_detection.
"""

import json
import tempfile
import unittest
from pathlib import Path

from memd.clients.python import prime_integration
from memd.clients.python.outcome_detection import detect_session, tool_evidence
from memd.clients.python.prime_learning import PrimeLearner

USAGE = {"input_tokens": 1000, "cached_tokens": 400, "uncached_tokens": 600, "output_tokens": 50}


def exp(n, user="do the thing", reply="done", tools=None, session="s1", **extra):
    return {"experience_id": f"e{n}", "task_id": f"t{n}", "session_id": session, "scope": "global",
            "task_instructions": user, "final_response": reply, "execution_status": "completed",
            "objective_outcome": None, "evaluation_status": "pending_human_label",
            "evidence": {"tools": tools or []}, **extra}


def verdict(n, outcome, evidence="pytest output shows it", confidence=0.9, objective="o1", on=None, kind="none"):
    return {"experience_id": f"e{n}", "objective_id": objective, "outcome": outcome, "evidence": evidence,
            "confidence": confidence, "feedback_on": on, "feedback_kind": kind}


class Scripted:
    def __init__(self, *rounds):
        self.rounds, self.payloads = list(rounds), []

    def __call__(self, instructions, payload, schema):
        self.payloads.append(payload)
        return {"turns": self.rounds.pop(0)}, dict(USAGE)


TESTS_OK = [{"tool_call_id": "c1", "tool": "terminal", "status": "ok", "exit_code": 0, "result": "5 passed"}]
TESTS_RED = [{"tool_call_id": "c2", "tool": "terminal", "status": "error", "exit_code": 1, "result": "2 failed"}]


class OutcomeDetectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.learner = PrimeLearner(Path(self.temp.name) / "prime.json")

    def tearDown(self):
        self.temp.cleanup()

    def observe(self, *items):
        for item in items:
            self.learner.observe(item)

    def stored(self, n):
        return self.learner.experience(f"e{n}")

    # --- evidence ---------------------------------------------------------------------------------------
    def test_tool_evidence_keeps_provenance_and_does_not_decide_the_outcome(self):
        messages = [
            {"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "terminal", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"output": "x" * 2000 + "3 passed", "exit_code": 0})},
            {"role": "assistant", "tool_calls": [{"id": "c2", "function": {"name": "read_file", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c2", "content": json.dumps({"error": "no such file"})},
        ]
        first, second = tool_evidence(messages)
        self.assertEqual((first["tool_call_id"], first["tool"], first["status"], first["exit_code"]), ("c1", "terminal", "ok", 0))
        self.assertLess(len(first["result"]), 400)
        self.assertTrue(first["result"].endswith("3 passed"), "the tail, where test summaries sit, is kept")
        self.assertEqual(second["status"], "error")
        self.assertNotIn("outcome", first)

    def test_capture_stores_tool_evidence_with_the_experience(self):
        config = {"provider": "prime", "prime": {"enabled": True}}
        old = (prime_integration._config, prime_integration._learner)
        prime_integration._config = lambda: config
        prime_integration._learner = lambda: self.learner
        try:
            prime_integration.capture_turn(session_id="s9", turn_id="t1", task_id="t1", task_instructions="fix it",
                                           final_response="fixed", turn_messages=[
                {"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "terminal", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"output": "1 failed", "exit_code": 1})}])
        finally:
            prime_integration._config, prime_integration._learner = old
        saved = self.learner.session_experiences("s9")[0]
        self.assertEqual(saved["evidence"]["tools"][0]["exit_code"], 1)
        self.assertIsNone(saved["objective_outcome"])

    # --- gating and cost ----------------------------------------------------------------------------------
    def test_single_turn_without_evidence_is_unknown_and_costs_no_model_call(self):
        self.observe(exp(1))
        model = Scripted()
        report = detect_session(self.learner, "s1", model)
        self.assertEqual((report["llm_calls"], report["gated"]), (0, 1))
        self.assertEqual(self.stored(1)["outcome"], "unknown")
        self.assertIsNone(self.stored(1)["objective_outcome"])

    def test_one_model_call_covers_a_whole_session(self):
        self.observe(exp(1, tools=TESTS_OK), exp(2, tools=TESTS_OK, user="now the second feature"), exp(3, user="thanks"))
        model = Scripted([verdict(1, "success"), verdict(2, "success", objective="o2"),
                          verdict(3, "unknown", confidence=0.2, objective="o2")])
        report = detect_session(self.learner, "s1", model)
        self.assertEqual(report["llm_calls"], 1)
        self.assertEqual(len(model.payloads), 1)
        self.assertEqual([self.stored(n)["outcome"] for n in (1, 2, 3)], ["success", "success", "unknown"])

    def test_nothing_new_means_no_second_call_and_usage_is_ledgered(self):
        self.observe(exp(1, tools=TESTS_OK))
        model = Scripted([verdict(1, "success")])
        detect_session(self.learner, "s1", model)
        again = detect_session(self.learner, "s1", Scripted())
        self.assertEqual(again["llm_calls"], 0)
        runs = self.learner._read()["outcome_detection_runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0]["usage"]["cached_tokens"], runs[0]["usage"]["uncached_tokens"],
                          runs[0]["usage"]["output_tokens"]), (400, 600, 50))
        self.assertIn("latency_s", runs[0]["usage"])

    def test_verifier_results_decide_without_a_model_when_nothing_followed(self):
        self.observe(exp(1, verification=[{"name": "tests", "passed": True}]),
                     exp(2, session="s2", verification=[{"name": "tests", "passed": False}]),
                     exp(3, session="s3", verification=[{"name": "tests", "passed": True}, {"name": "lint", "passed": False}]))
        for session in ("s1", "s2", "s3"):
            self.assertEqual(detect_session(self.learner, session, Scripted())["llm_calls"], 0)
        self.assertEqual([self.stored(n)["outcome"] for n in (1, 2, 3)], ["success", "failure", "partial"])
        self.assertEqual(self.stored(1)["outcome_source"], "deterministic")
        self.assertIs(self.stored(1)["objective_outcome"], True)
        self.assertIsNone(self.stored(3)["objective_outcome"], "partial is not learning evidence")

    def test_passing_verifier_does_not_settle_it_once_the_user_reacts(self):
        self.observe(exp(1, verification=[{"name": "tests", "passed": True}]),
                     exp(2, user="tests pass but you skipped the export option I asked for", tools=TESTS_OK))
        model = Scripted([verdict(1, "partial", evidence="e2: user says the export option is missing"),
                          verdict(2, "success", on="e1", kind="correction")])
        report = detect_session(self.learner, "s1", model)
        self.assertEqual(report["llm_calls"], 1)
        self.assertEqual(self.stored(1)["outcome"], "partial")
        self.assertIn("verification", model.payloads[0]["turns"][0])

    # --- validation of model answers ----------------------------------------------------------------------
    def test_unsupported_or_unsure_verdicts_become_unknown(self):
        self.observe(exp(1, tools=TESTS_OK), exp(2, tools=TESTS_OK), exp(3, tools=TESTS_OK))
        model = Scripted([verdict(1, "success", evidence=""), verdict(2, "failure", confidence=0.3),
                          {**verdict(3, "success"), "experience_id": "ghost"}])
        detect_session(self.learner, "s1", model)
        self.assertEqual([self.stored(n)["outcome"] for n in (1, 2, 3)], ["unknown"] * 3)
        self.assertEqual(self.stored(1)["downgraded"], "no_evidence")
        self.assertEqual(self.stored(2)["downgraded"], "below_confidence")
        self.assertEqual(self.stored(3)["downgraded"], "missing")
        self.assertTrue(all(self.stored(n)["objective_outcome"] is None for n in (1, 2, 3)))

    def test_feedback_pointing_at_a_later_or_unknown_turn_is_dropped(self):
        self.observe(exp(1, tools=TESTS_OK), exp(2, tools=TESTS_OK))
        detect_session(self.learner, "s1", Scripted([verdict(1, "success", on="e2", kind="correction"),
                                                     verdict(2, "success", on="nowhere", kind="correction")]))
        self.assertNotIn("feedback_on", self.stored(1))
        self.assertNotIn("feedback_on", self.stored(2))
        self.assertNotIn("corrected_by", self.stored(2))

    # --- delayed feedback, corrections, requirement changes -------------------------------------------------
    def test_delayed_correction_revises_the_earlier_success_and_links_the_attempts(self):
        self.observe(exp(1, tools=TESTS_OK))
        detect_session(self.learner, "s1", Scripted([verdict(1, "success")]))
        self.assertEqual(self.stored(1)["outcome"], "success")
        self.observe(exp(2, user="that crashes on empty input, fix it", tools=TESTS_OK),
                     exp(3, user="perfect, thanks", reply="you're welcome"))
        model = Scripted([verdict(1, "success"),  # the model misses it; the user's correction still revises e1
                          verdict(2, "success", on="e1", kind="correction"),
                          verdict(3, "unknown", confidence=0.1, on="e2", kind="acceptance")])
        detect_session(self.learner, "s1", model)
        first, second = self.stored(1), self.stored(2)
        self.assertEqual((first["outcome"], first["objective_outcome"]), ("failure", False))
        self.assertEqual(first["corrected_by"], "e2")
        self.assertEqual(first["revised_by"], "e2")
        self.assertEqual((second["outcome"], second["feedback_on"]), ("success", {"experience_id": "e1", "kind": "correction"}))
        self.assertEqual(self.stored(1)["feedback_from"][0]["experience_id"], "e2")
        self.assertEqual(len(self.learner._read()["outcome_detection_runs"]), 2)

    def test_a_bare_reaction_is_judged_in_the_same_call_so_its_link_is_kept(self):
        self.observe(exp(1, tools=TESTS_OK), exp(2, user="great, exactly what I wanted"))
        model = Scripted([verdict(1, "success"), verdict(2, "unknown", confidence=0.1, on="e1", kind="acceptance")])
        report = detect_session(self.learner, "s1", model)
        self.assertEqual((report["llm_calls"], report["gated"]), (1, 0))
        self.assertEqual(self.stored(2)["feedback_on"], {"experience_id": "e1", "kind": "acceptance"})

    def test_requirement_change_does_not_revise_the_earlier_attempt(self):
        self.observe(exp(1, tools=TESTS_OK), exp(2, user="actually also support CSV output", tools=TESTS_OK))
        detect_session(self.learner, "s1", Scripted([verdict(1, "success"),
                                                     verdict(2, "success", on="e1", kind="requirement_change")]))
        self.assertEqual(self.stored(1)["outcome"], "success")
        self.assertNotIn("corrected_by", self.stored(1))
        self.assertEqual(self.stored(1)["feedback_from"][0]["kind"], "requirement_change")

    def test_intermediate_failure_then_success_keeps_each_attempt_independent(self):
        self.observe(exp(1, tools=TESTS_RED), exp(2, user="try again", tools=TESTS_OK))
        detect_session(self.learner, "s1", Scripted([verdict(1, "failure", evidence="exit 1, 2 failed"),
                                                     verdict(2, "success", on="e1", kind="correction")]))
        self.assertEqual([self.stored(n)["objective_outcome"] for n in (1, 2)], [False, True])

    def test_multiple_objectives_in_one_session_are_kept_separate(self):
        self.observe(exp(1, tools=TESTS_OK), exp(2, user="unrelated: write the README", tools=TESTS_RED))
        detect_session(self.learner, "s1", Scripted([verdict(1, "success", objective="auth"),
                                                     verdict(2, "failure", objective="docs")]))
        self.assertEqual((self.stored(1)["objective_id"], self.stored(2)["objective_id"]), ("auth", "docs"))
        self.assertNotIn("feedback_on", self.stored(2))

    # --- human labels and eligibility ---------------------------------------------------------------------
    def test_human_label_is_never_overwritten_and_can_override_detection(self):
        self.observe(exp(1, tools=TESTS_OK), exp(2, tools=TESTS_OK))
        self.learner.label("e1", False)
        detect_session(self.learner, "s1", Scripted([verdict(1, "success"), verdict(2, "success")]))
        self.assertEqual((self.stored(1)["outcome"], self.stored(1)["outcome_source"]), ("failure", "human"))
        self.assertEqual(self.stored(2)["outcome"], "success")
        self.learner.label("e2", False)  # manual override of an automatic label
        self.assertEqual((self.stored(2)["objective_outcome"], self.stored(2)["outcome_source"]), (False, "human"))

    def test_partial_manual_label_is_recorded_but_is_not_learning_evidence(self):
        self.observe(exp(1))
        self.learner.label("e1", "partial")
        self.assertEqual((self.stored(1)["outcome"], self.stored(1)["objective_outcome"]), ("partial", None))
        with self.assertRaises(ValueError):
            self.learner.label("e1", "mostly")

    def test_only_confident_success_and_failure_reach_the_review_pool(self):
        self.observe(exp(1, tools=TESTS_OK), exp(2, tools=TESTS_RED), exp(3, tools=TESTS_OK), exp(4, tools=TESTS_OK))
        detect_session(self.learner, "s1", Scripted([verdict(1, "success"), verdict(2, "failure"),
                                                     verdict(3, "partial"), verdict(4, "unknown", confidence=0.1)]))
        pool = [e["experience_id"] for e in self.learner._read()["experiences"].values()
                if e.get("evaluation_status") in prime_integration._ELIGIBLE_STATUS
                and e.get("objective_outcome") is not None]
        self.assertEqual(pool, ["e1", "e2"])

    def test_detection_is_off_unless_enabled(self):
        self.observe(exp(1, tools=TESTS_OK))
        self.assertEqual(prime_integration.detect_outcomes(None, self.learner, {}, complete=Scripted()), [])
        on = {"outcome_detection": {"enabled": True}}
        reports = prime_integration.detect_outcomes(None, self.learner, on, complete=Scripted([verdict(1, "success")]))
        self.assertEqual(reports[0]["llm_calls"], 1)

    def test_review_runs_detection_before_choosing_evidence(self):
        self.observe(*(exp(n, tools=TESTS_OK) for n in (1, 2, 3)))
        config = {"provider": "prime", "prime": {"enabled": True, "minimum_experiences": 3,
                                                 "outcome_detection": {"enabled": True},
                                                 "validation_tasks": [{"task_id": "v", "instructions": "x", "checks": []}]}}
        old = (prime_integration._config, prime_integration._learner, prime_integration._structured_completer)
        prime_integration._config = lambda: config
        prime_integration._learner = lambda: self.learner
        prime_integration._structured_completer = lambda ctx: Scripted([verdict(1, "success"), verdict(2, "success"),
                                                                       verdict(3, "failure")])
        try:
            with self.assertRaises(Exception) as caught:  # proceeds past the evidence gate, stops at the missing reviewer
                prime_integration._review(object())
        finally:
            prime_integration._config, prime_integration._learner, prime_integration._structured_completer = old
        self.assertNotIn("explicitly labeled", str(caught.exception))
        self.assertEqual([self.stored(n)["evaluation_status"] for n in (1, 2, 3)], ["auto_detected"] * 3)


if __name__ == "__main__":
    unittest.main()
