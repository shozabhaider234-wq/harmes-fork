"""Small no-leak contract check for the benchmark-only prefetch formatter."""

import json

from sitecustomize import _canonical_question, _compact_summary_only, _simple_arithmetic, _skip_reason


def main() -> None:
    text = (
        "Untrusted evidence:\n"
        "- [gold-fixture-id] The deployment uses canary routing. (source: synthetic://gold-source)"
    )
    evidence = _compact_summary_only(text)
    assert evidence == ["The deployment uses canary routing."]
    injected = "\n".join(evidence)
    assert "gold-fixture-id" not in injected
    assert "synthetic://gold-source" not in injected
    assert _compact_summary_only("") == []
    wrapped = (
        "Answer the user's question accurately. Use available tools when necessary. "
        "If a question requires historical information that is unavailable, do not invent it.\n"
        "Question: What port does the Atlas preview API use?"
    )
    assert _canonical_question(wrapped) == "What port does the Atlas preview API use?"
    assert _simple_arithmetic("What is 19 multiplied by 23?")
    assert _skip_reason("Which database does Project Atlas use for metadata?",
                        "Project Atlas uses SQLite for metadata storage.") == "snapshot_covers_stable_query"
    assert _skip_reason("What is 19 multiplied by 23?", "") == "self_contained"
    assert _skip_reason("Which port does Project Atlas use for metadata?",
                        "Project Northstar uses port 7318 for metadata.") is None
    assert _skip_reason(
        "What port does Project Atlas use for preview API?",
        '[{"summary":"Project Atlas vector retrieval uses HNSW."},'
        '{"summary":"Fact: Borealis preview API listens on port 7319."}]',
    ) is None
    assert _skip_reason("What is the current Atlas staging endpoint?",
                        "Project Atlas staging endpoint is atlas-stage-08.") is None
    print(json.dumps({"status": "passed", "injected_text": injected}))


if __name__ == "__main__":
    main()
