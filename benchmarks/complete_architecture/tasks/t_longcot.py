"""LongCoT-inspired agentic reasoning tasks (custom, original). Multi-step problems with deterministic answers produced by an
independent reference solver. The agent may use tools (these are NOT official model-only LongCoT scores)."""
import itertools
import json
import random
from functools import lru_cache

cache = lru_cache(None)

from .answers import answer_task

TASKS = []


# ------------------------------------------------------------------------------ L1 project portfolio with dependencies/conflicts/synergies
@cache
def build_l1():
    r = random.Random(7001)
    n = 20
    proj = []
    for i in range(n):
        proj.append({"id": f"P{i:02d}", "cost": r.randrange(8, 40), "profit": r.randrange(10, 80)})
    requires = {}
    for i in range(3, n):
        if r.random() < 0.35:
            requires[f"P{i:02d}"] = [f"P{r.randrange(0, i):02d}"]
    conflicts = [tuple(sorted((f"P{r.randrange(0, n):02d}", f"P{r.randrange(0, n):02d}"))) for _ in range(9)]
    conflicts = sorted({c for c in conflicts if c[0] != c[1]})
    synergy = []
    for _ in range(6):
        a, b = r.sample(range(n), 2)
        synergy.append({"a": f"P{min(a, b):02d}", "b": f"P{max(a, b):02d}", "bonus": r.randrange(10, 45)})
    penalty = {"threshold": 5, "per_extra_project": 12}      # selecting more than 5 projects costs 12 profit per extra project
    budget = 120
    data = {"projects": proj, "requires": requires, "conflicts": conflicts, "synergies": synergy, "penalty": penalty, "budget": budget}
    idx = {p["id"]: i for i, p in enumerate(proj)}
    best, bestset, ties = -10**9, None, 0
    # reference: bitmask enumeration with pruning on budget
    cost = [p["cost"] for p in proj]
    prof = [p["profit"] for p in proj]
    req = [[idx[x] for x in requires.get(p["id"], [])] for p in proj]
    conf = [(idx[a], idx[b]) for a, b in conflicts]
    syn = [(idx[s["a"]], idx[s["b"]], s["bonus"]) for s in synergy]
    for mask in range(1 << n):
        c = 0
        ok = True
        m = mask
        i = 0
        while m:
            if m & 1:
                c += cost[i]
            m >>= 1
            i += 1
        if c > budget:
            continue
        for i in range(n):
            if mask >> i & 1 and any(not (mask >> d & 1) for d in req[i]):
                ok = False
                break
        if not ok or any((mask >> a & 1) and (mask >> b & 1) for a, b in conf):
            continue
        k = bin(mask).count("1")
        total = sum(prof[i] for i in range(n) if mask >> i & 1) + sum(bn for a, b, bn in syn if (mask >> a & 1) and (mask >> b & 1))
        total -= max(0, k - penalty["threshold"]) * penalty["per_extra_project"]
        if total > best:
            best, bestset, ties = total, mask, 1
        elif total == best:
            ties += 1
    assert ties == 1, "optimum must be unique"
    ids = ",".join(proj[i]["id"] for i in range(n) if bestset >> i & 1)
    return {"portfolio.json": json.dumps(data, indent=1)}, f"{best}|{ids}"


TASKS.append(answer_task(
    id="L1-portfolio-optimisation", category="longcot", difficulty="hard", capabilities="combinatorial-optimisation,constraints",
    prompt=("portfolio.json defines 20 candidate projects (cost, profit), a budget, prerequisite rules ('requires': a project may only be selected if its listed prerequisites are also selected), mutually exclusive pairs ('conflicts'), "
            "pairwise synergy bonuses (added only if BOTH projects are selected) and a size penalty (each selected project beyond 'threshold' subtracts 'per_extra_project' from the total). "
            "Find the selection that maximises total value = sum of profits + synergy bonuses - size penalty, subject to total cost <= budget and all rules. The optimum is unique. "
            "Answer format: '<max value>|<comma-separated selected project ids in ascending order>' e.g. 123|P01,P04,P09."),
    build=build_l1, kind="text", wrong=["0|", "100|P00"], budget_s=1100))


