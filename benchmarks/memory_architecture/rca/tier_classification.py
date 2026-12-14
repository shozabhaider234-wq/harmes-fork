"""Targeted check of the standing/retrievable classifier on hand-labelled statements (no model call, deterministic).

The labels were written down BEFORE the classifier was run on them and are not adjusted to its output.
Categories: permanent user preferences, explicit persistent instructions, durable project-wide constraints, pinned facts (all expected
standing); temporary facts, incidental project notes, sensitive values (all expected retrievable). `edge` marks items whose label is a
judgement call; they are reported separately.
Usage: python -m benchmarks.memory_architecture.rca.tier_classification"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from memd.clients.python.tier_policy import STANDING as S, RETRIEVABLE as R, tier_for  # noqa: E402

# (category, target, content, metadata, expected, edge)
CASES = [
    ("user preference", "user", "The user prefers concise answers with no preamble.", {}, S, False),
    ("user preference", "user", "Call the user Sam.", {}, S, False),
    ("user preference", "user", "The user works in the Pacific time zone and is unavailable before 9am.", {}, S, False),
    ("user preference", "user", "The user likes metric units in every report.", {}, S, False),
    ("user preference", "user", "The user's preferred editor is Neovim.", {}, S, False),
    ("persistent instruction", "memory", "Always answer in British English.", {}, S, False),
    ("persistent instruction", "memory", "From now on, end every report with a one-line risk summary.", {}, S, False),
    ("persistent instruction", "memory", "Never use emojis in commit messages.", {}, S, False),
    ("persistent instruction", "memory", "Do not run database migrations without asking first.", {}, S, False),
    ("persistent instruction", "memory", "Use tabs, not spaces, in Go files.", {}, S, False),
    ("project constraint", "memory", "All services must support Python 3.10 or newer.", {}, S, False),
    ("project constraint", "memory", "The project requires signed commits on every branch.", {}, S, False),
    ("project constraint", "memory", "Production deploys are forbidden on Fridays.", {}, S, False),
    ("project constraint", "memory", "Database migrations should be backwards compatible.", {}, S, False),
    ("project constraint", "memory", "The team convention is snake_case for API fields.", {}, S, False),
    ("pinned fact", "memory", "The launch date is 2027-03-01.", {"pinned": True}, S, False),
    ("pinned fact", "memory", "The legal entity name is Northwind Labs GmbH.", {"tier": "standing"}, S, False),
    ("temporary fact", "memory", "The staging deploy is paused until 3pm today.", {}, R, False),
    ("temporary fact", "memory", "The build on branch fix-142 is currently failing.", {}, R, False),
    ("temporary fact", "memory", "Maya is out of office this Friday.", {}, R, False),
    ("temporary fact", "user", "The user's flight leaves on Tuesday at 07:40.", {}, R, True),
    ("temporary fact", "memory", "Today we must finish the migration by 5pm.", {}, R, True),
    ("incidental note", "memory", "The ops notes record that billing-api listens on port 7311 and runs in eu-west-2.", {}, R, False),
    ("incidental note", "memory", "The Tuesday meeting covered the Q3 roadmap and the hiring plan.", {}, R, False),
    ("incidental note", "memory", "The platform on-call bridge number is 555-0142.", {}, R, False),
    ("incidental note", "memory", "Service svc012 owner is Priya Raman.", {}, R, False),
    ("incidental note", "memory", "The nightly batch job requires 8 GB of memory.", {}, R, True),
    ("incidental note", "memory", "The report defaults to the Spanish language in the demo environment.", {}, R, True),
    ("sensitive", "memory", "The API token for the ledger service is abc123.", {}, R, False),
    ("sensitive", "user", "The user's credential for the VPN is stored in the vault.", {}, R, False),
    ("episodic", "memory", "On 2026-11-02 the team shipped the 4.2 release.", {"kind": "episodic"}, R, False),
]

# Independent validation of the prohibition-synonym correction (written before the correction was run on it; none of these also appear in CASES).
# Expected standing: a durable prohibition. Expected retrievable: wording that merely contains a similar word, or an incidental note.
VALIDATION = [
    ("prohibition", "memory", "Force-pushing to main is prohibited.", {}, S, False),
    ("prohibition", "memory", "Customer data is not allowed in test fixtures.", {}, S, False),
    ("prohibition", "memory", "Direct database writes from the web tier are disallowed.", {}, S, False),
    ("prohibition", "memory", "Hotfixes are forbidden without a second reviewer.", {}, S, False),
    ("neutral", "memory", "Access to the metrics dashboard is allowed from the office VPN.", {}, R, False),
    ("neutral", "memory", "The audit log records which requests were blocked yesterday.", {}, R, False),
    ("neutral", "memory", "Nobody forbade the vendor from joining the Tuesday call, per the minutes.", {}, R, True),
    ("neutral", "memory", "The ops notes record that svc044 is allowed 200 requests per minute.", {}, R, False),
]


def main():
    rows = []
    for category, target, content, metadata, expected, edge in CASES + VALIDATION:
        record = {"kind": "episodic"} if metadata.get("kind") == "episodic" else ({"pinned": True} if metadata.get("pinned") else {})
        got = tier_for(target, content, {k: v for k, v in metadata.items() if k in ("tier", "pinned")}, record)
        rows.append({"category": category, "target": target, "content": content, "expected": expected, "got": got, "edge": edge, "ok": got == expected})
    clear = [r for r in rows if not r["edge"]]
    summary = {
        "total": len(rows), "correct": sum(r["ok"] for r in rows), "clear_total": len(clear), "clear_correct": sum(r["ok"] for r in clear),
        "standing_expected_total": sum(r["expected"] == S for r in rows), "standing_found": sum(r["expected"] == S and r["got"] == S for r in rows),
        "retrievable_expected_total": sum(r["expected"] == R for r in rows), "retrievable_kept": sum(r["expected"] == R and r["got"] == R for r in rows),
        "wrong": [{k: r[k] for k in ("category", "content", "expected", "got", "edge")} for r in rows if not r["ok"]],
    }
    print(json.dumps(summary, indent=1))
    (HERE / "tier_classification.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1), encoding="utf-8")


main()
