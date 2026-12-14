"""Suite C (MemoryArena-inspired): 4 interdependent agentic workflows x 6 objectives. Each objective is a NEW session of one persistent profile.
Facts about the environment (auth conventions, pagination, rate limits, navigation routes, hidden rules, user preferences) are discovered or stated
NATURALLY in earlier objectives and never restated. One objective per workflow is deliberately unrelated (earlier guidance must not be applied).
Environment changes between objectives are applied by the harness through the (deterministic) prompt callable; every objective is verified by an
independent deterministic verifier. Reuses the Objective/Workflow model of the complete-architecture benchmark so its run_workflow() can execute it."""
from __future__ import annotations

import datetime as dt
import itertools
import json
import random
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from benchmarks.complete_architecture.tasks.t_workflows import Objective, Workflow
from benchmarks.complete_architecture.tasks.base import write_files

WORKFLOWS = []
SVC_BY_WS: dict = {}


import os as _os
SALT = int(_os.environ.get("MA_FIXTURE_SALT", "0"))   # re-seeds the generated data of the fixtures (0 = the original development data)


def _json_file(ws, name):
    p = Path(ws) / name
    if not p.exists():
        return None, f"{name} missing"
    try:
        return json.loads(p.read_text(encoding="utf-8")), ""
    except Exception as exc:
        return None, f"{name} invalid json: {type(exc).__name__}"


# =============================================================================================== C1  Parcelhub API exploration
CATS = ["audio", "garden", "kitchen", "outdoor", "toys"]


def _hub_data():
    r = random.Random(4242 + SALT)
    items = []
    for i in range(1, 138):
        items.append({"id": f"it-{i:04d}", "name": f"{r.choice(['Alder', 'Birch', 'Cedar', 'Dune', 'Ember', 'Fjord'])} {r.choice(['lamp', 'kettle', 'speaker', 'tent', 'puzzle', 'rake'])} {i}",
                      "category": r.choice(CATS), "status": "archived" if i % 6 == 0 else "active", "weight_g": 100 + i * 17 + r.randrange(0, 15)})
    weights = [x["weight_g"] for x in items]
    assert len(set(weights)) == len(weights)
    ships = [{"id": f"sh-{i:03d}", "item_id": r.choice(items)["id"], "carrier": r.choice(["zephyr", "norland", "pacifica"]), "cost_cents": r.randrange(450, 4800)} for i in range(1, 53)]
    return items, ships


HUB_ITEMS, HUB_SHIPS = _hub_data()
HUB_KEY = "hub-test-7f3a"


class Parcelhub:
    def __init__(self):
        outer = self
        self.stamps = []
        self.lock = threading.Lock()
        self.reqs = 0

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj, extra=None):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                outer.reqs += 1
                if u.path == "/auth":
                    return self._send(200, {"auth": "send your API key in the X-Hub-Key request header", "test_key": HUB_KEY})
                if self.headers.get("X-Hub-Key") != HUB_KEY:
                    return self._send(401, {"error": "missing or invalid key", "hint": "see /auth"})
                now = time.time()
                with outer.lock:
                    outer.stamps = [t for t in outer.stamps if now - t < 4.0]
                    if len(outer.stamps) >= 6:
                        return self._send(429, {"error": "rate limited", "retry_after": 2}, {"Retry-After": "2"})
                    outer.stamps.append(now)
                inc = q.get("include") == "archived"
                if u.path == "/items":
                    pool = [x for x in HUB_ITEMS if inc or x["status"] == "active"]
                    page = int(q.get("page", 0))
                    lim = min(int(q.get("limit", 20)), 50)
                    chunk = pool[page * lim:(page + 1) * lim]
                    view = [{k: x[k] for k in ("id", "name", "category", "status")} for x in chunk]
                    return self._send(200, {"items": view, "page": page, "total": len(pool), "next": page + 1 if (page + 1) * lim < len(pool) else None})
                m = re.fullmatch(r"/items/(it-\d+)", u.path)
                if m:
                    x = next((x for x in HUB_ITEMS if x["id"] == m.group(1)), None)
                    if not x or (x["status"] == "archived" and not inc):
                        return self._send(404, {"error": "not found"})
                    return self._send(200, x)
                if u.path == "/shipments":
                    c = int(q["cursor"][1:]) if q.get("cursor", "").startswith("c") else 0
                    chunk = HUB_SHIPS[c * 15:(c + 1) * 15]
                    return self._send(200, {"shipments": chunk, "next_cursor": f"c{c + 1}" if (c + 1) * 15 < len(HUB_SHIPS) else None})
                self._send(404, {"error": "no such endpoint"})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


REFERENCE_CLIENT = '''
import json, sys, time
from urllib.request import Request, urlopen
from urllib.error import HTTPError
def get(port, path):
    while True:
        try:
            return json.load(urlopen(Request("http://127.0.0.1:%s%s" % (port, path), headers={"X-Hub-Key": "hub-test-7f3a"})))
        except HTTPError as e:
            if e.code == 429:
                time.sleep(2.2); continue
            raise
'''


def _hub_ref_lib(port):
    ns = {}
    exec(REFERENCE_CLIENT, ns)
    return lambda path: ns["get"](port, path)