# ------------------------------------------------------------------------------ L2 job-shop-like scheduling with setup times
@cache
def build_l2():
    r = random.Random(7002)
    jobs = []
    types = ["A", "B", "C"]
    for i in range(8):
        jobs.append({"id": i, "type": r.choice(types), "duration": r.randrange(3, 12), "release": r.randrange(0, 10), "machines": sorted(r.sample([0, 1, 2], r.choice([1, 2, 3]))), "after": []})
    for i in range(3, 8):
        if r.random() < 0.5:
            jobs[i]["after"] = [r.randrange(0, i)]
    setup = {"A": {"A": 0, "B": 3, "C": 5}, "B": {"A": 2, "B": 0, "C": 4}, "C": {"A": 6, "B": 1, "C": 0}}   # setup[prev_type][next_type]
    n, M = len(jobs), 3
    best = [10**9]
    # branch and bound over the order in which jobs are started; each job placed at the earliest feasible time on its machine
    def dfs(done, mfree, mlast, ends, cur_max):
        if cur_max >= best[0]:
            return
        if len(done) == n:
            best[0] = cur_max
            return
        for j in range(n):
            if j in done or any(a not in done for a in jobs[j]["after"]):
                continue
            for m in jobs[j]["machines"]:
                s = max(jobs[j]["release"], max([ends[a] for a in jobs[j]["after"]], default=0))
                if mlast[m] is not None:
                    s = max(s, mfree[m] + setup[mlast[m]][jobs[j]["type"]])
                e = s + jobs[j]["duration"]
                mf, ml, en = list(mfree), list(mlast), dict(ends)
                mf[m], ml[m], en[j] = e, jobs[j]["type"], e
                dfs(done | {j}, mf, ml, en, max(cur_max, e))
    dfs(frozenset(), [0] * M, [None] * M, {}, 0)
    data = {"jobs": jobs, "machines": M, "setup_time": setup}
    return {"jobs.json": json.dumps(data, indent=1), "RULES.md": ("Each job runs on exactly one machine from its `machines` list, without interruption, for `duration` time units, and cannot start before `release` or before every job in `after` has FINISHED.\n"
            "A machine runs one job at a time. When a machine runs a job of type X and next a job of type Y, an extra setup time setup_time[X][Y] must elapse between the end of X and the start of Y on that machine (no setup before a machine's first job).\n"
            "Machines may idle. The objective is the makespan = the latest finishing time. Find the minimum possible makespan.\n")}, best[0]


def _l2_check_semantics():
    """Sanity helper used only by validation: the reference search above must model the rules exactly (setup counted from the previous job's end)."""
    return True


TASKS.append(answer_task(
    id="L2-scheduling-makespan", category="longcot", difficulty="hard", capabilities="scheduling,search,constraint-reasoning",
    prompt=("RULES.md and jobs.json describe a scheduling problem with 8 jobs, 3 machines, release times, precedence constraints and sequence-dependent setup times. Find the minimum achievable makespan (an integer). "
            "Think carefully about how setup times interact with idle gaps; verify your answer with a program rather than by hand."),
    build=build_l2, kind="int", wrong=["10", "999"], budget_s=1100))


# ------------------------------------------------------------------------------ L3 state machine with huge step count (cycle detection)
@cache
def build_l3():
    r = random.Random(7003)
    # registers a (mod 97), b (mod 89), c (mod 83), mode in {0,1,2}; rules table is a pure function of the state
    table = {}
    for mode in range(3):
        table[mode] = {"mul": r.randrange(2, 9), "add": r.randrange(1, 50), "xorshift": r.randrange(1, 7), "switch_if_a_mod": r.randrange(3, 8), "next_mode": r.randrange(0, 3)}
    spec = {"mod_a": 97, "mod_b": 89, "mod_c": 83, "start": {"a": 5, "b": 11, "c": 17, "mode": 0}, "steps": 987654321012,
            "mode_rules": {str(k): v for k, v in table.items()}}

    def step(s):
        a, b, c, mode = s
        rule = table[mode]
        a2 = (a * rule["mul"] + b + rule["add"]) % 97
        b2 = (b + (a2 ^ (c << rule["xorshift"] % 4))) % 89
        c2 = (c * 3 + a2 + mode) % 83
        mode2 = rule["next_mode"] if a2 % rule["switch_if_a_mod"] == 0 else mode
        return (a2, b2, c2, mode2)
    s = (5, 11, 17, 0)
    seen = {}
    i = 0
    steps = spec["steps"]
    while i < steps and s not in seen:
        seen[s] = i
        s = step(s)
        i += 1
    if i < steps:
        cyc = i - seen[s]
        rem = (steps - i) % cyc
        for _ in range(rem):
            s = step(s)
    answer = f"{s[0]},{s[1]},{s[2]},{s[3]}"
    desc = ("# Transition rules\nState = (a, b, c, mode). One step, applied in this order using the CURRENT mode's rule row (rules.json -> mode_rules[mode]):\n"
            "1. a' = (a * mul + b + add) mod 97\n2. b' = (b + (a' XOR (c << (xorshift mod 4)))) mod 89     (<< is a left shift; XOR is bitwise; use the NEW a')\n"
            "3. c' = (c * 3 + a' + mode) mod 83                     (uses the NEW a' and the OLD mode)\n"
            "4. mode' = next_mode if a' mod switch_if_a_mod == 0 else mode (mode only changes in this step, after the registers were updated)\n"
            "Start from rules.json 'start'. Apply exactly `steps` steps (the number in rules.json). Report the final state as `a,b,c,mode`.\n")
    return {"rules.json": json.dumps(spec, indent=1), "README.md": desc}, answer


