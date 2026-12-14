"""How many ingestion sessions the review selector passes with and without the first-person-cue requirement (offline, all generated histories)."""
import collections
from agent.review_selector import is_statement
from benchmarks.memory_architecture import world

sets = {"dev H1-H6": world.build_histories(), "X1-X4": world.build_heldout(), "Y1-Y4": world.build_heldout2(), "Z1-Z4": world.build_heldout3(), "W1-W4": world.build_heldout4()}
tot = collections.Counter()
for name, hs in sets.items():
    c = collections.Counter()
    for h in hs:
        for s in h.sessions:
            a, b = is_statement(s["text"]), is_statement(s["text"], True)
            c["sessions"] += 1; c["first_person selector passes"] += a; c["broad passes"] += b
            if b and not a: c["newly passed (" + s["form"] + ")"] += 1
            if not b: c["still rejected (" + s["form"] + ")"] += 1
    print(f"{name:10s}", dict(c)); tot.update(c)
print("TOTAL", dict(tot))
