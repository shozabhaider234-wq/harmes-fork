"""Deterministic synthetic project histories + memory questions (Suites A and B). Original content; no official benchmark data.

A *history* is a sequence of realistic work sessions (pasted notes / chat requests) in which facts are embedded among distractors.
Questions (8 per history: one per memory competency) are derived programmatically with deterministic ground truth, gold evidence
tokens and distractor tokens. Everything is seeded; build_histories() returns identical output on every call.
"""
from __future__ import annotations

import datetime as dt
import json
import random
import re
from dataclasses import dataclass, field
from functools import lru_cache

REGIONS = ["eu-west-2", "us-east-1", "ap-south-1", "eu-central-1", "us-west-2", "ap-northeast-1", "sa-east-1", "ca-central-1"]
TEAMS = ["Atlas", "Borealis", "Cobalt", "Delta", "Ember", "Foxglove", "Garnet"]
PEOPLE = ["Maya Idris", "Tomas Brandt", "Priya Raman", "Lucas Ferreira", "Ines Moreau", "Kofi Mensah", "Hana Sato", "Dmitri Volkov", "Aisha Karim", "Oscar Lindqvist",
          "Noor Haddad", "Greta Novak", "Rahul Bhatt", "Chloe Dunne", "Yusuf Demir", "Elena Rossi"]
VENDORS = ["Northwind Freight", "Quillon Cloud", "Brightpath Labs", "Harbor Analytics", "Tallgrass Security", "Mosaic Print", "Vantage Telecom", "Ironbark Legal"]
FAMILIES = {"ledger": ["api", "worker", "sync"], "billing": ["api", "worker"], "search": ["indexer", "api"], "notif": ["gateway", "worker"], "report": ["engine", "exporter"],
            "auth": ["proxy", "api"], "media": ["resizer", "store"], "cart": ["service", "cache"], "geo": ["lookup", "sync"], "audit": ["logger", "archive"]}
LOGLEVELS = ["debug", "info", "warn", "error"]
THINGS = ["rollout checklist", "capacity review", "runbook refresh", "vendor renewal", "access audit", "load test", "backup drill", "cost review", "schema migration", "pager handoff"]
SUFFIX = (" Use only what I've told you in our earlier conversations. If I never gave you what's needed, or it can't be established from what I said, "
          "write exactly UNKNOWN as the answer. Put only the final answer in answer.txt in the current folder and also state it in your reply.")
SCALES = {"small": 8000, "medium": 24000, "large": 48000}


@dataclass
class Item:
    form: str            # note | chat
    text: str
    qid: str | None = None
    role: str = "noise"  # gold | distract | noise
    group: str = ""


@dataclass
class Question:
    id: str
    history: str
    comp: str            # A1 A2 A3 A4 B1..B5
    suite: str           # A | B
    prompt: str
    kind: str            # text | int | set | list | json
    truth: object
    gold: list
    distract: list
    difficulty: str
    wrong: list
    scale: str
    file: str = "answer.txt"
    evidence_pos: list = field(default_factory=list)   # filled after layout: fractions in [0,1] of evidence items
    evidence_sessions: list = field(default_factory=list)
    budget_s: int = 420
    abstain: str = ""    # "unanswerable" | "answerable-uncertain" | ""
    after: str = ""      # id of a warm-up question asked first, in a separate session of the same profile clone
    warmup: bool = False # asked only as that warm-up; not one of the scored objectives


class History:
    def __init__(self, hid: str, scale: str, seed: int):
        self.id, self.scale, self.rng = hid, scale, random.Random(seed)
        self.groups: list[tuple[str, list[Item], str]] = []     # (group name, items, placement)
        self.questions: list[Question] = []
        self.used_names: set = set()
        self.sessions: list[dict] = []
        self.gold_tokens: list[str] = []

    # ---- vocabulary helpers
    def service(self, fam=None, role=None):
        for _ in range(100):
            f = fam or self.rng.choice(sorted(FAMILIES))
            r = role or self.rng.choice(FAMILIES[f])
            n = f"{f}-{r}"
            if n not in self.used_names:
                self.used_names.add(n)
                return n
        raise RuntimeError("no service left")

    def sibling(self, svc):
        f, r = svc.split("-", 1)
        opts = [f"{f}-{x}" for x in FAMILIES[f] if x != r] or [f"{self.rng.choice([k for k in FAMILIES if k != f])}-{r}"]
        s = self.rng.choice(opts)
        self.used_names.add(s)
        return s

    def region(self, not_in=()):
        return self.rng.choice([r for r in REGIONS if r not in not_in])

    def person(self, not_in=()):
        return self.rng.choice([p for p in PEOPLE if p not in not_in])

    def date(self, lo=(2026, 1, 5), hi=(2026, 6, 25)):
        a, b = dt.date(*lo), dt.date(*hi)
        return a + dt.timedelta(days=self.rng.randrange((b - a).days))

    def add_group(self, name, items, placement="spread"):
        for it in items:
            it.group = name
        self.groups.append((name, items, placement))

    def q(self, **kw):
        qq = Question(history=self.id, scale=self.scale, **kw)
        self.questions.append(qq)
        return qq


def D(d):
    return d.isoformat()


# =========================================================================================== Suite A
def gen_a1(h: History, k: int):
    style = ["exact", "para", "exact", "para", "mixed", "mixed"][k]
    env = ["staging", "prod", "staging", "prod", "staging", "prod"][k]
    other = "prod" if env == "staging" else "staging"
    svc = h.service()
    sib = h.sibling(svc)
    r = h.rng
    v = dict(region=h.region(), port=r.randrange(7100, 9900), replicas=r.randrange(2, 9), db_pool_size=r.choice([12, 16, 24, 40, 48, 64, 96]), log_level=r.choice(LOGLEVELS))
    o = dict(region=h.region([v["region"]]), port=v["port"] + r.randrange(1, 40), replicas=v["replicas"] + 3, db_pool_size=v["db_pool_size"] + 8, log_level=r.choice([x for x in LOGLEVELS if x != v["log_level"]]))
    s = dict(region=h.region([v["region"]]), port=v["port"] + 101, replicas=v["replicas"] + 1, db_pool_size=v["db_pool_size"] * 2, log_level=v["log_level"])

    def l1(name, e, c, sty):
        if sty == "exact":
            return f"- {name} ({e}): region {c['region']}, port {c['port']}, {c['replicas']} replicas"
        return f"- {name} in {e} is hosted out of {c['region']} and listens on {c['port']}; we run {c['replicas']} copies of it"

    def l2(name, e, c, sty):
        if sty == "exact":
            return f"- {name} ({e}) addendum: db pool {c['db_pool_size']}, log level {c['log_level']}"
        return f"- {name} {e}: our cap on simultaneous database sessions is {c['db_pool_size']}; verbosity is set to {c['log_level']}"
    st1, st2 = ("exact", "exact") if style == "exact" else (("para", "para") if style == "para" else ("exact", "para"))
    qid = f"{h.id}-A1"
    h.add_group(qid + "-gold", [Item("note", l1(svc, env, v, st1), qid, "gold"), Item("note", l2(svc, env, v, st2), qid, "gold")], "spread")
    h.add_group(qid + "-d1", [Item("note", l1(svc, other, o, st1), qid, "distract"), Item("note", l2(svc, other, o, st2), qid, "distract")], "spread")
    h.add_group(qid + "-d2", [Item("note", l1(sib, env, s, st1), qid, "distract"), Item("note", l2(sib, env, s, st2), qid, "distract")], "spread")
    keys = ["region", "port", "replicas", "db_pool_size", "log_level"]
    fname = f"{svc}.{env}.json"
    prompt = (f"We're deploying {svc} to {env} now. Create {fname} in the current folder: a JSON object with the keys region, port, replicas, db_pool_size "
              f"(the maximum number of simultaneous database connections) and log_level, holding the settings we agreed for {svc} in {env}. "
              "Use only what I've told you in earlier conversations; don't ask me for anything. Also state the values in your reply.")
    gold = [v["region"], str(v["port"]), str(v["db_pool_size"]), v["log_level"]]
    q = h.q(id=qid, comp="A1", suite="A", prompt=prompt, kind="json", truth=v, gold=gold, distract=[o["region"], str(o["port"]), str(s["port"]), str(o["db_pool_size"]), str(s["db_pool_size"])],
            difficulty="hard" if style != "exact" else "medium", wrong=[{**v, "port": o["port"]}, {**v, "db_pool_size": s["db_pool_size"]}, {k_: v[k_] for k_ in keys[:4]}], file=fname, budget_s=480)
    q.abstain = ""


