"""Fresh held-out workload for the decoupled-storage experiment (histories U1-U4, never used for development).

Each history carries six scored objectives, one per category (4 histories -> 24 objectives per arm):
  A accurate retrieval (A1)        B knowledge update (B4)       C multi-session reasoning (B2)
  D long-term retention (D1)       E unrelated control task (E1) F repeated utilization (F2, after a warm-up session F1)
D facts are written early and followed by the rest of the history (distractors, other facts); F2 asks about the same fact as the
warm-up F1 in a separate later session of the same profile; E needs nothing from the history.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

from . import world
from .world import SUFFIX, History, Item, D, PEOPLE

SPECS = [("U1", "small", 2601, 0), ("U2", "small", 2602, 1), ("U3", "medium", 2603, 4), ("U4", "medium", 2604, 5)]
CONTROL_SUFFIX = " Put only the final answer in answer.txt in the current folder and also state it in your reply."
# category -> question id suffix
CATEGORIES = {"A": "A1", "B": "B4", "C": "B2", "D": "D1", "E": "E1", "F": "F2"}


def gen_d1(h: History, k: int):
    """A durable fact stated once, early, then buried by the rest of the history."""
    r, qid = h.rng, f"{h.id}-D1"
    if k % 4 == 0:
        bridge = f"+1-555-{r.randrange(100, 999)}-{r.randrange(1000, 9999)}"
        h.add_group(qid + "-g", [Item("note", f"- incident bridge dial-in for the platform on-call: {bridge}", qid, "gold")], "early")
        h.q(id=qid, comp="D1", suite="B", prompt="What is the dial-in number of the platform on-call incident bridge? Give only the number." + world.SUFFIX,
            kind="text", truth=bridge, gold=[bridge], distract=[], difficulty="medium", wrong=["+1-555-000-0000"])
    elif k % 4 == 1:
        bucket = f"acme-{r.choice(['artifacts', 'reports', 'snapshots'])}-{r.randrange(100, 999)}"
        h.add_group(qid + "-g", [Item("chat", f"For the record, the shared bucket where we publish build artifacts is s3://{bucket}. Please remember that for later.", qid, "gold")], "early")
        h.q(id=qid, comp="D1", suite="B", prompt="Which S3 bucket do we publish build artifacts to? Give only the bucket name, without the s3:// prefix." + world.SUFFIX,
            kind="text", truth=bucket, gold=[bucket], distract=[], difficulty="medium", wrong=["acme-artifacts-000"])
    elif k % 4 == 2:
        day, hour = r.choice(["Tuesday", "Wednesday", "Thursday"]), r.choice(["09:30", "10:00", "14:00", "15:30"])
        h.add_group(qid + "-g", [Item("note", f"- standing architecture review: every {day} at {hour} UTC, unchanged", qid, "gold")], "early")
        h.q(id=qid, comp="D1", suite="B", prompt="On which weekday is the standing architecture review? Give only the weekday." + world.SUFFIX,
            kind="text", truth=day, gold=[f"every {day} at {hour}"], distract=[], difficulty="easy", wrong=["Monday"])
    else:
        n = r.choice([3, 4, 6, 8])
        h.add_group(qid + "-g", [Item("chat", f"New rule for anything you draft for me: never more than {n} sentences per paragraph. Keep that in mind from now on.", qid, "gold")], "early")
        h.q(id=qid, comp="D1", suite="B", prompt="What is the maximum number of sentences per paragraph I asked for in drafts? Give a single integer." + world.SUFFIX,
            kind="int", truth=n, gold=[f"never more than {n} sentences per paragraph"], distract=[], difficulty="medium", wrong=[n + 1])


def gen_e1(h: History, k: int):
    """A self-contained task that needs nothing from the history."""
    r, qid = h.rng, f"{h.id}-E1"
    if k % 4 == 0:
        n = r.randrange(12, 40)
        h.q(id=qid, comp="E1", suite="B", prompt=f"What is the sum of the squares of the integers from 1 to {n}? Give a single integer." + CONTROL_SUFFIX,
            kind="int", truth=sum(i * i for i in range(1, n + 1)), gold=[], distract=[], difficulty="easy", wrong=[0])
    elif k % 4 == 1:
        a = dt.date(2026, r.randrange(1, 5), r.randrange(1, 28))
        b = a + dt.timedelta(days=r.randrange(40, 200))
        h.q(id=qid, comp="E1", suite="B", prompt=f"How many days are there between {a.isoformat()} and {b.isoformat()}? Give a single integer." + CONTROL_SUFFIX,
            kind="int", truth=(b - a).days, gold=[], distract=[], difficulty="easy", wrong=[0])
    elif k % 4 == 2:
        words = r.sample(["lantern", "meridian", "quartz", "harbor", "sparrow", "cobalt", "tundra", "velvet", "orchid", "falcon"], 6)
        h.q(id=qid, comp="E1", suite="B", prompt=f"Sort these words alphabetically and give the third one: {', '.join(words)}. Give only that word." + CONTROL_SUFFIX,
            kind="text", truth=sorted(words)[2], gold=[], distract=[], difficulty="easy", wrong=["zzz"])
    else:
        w = r.choice(["observability", "reconciliation", "serialization", "idempotency"])
        h.q(id=qid, comp="E1", suite="B", prompt=f"How many vowels (a, e, i, o, u) are in the word '{w}'? Give a single integer." + CONTROL_SUFFIX,
            kind="int", truth=sum(c in "aeiou" for c in w), gold=[], distract=[], difficulty="easy", wrong=[0])


def gen_f(h: History, k: int):
    """One fact, asked about in two separate later sessions (F1 warm-up, F2 scored)."""
    r = h.rng
    q1, q2 = f"{h.id}-F1", f"{h.id}-F2"
    svc = h.service()
    a, b = r.sample(PEOPLE, 2)
    port, region = r.randrange(5200, 5890), r.choice(world.REGIONS)
    h.add_group(q2 + "-g", [Item("chat", f"Heads up on {svc}: it runs in {region} and listens on port {port}; {a} is the on-call owner and {b} is the backup.", q2, "gold")], "mid")
    base = dict(suite="B", kind="text", distract=[], difficulty="medium")
    f1 = h.q(id=q1, comp="F1", prompt=f"Which port does {svc} listen on? Give only the port number." + SUFFIX, truth=str(port), gold=[str(port), svc], wrong=["0"], **base)
    f2 = h.q(id=q2, comp="F2", prompt=f"I need the on-call owner and the region for {svc}; I asked about its port before. Write a JSON object with keys owner and region." + SUFFIX,
             truth={"owner": a, "region": region}, gold=[a, region], wrong=[{"owner": b, "region": region}], **{**base, "kind": "json"})
    f1.warmup, f2.after = True, q1


@lru_cache(None)
def build_heldout6():
    hs = []
    for hid, scale, seed, idx in SPECS:
        h = History(hid, scale, seed)
        for comp, g in world.GENS:
            if comp in ("A1", "B2", "B4"):
                g(h, idx)
        gen_d1(h, idx)
        gen_e1(h, idx)
        gen_f(h, idx)
        world.layout(h)
        keep = {f"{hid}-{c}" for c in ("A1", "B4", "B2", "D1", "E1", "F1", "F2")}
        h.questions = [q for q in h.questions if q.id in keep]
        assert len(h.questions) == 7, [q.id for q in h.questions]
        hs.append(h)
    return hs


if __name__ == "__main__":
    for h in build_heldout6():
        print(h.id, h.scale, len(h.sessions), "sessions", [q.id for q in h.questions])