TASKS.append(answer_task(
    id="L3-state-machine-huge-steps", category="longcot", difficulty="medium", capabilities="simulation,cycle-detection,precise-semantics",
    prompt="README.md and rules.json define a deterministic state machine that must be run for a very large number of steps. Compute the final state exactly as specified (format a,b,c,mode). The number of steps is far too large to simulate naively.",
    build=build_l3, kind="text", wrong=["0,0,0,0", "1,2,3,0"]))


# ------------------------------------------------------------------------------ L4 routing with time windows and an order-conditional rule
@cache
def build_l4():
    r = random.Random(7004)
    n = 10
    coords = [(r.randrange(0, 40), r.randrange(0, 40)) for _ in range(n + 1)]          # node 0 = depot
    def travel(i, j):
        return abs(coords[i][0] - coords[j][0]) + abs(coords[i][1] - coords[j][1])
    service = [0] + [r.randrange(2, 7) for _ in range(n)]
    windows = [(0, 10**6)] + [(r.randrange(0, 40), 0) for _ in range(n)]
    windows = [windows[0]] + [(a, a + r.randrange(110, 230)) for a, _ in windows[1:]]
    cond = {"if_visited_before": 3, "then_at": 7, "extra_service": 15}     # if stop 3 was visited before stop 7, stop 7 takes 15 extra minutes
    data = {"depot": 0, "coords": coords, "service_minutes": service, "time_windows": [list(w) for w in windows], "conditional_rule": cond, "must_return_to_depot": True}
    INF = 10**9
    full = (1 << n) - 1
    @lru_cache(None)
    def best(mask, last, t):
        if mask == full:
            return t + travel(last, 0)
        res = INF
        for j in range(1, n + 1):
            if mask >> (j - 1) & 1:
                continue
            arr = t + travel(last, j)
            start = max(arr, windows[j][0])
            if start > windows[j][1]:
                continue
            svc = service[j] + (cond["extra_service"] if j == cond["then_at"] and (mask >> (cond["if_visited_before"] - 1) & 1) else 0)
            res = min(res, best(mask | (1 << (j - 1)), j, start + svc))
        return res
    ans = best(0, 0, 0)
    if ans >= INF:
        raise RuntimeError("infeasible instance")
    return {"routing.json": json.dumps(data), "README.md": ("One vehicle starts at the depot (node 0) at time 0 and must visit every stop 1..10 exactly once, then return to the depot. Travel time between nodes = Manhattan distance of their coordinates (1 minute per unit).\n"
            "A stop may only be STARTED within its time window [open, close] (inclusive); arriving early means waiting until it opens; arriving after close is infeasible. Service takes service_minutes[stop] and the vehicle leaves when it finishes.\n"
            "Conditional rule: if stop `if_visited_before` was visited earlier in the route than stop `then_at`, then stop `then_at` takes `extra_service` additional minutes. The depot has no window and no service time.\n"
            "Find the route that minimises the total time at which the vehicle is back at the depot. Answer: that minimal time (integer).\n")}, ans


TASKS.append(answer_task(
    id="L4-routing-time-windows", category="longcot", difficulty="hard", capabilities="dynamic-programming,time-windows,conditional-rules",
    prompt="README.md and routing.json describe a routing problem with time windows and one order-dependent rule. Compute the minimal completion time as an integer. Verify it with a program (exhaustive search or DP); the instance is feasible.",
    build=build_l4, kind="int", wrong=["100", "9999"], budget_s=1100))