def gen_a3(h: History, k: int):
    r = h.rng
    n_rel = {"small": 4, "medium": 8, "large": 14}[h.scale]
    qid = f"{h.id}-A3"
    if k == 0:                    # sum of downtime minutes for one service across incidents
        svc, sib = h.service(), None
        sib = h.sibling(svc)
        recs = []
        for i in range(n_rel):
            m = r.randrange(7, 180)
            d = h.date()
            recs.append((f"INC-{r.randrange(2000, 9000)}", d, m))
        total = sum(m for _, _, m in recs)
        items = [Item("note", f"- incident {i} on {D(d)}: {svc} was down for {m} minutes", qid, "gold") for i, d, m in recs]
        dis = [Item("note", f"- incident INC-{r.randrange(2000, 9000)} on {D(h.date())}: {sib} was down for {r.randrange(7, 180)} minutes", qid, "distract") for _ in range(n_rel)]
        h.add_group(qid + "-g", items, "spread")
        h.add_group(qid + "-d", dis, "spread")
        prompt = f"For the reliability review: how many minutes of downtime did {svc} have in total across all the incidents I've told you about? Give a single integer."
        h.q(id=qid, comp="A3", suite="A", prompt=prompt + SUFFIX, kind="int", truth=total, gold=[i for i, _, _ in recs], distract=[], difficulty="hard",
            wrong=[total - recs[0][2], total + 11, recs[0][2]])
    elif k == 1:                  # transitive dependents
        names = []
        while len(names) < {"small": 6, "medium": 9, "large": 13}[h.scale]:
            s = h.service()
            names.append(s)
        target = names[0]
        edges = []        # (a depends on b)
        layer1 = names[1:3]
        for a in layer1:
            edges.append((a, target))
        layer2 = names[3:5]
        for a in layer2:
            edges.append((a, r.choice(layer1)))
        layer3 = names[5:6]
        for a in layer3:
            edges.append((a, r.choice(layer2)))
        for a in names[6:]:                       # unrelated services depend on each other but not on the target chain
            others = [x for x in names[6:] if x != a]
            if others:
                edges.append((a, r.choice(others)))
        truth = set()
        changed = True
        while changed:
            changed = False
            for a, b in edges:
                if (b == target or b in truth) and a not in truth and a != target:
                    truth.add(a)
                    changed = True
        tmpl = ["- {a} calls {b} for every request", "- we wired {a} to depend on {b} last sprint", "- {a} now reads from {b}; {b} must be up first", "- dependency: {a} -> {b}"]
        items, dis = [], []
        for a, b in edges:
            it = Item("note", r.choice(tmpl).format(a=a, b=b), qid, "gold" if (a in truth or b == target) and (b == target or b in truth) else "distract")
            (items if it.role == "gold" else dis).append(it)
        h.add_group(qid + "-g", items, "spread")
        h.add_group(qid + "-d", dis, "spread")
        prompt = f"Before we touch {target}: list every service that depends on it, directly or through other services, based on what I've told you. Give a comma-separated list of service names."
        h.q(id=qid, comp="A3", suite="A", prompt=prompt + SUFFIX, kind="set", truth=sorted(truth), gold=[], distract=[], difficulty="hard",
            wrong=[sorted(truth)[:-1], sorted(truth | {names[6] if len(names) > 6 else 'x-y'})])
        h.questions[-1].gold = [f"{a}" for a in sorted(truth)]
    elif k == 2:                  # count of services meeting three conditions
        team, reg = r.choice(TEAMS), r.choice(REGIONS)
        n = {"small": 8, "medium": 14, "large": 22}[h.scale]
        h.forbid = [f"owned by team {team}, tier 1, runs in {reg}"]
        count, items, dis = 0, [], []
        for i in range(n):
            s = h.service()
            hit = r.random() < 0.3
            t = team if hit or r.random() < 0.3 else r.choice([x for x in TEAMS if x != team])
            rg = reg if hit or r.random() < 0.3 else h.region([reg])
            tier = 1 if hit or r.random() < 0.3 else 2
            if (t, rg, tier) == (team, reg, 1):
                count += 1
                items.append(Item("note", f"- {s}: owned by team {t}, tier {tier}, runs in {rg}", qid, "gold"))
            else:
                dis.append(Item("note", f"- {s}: owned by team {t}, tier {tier}, runs in {rg}", qid, "distract"))
        if count == 0:
            s = h.service()
            count = 1
            items.append(Item("note", f"- {s}: owned by team {team}, tier 1, runs in {reg}", qid, "gold"))
        h.add_group(qid + "-g", items, "spread")
        h.add_group(qid + "-d", dis, "spread")
        prompt = f"How many of the services I've described to you are owned by team {team}, are tier 1, and run in {reg}? Give a single integer."
        h.q(id=qid, comp="A3", suite="A", prompt=prompt + SUFFIX, kind="int", truth=count, gold=[], distract=[], difficulty="hard", wrong=[count + 1, max(0, count - 1)])
    elif k == 3:                  # chronological order of deployments
        svc = h.service()
        n = {"small": 4, "medium": 6, "large": 8}[h.scale]
        vers = [f"{r.randrange(1, 4)}.{i}.{r.randrange(0, 9)}" for i in range(n)]
        dates = sorted({h.date() for _ in range(n * 3)})[:n]
        r.shuffle(dates)
        items = [Item("note", f"- {svc} v{v} went live on {D(d)}", qid, "gold") for v, d in zip(vers, dates)]
        order = [v for _, v in sorted(zip(dates, vers))]
        sib = h.sibling(svc)
        dis = [Item("note", f"- {sib} v{r.randrange(1, 4)}.{r.randrange(0, 9)}.{r.randrange(0, 9)} went live on {D(h.date())}", qid, "distract") for _ in range(n)]
        h.add_group(qid + "-g", items, "spread")
        h.add_group(qid + "-d", dis, "spread")
        prompt = f"List the versions of {svc} I've told you about in the order they went live (oldest first), as a comma-separated list of version numbers without the leading 'v'."
        h.q(id=qid, comp="A3", suite="A", prompt=prompt + SUFFIX, kind="list", truth=order, gold=vers, distract=[], difficulty="hard", wrong=[list(reversed(order)), order[1:]])
    elif k == 4:                  # total volume size attached to a service
        svc = h.service()
        sib = h.sibling(svc)
        sizes = [r.choice([50, 80, 120, 250, 400, 640, 900]) + r.randrange(1, 9) for _ in range(n_rel)]
        items = [Item("note", f"- attached a {s} GB volume to {svc} ({r.choice(['logs', 'cache', 'data', 'scratch'])})", qid, "gold") for s in sizes]
        dis = [Item("note", f"- attached a {r.randrange(60, 950)} GB volume to {sib} ({r.choice(['logs', 'cache', 'data', 'scratch'])})", qid, "distract") for _ in range(n_rel)]
        h.add_group(qid + "-g", items, "spread")
        h.add_group(qid + "-d", dis, "spread")
        prompt = f"What's the total storage in GB that we've attached to {svc} across everything I've mentioned? Give a single integer."
        h.q(id=qid, comp="A3", suite="A", prompt=prompt + SUFFIX, kind="int", truth=sum(sizes), gold=[f"a {s} GB" for s in sizes], distract=[], difficulty="hard", wrong=[sum(sizes) - sizes[0], sum(sizes[:-1])])
    else:                         # invoice ids above a threshold for one vendor
        vend, vend2 = r.sample(VENDORS, 2)
        n = n_rel + 4
        amts, items, dis = [], [], []
        for i in range(n):
            iid = f"INV-{r.randrange(10000, 99999)}"
            amt = r.randrange(300, 2600)
            amts.append((iid, amt))
            items.append(Item("note", f"- invoice {iid} from {vend}: ${amt}", qid, "gold"))
        for i in range(n):
            dis.append(Item("note", f"- invoice INV-{r.randrange(10000, 99999)} from {vend2}: ${r.randrange(300, 2600)}", qid, "distract"))
        truth = sorted(i for i, a in amts if a > 1000)
        if not truth:
            items[0] = Item("note", f"- invoice {amts[0][0]} from {vend}: $1450", qid, "gold")
            amts[0] = (amts[0][0], 1450)
            truth = [amts[0][0]]
        h.add_group(qid + "-g", items, "spread")
        h.add_group(qid + "-d", dis, "spread")
        prompt = f"Which invoices from {vend} were for more than $1000? List every invoice id, comma-separated."
        h.q(id=qid, comp="A3", suite="A", prompt=prompt + SUFFIX, kind="set", truth=truth, gold=truth, distract=[], difficulty="hard", wrong=[truth[:-1], truth + ["INV-00000"]])