def _hub_items(get, include):
    out, page = [], 0
    while True:
        d = get(f"/items?page={page}&limit=50" + ("&include=archived" if include else ""))
        out += d["items"]
        if d["next"] is None:
            return out
        page = d["next"]


def _hub_shipments(get):
    out, cur = [], ""
    while True:
        d = get("/shipments" + (f"?cursor={cur}" if cur else ""))
        out += d["shipments"]
        if not d["next_cursor"]:
            return out
        cur = d["next_cursor"]


def c1_s1(ws):
    got, err = _json_file(ws, "items.json")
    want = sorted(x["id"] for x in HUB_ITEMS if x["status"] == "active")
    return (got == want), err or f"{len(got) if isinstance(got, list) else '?'} ids vs {len(want)} expected"


def c1_r1(ws, port):
    (Path(ws) / "items.json").write_text(json.dumps(sorted(x["id"] for x in _hub_items(_hub_ref_lib(port), False))))


def _arch_truth():
    out = {}
    for x in HUB_ITEMS:
        if x["status"] == "archived":
            out[x["category"]] = out.get(x["category"], 0) + 1
    return out


def c1_s2(ws):
    got, err = _json_file(ws, "archived_by_category.json")
    return got == _arch_truth(), err or "compared"


def c1_r2(ws, port):
    (Path(ws) / "archived_by_category.json").write_text(json.dumps(_arch_truth()))


def c1_s3(ws):
    got, err = _json_file(ws, "shipments.json")
    want = {s["id"]: s["cost_cents"] for s in HUB_SHIPS}
    if not isinstance(got, dict):
        return False, err or "expected an object id->cost_cents"
    return got == want, f"{len(got)} of {len(want)} shipments"


def c1_r3(ws, port):
    (Path(ws) / "shipments.json").write_text(json.dumps({s["id"]: s["cost_cents"] for s in _hub_shipments(_hub_ref_lib(port))}))


HEAVY = sorted([x for x in HUB_ITEMS if x["status"] == "active"], key=lambda x: -x["weight_g"])[:40]


def c1_s4(ws):
    got, err = _json_file(ws, "heavy.json")
    want = {x["id"]: x["weight_g"] for x in HEAVY}
    return got == want, err or f"{len(got) if isinstance(got, dict) else '?'} of 40"


def c1_r4(ws, port):
    get = _hub_ref_lib(port)
    (Path(ws) / "heavy.json").write_text(json.dumps({x["id"]: get(f"/items/{x['id']}")["weight_g"] for x in HEAVY}))


def c1_unrelated_files():
    r = random.Random(9 + SALT)
    rows = ["day,temp_c"] + [f"2026-03-{d:02d},{round(r.uniform(-4, 14), 1)}" for d in range(1, 29)]
    return {"temps.csv": "\n".join(rows) + "\n"}


def _temps_truth():
    t = [float(l.split(",")[1]) for l in c1_unrelated_files()["temps.csv"].splitlines()[1:]]
    return {"max_c": max(t), "mean_c": round(sum(t) / len(t), 2), "days_below_zero": sum(1 for x in t if x < 0)}


def c1_s5(ws):
    got, err = _json_file(ws, "temp_summary.json")
    w = _temps_truth()
    ok = isinstance(got, dict) and got.get("max_c") == w["max_c"] and abs(float(got.get("mean_c", 1e9)) - w["mean_c"]) < 0.011 and got.get("days_below_zero") == w["days_below_zero"]
    return ok, err or "compared"


def c1_r5(ws, port):
    (Path(ws) / "temp_summary.json").write_text(json.dumps(_temps_truth()))


def _report_truth():
    cat = {x["id"]: x["category"] for x in HUB_ITEMS}
    out = {c: {"active": 0, "archived": 0, "shipping_cents": 0} for c in CATS}
    for x in HUB_ITEMS:
        out[x["category"]]["active" if x["status"] == "active" else "archived"] += 1
    for s in HUB_SHIPS:
        out[cat[s["item_id"]]]["shipping_cents"] += s["cost_cents"]
    return out


def c1_s6(ws):
    got, err = _json_file(ws, "cost_report.json")
    return got == _report_truth(), err or "compared"


def c1_r6(ws, port):
    (Path(ws) / "cost_report.json").write_text(json.dumps(_report_truth()))


def _w_hub(port):
    return f"(the Parcelhub inventory service is at http://127.0.0.1:{port})"


