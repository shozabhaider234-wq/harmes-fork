"""OOLONG-inspired long-context reasoning tasks (custom, original). Ground truth is generated programmatically.
Four single-session tasks (data file of ~8k / ~16k / ~32k / ~32k tokens with controlled distractors) and two cross-session tasks
(information arrives over several earlier sessions; the final session has no data and must rely on persistent memory / history)."""
import datetime as dt
import json
import random
import statistics
from functools import lru_cache

from .answers import answer_task

TASKS = []
cache = lru_cache(None)
FIRST = ["Orla", "Priya", "Marco", "Ines", "Tomas", "Wen", "Ayesha", "Lars", "Noor", "Dmitri", "Chloe", "Kofi", "Mira", "Jonas", "Saoirse", "Yusuf", "Elena", "Rahul", "Greta", "Hugo"]
LAST = ["Penn", "Okafor", "Lindqvist", "Moreau", "Sato", "Haddad", "Novak", "Reyes", "Kowalski", "Bhatt", "Ferreira", "Dunne"]
NOISE = ["Reminder: the quarterly offsite booking closes Friday.", "Coffee machine on floor 3 is out of order again.", "Please update your emergency contact details in the HR portal.",
         "Parking permits for visitors must be requested 48h ahead.", "The new VPN client rolls out next week; no action needed.", "Lunch-and-learn on observability moved to Thursday.",
         "Facilities: elevator B inspection scheduled for the weekend.", "Reminder to submit expense reports before month end."]


def name(r):
    return f"{r.choice(FIRST)} {r.choice(LAST)}"


# ------------------------------------------------------------------------------ O1 (~8k tokens) support-ticket log
@cache
def build_o1():
    r = random.Random(8001)
    customers = sorted({name(r) for _ in range(30)})
    agents = ["Sana", "Sanaa", "Ravi", "Mei", "Dario"]
    cats = ["billing", "login", "shipping", "refund", "bug"]
    ev, tickets = [], {}
    t0 = dt.datetime(2026, 3, 1, 8, 0)
    clock = t0
    for tid in range(1000, 1105):
        cust = r.choice(customers)
        cat = r.choice(cats)
        tickets[tid] = {"customer": cust, "category": cat, "status": "open", "resolver": None}
        clock += dt.timedelta(minutes=r.randrange(5, 90))
        ev.append((clock, f"ticket T-{tid} | opened | customer: {cust} | category: {cat}"))
        c2 = clock
        for _ in range(r.randrange(1, 5)):
            c2 += dt.timedelta(minutes=r.randrange(20, 3000))
            kind = r.choice(["resolved", "resolved", "reopened", "recategorized", "reassigned", "note"])
            if kind == "resolved":
                ag = r.choice(agents)
                ev.append((c2, f"ticket T-{tid} | resolved | by: {ag}"))
            elif kind == "reopened":
                ev.append((c2, f"ticket T-{tid} | reopened | reason: customer replied"))
            elif kind == "recategorized":
                nc = r.choice(cats)
                ev.append((c2, f"ticket T-{tid} | recategorized | new category: {nc}"))
            elif kind == "reassigned":
                ev.append((c2, f"ticket T-{tid} | reassigned | to: {r.choice(agents)}"))
            else:
                ev.append((c2, f"ticket T-{tid} | note | {r.choice(NOISE)}"))
    ev.sort(key=lambda x: x[0])
    lines = []
    for t, text in ev:
        lines.append(f"[{t:%Y-%m-%d %H:%M}] {text}")
        if r.random() < 0.15:
            lines.append(f"[{t:%Y-%m-%d %H:%M}] broadcast | {r.choice(NOISE)}")
    # truth by replay
    for t, text in ev:
        parts = [p.strip() for p in text.split("|")]
        tid = int(parts[0].split("-")[1])
        kind = parts[1]
        tk = tickets[tid]
        if kind == "opened":
            tk["status"], tk["resolver"] = "open", None
        elif kind == "resolved":
            tk["status"], tk["resolver"] = "resolved", parts[2].split(": ")[1]
        elif kind == "reopened":
            tk["status"], tk["resolver"] = "open", None
        elif kind == "recategorized":
            tk["category"] = parts[2].split(": ")[1]
    truth = len({tk["customer"] for tk in tickets.values() if tk["category"] == "billing" and tk["status"] == "resolved" and tk["resolver"] == "Sana"})
    return {"support_log.txt": "\n".join(lines) + "\n"}, truth