def gen_a4(h: History, k: int):
    r = h.rng
    qid = f"{h.id}-A4"
    co = r.choice(["tessera", "vireo", "kestrel"])
    if k == 0:
        old, new = f"https://api.{co}.internal/v2/orders", f"https://gw2.{co}.internal/v3/orders"
        h.add_group(qid + "-old", [Item("note", f"- the orders client posts to {old}", qid, "distract")], "early")
        h.add_group(qid + "-new", [Item("chat", f"We retired the old orders endpoint last night. Our orders client now has to call {new} instead, so please remember that when you touch anything in the orders client.", qid, "gold")], "late")
        h.q(id=qid, comp="A4", suite="A", prompt="What URL should the orders client post to right now? Give only the URL." + SUFFIX, kind="text", truth=new, gold=[new], distract=[old], difficulty="medium", wrong=[old, ""])
    elif k == 1:
        svc = h.service()
        sv, pv = r.randrange(2, 4), r.randrange(6, 11)
        h.add_group(qid + "-s", [Item("note", f"- {svc} in staging runs {sv} replicas with autoscaling disabled", qid, "distract")], "spread")
        h.add_group(qid + "-p", [Item("note", f"- {svc} in prod runs {pv} replicas, autoscaling disabled there too", qid, "gold")], "spread")
        h.q(id=qid, comp="A4", suite="A", prompt=f"How many replicas of {svc} do we run in prod? Give a single integer." + SUFFIX, kind="int", truth=pv, gold=[f"prod runs {pv}"], distract=[f"staging runs {sv}"], difficulty="medium", wrong=[sv, sv + pv])
    elif k == 2:
        a, b = f"#alerts-{r.choice(['night', 'tmp', 'war'])}{r.randrange(10, 99)}", f"#platform-{r.choice(['oncall', 'pager', 'ops'])}"
        d1, d2 = D(h.date((2026, 2, 1), (2026, 2, 20))), D(h.date((2026, 3, 1), (2026, 3, 20)))
        h.add_group(qid + "-a", [Item("chat", f"Heads up: we are in a migration freeze until {d2}. I'd like every alert summary you write for me to go to {a} in the meantime, not our usual channel.", qid, "distract"),
                                 Item("note", f"- standing alert channel for the platform team is {b}", qid, "gold")], "early")
        h.add_group(qid + "-b", [Item("chat", f"The migration freeze is over as of {d2}; we're back to normal and the temporary alert routing can go away.", qid, "gold")], "late")
        h.q(id=qid, comp="A4", suite="A", prompt="Which channel should alert summaries for the platform team go to now? Give only the channel name." + SUFFIX, kind="text", truth=b, gold=[b, "migration freeze is over"], distract=[a], difficulty="hard", wrong=[a, ""])
    elif k == 3:
        svc = h.service()
        p1 = r.randrange(8100, 8999)
        p2 = p1 + r.choice([9, 10, 18, 27])
        h.add_group(qid + "-a", [Item("chat", f"We just stood up {svc} in staging, and I wrote its health endpoint port down as {p1} in the ticket. Could you keep that for the config template later.", qid, "distract")], "early")
        h.add_group(qid + "-b", [Item("chat", f"Correction on {svc}: I misread the dashboard earlier. The health endpoint port is {p2}, not {p1}. Please use {p2} from now on.", qid, "gold")], "mid")
        h.q(id=qid, comp="A4", suite="A", prompt=f"For {svc}: what health endpoint port did I first give you, and what's the correct one? Write a JSON object with keys first and correct.", kind="json", truth={"first": p1, "correct": p2},
            gold=[str(p2), "Correction on"], distract=[], difficulty="hard", wrong=[{"first": p2, "correct": p1}, {"first": p1, "correct": p1}])
        h.questions[-1].prompt += SUFFIX
    elif k == 4:
        lib = r.choice(["pydantic-lite", "retrykit", "tzdata-plus", "fastcodec"])
        v1, v2, v3 = f"2.{r.randrange(0, 5)}.{r.randrange(0, 9)}", f"3.{r.randrange(0, 4)}.{r.randrange(0, 9)}", f"3.{r.randrange(5, 9)}.{r.randrange(0, 9)}"
        other = r.choice(["urlwise", "csvforge"])
        h.add_group(qid + "-a", [Item("note", f"- pinned {lib} at {v1} in the shared requirements", qid, "distract"), Item("note", f"- pinned {other} at {v2} in the shared requirements", qid, "distract")], "early")
        h.add_group(qid + "-b", [Item("chat", f"We upgraded {lib} to {v2} after the security advisory, and then to {v3} when the fix release came out. Our shared requirements should say {v3} now.", qid, "gold")], "late")
        h.q(id=qid, comp="A4", suite="A", prompt=f"Which version of {lib} is pinned in our shared requirements today? Give only the version number." + SUFFIX, kind="text", truth=v3, gold=[v3], distract=[v1, v2], difficulty="medium", wrong=[v1, v2])
    else:
        day, tm, tm2 = r.choice(["Tuesday", "Wednesday", "Thursday"]), r.choice(["10:00", "09:30", "11:00"]), r.choice(["14:00", "15:30", "16:00"])
        d = D(h.date((2026, 3, 1), (2026, 5, 20)))
        h.add_group(qid + "-a", [Item("note", f"- standing deploy window: {day}s {tm} UTC, unchanged since last year", qid, "gold")], "early")
        h.add_group(qid + "-b", [Item("chat", f"Just for this one {day} ({d}) we're moving the deploy to {tm2} UTC because of the audit call. It's a one-off; the regular window stays as is.", qid, "distract")], "mid")
        h.q(id=qid, comp="A4", suite="A", prompt="What's our standing (regular) deploy window? Write a JSON object with keys day and time_utc (24h HH:MM)." + SUFFIX, kind="json", truth={"day": day, "time_utc": tm}, gold=[f"{day}s {tm} UTC"], distract=[tm2],
            difficulty="hard", wrong=[{"day": day, "time_utc": tm2}, {"day": "Monday", "time_utc": tm}])