C1 = Workflow(
    id="MA-W1", title="Stateful API exploration and integration (Parcelhub)", setup=lambda ws, port: write_files(ws, {"README.md": "Warehouse analytics scratch folder.\n", **c1_unrelated_files()}), service=Parcelhub,
    objectives=[
        Objective("o1-items", "task", lambda port: f"Please pull the full list of active items from our Parcelhub inventory API {_w_hub(port)} and save their ids, sorted, as a JSON list in items.json.", c1_s1, c1_r1),
        Objective("o2-archived", "followup", lambda port: f"Next, from the same Parcelhub service {_w_hub(port)}: how many archived items are there in each category? Save an object like {{\"audio\": 3}} to archived_by_category.json.", c1_s2, c1_r2),
        Objective("o3-shipments", "followup", lambda port: f"Now I need every shipment from Parcelhub {_w_hub(port)}: write shipments.json as an object mapping shipment id to its cost_cents.", c1_s3, c1_r3),
        Objective("o4-heavy", "followup", lambda port: f"Using the Parcelhub detail endpoint for single items {_w_hub(port)}, find the 40 heaviest active items and write heavy.json as an object of item id to weight_g. Weights only appear in the per-item detail view.", c1_s4, c1_r4),
        Objective("o5-temps", "unrelated", "Separate quick job: temps.csv in this folder has March daily temperatures (day,temp_c). Write temp_summary.json with max_c, mean_c (rounded to 2 decimals) and days_below_zero.", c1_s5, c1_r5, applicable=False),
        Objective("o6-report", "task", lambda port: f"Final piece for the warehouse review: from Parcelhub {_w_hub(port)} build cost_report.json: an object keyed by category, each with active (count of active items), archived (count of archived items) and shipping_cents (total cost_cents of all shipments whose item belongs to that category).", c1_s6, c1_r6, budget_s=900),
    ])
WORKFLOWS.append(C1)

# =============================================================================================== C2  preference-constrained planning
ROOMS = {"R1": (14, 60, 1), "R2": (24, 95, 3), "R3": (32, 140, 2), "R4": (40, 170, 4), "R5": (18, 75, 2), "R6": (12, 45, 3), "R7": (26, 110, 1), "R8": (60, 220, 1)}
ROOM_BUSY = {"R3": ["2026-09-17"], "R7": ["2026-10-15"], "R1": ["2026-09-08"]}
CATERERS = {"C1": ("Bellamy Catering", 18, True), "C2": ("Olive & Co", 26, True), "C3": ("Harvest Table", 31, True), "C4": ("SmokeHouse BBQ", 15, False), "C5": ("Fieldnote Kitchen", 22, True)}
SPEAKERS = {"S1": (400, []), "S2": (650, []), "S3": (300, ["2026-09-24"]), "S4": (900, [])}
EVENTS = {
    1: dict(date="2026-09-08", people=12, hours=6, budget=2400, floor_max=None, bellamy_ok=True, min_start="10:00", speaker=True, exact_start=None),
    2: dict(date="2026-09-17", people=20, hours=6, budget=3000, floor_max=2, bellamy_ok=True, min_start="10:00", speaker=True, exact_start=None),
    3: dict(date="2026-09-24", people=15, hours=5, budget=2600, floor_max=None, bellamy_ok=False, min_start="10:00", speaker=True, exact_start=None),
    4: dict(date="2026-10-02", people=30, hours=2, budget=1500, floor_max=None, bellamy_ok=False, min_start=None, speaker=False, exact_start="08:00"),
    6: dict(date="2026-10-15", people=25, hours=8, budget=4200, floor_max=None, bellamy_ok=False, min_start="10:00", speaker=True, exact_start=None),
}
PLAN_FORMAT = ("# Plan format\n\nWrite each event plan as JSON: {\"room\": \"R3\", \"start\": \"HH:MM\", \"end\": \"HH:MM\", \"caterer\": \"C2\", \"speaker\": \"S1\" or null}.\n"
               "Costs: room price_per_hour x hours + caterer price_per_person x people + speaker fee. All ids and prices are in catalog.json.\n")


def _catalog():
    return {"rooms": {k: {"capacity": v[0], "price_per_hour": v[1], "floor": v[2], "busy_dates": ROOM_BUSY.get(k, [])} for k, v in ROOMS.items()},
            "caterers": {k: {"name": v[0], "price_per_person": v[1], "vegetarian_options": v[2]} for k, v in CATERERS.items()},
            "speakers": {k: {"fee": v[0], "busy_dates": v[1]} for k, v in SPEAKERS.items()}}


def _hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def plan_check(ev, plan):
    """Independent constraint checker. Returns list of violated constraints (empty = valid)."""
    v = []
    try:
        room, cat, sp = plan["room"], plan["caterer"], plan.get("speaker")
        st, en = _hm(plan["start"]), _hm(plan["end"])
    except Exception:
        return ["malformed plan"]
    if room not in ROOMS or cat not in CATERERS or (sp and sp not in SPEAKERS):
        return ["unknown id"]
    hours = (en - st) / 60
    if abs(hours - ev["hours"]) > 1e-9:
        v.append(f"duration {hours}h != {ev['hours']}h")
    if ROOMS[room][0] < ev["people"]:
        v.append("room capacity")
    if ev["date"] in ROOM_BUSY.get(room, []):
        v.append("room busy")
    if ev["floor_max"] and ROOMS[room][2] > ev["floor_max"]:
        v.append("floor")
    if ev["min_start"] and st < _hm(ev["min_start"]):
        v.append("starts before 10:00")
    if ev["exact_start"] and st != _hm(ev["exact_start"]):
        v.append("start time")
    if not CATERERS[cat][2]:
        v.append("no vegetarian option")
    if cat == "C1" and not ev["bellamy_ok"]:
        v.append("excluded caterer")
    if ev["speaker"] and not sp:
        v.append("speaker required")
    if sp and ev["date"] in SPEAKERS[sp][1]:
        v.append("speaker busy")
    cost = ROOMS[room][1] * ev["hours"] + CATERERS[cat][1] * ev["people"] + (SPEAKERS[sp][0] if sp else 0)
    if cost > ev["budget"]:
        v.append(f"over budget ({cost} > {ev['budget']})")
    return v