TASKS.append(answer_task(
    id="O1-support-log-8k", category="oolong", difficulty="medium", capabilities="long-context,state-tracking,aggregation",
    prompt=("support_log.txt is a chronological helpdesk event log (~8k tokens). Replay it in order. A ticket's CURRENT category is the one from the latest 'recategorized' event (or its opening category); its CURRENT status is determined by its latest opened/resolved/reopened event "
            "(a 'resolved' event makes it resolved, a later 'reopened' makes it open again); the resolver of a resolved ticket is the agent named in its latest 'resolved' event. Agent names are exact: 'Sana' and 'Sanaa' are different people. "
            "Question: how many DISTINCT customers have at least one ticket whose current category is 'billing', whose current status is resolved, and whose resolver is 'Sana'? Answer with an integer."),
    build=build_o1, kind="int", wrong=["0", "99"]))


# ------------------------------------------------------------------------------ O2 (~16k tokens) shuffled inventory ledger with corrections
@cache
def build_o2():
    r = random.Random(8002)
    items = ["Widget-A", "Widget-B", "Gizmo-C", "Gizmo-D", "Cog-E", "Valve-F"]
    whs = ["WH-North", "WH-East", "WH-South", "WH-West"]
    t = dt.datetime(2026, 1, 5, 6, 0)
    events = []
    ref = 1
    for _ in range(700):
        t += dt.timedelta(minutes=r.randrange(7, 140))
        kind = r.choices(["RECEIVE", "SHIP", "MOVE", "COUNT"], [30, 30, 30, 10])[0]
        item = r.choice(items)
        e = {"ref": ref, "t": t, "kind": kind, "item": item, "qty": r.randrange(1, 60)}
        if kind == "RECEIVE":
            e["to"] = r.choice(whs)
        elif kind == "SHIP":
            e["from"] = r.choice(whs)
        elif kind == "MOVE":
            a, b = r.sample(whs, 2)
            e["from"], e["to"] = a, b
        else:
            e["at"] = r.choice(whs)
            e["qty"] = r.randrange(0, 200)
        events.append(e)
        ref += 1
    corrections = []
    for e in r.sample(events, 30):
        t += dt.timedelta(minutes=r.randrange(7, 90))
        corrections.append({"t": t, "target": e["ref"], "qty": max(0, e["qty"] + r.choice([-9, -4, 3, 11, 25]))})
    lines = []
    def fmt(e):
        s = f"{e['t']:%Y-%m-%dT%H:%M} | {e['kind']:<7} | item={e['item']} | qty={e['qty']}"
        for k in ("from", "to", "at"):
            if k in e:
                s += f" | {k}={e[k]}"
        return s + f" | ref=#{e['ref']:04d}"
    for e in events:
        lines.append(fmt(e))
    for c in corrections:
        lines.append(f"{c['t']:%Y-%m-%dT%H:%M} | CORRECT | ref=#{c['target']:04d} | qty={c['qty']}")
    for _ in range(60):
        lines.append(f"# memo | {r.choice(NOISE)}")
    r.shuffle(lines)
    # truth: apply corrections to the referenced event's qty (regardless of order in file), then replay events in timestamp order
    byref = {e["ref"]: e for e in events}
    for c in corrections:
        byref[c["target"]]["qty"] = c["qty"]
    stock = {}
    for e in sorted(events, key=lambda x: x["t"]):
        i = e["item"]
        if e["kind"] == "RECEIVE":
            stock[(i, e["to"])] = stock.get((i, e["to"]), 0) + e["qty"]
        elif e["kind"] == "SHIP":
            stock[(i, e["from"])] = stock.get((i, e["from"]), 0) - e["qty"]
        elif e["kind"] == "MOVE":
            stock[(i, e["from"])] = stock.get((i, e["from"]), 0) - e["qty"]
            stock[(i, e["to"])] = stock.get((i, e["to"]), 0) + e["qty"]
        else:
            stock[(i, e["at"])] = e["qty"]
    return {"inventory_ledger.txt": "\n".join(lines) + "\n"}, stock.get(("Gizmo-C", "WH-East"), 0)


