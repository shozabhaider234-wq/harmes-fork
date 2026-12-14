"""Fresh sealed static histories for the final comparison (S1-S6): new seeds and entities, all eight static competencies per history.

Same generators and question variants as the development histories H1-H6 (variant index 0..5), different seeds, so entities, values, positions of the
evidence and the distractor text are new. Never used for development, tuning or any earlier run. 6 histories x 8 questions = 48 scored static
objectives per arm and repetition: A1, A3, A4 (suite A, 18) and B1-B5 (suite B, 30).
"""
from __future__ import annotations

from functools import lru_cache

from . import world
from .world import History

SPECS = [("S1", "small", 3101, 0), ("S2", "small", 3102, 1), ("S3", "medium", 3103, 2), ("S4", "medium", 3104, 3), ("S5", "large", 3105, 4), ("S6", "large", 3106, 5)]
COMPETENCIES = ("A1", "A3", "A4", "B1", "B2", "B3", "B4", "B5")


@lru_cache(None)
def build_final():
    hs = []
    for hid, scale, seed, idx in SPECS:
        h = History(hid, scale, seed)
        for comp, g in world.GENS:
            g(h, idx)
        world.layout(h)
        h.questions = [q for q in h.questions if q.id.split("-", 1)[1] in COMPETENCIES]
        assert len(h.questions) == 8, [q.id for q in h.questions]
        for q in h.questions:
            assert q.truth is not None
        hs.append(h)
    return hs


if __name__ == "__main__":
    for h in build_final():
        print(h.id, h.scale, len(h.sessions), "sessions", "tokens~", h.history_tokens_est, [q.id for q in h.questions])