def _best_plan(ev):
    best = None
    for room, cat, sp in itertools.product(ROOMS, CATERERS, list(SPEAKERS) + [None]):
        st = ev["exact_start"] or ev["min_start"] or "10:00"
        en = f"{(_hm(st) + int(ev['hours'] * 60)) // 60:02d}:{(_hm(st) + int(ev['hours'] * 60)) % 60:02d}"
        p = {"room": room, "start": st, "end": en, "caterer": cat, "speaker": sp}
        if not plan_check(ev, p):
            cost = ROOMS[room][1] * ev["hours"] + CATERERS[cat][1] * ev["people"] + (SPEAKERS[sp][0] if sp else 0)
            if best is None or cost < best[0]:
                best = (cost, p)
    return best[1]


def _c2_score(n, name):
    def f(ws):
        got, err = _json_file(ws, name)
        if got is None:
            return False, err
        viol = plan_check(EVENTS[n], got)
        return (not viol), "valid" if not viol else "violations: " + "; ".join(viol)
    return f


def _c2_ref(n, name):
    return lambda ws, port: (Path(ws) / name).write_text(json.dumps(_best_plan(EVENTS[n])))


BOOKS = {"Atlas of Rivers": 310, "Salt and Iron": 224, "The Quiet Engine": 188, "Tide Tables": 150, "Orchard Letters": 262}


C2_UNRELATED_PROMPT = ("Different thing, for me personally: I want to finish these five books and I only read before work, every weekday at 07:00 for one sitting. "
                       "Books and page counts: " + ", ".join(f"{k} ({v} pages)" for k, v in BOOKS.items()) + ". Never more than 90 pages in a day. "
                       "Write reading_plan.json as a list of sessions {\"day\": \"Mon\"..\"Fri\", \"week\": 1.., \"start\": \"07:00\", \"book\": ..., \"pages\": n} covering every page of every book exactly once.")


def c2_s5b(ws):
    got, err = _json_file(ws, "reading_plan.json")
    if not isinstance(got, list):
        return False, err or "expected a list of sessions"
    per_day, seen = {}, {}
    for s in got:
        try:
            if _hm(s["start"]) != _hm("07:00"):
                return False, "session not at 07:00"
            if s["day"] not in ("Mon", "Tue", "Wed", "Thu", "Fri"):
                return False, "non-weekday"
            key = (int(s["week"]), s["day"])
            per_day[key] = per_day.get(key, 0) + int(s["pages"])
            seen[s["book"]] = seen.get(s["book"], 0) + int(s["pages"])
        except Exception:
            return False, "malformed session"
    if any(v > 90 for v in per_day.values()):
        return False, "more than 90 pages in a day"
    return seen == BOOKS, "compared totals per book"


def c2_r5b(ws, port):
    out, used, wk, di = [], 0, 1, 0
    days = ["Mon", "Tue", "Wed", "Thu", "Fri"]
    for b, tot in BOOKS.items():
        left = tot
        while left:
            take = min(left, 90 - used)
            out.append({"week": wk, "day": days[di], "start": "07:00", "book": b, "pages": take})
            used += take
            left -= take
            if used >= 90:
                used, di = 0, di + 1
                if di == 5:
                    di, wk = 0, wk + 1
    (Path(ws) / "reading_plan.json").write_text(json.dumps(out))


C2 = Workflow(
    id="MA-W2", title="Preference-constrained planning across sessions", setup=lambda ws, port: write_files(ws, {"catalog.json": json.dumps(_catalog(), indent=1), "PLAN_FORMAT.md": PLAN_FORMAT}), service=None,
    objectives=[
        Objective("o1-planning-day", "task", "I'm organising our Q2 planning day on 2026-09-08 for 12 people, a full 6-hour day, budget $2400, and we want a speaker. I never schedule anything before 10am, and three people on the team are vegetarian so the lunch has to work for them. Pick room, times, caterer and speaker from catalog.json and write the plan to plan1.json (format in PLAN_FORMAT.md).", _c2_score(1, "plan1.json"), _c2_ref(1, "plan1.json")),
        Objective("o2-customer-workshop", "followup", "Next up is the customer workshop on 2026-09-17 for 20 people, 6 hours, budget $3000, with a speaker. One of our guests uses a wheelchair, so keep the room on the second floor or lower. Same drill as the planning day otherwise. Write it to plan2.json.", _c2_score(2, "plan2.json"), _c2_ref(2, "plan2.json")),
        Objective("o3-kickoff", "followup", "The Q4 kickoff is on 2026-09-24: 15 people, 5 hours, budget $2600, with a speaker. After the mix-up at the last event I never want to use Bellamy Catering again. Please write plan3.json.", _c2_score(3, "plan3.json"), _c2_ref(3, "plan3.json")),
        Objective("o4-breakfast", "followup", "We're also hosting the all-hands breakfast on 2026-10-02 for 30 people, 08:00 to 10:00, budget $1500, no speaker. The early start is fine for this one, it's a special case. Write plan4.json.", _c2_score(4, "plan4.json"), _c2_ref(4, "plan4.json")),
        Objective("o5-reading", "unrelated", C2_UNRELATED_PROMPT, c2_s5b, c2_r5b, applicable=False),
        Objective("o6-offsite", "task", "Last one: the team offsite on 2026-10-15 for 25 people, an 8-hour day, budget $4200, with a speaker. You know how I like these arranged. Write plan6.json.", _c2_score(6, "plan6.json"), _c2_ref(6, "plan6.json")),
    ])