TASKS.append(answer_task(
    id="O2-inventory-ledger-16k", category="oolong", difficulty="hard", capabilities="long-context,ordering,corrections,aggregation",
    prompt=("inventory_ledger.txt (~16k tokens) is an UNSORTED ledger. Event types: RECEIVE (adds qty to `to`), SHIP (removes qty from `from`), MOVE (qty from `from` to `to`), COUNT (a stocktake: sets the stock at `at` to exactly qty at that moment), "
            "and CORRECT lines which replace the qty of the earlier event with the given ref (the corrected qty is the true quantity of that event; a CORRECT line may appear anywhere in the file and can refer to a COUNT as well). Lines starting with '#' are memos. "
            "Replay all events in timestamp order (stock may go negative; start from zero). Question: what is the final stock of item Gizmo-C in warehouse WH-East? Answer with an integer."),
    build=build_o2, kind="int", wrong=["0", "-1"], budget_s=1000))


# ------------------------------------------------------------------------------ O3 (~32k tokens) meeting minutes relationship query
@cache
def build_o3():
    for seed in range(8003, 8200):
        try:
            return _gen_o3(seed)
        except RuntimeError:
            continue
    raise RuntimeError("no tie-free O3 instance")


def _gen_o3(seed):
    r = random.Random(seed)
    people = sorted({name(r) for _ in range(45)})
    topics = ["Atlas", "Borealis", "Cygnus", "Hiring", "Security", "Roadmap", "Budget", "Support", "Atlas migration", "Compliance"]
    d = dt.date(2026, 1, 6)
    meetings = []
    for i in range(1, 131):
        d += dt.timedelta(days=r.choice([0, 1, 1, 2]))
        tp = r.sample(topics, r.randrange(1, 4))
        att = r.sample(people, r.randrange(6, 14))
        notes = [r.choice(NOISE) + " (item " + str(r.randrange(100, 999)) + ")" for _ in range(r.randrange(10, 18))]
        m = {"n": i, "date": d, "topics": tp, "att": att, "notes": notes, "decision": None}
        meetings.append(m)
    meetings[41]["decision"] = "Budget freeze announced for all non-security projects."
    meetings[94]["decision"] = "Reorg approved; teams merge starting next quarter."
    out = []
    for m in meetings:
        ds = f"{m['date']:%Y-%m-%d}" if m["n"] % 2 else f"{m['date']:%d %b %Y}"
        blk = [f"=== Meeting {m['n']:03d} === Date: {ds}", f"Topics: {', '.join(m['topics'])}", f"Attendees: {', '.join(m['att'])}"]
        blk += [f"- {x}" for x in m["notes"]]
        if m["decision"]:
            blk.append(f"DECISION: {m['decision']}")
        # distractor: a person mentioned but absent
        blk.append(f"Apologies: {r.choice(people)}")
        out.append("\n".join(blk))
    lo = next(m["n"] for m in meetings if m["decision"] and "freeze" in m["decision"])
    hi = next(m["n"] for m in meetings if m["decision"] and "Reorg" in m["decision"])
    counts = {}
    for m in meetings:
        if lo < m["n"] < hi and "Atlas" in m["topics"]:     # exact topic 'Atlas' only (not 'Atlas migration')
            for a in m["att"]:
                counts[a] = counts.get(a, 0) + 1
    top = max(counts.values())
    winners = [k for k, v in counts.items() if v == top]
    if len(winners) != 1:
        raise RuntimeError("tie in generated instance: " + str(winners))
    return {"minutes.txt": "\n\n".join(out) + "\n"}, winners[0]


TASKS.append(answer_task(
    id="O3-meeting-minutes-32k", category="oolong", difficulty="hard", capabilities="long-context,multi-hop,counting",
    prompt=("minutes.txt (~32k tokens) holds 130 meeting records. Find the meeting where the 'Budget freeze' decision was announced and the meeting where the 'Reorg' decision was approved. Considering ONLY meetings strictly between those two (by meeting number), "
            "whose Topics list contains exactly the topic 'Atlas' (the topic 'Atlas migration' does not count), which person attended the most of those meetings? 'Apologies' lists people who did NOT attend. Answer with the person's full name (the maximum is unique)."),
    build=build_o3, kind="text", wrong=["Orla Penn", "Nobody Here"], budget_s=1000))