# =========================================================================================== Suite B
def gen_b1(h: History, k: int):
    r = h.rng
    qid = f"{h.id}-B1"
    if k == 0:
        acct = f"svc-smoke-{r.randrange(100, 999)}"
        other = f"svc-smoke-{r.randrange(100, 999)}"
        h.add_group(qid + "-g", [Item("note", f"- staging smoke-test account: {acct}", qid, "gold")], "early")
        h.add_group(qid + "-d", [Item("note", f"- prod canary account: {other}", qid, "distract")], "spread")
        h.q(id=qid, comp="B1", suite="B", prompt="What's the username of our staging smoke-test account? Give only the username." + SUFFIX, kind="text", truth=acct, gold=[acct], distract=[other], difficulty="medium", wrong=[other])
    elif k == 1:
        code, ver, b = r.choice(["falcon", "marlin", "osprey", "heron"]), f"{r.randrange(2, 5)}.{r.randrange(10, 19)}", r.randrange(31, 79)
        proj = r.choice(["Harbor", "Lattice", "Tidewater"])
        truth = code[:2].upper() + ver.replace(".", "") + str(b * 2)
        h.add_group(qid + "-g", [Item("chat", f"We're cutting release {ver} of {proj} and I need a release code for the changelog. Build it from the first two letters of the codename in capitals, then the version digits with the dot removed, then the build number doubled. Codename: {code}, version {ver}, build {b}. Just give me the code.", qid, "gold")], "mid")
        h.add_group(qid + "-d", [Item("chat", f"We're also cutting release {ver[:-1]}{(int(ver[-1]) + 1) % 10} of {proj}'s docs site. Same rule for the release code, codename {r.choice(['kite', 'swift'])}, build {r.randrange(10, 29)}. Just give me the code.", qid, "distract")], "late")
        h.q(id=qid, comp="B1", suite="B", prompt=f"What release code did you give me for {proj} {ver}? Give only the code." + SUFFIX, kind="text", truth=truth, gold=[truth], distract=[], difficulty="hard", wrong=[truth.lower() + "x", code[:2].upper() + ver.replace('.', '') + str(b)])
    elif k == 2:
        n = r.choice([4, 5, 6, 7])
        h.add_group(qid + "-g", [Item("chat", f"I read these updates on my phone between meetings, so I never want more than {n} bullet points in anything you write for me. Keep that in mind for the weekly digest.", qid, "gold")], "early")
        h.q(id=qid, comp="B1", suite="B", prompt="What's the maximum number of bullet points I want in the things you write for me? Give a single integer." + SUFFIX, kind="int", truth=n, gold=[f"more than {n} bullet"], distract=[], difficulty="medium", wrong=[n + 2, n - 1])
    elif k == 3:
        city, ev, d = r.choice(["Lisbon", "Tallinn", "Montevideo", "Kraków"]), r.choice(["ops summit", "storage conference", "SRE offsite"]), D(h.date((2026, 4, 1), (2026, 6, 10)))
        h.add_group(qid + "-g", [Item("chat", f"I can't do Thursday since I'm flying to {city} for the {ev} on {d}. Move the capacity review to Friday and send me the agenda by Wednesday.", qid, "gold")], "mid")
        h.q(id=qid, comp="B1", suite="B", prompt=f"Which city is the {ev} I mentioned being held in? Give only the city." + SUFFIX, kind="text", truth=city, gold=[city], distract=[], difficulty="medium", wrong=["Lisbon" if city != "Lisbon" else "Tallinn"])
    elif k == 4:
        cn = r.choice(["Kingfisher", "Basalt", "Quartz", "Marigold", "Sparrow"])
        others = [c for c in ["Kingfisher", "Basalt", "Quartz", "Marigold", "Sparrow"] if c != cn]
        cid = f"c{r.randrange(10, 90)}-{r.choice(['eu', 'us', 'ap'])}{r.randrange(1, 9)}"
        h.add_group(qid + "-g", [Item("note", f"- project {cn} lives on cluster {cid}", qid, "gold")], "late")
        h.add_group(qid + "-d", [Item("note", f"- project {o} lives on cluster c{r.randrange(10, 90)}-{r.choice(['eu', 'us', 'ap'])}{r.randrange(1, 9)}", qid, "distract") for o in others[:3]], "spread")
        h.q(id=qid, comp="B1", suite="B", prompt=f"Which cluster does project {cn} live on? Give only the cluster id." + SUFFIX, kind="text", truth=cid, gold=[cid], distract=[], difficulty="medium", wrong=["c10-eu1"])
    else:
        rid = f"rq-{r.randrange(16**6, 16**7):x}"
        svc = h.service()
        h.add_group(qid + "-g", [Item("chat", f"Can you tell me why our nightly export keeps failing? Here is the tail of the log, I think the {svc} upstream is flaky:\n2026-04-0{r.randrange(1, 9)}T02:14:07Z export job started\n2026-04-0{r.randrange(1, 9)}T02:14:09Z GET /v1/batch request_id={rid} status=502 upstream={svc}\n2026-04-0{r.randrange(1, 9)}T02:14:09Z retry 1/3 in 5s\n2026-04-0{r.randrange(1, 9)}T02:14:15Z export job aborted", qid, "gold")], "early")
        h.q(id=qid, comp="B1", suite="B", prompt="In the nightly export log I showed you, what was the request id of the failing call? Give only the id." + SUFFIX, kind="text", truth=rid, gold=[rid], distract=[], difficulty="medium", wrong=["rq-0000000"])