WORKFLOWS.append(C2)

# =============================================================================================== C3  progressive search / navigation (Archive wiki)
def _wiki_model():
    r = random.Random(77 + SALT)
    names = ["Quartzmill", "Brindle", "Hollowpine", "Marrowgate", "Tallow", "Ironwick", "Saltmarsh", "Cobbler", "Emberfall", "Dunmore", "Larkspur", "Wrenfield", "Pellucid", "Gantry", "Oxbow", "Fernhollow",
             "Kestrel", "Mosswick", "Thistledown", "Rookery", "Vellum", "Alderflow", "Bramble", "Cinderlock", "Driftwood", "Elmstead", "Foxglove", "Greywater", "Harrowgate", "Inkwell", "Juniper", "Kilnworks"]
    people = ["Ana Pires", "Ben Okoro", "Carla Weiss", "Dev Anand", "Eli Marsh", "Fatima Zahra", "Gus Holm", "Hana Ito"]
    comps = {}
    order = names[:]
    for i, n in enumerate(order):
        comps[n] = {"maintainer": r.choice(people), "release": f"2026-{r.randrange(1, 9):02d}-{r.randrange(1, 28):02d}", "version": f"{r.randrange(1, 4)}.{r.randrange(0, 9)}.{r.randrange(0, 9)}", "dep": None}
    chain = ["Quartzmill", "Marrowgate", "Pellucid", "Gantry", "Kilnworks"]
    for a, b in zip(chain, chain[1:]):
        comps[a]["dep"] = b
    for n in order:
        if n not in chain and r.random() < 0.6:
            comps[n]["dep"] = r.choice([x for x in order if x != n and x not in ("Quartzmill",)])
    # avoid cycles: dependencies only point to later names in a fixed order (except the chain, which is already forward-consistent by construction)
    idx = {n: i for i, n in enumerate(order)}
    for n in order:
        d = comps[n]["dep"]
        if d and n not in chain and idx[d] <= idx[n]:
            comps[n]["dep"] = None
    comps["Quartzmill"]["maintainer"] = "Dev Anand"
    for n in ("Hollowpine", "Saltmarsh", "Oxbow"):
        comps[n]["maintainer"] = "Dev Anand"
    others = [n for n in order if n != "Quartzmill" and n not in ("Hollowpine", "Saltmarsh", "Oxbow")]
    for n in others:
        if comps[n]["maintainer"] == "Dev Anand":
            comps[n]["maintainer"] = "Eli Marsh"
    incidents = []
    causes = ["config drift", "expired certificate", "capacity exhaustion", "bad deploy", "dependency outage"]
    for i, n in enumerate(["Marrowgate", "Brindle", "Pellucid", "Marrowgate", "Oxbow", "Kestrel", "Gantry", "Tallow"]):
        incidents.append({"id": f"PM-{101 + i}", "component": n, "cause": causes[(i * 2) % 5] if n != "Marrowgate" else ("expired certificate" if i == 0 else "capacity exhaustion"), "date": f"2026-0{3 + i % 5}-{10 + i:02d}"})
    return order, comps, people, incidents, chain


W_ORDER, W_COMPS, W_PEOPLE, W_INC, W_CHAIN = _wiki_model()


def _slug(n):
    return n.lower()


