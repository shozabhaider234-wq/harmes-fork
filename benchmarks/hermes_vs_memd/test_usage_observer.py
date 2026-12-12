"""Deterministic tests for Codex app-server usage observation; no provider calls."""

import unittest

from usage_observer import CodexUsageObserver


def note(last=None, total=None):
    usage = {}
    if last is not None:
        usage["last"] = last
    if total is not None:
        usage["total"] = total
    return {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": usage}}


class UsageObserverTests(unittest.TestCase):
    def test_single_provider_event_preserves_allowlisted_numeric_fields(self):
        observer = CodexUsageObserver()
        observer.observe_notification(note(
            {"inputTokens": 100, "cachedInputTokens": 20, "outputTokens": 10,
             "reasoningOutputTokens": 3, "totalTokens": 110, "apiCalls": 1,
             "secret": "discard"},
            {"inputTokens": 100, "cachedInputTokens": 20, "outputTokens": 10,
             "reasoningOutputTokens": 3, "totalTokens": 110}))
        receipt = observer.receipt(hermes_api_calls=1)
        self.assertEqual(receipt["provider_call_count"], 1)
        self.assertEqual(receipt["per_call_usage"][0]["original_field_names_and_values"], {
            "inputTokens": 100, "cachedInputTokens": 20, "outputTokens": 10,
            "reasoningOutputTokens": 3, "totalTokens": 110, "apiCalls": 1,
        })
        self.assertTrue(receipt["normalized"]["reported_total_matches_accounted"])
        self.assertNotIn("secret", str(receipt))

    def test_multiple_calls_keep_per_call_snapshots_and_cumulative_final(self):
        observer = CodexUsageObserver()
        observer.observe_notification(note(
            {"inputTokens": 100, "cachedInputTokens": 20, "outputTokens": 10, "totalTokens": 110},
            {"inputTokens": 100, "cachedInputTokens": 20, "outputTokens": 10, "totalTokens": 110}))
        observer.observe_notification(note(
            {"inputTokens": 80, "cachedInputTokens": 10, "outputTokens": 5, "totalTokens": 85},
            {"inputTokens": 180, "cachedInputTokens": 30, "outputTokens": 15, "totalTokens": 195}))
        receipt = observer.receipt(hermes_api_calls=2)
        self.assertEqual(receipt["provider_call_count"], 2)
        self.assertEqual(receipt["normalized"]["provider_total_input_tokens"], 180)
        self.assertEqual(receipt["normalized"]["cached_input_tokens"], 30)
        self.assertEqual(receipt["normalized"]["output_tokens"], 15)
        self.assertTrue(receipt["per_call_usage_reconciles_cumulative"])

    def test_codex_responses_adapter_captures_provider_response_usage_per_call(self):
        observer = CodexUsageObserver()
        observer.observe_response_usage(
            {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 20},
             "output_tokens": 10, "output_tokens_details": {"reasoning_tokens": 3}, "total_tokens": 110},
            call_metadata={"call_sequence": 1, "provider": "openai-codex", "model": "gpt-6-luna"})
        observer.observe_response_usage(
            {"input_tokens": 80, "input_tokens_details": {"cached_tokens": 10},
             "output_tokens": 5, "output_tokens_details": {"reasoning_tokens": 1}, "total_tokens": 85},
            call_metadata={"call_sequence": 2, "provider": "openai-codex", "model": "gpt-6-luna"})
        receipt = observer.receipt(hermes_api_calls=2)
        self.assertEqual(receipt["source"], "Codex Responses provider response usage")
        self.assertEqual(receipt["provider_call_count"], 2)
        self.assertEqual(receipt["normalized"]["total_input_tokens"], 180)
        self.assertEqual(receipt["normalized"]["cached_input_tokens"], 30)
        self.assertEqual(receipt["normalized"]["uncached_input_tokens"], 150)
        self.assertEqual(receipt["normalized"]["reasoning_tokens"], 4)
        self.assertTrue(receipt["normalized"]["reported_total_matches_accounted"])
        self.assertEqual(receipt["per_call_usage"][1]["call_sequence"], 2)

    def test_repeated_cumulative_notification_is_deduplicated(self):
        observer = CodexUsageObserver()
        last = {"inputTokens": 10, "outputTokens": 2, "totalTokens": 12}
        total = {"inputTokens": 10, "outputTokens": 2, "totalTokens": 12}
        observer.observe_notification(note(last, total))
        observer.observe_notification(note(last, total))
        self.assertEqual(len(observer.last_snapshots), 1)
        self.assertEqual(len(observer.cumulative_snapshots), 1)

    def test_identical_last_usage_with_advanced_cumulative_is_a_new_call(self):
        observer = CodexUsageObserver()
        last = {"inputTokens": 10, "outputTokens": 2, "totalTokens": 12}
        observer.observe_notification(note(last, last))
        observer.observe_notification(note(last, {"inputTokens": 20, "outputTokens": 4, "totalTokens": 24}))
        self.assertEqual(len(observer.last_snapshots), 2)

    def test_openai_style_cache_and_reasoning_paths_are_supported(self):
        observer = CodexUsageObserver()
        raw = {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 40},
               "output_tokens": 9, "output_tokens_details": {"reasoning_tokens": 4}, "total_tokens": 109}
        observer.observe_notification(note(raw, raw))
        normalized = observer.receipt()["normalized"]
        self.assertEqual(normalized["uncached_input_tokens"], 60)
        self.assertEqual(normalized["cached_input_tokens"], 40)
        self.assertEqual(normalized["reasoning_tokens"], 4)
        self.assertTrue(normalized["reported_total_matches_accounted"])

    def test_missing_optional_fields_remain_unavailable(self):
        observer = CodexUsageObserver()
        raw = {"inputTokens": 5, "outputTokens": 2, "totalTokens": 7}
        observer.observe_notification(note(raw, raw))
        normalized = observer.receipt()["normalized"]
        self.assertIsNone(normalized["cached_input_tokens"])
        self.assertIsNone(normalized["reasoning_tokens"])
        self.assertTrue(normalized["reported_total_matches_accounted"])

    def test_unavailable_provider_total_is_not_inferred(self):
        observer = CodexUsageObserver()
        raw = {"inputTokens": 5, "outputTokens": 2}
        observer.observe_notification(note(raw, raw))
        normalized = observer.receipt()["normalized"]
        self.assertEqual(normalized["accounted_total_tokens"], 7)
        self.assertIsNone(normalized["provider_total_tokens"])
        self.assertIsNone(normalized["reported_total_matches_accounted"])

    def test_unknown_usage_schema_retains_only_event_name_and_key_paths(self):
        observer = CodexUsageObserver()
        observer.observe_notification({"method": "thread/tokenUsage/updated",
                                       "params": {"tokenUsage": {"newShape": {"private": "value"}}}})
        receipt = observer.receipt()
        self.assertEqual(receipt["unknown_event_schemas"][0]["event_type"], "thread/tokenUsage/updated")
        self.assertIn("newShape.private", receipt["unknown_event_schemas"][0]["field_paths"])
        self.assertNotIn("value", str(receipt))

    def test_unrelated_event_is_ignored(self):
        observer = CodexUsageObserver()
        observer.observe_notification({"method": "turn/completed", "params": {"private": "discard"}})
        self.assertEqual(observer.notifications_seen, 0)
        self.assertEqual(observer.unknown_events, [])


if __name__ == "__main__":
    unittest.main()
