"""Exhaustive retrieval is paged, countable and never presented as complete when it is not."""
import json

import pytest

from hermes_state import SessionDB
from memd.clients.python import memory_paging as mp
from memd.clients.python.hermes_bridge import MemdMemoryProvider


def _records(n, *, owner="Garnet", tier=1, region="sa-east-1", start=0):
    return [{"id": f"r{start + i:04d}", "content": f"svc-{start + i} is owned by {owner}, tier {tier}, in {region}.",
             "kind": "semantic", "created_at": f"2026-01-01T00:{(start + i) // 60:02d}:{(start + i) % 60:02d}Z",
             "updated_at": "2026-01-02T00:00:00Z"} for i in range(n)]


def _walk(records, query, **kw):
    pages, cursor = [], None
    while True:
        page = mp.list_page(records, query, cursor=cursor, **kw)
        pages.append(page)
        cursor = page["next_cursor"]
        if not cursor:
            return pages


@pytest.mark.parametrize("count", [12, 130, 250])
def test_all_matches_come_back_once_in_a_stable_order_however_many_there_are(count):
    pages = _walk(_records(count), "Garnet tier sa-east-1", limit=40, token_budget=100000)
    ids = [r["id"] for p in pages for r in p["records"]]
    assert ids == sorted(set(ids)) and len(ids) == count            # no duplicates, nothing lost, stable order
    assert {p["total"] for p in pages} == {count}
    assert [p["has_more"] for p in pages] == [True] * (len(pages) - 1) + [False]
    assert all(p["next_cursor"] for p in pages[:-1]) and pages[-1]["next_cursor"] is None


def test_a_partial_page_never_claims_completeness():
    page = mp.list_page(_records(60), "Garnet", limit=25, token_budget=100000)
    assert page["returned"] == 25 and page["total"] == 60 and page["has_more"] and not page["complete"]
    assert "next_cursor" in page["note"] and page["next_cursor"]


def test_counting_with_distractors_is_exact_and_needs_no_page_of_records():
    pool = (_records(37, owner="Garnet", tier=1, region="sa-east-1")
            + _records(19, owner="Garnet", tier=2, region="sa-east-1", start=100)
            + _records(41, owner="Delta", tier=1, region="sa-east-1", start=200)
            + _records(13, owner="Garnet", tier=1, region="eu-west-2", start=300))
    page = mp.list_page(pool, "owned by Garnet, tier 1, sa-east-1", count_only=True)
    # lexical AND over the terms: tier 1 vs tier 2 differ by the digit, region by name, owner by name
    assert page["total"] == 37 and page["returned"] == 0 and not page["has_more"]