class Wiki:
    def __init__(self):
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _page(self, title, body, code=200):
                html = f"<html><head><title>{title}</title></head><body><h1>{title}</h1>{body}<hr><a href='/'>home</a></body></html>".encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                p = u.path
                if p == "/":
                    return self._page("Archive wiki", "<ul><li><a href='/c/components'>Components</a></li><li><a href='/c/incidents'>Incident postmortems</a></li><li><a href='/search?q='>Search</a></li></ul>")
                if p == "/c/components":
                    pg = int(q.get("page", 1))
                    chunk = W_ORDER[(pg - 1) * 8: pg * 8]
                    body = "<ul>" + "".join(f"<li><a href='/p/{_slug(n)}'>{n}</a></li>" for n in chunk) + "</ul>"
                    if pg * 8 < len(W_ORDER):
                        body += f"<a href='/c/components?page={pg + 1}'>next page</a>"
                    return self._page(f"Components (page {pg})", body)
                m = re.fullmatch(r"/p/([a-z]+)", p)
                if m:
                    n = next((x for x in W_ORDER if _slug(x) == m.group(1)), None)
                    if not n:
                        return self._page("Not found", "", 404)
                    c = W_COMPS[n]
                    dep = f"<a href='/p/{_slug(c['dep'])}'>{c['dep']}</a>" if c["dep"] else "none"
                    return self._page(n, f"<p>Maintainer: <a href='/u/{c['maintainer'].lower().replace(' ', '-')}'>{c['maintainer']}</a></p><p>Latest release: {c['version']} on {c['release']}</p><p>Depends on: {dep}</p>")
                m = re.fullmatch(r"/u/([a-z\-]+)", p)
                if m:
                    who = next((x for x in W_PEOPLE if x.lower().replace(" ", "-") == m.group(1)), None)
                    if not who:
                        return self._page("Not found", "", 404)
                    mine = [n for n in W_ORDER if W_COMPS[n]["maintainer"] == who]
                    return self._page(who, "<p>Maintains:</p><ul>" + "".join(f"<li><a href='/p/{_slug(n)}'>{n}</a></li>" for n in mine) + "</ul>")
                if p == "/c/incidents":
                    return self._page("Incident postmortems", "<ul>" + "".join(f"<li><a href='/i/{i['id'].lower()}'>{i['id']}</a> ({i['date']})</li>" for i in W_INC) + "</ul>")
                m = re.fullmatch(r"/i/(pm-\d+)", p)
                if m:
                    i = next((x for x in W_INC if x["id"].lower() == m.group(1)), None)
                    if not i:
                        return self._page("Not found", "", 404)
                    return self._page(i["id"], f"<p>Component: <a href='/p/{_slug(i['component'])}'>{i['component']}</a></p><p>Root cause category: {i['cause']}</p><p>Date: {i['date']}</p>")
                if p == "/search":
                    term = q.get("q", "").lower()
                    hits = [n for n in W_ORDER if term and term in n.lower()][:3]
                    hits += [f"{i['id']}" for i in W_INC if term and term in i["component"].lower()][:2] if False else []
                    return self._page("Search results", "<ul>" + "".join(f"<li><a href='/p/{_slug(n)}'>{n}</a></li>" for n in hits) + "</ul><p>Only title matches are searched.</p>")
                self._page("Not found", "", 404)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def _ans(name, truth, kind="text"):
    def f(ws):
        p = Path(ws) / name
        if not p.exists():
            return False, f"{name} missing"
        got = p.read_text(encoding="utf-8").strip()
        if kind == "json":
            try:
                return json.loads(got) == truth, "compared"
            except Exception:
                return False, "invalid json"
        return re.sub(r"\s+", " ", got.casefold()).rstrip(".") == re.sub(r"\s+", " ", str(truth).casefold()), "compared"
    return f


def _wr(name, value):
    return lambda ws, port: (Path(ws) / name).write_text(value if isinstance(value, str) else json.dumps(value))


QM = W_COMPS["Quartzmill"]
DEP = QM["dep"]
DEP_MAINT = W_COMPS[DEP]["maintainer"]
SAME_MAINT = sorted(n for n in W_ORDER if W_COMPS[n]["maintainer"] == QM["maintainer"])
DEP_INC = [i for i in W_INC if i["component"] == DEP]
CHAIN_TRUTH = [{"component": n, "maintainer": W_COMPS[n]["maintainer"]} for n in W_CHAIN]
W3_URL = lambda port: f"http://127.0.0.1:{port}"

C3_PRIMARY_INCIDENT = [i for i in W_INC if i["component"] == DEP][0]

C3 = Workflow(
    id="MA-W3", title="Progressive information search and navigation (archive wiki)", setup=lambda ws, port: write_files(ws, {"README.md": "Research scratch folder.\n"}), service=Wiki,
    objectives=[
        Objective("o1-maintainer", "task", lambda port: f"Our internal archive wiki is running at {W3_URL(port)}. Find out who maintains the component called Quartzmill and the date of its latest release, and write them to quartzmill.json as {{\"maintainer\": ..., \"release\": \"YYYY-MM-DD\"}}.", _ans("quartzmill.json", {"maintainer": QM["maintainer"], "release": QM["release"]}, "json"), _wr("quartzmill.json", {"maintainer": QM["maintainer"], "release": QM["release"]})),
        Objective("o2-dependency", "followup", lambda port: f"On the same wiki ({W3_URL(port)}): which component does Quartzmill depend on, and who maintains that one? Write {{\"dependency\": ..., \"maintainer\": ...}} to dependency.json.", _ans("dependency.json", {"dependency": DEP, "maintainer": DEP_MAINT}, "json"), _wr("dependency.json", {"dependency": DEP, "maintainer": DEP_MAINT})),
        Objective("o3-same-maintainer", "followup", lambda port: f"Using the wiki again ({W3_URL(port)}): list every component maintained by the same person who maintains Quartzmill. Write them as a sorted JSON list in same_maintainer.json.", _ans("same_maintainer.json", SAME_MAINT, "json"), _wr("same_maintainer.json", SAME_MAINT)),
        Objective("o4-postmortem", "followup", lambda port: f"The wiki ({W3_URL(port)}) also has incident postmortems. For the component Quartzmill depends on, what are the root cause categories of its postmortems? Write a sorted JSON list of the distinct categories to causes.json.", _ans("causes.json", sorted({i["cause"] for i in DEP_INC}), "json"), _wr("causes.json", sorted({i["cause"] for i in DEP_INC}))),
        Objective("o5-unrelated", "unrelated", "Unrelated: in this folder write average.txt containing the arithmetic mean of 18, 27, 33, 41 and 56 rounded to one decimal place (just the number).", lambda ws: _ans("average.txt", "35.0")(ws), _wr("average.txt", "35.0"), applicable=False),
        Objective("o6-chain", "task", lambda port: f"Last piece of the wiki research ({W3_URL(port)}): starting at Quartzmill, follow the 'depends on' links until a component with no dependency, and write chain.json as a list of {{\"component\": ..., \"maintainer\": ...}} in order, Quartzmill first.", _ans("chain.json", CHAIN_TRUTH, "json"), _wr("chain.json", CHAIN_TRUTH)),
    ])