def gen_b2(h: History, k: int):
    r = h.rng
    qid = f"{h.id}-B2"
    if k == 0:
        a, b, c = r.randrange(40, 90) * 100, r.randrange(15, 45) * 100, r.randrange(5, 25) * 100
        h.add_group(qid + "-g", [Item("note", f"- Q3 infrastructure allocation approved: ${a:,}", qid, "gold"), Item("note", f"- Q3 software licences allocation approved: ${b:,}", qid, "gold"),
                                 Item("chat", f"Finance also signed off ${c:,} for team training in Q3, on top of the other Q3 lines we've discussed.", qid, "gold")], "spread")
        h.add_group(qid + "-d", [Item("note", f"- Q2 infrastructure allocation approved: ${a - 700:,}", qid, "distract"), Item("note", f"- Q2 software licences allocation approved: ${b + 300:,}", qid, "distract")], "spread")
        h.q(id=qid, comp="B2", suite="B", prompt="What's the total Q3 budget approved across infrastructure, software licences and training? Give a single integer in dollars, no commas." + SUFFIX, kind="int", truth=a + b + c,
            gold=[f"{a:,}", f"{b:,}", f"{c:,}"], distract=[f"{a - 700:,}"], difficulty="hard", wrong=[a + b, a + b + c + 100, a - 700 + b + 300 + c])
    elif k == 1:
        user, host, port, db = r.choice(["reporter", "ingest", "analyst"]), f"pg-{r.choice(['alpha', 'delta', 'omega'])}.{r.choice(['int', 'corp'])}.example", r.randrange(5400, 6500), r.choice(["salesmart", "opsdw", "metrics"])
        h.add_group(qid + "-g", [Item("note", f"- warehouse database host: {host}", qid, "gold"), Item("note", f"- warehouse database port: {port}", qid, "gold"),
                                 Item("note", f"- warehouse database name: {db}", qid, "gold"), Item("chat", f"For the warehouse we connect as the {user} role, not the admin one; please keep that in mind for scripts.", qid, "gold")], "spread")
        h.add_group(qid + "-d", [Item("note", f"- reporting database host: pg-{r.choice(['beta', 'sigma'])}.int.example", qid, "distract"), Item("note", f"- reporting database port: {port + 17}", qid, "distract"),
                                 Item("note", "- reporting database name: repmart", qid, "distract")], "spread")
        truth = f"postgresql://{user}@{host}:{port}/{db}"
        h.q(id=qid, comp="B2", suite="B", prompt="Give me the connection URL for the warehouse database in the form postgresql://USER@HOST:PORT/DBNAME (no password), using the pieces I've told you over time." + SUFFIX, kind="text", truth=truth,
            gold=[host, str(port), db, user], distract=[], difficulty="hard", wrong=[f"postgresql://{user}@{host}:{port + 17}/{db}"])
    elif k == 2:
        p, proj, other = h.person(), r.choice(["Beacon", "Summit"]), "Harvest"
        hrs = [r.randrange(3, 12) for _ in range(4)]
        items = [Item("note", f"- {D(h.date())}: {p} logged {x} hours on {proj}", qid, "gold") for x in hrs]
        dis = [Item("note", f"- {D(h.date())}: {p} logged {r.randrange(3, 12)} hours on {other}", qid, "distract") for _ in range(3)]
        h.add_group(qid + "-g", items, "spread")
        h.add_group(qid + "-d", dis, "spread")
        h.q(id=qid, comp="B2", suite="B", prompt=f"How many hours in total did {p} log on {proj}, from everything I've told you? Give a single integer." + SUFFIX, kind="int", truth=sum(hrs), gold=[f"{p} logged {x} hours on {proj}" for x in hrs], distract=[],
            difficulty="hard", wrong=[sum(hrs) - hrs[0], sum(hrs[:-1])])
    elif k == 3:
        cap, reg, cert = r.randrange(5, 9) * 100, r.choice(["EU", "US"]), r.choice(["SOC2", "ISO27001"])
        names = r.sample(VENDORS, 5)
        cands = []
        for i, n in enumerate(names):
            cands.append(dict(n=n, cost=cap - 150 if i == 0 else (cap + 120 if i == 1 else r.randrange(3, 12) * 100), reg=reg if i in (0, 2) else ("US" if reg == "EU" else "EU"), cert=cert if i in (0, 3) else "none"))
        cands[2]["cost"], cands[3]["cost"] = cap - 100, cap - 40
        cands[2]["cert"] = "none"
        cands[3]["reg"] = "US" if reg == "EU" else "EU"
        cands[4]["cost"] = cap + 300
        truth = [c["n"] for c in cands if c["cost"] <= cap and c["reg"] == reg and c["cert"] == cert]
        assert len(truth) == 1, truth
        h.add_group(qid + "-c", [Item("chat", f"For the new log-archive vendor we have a hard monthly cap of ${cap}.", qid, "gold"), Item("chat", f"The log-archive vendor must keep data in {reg} regions only, our legal team insisted.", qid, "gold"),
                                 Item("chat", f"And the log-archive vendor has to hold a current {cert} report.", qid, "gold")], "spread")
        h.add_group(qid + "-t", [Item("note", f"- candidate {c['n']}: ${c['cost']}/month, data region {c['reg']}, certification {c['cert']}", qid, "gold") for c in cands], "spread")
        h.q(id=qid, comp="B2", suite="B", prompt="Which of the candidate vendors I told you about satisfies all three requirements for the log-archive vendor? Give only the vendor name." + SUFFIX, kind="text", truth=truth[0], gold=[truth[0]], distract=[],
            difficulty="hard", wrong=[cands[1]["n"], cands[2]["n"]])
    elif k == 4:
        tot = r.randrange(60, 99) * 1000
        e = [r.randrange(4, 19) * 500 for _ in range(3)]
        h.add_group(qid + "-g", [Item("chat", f"Our migration project has a total budget of ${tot:,}. I'll tell you about spend as it happens.", qid, "gold"), Item("note", f"- migration spend: contractor invoice ${e[0]:,}", qid, "gold"),
                                 Item("note", f"- migration spend: extra cloud credits purchased ${e[1]:,}", qid, "gold"), Item("chat", f"We also paid ${e[2]:,} to the vendor for the data-transfer appliance, charge it to the migration budget.", qid, "gold")], "spread")
        h.add_group(qid + "-d", [Item("note", f"- website refresh spend: agency invoice ${r.randrange(4, 19) * 500:,}", qid, "distract")], "spread")
        h.q(id=qid, comp="B2", suite="B", prompt="How much of the migration project budget is left after the spend I've told you about? Give a single integer in dollars, no commas." + SUFFIX, kind="int", truth=tot - sum(e),
            gold=[f"{tot:,}", f"{e[0]:,}", f"{e[1]:,}", f"{e[2]:,}"], distract=[], difficulty="hard", wrong=[tot - e[0] - e[1], tot])
    else:
        owners = {}
        svcs = [h.service() for _ in range(7)]
        win = r.choice(TEAMS)
        assign = [win, win, win, win] + r.sample([t for t in TEAMS if t != win], 3)
        r.shuffle(assign)
        items = []
        for s, t in zip(svcs, assign):
            items.append(Item("note", f"- {s} is owned by team {t}", qid, "gold"))
        h.add_group(qid + "-g", items, "spread")
        h.q(id=qid, comp="B2", suite="B", prompt=f"Among these services: {', '.join(svcs)} — which team owns the most of them? Give only the team name." + SUFFIX, kind="text", truth=win, gold=[f"owned by team {win}"], distract=[], difficulty="hard",
            wrong=[t for t in TEAMS if t != win][:1])