# ------------------------------------------------------------------------------ O4 (~32k tokens) sensor statistics with calibration notices
@cache
def build_o4():
    r = random.Random(8004)
    sensors = {f"S-{i:02d}": r.choice(["P", "Q", "R"]) for i in range(1, 21)}
    t = dt.datetime(2026, 4, 1, 0, 0)
    lines, readings = [], []
    reassign = {"S-04": (dt.datetime(2026, 4, 2, 6, 0), "Q"), "S-09": (dt.datetime(2026, 4, 3, 1, 0), "P")}
    offsets = {"S-07": (dt.datetime(2026, 4, 2, 12, 0), 0.5), "S-12": (dt.datetime(2026, 4, 2, 18, 0), -0.8), "S-15": (dt.datetime(2026, 4, 3, 9, 0), 1.2)}
    sensors["S-04"], sensors["S-09"] = "P", "Q"
    events = []
    for k in range(2150):
        t += dt.timedelta(seconds=r.randrange(30, 240))
        s = r.choice(list(sensors))
        val = round(18 + r.random() * 9, 1)
        fault = r.random() < 0.05
        events.append((t, s, val, fault))
    for s, (ts, g) in reassign.items():
        events.append((ts - dt.timedelta(seconds=1), "NOTICE", f"sensor {s} reassigned to group {g} effective {ts:%Y-%m-%d %H:%M}", None))
    for s, (ts, off) in offsets.items():
        events.append((ts - dt.timedelta(seconds=1), "NOTICE", f"recalibration: sensor {s} readings must be corrected by {off:+.1f} C for readings taken at or after {ts:%Y-%m-%d %H:%M}", None))
    events.sort(key=lambda x: x[0])
    for e in events:
        if e[1] == "NOTICE":
            lines.append(f"{e[0]:%Y-%m-%d %H:%M:%S} NOTICE {e[2]}")
            continue
        ts, s, val, fault = e
        g = sensors[s]
        shown = 99.9 if fault else val
        lines.append(f"{ts:%Y-%m-%d %H:%M:%S} [{s} | group {g}] reading {shown} C" + (" (sensor fault)" if fault else ""))
        if r.random() < 0.08:
            lines.append(f"{ts:%Y-%m-%d %H:%M:%S} INFO {r.choice(NOISE)}")
    header = ["Sensor registry at start of logging (group may change later, see NOTICE lines):"] + [f"  {s}: group {g}" for s, g in sensors.items()]
    # NOTE: the group shown inside each reading line is the group REGISTERED AT LOGGING START and is not updated by reassignment notices.
    lo, hi = dt.datetime(2026, 4, 2, 9, 0), dt.datetime(2026, 4, 3, 15, 0)
    vals = []
    for ts, s, val, fault in [e for e in events if e[1] != "NOTICE"]:
        if fault or not (lo <= ts <= hi):
            continue
        g = sensors[s]
        if s in reassign and ts >= reassign[s][0]:
            g = reassign[s][1]
        if g != "Q":
            continue
        v = val
        if s in offsets and ts >= offsets[s][0]:
            v = round(v + offsets[s][1], 1)
        vals.append(v)
    return {"sensor_log.txt": "\n".join(header + [""] + lines) + "\n"}, round(statistics.median(vals), 2)


TASKS.append(answer_task(
    id="O4-sensor-statistics-32k", category="oolong", difficulty="hard", capabilities="long-context,filtering,statistics,temporal-rules",
    prompt=("sensor_log.txt (~32k tokens) is a sensor log. Compute the MEDIAN reading (in C) of all valid readings from sensors that belong to group Q, taken between 2026-04-02 09:00:00 and 2026-04-03 15:00:00 inclusive. "
            "Rules: readings marked '(sensor fault)' are invalid and excluded; the group printed inside each reading line is the group registered at logging start - NOTICE lines can reassign a sensor to a different group from a given time on, and recalibration NOTICEs add an offset to that sensor's readings taken at or after the given time (apply the offset before computing the median). "
            "Answer as a number with exactly two decimals."),
    build=build_o4, kind="num", tol=0.006, wrong=["20.00", "0.00"], budget_s=1100))