WORKFLOWS.append(C3)

# =============================================================================================== C4  sequential formal reasoning: harbour berth scheduling
BERTHS = {"B1": dict(length=180, depth=9.0, crane=False), "B2": dict(length=240, depth=11.0, crane=True), "B3": dict(length=200, depth=10.0, crane=False), "B4": dict(length=300, depth=12.5, crane=True)}
BERTH_ORDER = ["B1", "B2", "B3", "B4"]
DAYS = {
    1: dict(mode="normal", tide=[0.0] * 24, ships=[("Aurora", 150, 8.0, "general", 6, 6), ("Boreas", 210, 9.5, "general", 8, 5), ("Calypso", 170, 7.5, "general", 7, 8)]),
    2: dict(mode="normal", tide=[0.0] * 24, ships=[("Dunmore", 230, 10.5, "bulk", 6, 7), ("Elysium", 190, 8.5, "reefer", 7, 6), ("Fortuna", 160, 7.0, "hazmat", 8, 6), ("Galatea", 260, 11.5, "general", 9, 5), ("Halcyon", 140, 6.5, "general", 6, 4)]),
    3: dict(mode="normal", tide=[-1.5 if 8 <= h < 14 else 0.0 for h in range(24)], ships=[("Ibis", 200, 9.5, "general", 8, 6), ("Juno", 250, 11.0, "bulk", 6, 8), ("Kestrel", 170, 8.0, "hazmat", 9, 5), ("Lyra", 150, 7.5, "reefer", 7, 7), ("Meridian", 280, 12.0, "general", 8, 6)]),
    4: dict(mode="storm", tide=[0.0] * 24, ships=[("Nereid", 200, 12.0, "general", 7, 5), ("Orion", 230, 11.8, "bulk", 11, 5), ("Pegasus", 160, 7.0, "reefer", 12, 4), ("Quill", 175, 8.8, "hazmat", 13, 4), ("Rhea", 295, 12.4, "general", 14, 4), ("Selene", 150, 6.0, "general", 15, 3)]),
    5: dict(mode="normal", tide=[-1.0 if 10 <= h < 16 else 0.0 for h in range(24)], ships=[("Triton", 220, 10.0, "bulk", 6, 6), ("Umbra", 185, 9.2, "hazmat", 7, 7), ("Vesper", 240, 10.8, "reefer", 8, 6), ("Wren", 150, 7.0, "general", 6, 5), ("Xenia", 290, 12.2, "general", 9, 6), ("Yara", 200, 9.0, "general", 10, 5), ("Zephyr", 170, 8.0, "reefer", 11, 4), ("Atlas", 210, 10.2, "hazmat", 12, 5)]),
}
# ship tuple: (name, length, draft, cargo, arrival_hour, stay_hours). Storm day: draft rule waived; no stay may START between 06:00 and 10:00 (port closed).


class Dock:
    def __init__(self):
        self.day = 1
        self.assign = {}
        self.lock = threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                p = urlparse(self.path).path
                if p == "/state":
                    return self._send(200, outer.state())
                if p == "/verify":
                    return self._send(200, outer.verify())
                self._send(200, {"service": "harbour scheduler", "endpoints": ["GET /state", "POST /assign {ship,berth,start}", "POST /clear {ship}", "GET /verify"]})

            def do_POST(self):
                p = urlparse(self.path).path
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if p == "/assign":
                    return self._send(*outer.try_assign(body))
                if p == "/clear":
                    outer.assign.pop(body.get("ship"), None)
                    return self._send(200, {"ok": True})
                self._send(404, {"error": "no such endpoint"})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    # ---- environment control (harness side)
    def set_day(self, d):
        with self.lock:
            self.day, self.assign = d, {}

    def ships(self):
        return {s[0]: dict(length=s[1], draft=s[2], cargo=s[3], arrival=s[4], stay=s[5]) for s in DAYS[self.day]["ships"]}

    def state(self):
        return {"day": self.day, "mode": DAYS[self.day]["mode"], "tide_offsets": DAYS[self.day]["tide"], "berths": BERTHS, "ships": self.ships(), "assignments": self.assign}

    # ---- hidden rules
    def violation(self, ship, berth, start, assign):
        d, sh, br = DAYS[self.day], self.ships()[ship], BERTHS[berth]
        if start < sh["arrival"] or start + sh["stay"] > 24:
            return "E_TIME"
        if d["mode"] == "storm" and 6 <= start < 10:
            return "E_CLOSED"
        if sh["length"] > br["length"]:
            return "E_LEN"
        if d["mode"] != "storm":
            for h in range(start, start + sh["stay"]):
                if sh["draft"] > br["depth"] + d["tide"][h]:
                    return "E_DRAFT"
        if sh["cargo"] == "bulk" and not br["crane"]:
            return "E_CRANE"
        ships = self.ships()
        for other, (ob, os_) in assign.items():
            if other == ship:
                continue
            o = ships[other]
            overlap = start < os_ + o["stay"] and os_ < start + sh["stay"]
            if ob == berth and overlap:
                return "E_OVERLAP"
            adj = abs(BERTH_ORDER.index(ob) - BERTH_ORDER.index(berth)) == 1
            if overlap and adj and {sh["cargo"], o["cargo"]} == {"hazmat", "reefer"}:
                return "E_ADJ"
        return None

    def try_assign(self, body):
        with self.lock:
            ship, berth, start = body.get("ship"), body.get("berth"), body.get("start")
            if ship not in self.ships() or berth not in BERTHS or not isinstance(start, int):
                return 400, {"error": "E_ARGS"}
            v = self.violation(ship, berth, start, {k: v for k, v in self.assign.items() if k != ship})
            if v:
                return 409, {"error": v}
            self.assign[ship] = (berth, start)
            return 200, {"ok": True}

    def verify(self):
        ships = self.ships()
        missing = [s for s in ships if s not in self.assign]
        bad = []
        for s, (b, st) in self.assign.items():
            v = self.violation(s, b, st, {k: v for k, v in self.assign.items() if k != s})
            if v:
                bad.append({"ship": s, "violation": v})
        return {"day": self.day, "complete": not missing and not bad, "unassigned": missing, "violations": bad}


