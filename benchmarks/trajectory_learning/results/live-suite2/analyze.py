import json, sqlite3, collections, sys, os
R = r"C:\Users\bench\AppData\Local\Temp\claude\s\610569348819\scratchpad\suite2-run"
rows = []
for r in range(3):
    for l in open(f"{R}/rep{r}/results.jsonl", encoding="utf-8"):
        d = json.loads(l); d["rep"] = r; rows.append(d)
print(collections.Counter((d["stage"], d["arm"]) for d in rows))
print("keys", sorted({k for d in rows for k in d}))
# training
print("\n== TRAINING (arm C)")
for d in rows:
    if d["stage"] == "train":
        i = d["inspect"]
        print(d["rep"], d["task"], d["kind"], "first", d["pass_first"], "final", d["pass"], "corr", d.get("corrected"), "tools", i.get("tool_call_count"), "err", i.get("tool_error_results"))
# held / control
print("\n== HELD/CONTROL")
agg = collections.defaultdict(lambda: collections.defaultdict(list))
for d in rows:
    if d["stage"] != "train":
        agg[(d["task"], d.get("kind"))][d["arm"]].append(d)
for (t, k), arms in sorted(agg.items()):
    line = f"{t:22s}{str(k):10s}"
    for a in "ABC":
        L = arms.get(a, [])
        p = sum(1 for x in L if x["pass"]); f = sum(1 for x in L if x.get("pass_first"))
        inj = sum(1 for x in L if x["inspect"].get("injected_procedures"))
        fol = sum(1 for x in L if x["inspect"].get("followed_procedure"))
        line += f" | {a}: pass {p}/{len(L)} first {f} inj {inj} fol {fol}"
    print(line)
# totals per arm per kind
print("\n== TOTALS")
for stage in ("held", "control"):
    pass
kinds = sorted({str(d.get("kind")) for d in rows if d["stage"] != "train"})
for kd in kinds:
    for a in "ABC":
        L = [d for d in rows if d["stage"] != "train" and d["arm"] == a and str(d.get("kind")) == kd]
        if not L: continue
        n = len(L)
        s = lambda f: sum(f(x) for x in L)
        print(kd, a, "n", n, "pass", s(lambda x: x["pass"]), "first", s(lambda x: bool(x.get("pass_first"))),
              "tools", s(lambda x: x["inspect"].get("tool_call_count") or 0),
              "err", s(lambda x: x["inspect"].get("tool_error_results") or 0),
              "in", s(lambda x: x["inspect"].get("input_tokens") or 0),
              "out", s(lambda x: x["inspect"].get("output_tokens") or 0),
              "cache", s(lambda x: x["inspect"].get("cache_read_tokens") or 0),
              "injchars", s(lambda x: x["inspect"].get("injected_chars") or 0),
              "sec", round(s(lambda x: x["turn1"]["seconds"] + (x.get("turn2") or {}).get("seconds", 0))))
# train totals
L = [d for d in rows if d["stage"] == "train"]
print("train n", len(L), "tokens in", sum(x["inspect"].get("input_tokens") or 0 for x in L), "out", sum(x["inspect"].get("output_tokens") or 0 for x in L),
      "cache", sum(x["inspect"].get("cache_read_tokens") or 0 for x in L), "sec", round(sum(x["turn1"]["seconds"] + (x.get("turn2") or {}).get("seconds", 0) for x in L)))
# learning state
print("\n== LEARNING STATE after training")
for r in range(3):
    j = json.load(open(f"{R}/rep{r}/learning_after_training.json", encoding="utf-8"))
    print("rep", r, "keys", list(j)[:10])
    for p in j.get("procedures", []):
        print("  ", {k: (str(v)[:110]) for k, v in p.items() if k in ("id", "state", "validation_level", "title", "text", "version", "conflicts")})
    print("  ledger", json.dumps(j.get("ledger"))[:600])
    print("  jobs", json.dumps(j.get("jobs"))[:500])