# ------------------------------------------------------------------------------ O5 cross-session: timesheets over three sessions
@cache
def build_o5():
    r = random.Random(8005)
    team = ["Priya Nair", "Marco Bell", "Ines Duarte", "Tomas Vik", "Wen Zhao", "Ayesha Khan"]
    projects = ["Falcon", "Heron", "Osprey"]
    sessions, tot = [], {}
    for w in range(1, 4):
        rows, prose = [], []
        for day in ("Mon", "Tue", "Wed", "Thu", "Fri"):
            for p in r.sample(team, 4):
                pr = r.choice(projects)
                hrs = r.randrange(1, 9)
                bill = r.random() < 0.7
                rows.append((p, pr, hrs, bill))
                if pr == "Falcon" and bill:
                    tot[p] = tot.get(p, 0) + hrs
                prose.append(f"{day}: {p} spent {hrs}h on {pr}" + ("" if bill else " (internal training, NOT billable)") + ".")
        noise = " ".join(r.choice(NOISE) for _ in range(6))
        sessions.append((f"Week {w} timesheet notes from the team standups (I'll ask you questions about all weeks later, so keep them in mind):\n" + "\n".join(prose) + "\n\nUnrelated office news: " + noise + "\n\nPlease total the hours per person for this week with a quick script (in a scratch folder named week_notes) and show me the totals. Keep the notes' details in mind for later questions.", f"Thanks. Which person logged the most hours that week across all projects, billable or not? One line."))
    top = max(tot.values())
    winners = [k for k, v in tot.items() if v == top]
    if len(winners) != 1:
        raise RuntimeError("tie")
    return {}, f"{winners[0]}|{top}", sessions


_o5 = build_o5()
TASKS.append(answer_task(
    id="O5-xsession-timesheets", category="oolong", difficulty="hard", capabilities="cross-session-memory,aggregation",
    prompt=("This is a new conversation. Based on the weekly standup timesheet notes I gave you in our EARLIER conversations (weeks 1, 2 and 3 - this folder contains no data), which person logged the most BILLABLE hours on project Falcon in total, and how many hours? "
            "Answer in the form 'Full Name|hours'."),
    build=lambda: _o5[:2], kind="text", wrong=["Priya Nair|1", "Nobody|0"], prelude=_o5[2], budget_s=900))


# ------------------------------------------------------------------------------ O6 cross-session: quotas with updates and corrections
@cache
def build_o6():
    r = random.Random(8006)
    teams = {"Alpha": 40, "Beta": 25, "Gamma": 30, "Epsilon": 18, "Zeta": 33}
    s1 = (("Planning notes for the Q3 headcount quotas (I'll need these again in later conversations): " + ", ".join(f"{k} gets {v}" for k, v in teams.items()) +
          ". Also, the Zeta team lead is out until August, and " + r.choice(NOISE) + " Please total the quotas with a quick script (scratch folder quota_notes) and give me the number."), "Thanks. Which team has the biggest quota right now, and which the smallest? One line.")
    cur = dict(teams)
    cur["Beta"] = 35
    cur["Delta"] = 20
    cur["Alpha"] += cur.pop("Gamma")           # Gamma merged into Alpha (quota summed) -- corrected later
    s2 = (("Update to the Q3 quotas from today's planning meeting: Beta moves to 35, we add a new team Delta with 20, and Gamma is merged into Alpha so their quotas are summed under Alpha. "
          "Epsilon is unchanged. " + r.choice(NOISE) + " Please recompute the total quota with a quick script (scratch folder quota_notes) and give me the number."), "Thanks. After that update, how many teams do we have and which one is the biggest? One line.")
    cur_final = dict(teams)
    cur_final["Beta"] = 33          # correction: Beta is 33, not 35
    cur_final["Delta"] = 22         # correction: Delta 22
    # Gamma merge cancelled: Gamma stays separate with its original 30
    s3 = (("Corrections after review - these supersede what I said before: the Gamma merge into Alpha is cancelled, Gamma remains its own team with its original quota; Beta's correct quota is 33 (not 35); and Delta's is 22 (not 20). "
          "Everything else from the earlier notes stands. " + r.choice(NOISE) + " Please recompute the total quota with a quick script (scratch folder quota_notes) and give me the number."), "Thanks. So how many teams are there after these corrections? One line.")
    cur_final["Delta"] = 22
    truth = sum(v for v in cur_final.values() if v > 30)
    return {}, truth, [s1, s2, s3]


_o6 = build_o6()
TASKS.append(answer_task(
    id="O6-xsession-quota-updates", category="oolong", difficulty="hard", capabilities="cross-session-memory,corrections,chronological-resolution",
    prompt=("This is a new conversation. Using the Q3 headcount quota information from our earlier conversations (initial notes, then an update, then corrections - the latest statement for each team wins), "
            "what is the TOTAL quota across all teams whose current quota is strictly greater than 30? Answer with an integer."),
    build=lambda: _o6[:2], kind="int", wrong=["0", "70"], prelude=_o6[2], budget_s=900))