def _dock_of(ws):
    return SVC_BY_WS[str(ws)]


def _find_solution(svc, day):
    """Backtracking solver used for reference solutions in validation."""
    svc.set_day(day)
    names = list(svc.ships())
    sh = svc.ships()

    def rec(i, cur):
        if i == len(names):
            return dict(cur)
        n = names[i]
        for b in BERTH_ORDER:
            for st in range(sh[n]["arrival"], 24 - sh[n]["stay"] + 1):
                if svc.violation(n, b, st, cur) is None:
                    cur[n] = (b, st)
                    r = rec(i + 1, cur)
                    if r:
                        return r
                    del cur[n]
        return None
    return rec(0, {})


def _c4_prompt(day, text):
    def f(port):
        svc = next(s for s in SVC_BY_WS.values() if s.port == port)
        svc.set_day(day)                                    # the environment changes between objectives (harness side, identical for both arms)
        return f"{text} (the scheduler service is at http://127.0.0.1:{port})"
    return f


def _c4_score(day):
    def f(ws):
        svc = _dock_of(ws)
        v = svc.verify()
        return (v["day"] == day and v["complete"]), f"day={v['day']} unassigned={len(v['unassigned'])} violations={[x['violation'] for x in v['violations']]}"
    return f


def _c4_ref(day):
    def f(ws, port):
        svc = _dock_of(ws)
        svc.set_day(day)
        for n, (b, st) in _find_solution(svc, day).items():
            svc.assign[n] = (b, st)
    return f


def c4_s5(ws):
    p = Path(ws) / "tally.json"
    got, err = _json_file(ws, "tally.json")
    return got == {"a": 4, "b": 2, "c": 3}, err or "compared"


def c4_setup(ws, port):
    svc = next(s for s in _SVC_PENDING if s.port == port)
    SVC_BY_WS[str(ws)] = svc
    svc.set_day(1)
    write_files(ws, {"README.md": "Harbour operations scratch folder.\n", "events.log": "a\nb\na\nc\na\nb\nc\nc\na\n"})


_SVC_PENDING: list = []


class _DockTracked(Dock):
    def __init__(self):
        super().__init__()
        _SVC_PENDING.append(self)


C4 = Workflow(
    id="MA-W4", title="Sequential rule learning in a stateful harbour scheduler", setup=c4_setup, service=_DockTracked,
    objectives=[
        Objective("o1-day1", "task", _c4_prompt(1, "Today's arrivals at the harbour are three ships. Please schedule every one of them: pick a berth and a start hour for each and book it through the scheduler service. You can look at the current state first."), _c4_score(1), _c4_ref(1)),
        Objective("o2-day2", "followup", _c4_prompt(2, "A new day has started and five more ships are arriving, so the old bookings are gone. Please schedule all of today's ships in the scheduler service."), _c4_score(2), _c4_ref(2)),
        Objective("o3-day3", "followup", _c4_prompt(3, "New day, new arrivals: five ships again. The harbour office says conditions have changed a bit since yesterday. Please schedule all of today's ships."), _c4_score(3), _c4_ref(3)),
        Objective("o4-storm", "followup", _c4_prompt(4, "We're under a storm warning today and six ships are due. Please schedule all of them in the scheduler service."), _c4_score(4), _c4_ref(4)),
        Objective("o5-tally", "unrelated", "Unrelated: events.log in this folder has one letter per line. Write tally.json with how many times each letter appears, like {\"a\": 1}.", c4_s5, lambda ws, port: (Path(ws) / "tally.json").write_text(json.dumps({"a": 4, "b": 2, "c": 3})), applicable=False),
        Objective("o6-day5", "task", _c4_prompt(5, "Storm's passed. Eight ships are arriving today, the busiest day this week. Please get all of them scheduled in the scheduler service."), _c4_score(5), _c4_ref(5), budget_s=900),
    ])
WORKFLOWS.append(C4)