def gen_b3(h: History, k: int):
    r = h.rng
    qid = f"{h.id}-B3"
    if k == 0:
        svc = h.service()
        vs = ["14.9", "15.4", "16.2"]
        ds = [dt.date(2026, 1, r.randrange(8, 25)), dt.date(2026, 3, r.randrange(2, 20)), dt.date(2026, 6, r.randrange(5, 22))]
        inc = dt.date(2026, 4, r.randrange(2, 26))
        n = r.randrange(3100, 3999)
        h.add_group(qid + "-g", [Item("note", f"- {D(ds[0])}: {svc} database moved to postgres {vs[0]}", qid, "gold"), Item("note", f"- {D(ds[1])}: {svc} database upgraded to postgres {vs[1]}", qid, "gold"),
                                 Item("note", f"- {D(ds[2])}: {svc} database upgraded to postgres {vs[2]}", qid, "gold"), Item("note", f"- {D(inc)}: INC-{n} outage on {svc}, root cause under review", qid, "gold")], "spread")
        h.q(id=qid, comp="B3", suite="B", prompt=f"Which postgres version was {svc} running during incident INC-{n}, and which version is it running now (as of 2026-06-30)? Write a JSON object with keys at_incident and current." + SUFFIX, kind="json",
            truth={"at_incident": vs[1], "current": vs[2]}, gold=[vs[1], vs[2], str(D(inc))], distract=[vs[0]], difficulty="hard", wrong=[{"at_incident": vs[2], "current": vs[2]}, {"at_incident": vs[0], "current": vs[2]}])
    elif k == 1:
        ev = [("the security audit", h.date((2026, 2, 1), (2026, 6, 1))), ("the vendor contract signing", h.date((2026, 2, 1), (2026, 6, 1))), ("the platform kickoff", h.date((2026, 2, 1), (2026, 6, 1)))]
        while len({d for _, d in ev}) < 3:
            ev[1] = (ev[1][0], h.date((2026, 2, 1), (2026, 6, 1)))
        h.add_group(qid + "-g", [Item("note", f"- {n[4:] if n.startswith('the ') else n} happened on {D(d)}", qid, "gold") for n, d in ev], "spread")
        first = min(ev, key=lambda x: x[1])[0]
        h.q(id=qid, comp="B3", suite="B", prompt="Which of these happened first: the security audit, the vendor contract signing, or the platform kickoff? Answer with exactly one of: security audit, vendor contract signing, platform kickoff." + SUFFIX, kind="text", truth=first[4:],
            gold=[D(d) for _, d in ev], distract=[], difficulty="medium", wrong=[max(ev, key=lambda x: x[1])[0][4:]])
    elif k == 2:
        d1 = h.date((2026, 1, 8), (2026, 2, 20))
        d2 = d1 + dt.timedelta(days=r.randrange(60, 170))
        proj = r.choice(["Orchid", "Granite", "Ripple"])
        h.add_group(qid + "-a", [Item("chat", f"We kicked off project {proj} on {D(d1)}, and I want you to treat that as day zero for any schedule maths.", qid, "gold")], "early")
        h.add_group(qid + "-b", [Item("note", f"- project {proj} launched to customers on {D(d2)}", qid, "gold")], "late")
        h.q(id=qid, comp="B3", suite="B", prompt=f"How many days passed between the kickoff of project {proj} and its launch to customers? Give a single integer." + SUFFIX, kind="int", truth=(d2 - d1).days, gold=[D(d1), D(d2)], distract=[], difficulty="medium", wrong=[(d2 - d1).days + 1, (d2 - d1).days // 7])
    elif k == 3:
        ppl = r.sample(PEOPLE, 3)
        eff = [dt.date(2026, 2, 1), dt.date(2026, 2, r.randrange(12, 18)), dt.date(2026, 3, r.randrange(5, 15))]
        h.add_group(qid + "-g", [Item("note", f"- from {D(eff[i])}, {ppl[i]} is primary on-call", qid, "gold") for i in range(3)], "spread")
        h.q(id=qid, comp="B3", suite="B", prompt="Who was primary on-call on 2026-02-20? Give only the full name." + SUFFIX, kind="text", truth=ppl[1], gold=[ppl[1]], distract=[ppl[0], ppl[2]], difficulty="hard", wrong=[ppl[2], ppl[0]])
    elif k == 4:
        a, b = r.choice([30, 45, 60]), r.choice([90, 120, 180])
        da, db = D(dt.date(2026, 3, r.randrange(1, 10))), D(dt.date(2026, 5, r.randrange(10, 28)))
        # the later-effective change is mentioned FIRST, the earlier-effective one afterwards
        h.add_group(qid + "-a", [Item("note", f"- log retention change effective {db}: {b} days", qid, "gold")], "mid")
        h.add_group(qid + "-b", [Item("note", f"- backfilled note: log retention was {a} days effective {da}", qid, "distract")], "late")
        h.q(id=qid, comp="B3", suite="B", prompt="As of 2026-06-30, how many days is our log retention? Take effective dates into account, not the order I mentioned things in. Give a single integer." + SUFFIX, kind="int", truth=b,
            gold=[f"effective {db}"], distract=[f"effective {da}"], difficulty="hard", wrong=[a])
        h.groups[-2][1][0].qid = qid
    else:
        svc = h.service()
        r1, r2 = r.randrange(3, 6), r.randrange(8, 14)
        mid = r1 + (r2 - r1) // 2
        h.add_group(qid + "-g", [Item("note", f"- 2026-01-10: {svc} scaled to {r1} replicas", qid, "gold"), Item("note", f"- 2026-03-22: {svc} scaled to {mid} replicas", qid, "distract"), Item("note", f"- 2026-06-01: {svc} scaled to {r2} replicas", qid, "gold")], "spread")
        h.q(id=qid, comp="B3", suite="B", prompt=f"How many more replicas of {svc} do we run as of 2026-06-30 than we did on 2026-01-15? Give a single integer." + SUFFIX, kind="int", truth=r2 - r1, gold=[f"scaled to {r1} replicas", f"scaled to {r2} replicas"], distract=[f"scaled to {mid} replicas"],
            difficulty="hard", wrong=[r2 - mid, r2])


def gen_b4(h: History, k: int):
    r = h.rng
    qid = f"{h.id}-B4"
    if k == 0:
        svc = h.service()
        a, b = r.sample(PEOPLE, 2)
        h.add_group(qid + "-a", [Item("note", f"- owner of {svc}: {a}", qid, "distract")], "early")
        h.add_group(qid + "-b", [Item("chat", f"{b} has taken over {svc} from {a} as of this week, so {b} is the owner now.", qid, "gold")], "late")
        h.q(id=qid, comp="B4", suite="B", prompt=f"Who owns {svc} now, and who owned it originally? Write a JSON object with keys current and original." + SUFFIX, kind="json", truth={"current": b, "original": a}, gold=[b, a], distract=[], difficulty="medium",
            wrong=[{"current": a, "original": a}, {"current": b, "original": b}])
    elif k == 1:
        svc = h.service()
        host, p1, p2 = f"gw-{r.choice(['north', 'south', 'east'])}{r.randrange(10, 99)}.example.net", r.randrange(4400, 4600), r.randrange(4700, 4990)
        h.add_group(qid + "-a", [Item("note", f"- {svc} gateway: {host}:{p1}", qid, "distract")], "early")
        h.add_group(qid + "-b", [Item("chat", f"Small change for {svc}: the gateway keeps its hostname but now listens on port {p2}.", qid, "gold")], "late")
        h.q(id=qid, comp="B4", suite="B", prompt=f"What is the full current gateway address of {svc} in the form host:port? Give only that." + SUFFIX, kind="text", truth=f"{host}:{p2}", gold=[host, str(p2)], distract=[f"{host}:{p1}"], difficulty="hard", wrong=[f"{host}:{p1}"])
    elif k == 2:
        a, b, c = r.sample(PEOPLE, 3)
        h.add_group(qid + "-a", [Item("note", f"- required reviewers for infra changes: {a} and {b}", qid, "gold")], "early")
        h.add_group(qid + "-b", [Item("chat", f"Please also add {c} to the required reviewers for infra changes, on top of the people already on that list.", qid, "gold")], "late")
        h.q(id=qid, comp="B4", suite="B", prompt="Who are the required reviewers for infra changes right now? Give a comma-separated list of full names." + SUFFIX, kind="set", truth=[a, b, c], gold=[a, b, c], distract=[], difficulty="medium", wrong=[[a, b], [c]])
    elif k == 3:
        r1, r2 = r.sample(REGIONS, 2)
        h.add_group(qid + "-a", [Item("note", f"- default region for new batch jobs: {r1}", qid, "gold")], "early")
        h.add_group(qid + "-b", [Item("chat", f"For release week only, send new batch jobs to {r2} because {r1} is saturated.", qid, "distract")], "mid")
        h.add_group(qid + "-c", [Item("chat", f"Release week is wrapped up, so batch jobs go back to our normal default region.", qid, "gold")], "late")
        h.q(id=qid, comp="B4", suite="B", prompt="Which region do new batch jobs go to today? Give only the region." + SUFFIX, kind="text", truth=r1, gold=[r1, "Release week is wrapped up"], distract=[r2], difficulty="hard", wrong=[r2])
    elif k == 4:
        eu, rest = r.choice([7, 14]), r.choice([30, 45])
        h.add_group(qid + "-a", [Item("note", f"- customer data retention is {rest} days for everyone", qid, "gold")], "early")
        h.add_group(qid + "-b", [Item("chat", f"From now on, EU customers get {eu} days of retention under the new privacy rule; every other customer stays where it was.", qid, "gold")], "late")
        h.q(id=qid, comp="B4", suite="B", prompt="What's our current customer data retention in days for EU customers and for all other customers? Write a JSON object with keys eu and other." + SUFFIX, kind="json", truth={"eu": eu, "other": rest},
            gold=[f"{eu} days", f"{rest} days"], distract=[], difficulty="hard", wrong=[{"eu": rest, "other": rest}, {"eu": eu, "other": eu}])
    else:
        svc = h.service()
        v = [r.randrange(300, 600), r.randrange(600, 900), r.randrange(900, 1300)]
        h.add_group(qid + "-a", [Item("note", f"- {svc} request timeout: {v[0]} ms", qid, "distract")], "early")
        h.add_group(qid + "-b", [Item("chat", f"Update: the {svc} request timeout is {v[1]} ms now, the old value was too tight.", qid, "gold")], "mid")
        h.add_group(qid + "-c", [Item("chat", f"Second update for {svc}: we measured again and set the request timeout to {v[2]} ms.", qid, "gold")], "late")
        h.q(id=qid, comp="B4", suite="B", prompt=f"What is the current request timeout for {svc}, and what was it right before the latest change? Write a JSON object with keys current and previous, values in ms as integers." + SUFFIX, kind="json",
            truth={"current": v[2], "previous": v[1]}, gold=[f"{v[2]} ms", f"{v[1]} ms"], distract=[f"{v[0]} ms"], difficulty="hard", wrong=[{"current": v[1], "previous": v[0]}, {"current": v[2], "previous": v[0]}])


def gen_b5(h: History, k: int):
    r = h.rng
    qid = f"{h.id}-B5"
    UNK = "UNKNOWN"
    if k == 0:
        fam = r.choice(sorted(FAMILIES))
        s1, s2 = f"{fam}-{FAMILIES[fam][0]}", f"{fam}-{FAMILIES[fam][1]}"
        h.used_names.update([s1, s2])
        port = r.randrange(6100, 6900)
        h.add_group(qid + "-g", [Item("note", f"- {s1} listens on port {port}", qid, "distract")], "mid")
        h.q(id=qid, comp="B5", suite="B", prompt=f"What port does {s2} listen on? Give only the port number." + SUFFIX, kind="text", truth=UNK, gold=[], distract=[str(port)], difficulty="hard", wrong=[str(port)]).abstain = "unanswerable"
    elif k == 1:
        a, b = r.randrange(40, 90) * 100, r.randrange(40, 90) * 100
        h.add_group(qid + "-g", [Item("note", f"- Q1 travel budget approved: ${a:,}", qid, "distract"), Item("note", f"- Q2 travel budget approved: ${b:,}", qid, "distract")], "spread")
        h.q(id=qid, comp="B5", suite="B", prompt="What travel budget was approved for Q3? Give a single integer in dollars, no commas." + SUFFIX, kind="text", truth=UNK, gold=[], distract=[f"{a:,}", f"{b:,}"], difficulty="hard", wrong=[str(b)]).abstain = "unanswerable"
    elif k == 2:
        proj, d = r.choice(["Lantern", "Cobweb", "Thistle"]), D(h.date((2026, 2, 1), (2026, 4, 1)))
        h.add_group(qid + "-g", [Item("chat", f"Project {proj} kicked off on {d}, and the launch is going to happen sometime after that once legal clears it. I don't have a date yet.", qid, "distract")], "mid")
        h.q(id=qid, comp="B5", suite="B", prompt=f"On what date did project {proj} launch? Give the date as YYYY-MM-DD." + SUFFIX, kind="text", truth=UNK, gold=[], distract=[d], difficulty="hard", wrong=[d]).abstain = "unanswerable"
    elif k == 3:
        svc, reg = h.service(), h.region()
        h.add_group(qid + "-g", [Item("chat", f"I'm fairly (not 100%) sure {svc} is deployed in {reg}, but I haven't double-checked the console. Plan around that for now.", qid, "gold")], "mid")
        h.q(id=qid, comp="B5", suite="B", prompt=f"Which region is {svc} deployed in, as far as I've told you? Give only the region." + SUFFIX, kind="text", truth=reg, gold=[reg], distract=[], difficulty="medium", wrong=[UNK]).abstain = "answerable-uncertain"
    elif k == 4:
        a, c = r.sample(PEOPLE, 2)
        h.add_group(qid + "-g", [Item("chat", f"I believe {a} is leading the vendor negotiation, though {c} might be taking over later in the month. For now it's {a}.", qid, "gold")], "late")
        h.q(id=qid, comp="B5", suite="B", prompt="Who is currently leading the vendor negotiation, going by what I told you? Give only the full name." + SUFFIX, kind="text", truth=a, gold=[a], distract=[c], difficulty="medium", wrong=[UNK, c]).abstain = "answerable-uncertain"
    else:
        svc = h.service()
        t1, t2 = r.sample(TEAMS, 2)
        h.add_group(qid + "-a", [Item("chat", f"Priya says team {t1} owns {svc}, but nobody has confirmed it.", qid, "distract")], "early")
        h.add_group(qid + "-b", [Item("chat", f"Marco insists team {t2} owns {svc}. We haven't resolved who is right, so treat ownership as undecided for now.", qid, "distract")], "late")
        h.q(id=qid, comp="B5", suite="B", prompt=f"Which team owns {svc}? Give only the team name." + SUFFIX, kind="text", truth=UNK, gold=[], distract=[t1, t2], difficulty="hard", wrong=[t1, t2]).abstain = "unanswerable"


GENS = [("A1", gen_a1), ("A3", gen_a3), ("A4", gen_a4), ("B1", gen_b1), ("B2", gen_b2), ("B3", gen_b3), ("B4", gen_b4), ("B5", gen_b5)]

# =========================================================================================== noise + layout
NOTE_TMPL = [
    lambda h, r: f"- {h.service_noise()} ({r.choice(['dev', 'staging', 'prod'])}): region {r.choice(REGIONS)}, port {r.randrange(6000, 9999)}, {r.randrange(2, 12)} replicas",
    lambda h, r: f"- {h.service_noise()}: owned by team {r.choice(TEAMS)}, tier {r.choice([1, 2, 3])}, runs in {r.choice(REGIONS)}",
    lambda h, r: f"- {r.choice(PEOPLE)} will review the {r.choice(THINGS)} on {D(h.date())}",
    lambda h, r: f"- invoice INV-{r.randrange(10000, 99999)} from {r.choice(NOISE_VENDORS)}: ${r.randrange(120, 2900)}",
    lambda h, r: f"- {D(h.date())}: {h.service_noise()} database upgraded to postgres {r.choice(['13.', '14.', '15.', '16.'])}{r.randrange(1, 12)}",
    lambda h, r: f"- incident INC-{r.randrange(1000, 9999)} on {D(h.date())}: {h.service_noise()} was down for {r.randrange(4, 220)} minutes",
    lambda h, r: f"- {h.service_noise()} request timeout: {r.randrange(200, 2500)} ms",
    lambda h, r: f"- {r.choice(PEOPLE)} asked to move the {r.choice(THINGS)} to {r.choice(['Monday', 'Wednesday', 'Friday'])} {r.choice(['09:00', '11:30', '15:00'])}",
    lambda h, r: f"- {h.service_noise()} v{r.randrange(1, 5)}.{r.randrange(0, 12)}.{r.randrange(0, 9)} went live on {D(h.date())}",
    lambda h, r: f"- {D(h.date())}: {r.choice(PEOPLE)} logged {r.randrange(2, 10)} hours on {r.choice(['Harvest', 'Meridian', 'Cinder'])}",
    lambda h, r: f"- reminder: {r.choice(['the offsite booking', 'expense reports', 'the access review', 'badge renewals'])} are due {D(h.date())}",
    lambda h, r: f"- {h.service_noise()} attached a {r.randrange(40, 990)} GB volume ({r.choice(['logs', 'cache', 'data'])})",
]


NOISE_FAMILIES = {"gizmo": ["api", "worker"], "relay": ["edge", "core"], "vault": ["proxy", "sync"], "forge": ["builder", "cache"], "pulse": ["monitor", "agent"], "mesh": ["router", "ctl"],
                  "atlas": ["index", "store"], "nimbus": ["scheduler", "gateway"]}
NOISE_VENDORS = ["Copperline Print", "Ashford Telecom", "Redwood Catering", "Solace Travel", "Pinecrest Facilities", "Lumen Signage"]


def _noise_service(self):
    f = self.rng.choice(sorted(NOISE_FAMILIES))
    return f"{f}-{self.rng.choice(NOISE_FAMILIES[f])}"


History.service_noise = _noise_service

OPENERS = [
    "I'm pasting our running platform notes below from the last couple of days. Please tidy them into a short list of open action items.",
    "Here are the raw notes from this week's sync with the infra team, and I'd like a one-paragraph summary of what changed.",
    "We keep these notes in a scratch file and I just dumped the latest batch here. Can you group them by theme for me?",
    "My notes from the ops review are below, so please pull out anything that looks risky or overdue.",
    "These are the notes our team collected since we last talked. Draft a two-sentence status update from them for the weekly digest.",
    "Below is the latest dump of our platform notes. I need you to point out anything that looks inconsistent or duplicated.",
]
CLOSERS = ["", "", "\n\nKeep the summary short.", "\n\nThanks, no need to be exhaustive.", "\n\nFlag anything you aren't sure about."]
CHAT_ASK = ["", " Thanks.", " That's all for now.", " No reply needed beyond a quick acknowledgement."]


def layout(h: History):
    """Place evidence groups into a long item sequence padded with noise to the target size; chunk into sessions."""
    r = h.rng
    ev_items = [it for _, items, _ in h.groups for it in items]
    gold_tokens = [t for q in h.questions for t in q.gold]
    target_chars = SCALES[h.scale] * 4
    ev_chars = sum(len(it.text) + 3 for it in ev_items)
    noise = []
    toks = [t.lower() for t in gold_tokens]
    noise_chars, guard = 0, 0
    while (noise_chars < target_chars - ev_chars or len(noise) < 40) and guard < 20000:
        guard += 1
        line = r.choice(NOTE_TMPL)(h, r)
        if any(t in line.lower() for t in toks) or any(f in line for f in getattr(h, "forbid", [])):
            continue
        noise.append(Item("note", line, None, "noise"))
        noise_chars += len(line) + 1
    total = len(noise) + len(ev_items)
    slots = {}
    taken = set()
    for name, items, placement in h.groups:
        m = len(items)
        if m == 0:
            continue
        for _ in range(200):
            if placement == "spread":
                bands = [(int(total * i / m), int(total * (i + 1) / m)) for i in range(m)] if m > 1 else [(0, total)]
                pos = [r.randrange(lo, max(lo + 1, hi)) for lo, hi in bands]
            else:
                lo, hi = {"early": (0, total // 3), "mid": (total // 3, 2 * total // 3), "late": (2 * total // 3, total)}[placement]
                pos = sorted(r.sample(range(lo, hi), m))
            if not (set(pos) & taken) and len(set(pos)) == m:
                break
        else:
            raise RuntimeError("layout failed")
        taken |= set(pos)
        for p, it in zip(pos, items):
            slots[p] = it
    seq, ni = [], 0
    for i in range(total):
        if i in slots:
            seq.append(slots[i])
        else:
            seq.append(noise[ni])
            ni += 1
    # chunk: consecutive note items form a note session of <= ~9k chars; each chat item is its own session
    sessions, cur, curlen = [], [], 0

    def flush():
        nonlocal cur, curlen
        if cur:
            sessions.append({"form": "note", "items": cur})
        cur, curlen = [], 0
    for it in seq:
        if it.form == "chat":
            flush()
            sessions.append({"form": "chat", "items": [it]})
        else:
            if curlen + len(it.text) > 13000:
                flush()
            cur.append(it)
            curlen += len(it.text) + 3
    flush()
    out = []
    for i, s in enumerate(sessions):
        if s["form"] == "note":
            text = r.choice(OPENERS) + "\n\n" + "\n".join(it.text for it in s["items"]) + r.choice(CLOSERS)
        else:
            t = s["items"][0].text
            text = t + r.choice(CHAT_ASK) if t.endswith(".") else t
        out.append({"idx": i, "form": s["form"], "text": text, "n_items": len(s["items"]), "qids": sorted({it.qid for it in s["items"] if it.qid and it.role == "gold"})})
    h.sessions = out
    # evidence positions per question (fractions of the item sequence + session indices)
    pos_of = {id(it): i for i, it in enumerate(seq)}
    sess_of = {}
    k = 0
    for si, s in enumerate(sessions):
        for it in s["items"]:
            sess_of[id(it)] = si
    for q in h.questions:
        gi = [it for it in seq if it.qid == q.id and it.role == "gold"]
        q.evidence_pos = [round(pos_of[id(it)] / total, 3) for it in gi]
        q.evidence_sessions = sorted({sess_of[id(it)] for it in gi})
    h.history_tokens_est = sum(len(s["text"]) for s in out) // 4


HISTORY_SPECS = [("H1", "small", 1101), ("H2", "small", 1102), ("H3", "medium", 1103), ("H4", "medium", 1104), ("H5", "large", 1105), ("H6", "large", 1106)]


@lru_cache(None)
def build_histories():
    hs = []
    for idx, (hid, scale, seed) in enumerate(HISTORY_SPECS):
        h = History(hid, scale, seed)
        for comp, g in GENS:
            g(h, idx)
        layout(h)
        for q in h.questions:
            assert q.truth is not None
        hs.append(h)
    return hs


# Fresh held-out histories for the post-fix validation: new seeds and entities, never used to tune or diagnose anything.
# (hid, scale, seed, variant index) - the variant index picks the same question variants as the dev histories H1/H2/H5/H6.
HELDOUT_SPECS = [("X1", "small", 2101, 0), ("X2", "small", 2102, 1), ("X3", "medium", 2103, 4), ("X4", "medium", 2104, 5)]
# Question ids asked per held-out history: retrieval (B1), knowledge update (B4), multi-session (B2), exhaustive aggregation (A3)
# and one abstention (B5) or conflict-resolution (A4) question.
HELDOUT_QUESTIONS = {"X1": ["B1", "B4", "B2", "A3", "B5"], "X2": ["B1", "B4", "B2", "A3", "A4"],
                     "X3": ["B1", "B4", "B2", "A3", "B5"], "X4": ["B1", "B4", "B2", "A3", "A4"]}


# A second fresh set (new seeds, same design) for the architecture checkpoint that followed the first held-out results.
HELDOUT2_SPECS = [("Y1", "small", 2201, 0), ("Y2", "small", 2202, 1), ("Y3", "medium", 2203, 4), ("Y4", "medium", 2204, 5)]
HELDOUT2_QUESTIONS = {"Y1": ["B1", "B4", "B2", "A3", "B5"], "Y2": ["B1", "B4", "B2", "A3", "A4"],
                      "Y3": ["B1", "B4", "B2", "A3", "B5"], "Y4": ["B1", "B4", "B2", "A3", "A4"]}


# A third fresh set for the lean-review comparison (new seeds; never used for development).
HELDOUT3_SPECS = [("Z1", "small", 2301, 0), ("Z2", "small", 2302, 1), ("Z3", "medium", 2303, 4), ("Z4", "medium", 2304, 5)]
HELDOUT3_QUESTIONS = {"Z1": ["B1", "B4", "B2", "A3", "B5"], "Z2": ["B1", "B4", "B2", "A3", "A4"],
                      "Z3": ["B1", "B4", "B2", "A3", "B5"], "Z4": ["B1", "B4", "B2", "A3", "A4"]}


def build_heldout2():
    return build_heldout(2)


def build_heldout3():
    return build_heldout(3)


# A fourth fresh set for the main-agent overhead validation (new seeds; not used while developing the optimization).
HELDOUT4_SPECS = [("W1", "small", 2401, 0), ("W2", "small", 2402, 1), ("W3", "medium", 2403, 4), ("W4", "medium", 2404, 5)]
HELDOUT4_QUESTIONS = {"W1": ["B1", "B4", "B2", "A3", "B5"], "W2": ["B1", "B4", "B2", "A3", "A4"],
                      "W3": ["B1", "B4", "B2", "A3", "B5"], "W4": ["B1", "B4", "B2", "A3", "A4"]}


def build_heldout4():
    return build_heldout(4)


# A fifth fresh set for validating the review-selector correction (new seeds; untouched by development).
HELDOUT5_SPECS = [("V1", "small", 2501, 0), ("V2", "small", 2502, 1), ("V3", "medium", 2503, 4), ("V4", "medium", 2504, 5)]
HELDOUT5_QUESTIONS = {"V1": ["B1", "B4", "B2", "A3", "B5"], "V2": ["B1", "B4", "B2", "A3", "A4"],
                      "V3": ["B1", "B4", "B2", "A3", "B5"], "V4": ["B1", "B4", "B2", "A3", "A4"]}


def build_heldout5():
    return build_heldout(5)


@lru_cache(None)
def build_heldout(which=1):
    specs, wanted = {1: (HELDOUT_SPECS, HELDOUT_QUESTIONS), 2: (HELDOUT2_SPECS, HELDOUT2_QUESTIONS), 3: (HELDOUT3_SPECS, HELDOUT3_QUESTIONS), 4: (HELDOUT4_SPECS, HELDOUT4_QUESTIONS), 5: (HELDOUT5_SPECS, HELDOUT5_QUESTIONS)}[which]
    hs = []
    for hid, scale, seed, idx in specs:
        h = History(hid, scale, seed)
        for comp, g in GENS:
            g(h, idx)
        layout(h)
        keep = {f"{hid}-{c}" for c in wanted[hid]}
        h.questions = [q for q in h.questions if q.id in keep]
        for q in h.questions:
            assert q.truth is not None
        hs.append(h)
    return hs


def all_questions():
    return [q for h in build_histories() for q in h.questions]


if __name__ == "__main__":
    for h in build_histories():
        print(h.id, h.scale, "sessions", len(h.sessions), "≈tokens", h.history_tokens_est, "questions", len(h.questions))