def test_the_token_budget_ends_a_page_and_says_so():
    page = mp.list_page(_records(200), "Garnet", limit=100, token_budget=400, count_tokens=lambda t: len(t) // 4)
    assert 0 < page["returned"] < 100 and page["has_more"] and page["truncated"]
    nxt = mp.list_page(_records(200), "Garnet", limit=100, token_budget=400, count_tokens=lambda t: len(t) // 4,
                       cursor=page["next_cursor"])
    assert nxt["records"][0]["id"] == f"r{page['returned']:04d}"      # continues exactly where the budget stopped it


def test_a_cursor_cannot_be_replayed_against_another_query_and_changes_are_flagged():
    base = _records(60)
    first = mp.list_page(base, "Garnet", limit=20)
    with pytest.raises(mp.CursorError):
        mp.list_page(base, "Delta", cursor=first["next_cursor"])
    with pytest.raises(mp.CursorError):
        mp.list_page(base, "Garnet", cursor="not-a-cursor")
    grown = base + _records(5, start=500)
    assert "store_changed" in mp.list_page(grown, "Garnet", cursor=first["next_cursor"], limit=20)


def test_superseded_and_expired_records_are_left_out_unless_asked():
    records = _records(4)
    records[0]["superseded_by"] = "r0001"
    records[1]["expires_at"] = "2001-01-01T00:00:00Z"
    assert mp.list_page(records, "Garnet", count_only=True)["total"] == 2
    assert mp.list_page(records, "Garnet", count_only=True, include_superseded=True)["total"] == 3


def test_match_any_widens_and_empty_queries_are_refused():
    records = _records(3) + _records(2, owner="Delta", start=10)
    assert mp.list_page(records, "Garnet Delta", mode="all", count_only=True)["total"] == 0
    assert mp.list_page(records, "Garnet Delta", mode="any", count_only=True)["total"] == 5
    with pytest.raises(ValueError):
        mp.list_page(records, "   ")


# ---- history paging over a real SessionDB -------------------------------------------------------------------------
@pytest.fixture
def home(tmp_path):
    path = tmp_path / ".hermes"
    path.mkdir()
    return path


def test_history_pages_across_sessions_without_repeats(monkeypatch, home):
    db = SessionDB(db_path=home / "state.db")
    for i in range(7):
        db.create_session(session_id=f"s{i}", source="cli", model="m")
        db.append_message(f"s{i}", role="user", content=f"Priya Raman logged {i + 1} hours on Beacon in week {i + 1}.")
    db.create_session(session_id="now", source="cli", model="m")
    db.close()
    provider = MemdMemoryProvider({"endpoint": "tcp:127.0.0.1:9"})
    monkeypatch.setattr(provider, "_ensure_daemon", lambda *_a: None)
    provider.initialize("now", hermes_home=str(home))
    first = provider.history_page("Priya Raman hours Beacon", limit=3)
    assert first["returned"] == 3 and first["has_more"] and first["next_cursor"]
    seen, page = list(first["results"]), first
    while page["has_more"]:
        page = provider.history_page("Priya Raman hours Beacon", limit=3, cursor=page["next_cursor"])
        seen += page["results"]
    refs = [r["source_ref"] for r in seen]
    assert len(refs) == len(set(refs)) == 7 and len({r["session_id"] for r in seen}) == 7
    with pytest.raises(mp.CursorError):
        provider.history_page("another query", cursor=first["next_cursor"])


def test_an_empty_result_explains_which_terms_never_occur_instead_of_claiming_there_is_nothing():
    page = mp.list_page(_records(30), "services team Garnet tier 1 sa-east-1")
    assert page["total"] == 0 and page["term_hits"]["services"] == 0 and page["term_hits"]["garnet"] == 30
    assert "does not show the facts were never said" in page["note"]
    assert mp.list_page(_records(30), "Garnet tier 1 sa-east-1", count_only=True)["total"] == 30


def test_a_long_message_is_read_in_slices_to_the_end_without_gaps_or_repeats(monkeypatch, home):
    text = " ".join(f"line{i:04d}: service svc-{i} is owned by Garnet, tier {i % 3 + 1}." for i in range(400))
    db = SessionDB(db_path=home / "state.db")
    db.create_session(session_id="past", source="cli", model="m")
    db.create_session(session_id="now", source="cli", model="m")
    db.append_message("past", role="user", content="Platform notes dump: " + text)
    db.close()
    provider = MemdMemoryProvider({"endpoint": "tcp:127.0.0.1:9"})
    monkeypatch.setattr(provider, "_ensure_daemon", lambda *_a: None)
    provider.initialize("now", hermes_home=str(home))
    ref = provider.history_page("svc Garnet tier", limit=5)["results"][0]["source_ref"]
    assert len(provider.resolve_source(ref)["excerpt"]) <= 400                      # default stays a snippet
    parts, cursor = [], None
    while True:
        page = json.loads(provider.handle_tool_call("memd_memory", {"action": "source", "source_ref": ref, "limit": 3000, **({"cursor": cursor} if cursor else {})}))
        parts.append(page["content"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert "".join(parts) == "Platform notes dump: " + text and len(parts) > 3 and page["has_more"] is False
