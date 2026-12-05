"""The daemon selects the startup list's facts; it must pick exactly what listing every record picks."""
import memd.clients.python.initial_context as listing
from memd.tests.test_profile_storage import _Daemon, _record


class _WithoutSelection:
    """The same daemon, listed record by record."""

    def __init__(self, client):
        self.inventory_records, self.retrieve = client.inventory_records, client.retrieve


def test_daemon_selection_matches_listing_every_record(tmp_path):
    daemon = _Daemon(tmp_path / "memories.db")
    scope = {"namespace": "n", "access_scope": "private", "agent_id": None}
    user = {**scope, "namespace": "n:user"}
    try:
        with daemon.client() as client:
            records = [_record(scope, f"f{i:03d}", f"fact {i} " + "word " * (i % 40),
                               **({} if i % 3 else {"importance": (i % 10) / 10}),
                               updated_at=f"2026-01-{1 + i % 27:02d}T00:00:00Z") for i in range(300)]
            records += [
                _record(scope, "old", "replaced value", superseded_by="f001"),
                _record(scope, "meta", "replaced by metadata", metadata={"superseded_by": "f001"}),
                _record(scope, "gone", "expired value", expires_at="2020-01-01T00:00:00Z"),
                _record(scope, "later", "freeze is\nactive", expires_at="2090-01-01T00:00:00Z"),
                _record(scope, "event", "something happened", kind="episodic"),
                _record(scope, "tagged", "the password", tags=["API-Token"]),
                _record(scope, "category", "the key", category="secret"),
                _record(scope, "repeat", "Shared   Preference", importance=0.1),
            ]
            for record in records:
                client.store(record)
            client.store(_record(user, "mine", "shared preference"))
            for budget in (200, 800, 2000, 100_000):
                chosen = listing.build_initial_context(client, scope, token_budget=budget)
                listed = listing.build_initial_context(_WithoutSelection(client), scope, token_budget=budget)
                assert chosen[0] == listed[0], budget
                for key in ("selected_memory_ids", "retrieved_count", "complete", "generation_method"):
                    assert chosen[1][key] == listed[1][key], (budget, key)
            answered = client.snapshot_candidates([user, scope], limit=5)
            assert len(answered["entries"]) == 5 and answered["total"] == 302  # 300 facts, "later", "mine"
    finally:
        daemon.stop()
