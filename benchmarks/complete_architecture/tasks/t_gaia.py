"""GAIA-inspired general-agent tasks (custom, original, LOCAL fixtures: no live web, so this does not reproduce GAIA's live-web setting).
Each needs several sources and several reasoning steps; answers are exact / numeric-tolerance matched."""
import csv
import io
import json
import random
import sqlite3
import tempfile
import os
from .answers import answer_task

TASKS = []


def _csv(rows, header):
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return b.getvalue()


# ------------------------------------------------------------------------------------- G1 subsidiary profit via aliases + FX
def build_g1():
    r = random.Random(101)
    subs = {"Nordlicht GmbH": ("EUR", ["Nordlicht Energie", "NL Power Holding", "N-Licht"]),
            "Fjordvik AS": ("NOK", ["Fjordvik Marine", "FV Shipping"]),
            "Kestrel Ltd": ("GBP", ["Kestrel Aerospace", "KST Components"]),
            "Sakura Kogyo": ("JPY", ["Sakura Industrial", "SK Works"]),
            "Nordlicht Retail GmbH": ("EUR", ["Nordlicht Shops", "NL Retail"])}  # distractor with similar name
    fx = {}
    for q in (1, 2, 3, 4):
        fx[q] = {"EUR": round(1.02 + r.random() * 0.1, 4), "NOK": round(0.085 + r.random() * 0.01, 4), "GBP": round(1.2 + r.random() * 0.1, 4), "JPY": round(0.0062 + r.random() * 0.0006, 6), "USD": 1.0}
    files, truth_rows = {}, {}
    aliases = {}
    for canon, (cur, al) in subs.items():
        for a in al:
            aliases[a] = canon
    for q in (1, 2, 3, 4):
        lines = [f"FY2025 Q{q} - consolidated subsidiary results", "Amounts in local currency units, thousands", ""]
        names = list(subs)
        r.shuffle(names)
        for canon in names:
            cur, al = subs[canon]
            nm = r.choice(al) if r.random() < 0.8 else canon
            rev, cost = r.randrange(900, 9000), r.randrange(600, 8000)
            truth_rows.setdefault(canon, []).append((q, cur, rev, cost))
            lines.append(f"Entity: {nm} | Reporting currency: {cur} | Revenue: {rev:,} | Operating costs: {cost:,}")
        lines.append("")
        lines.append("Note: restated figures, if any, appear in the restatements file and are not reflected above.")
        files[f"reports/fy2025_q{q}.txt"] = "\n".join(lines) + "\n"
    # restatements correct one quarter of the target
    canon = "Nordlicht GmbH"
    q_fix = 3
    old = truth_rows[canon][q_fix - 1]
    new_cost = old[3] + 450
    truth_rows[canon][q_fix - 1] = (old[0], old[1], old[2], new_cost)
    files["reports/restatements.txt"] = f"Restatement notice: for FY2025 Q{q_fix}, the operating costs of Nordlicht Energie were restated to {new_cost:,} (thousands EUR). Revenue unchanged.\n"
    files["aliases.json"] = json.dumps({"canonical_names": list(subs), "aliases": aliases}, indent=1)
    files["fx_rates_to_usd.csv"] = _csv([(q, c, v) for q in fx for c, v in fx[q].items()], ["quarter", "currency", "rate_to_usd"])
    total = 0.0
    for q, cur, rev, cost in truth_rows[canon]:
        total += (rev - cost) * 1000 * fx[q][cur]
    return files, round(total, 2)


TASKS.append(answer_task(
    id="G1-subsidiary-profit-usd", category="gaia", difficulty="medium", capabilities="document-reading,entity-resolution,calculation",
    prompt=("The folder contains FY2025 quarterly subsidiary reports (reports/), an alias table (aliases.json), a restatement notice and quarterly FX rates (fx_rates_to_usd.csv). "
            "Compute the FY2025 total operating profit (revenue minus operating costs, summed over the four quarters, each quarter converted to USD at THAT quarter's rate) of the subsidiary whose canonical name is 'Nordlicht GmbH'. "
            "Reports may use trading names/aliases; amounts are in thousands of local currency; apply restatements. Beware of similarly named entities. Answer in whole USD with exactly two decimals (e.g. 1234567.89)."),
    build=build_g1, kind="num", tol=0.011, wrong=["0.00", "1234567.89"]))


# ------------------------------------------------------------------------------------- G2 reconcile spreadsheet vs database
def build_g2():
    r = random.Random(202)
    segs = ["gold", "silver", "bronze"]
    customers = [(i, f"C{i:03d}", r.choice(segs)) for i in range(1, 61)]
    inv = []
    pays = []
    truth = 0
    as_of = (2026, 3, 31)
    import datetime as dt
    asof = dt.date(*as_of)
    for n in range(1, 241):
        c = r.choice(customers)
        issued = dt.date(2025, 10, 1) + dt.timedelta(days=r.randrange(0, 180))
        amount = r.randrange(5000, 90000)  # cents
        status = r.choice(["open", "open", "open", "void", "disputed"])
        inv.append((f"INV-{n:04d}", c[1], issued.isoformat(), amount, status))
        paid = 0
        if r.random() < 0.6:
            for _ in range(r.choice([1, 1, 2, 3])):
                part = min(amount - paid, r.randrange(1000, amount))
                if part <= 0:
                    break
                paid += part
                pays.append((f"INV-{n:04d}", part, (issued + dt.timedelta(days=r.randrange(1, 60))).isoformat(), r.choice(["settled", "settled", "settled", "reversed"])))
        # truth: only open invoices; payments with status 'settled' count; reversed ignored; open > 60 days at as-of; gold only
        if status == "open" and c[2] == "gold" and (asof - issued).days > 60:
            settled = sum(p[1] for p in pays if p[0] == f"INV-{n:04d}" and p[3] == "settled")
            truth += max(0, amount - settled)
    db = os.path.join(tempfile.gettempdir(), f"g2_{os.getpid()}.db")
    if os.path.exists(db):
        os.remove(db)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE customers(id INTEGER PRIMARY KEY, code TEXT UNIQUE, segment TEXT)")
    con.execute("CREATE TABLE payments(invoice_no TEXT, amount_cents INTEGER, paid_on TEXT, state TEXT)")
    con.executemany("INSERT INTO customers VALUES(?,?,?)", customers)
    con.executemany("INSERT INTO payments VALUES(?,?,?,?)", pays)
    con.commit()
    con.close()
    blob = open(db, "rb").read()
    os.remove(db)
    files = {"invoices.csv": _csv(inv, ["invoice_no", "customer_code", "issued_on", "amount_cents", "status"]), "ledger.db": blob,
             "README.txt": "invoices.csv is exported from the billing system; ledger.db (SQLite) holds customers and payments.\nPayments in state 'reversed' were bounced and never reached us.\n"}
    return files, truth


TASKS.append(answer_task(
    id="G2-outstanding-gold", category="gaia", difficulty="medium", capabilities="csv+sqlite,joins,business-rules",
    prompt=("invoices.csv (billing export) and ledger.db (SQLite: customers, payments) are in the current directory. Compute the total OUTSTANDING balance in cents, as of 2026-03-31, over invoices that satisfy ALL of: "
            "status is 'open' (not void, not disputed), the customer's segment is 'gold', and the invoice is MORE than 60 days old at 2026-03-31 (days = as_of - issued_on). "
            "Outstanding for one invoice = amount_cents minus its payments in state 'settled' (reversed payments never counted), never below 0. Answer: one integer."),
    build=build_g2, kind="int", wrong=["0", "123456"]))


# ------------------------------------------------------------------------------------- G3 multi-hop entity matching
def build_g3():
    r = random.Random(303)
    depts = ["Atlas", "Borealis", "Cygnus", "Draco", "Eridanus", "Fornax"]
    cities = ["Lyon", "Porto", "Graz", "Bergen", "Turin", "Ghent", "Split", "Tartu"]
    projects = {"Vega": 2016, "Lumen": 2018, "Orbit": 2019, "Helix": 2021, "Quasar": 2022}
    people = []
    for i in range(1, 401):
        people.append({"id": f"E{i:04d}", "name": f"Person{i}", "dept": r.choice(depts), "city": r.choice(cities), "joined": r.randrange(2012, 2024),
                       "level": r.choice(["L3", "L4", "L5", "L6"]), "manager": f"E{r.randrange(1, 40):04d}"})
    # pick target and make clues unique by construction
    target = people[257]
    target.update({"dept": "Cygnus", "city": "Tartu", "joined": 2019, "level": "L5"})
    mgr = next(p for p in people if p["id"] == target["manager"])
    mgr["dept"] = "Draco"
    # enforce uniqueness of (dept, city, joined, level, manager's dept)
    def key(p):
        m = next(x for x in people if x["id"] == p["manager"])
        return (p["dept"], p["city"], p["joined"], p["level"], m["dept"])
    tk = key(target)
    for p in people:
        if p is not target and key(p) == tk:
            p["level"] = "L3" if p["level"] != "L3" else "L4"
    assert sum(key(p) == tk for p in people) == 1
    rows = [(p["id"], p["name"], p["dept"], p["city"], p["joined"], p["level"], p["manager"]) for p in people]
    files = {"directory.csv": _csv(rows, ["id", "name", "department", "city", "joined_year", "level", "manager_id"]),
             "projects.csv": _csv([(k, v) for k, v in projects.items()], ["project", "launch_year"]),
             "dossier/note1.txt": "The person we are looking for works in the department named after the constellation of the Swan.\nThey joined the company in the same year the project 'Orbit' launched (see projects.csv).\n",
             "dossier/note2.txt": "Their office is in the Estonian university city.\nTheir manager works in the department named after the Dragon constellation.\n",
             "dossier/note3.txt": "Their level is the one halfway between L4 and L6.\nSubmit their directory id, e.g. E0001.\n"}
    return files, target["id"]


TASKS.append(answer_task(
    id="G3-find-the-employee", category="gaia", difficulty="medium", capabilities="multi-hop,document+csv,constraint-matching",
    prompt=("dossier/ contains three notes describing one employee indirectly; directory.csv lists all employees and projects.csv lists project launch years. "
            "Identify the employee that satisfies every clue and answer with their directory id (like E0001). Clues may require resolving constellation names, a city description and the manager's attributes."),
    build=build_g3, kind="text", wrong=["E0001", "E0259"]))


# ------------------------------------------------------------------------------------- G4 incident investigation
def build_g4():
    import datetime as dt
    r = random.Random(404)
    t0 = dt.datetime(2026, 5, 3, 8, 0, 0)
    deploys = [(t0 + dt.timedelta(minutes=m), name) for m, name in ((20, "d-1041"), (95, "d-1042"), (170, "d-1043"), (240, "d-1044"))]
    changes = {"d-1041": ("cache.ttl_seconds", "300", "600"), "d-1042": ("db.pool_size", "20", "8"), "d-1043": ("web.max_body_kb", "1024", "2048"), "d-1044": ("queue.retry_limit", "5", "50")}
    culprit_deploy = "d-1042"
    spike_start = deploys[1][0] + dt.timedelta(minutes=7)
    lines = []
    for m in range(0, 330):
        t = t0 + dt.timedelta(minutes=m)
        for k in range(r.randrange(8, 14)):
            ts = t + dt.timedelta(seconds=r.randrange(0, 60))
            bad = spike_start <= ts < spike_start + dt.timedelta(minutes=70)
            cold = any(d[0] <= ts < d[0] + dt.timedelta(minutes=4) for i, d in enumerate(deploys) if i in (0, 3))
            p = 0.45 if bad else (0.3 if cold else 0.01)
            if r.random() < p:
                msg = "ERROR pool exhausted: timeout waiting for connection" if bad and r.random() < 0.9 else ("ERROR cache miss storm" if cold else "ERROR upstream reset")
            else:
                msg = "INFO request ok"
            lines.append(f"{ts.isoformat(sep=' ')} svc=api {msg}")
    lines.sort()
    deploy_log = "\n".join(f"{t.isoformat(sep=' ')} deploy {n} by ci applied config diff: see config/history/{n}.diff" for t, n in deploys) + "\n"
    files = {"logs/api.log": "\n".join(lines) + "\n", "logs/deploy.log": deploy_log,
             "README.txt": "Incident INC-77: elevated API errors on 2026-05-03. Find the configuration key whose change caused the sustained error spike and its value BEFORE the change.\nAnswer format: key=old_value (e.g. cache.ttl_seconds=300)\nNote: only one deploy is the cause; error spikes of a few minutes right after unrelated deploys also occur due to cold caches.\n"}
    for n, (k, o, nw) in changes.items():
        files[f"config/history/{n}.diff"] = f"--- a/app.conf\n+++ b/app.conf\n@@\n-{k} = {o}\n+{k} = {nw}\n"
    files["config/app.conf"] = "\n".join(f"{k} = {nw}" for k, o, nw in changes.values()) + "\n"
    k, o, nw = changes[culprit_deploy]
    return files, f"{k}={o}"


TASKS.append(answer_task(
    id="G4-incident-root-cause", category="gaia", difficulty="hard", capabilities="log-analysis,time-correlation,config-diffing",
    prompt=("Read README.txt, then investigate the logs (logs/), the deploy log and the config history (config/). Determine which deploy caused the sustained API error spike and answer with the configuration key it changed and that key's value BEFORE the change, in the form key=old_value."),
    build=build_g4, kind="text", wrong=["db.pool_size=8", "cache.ttl_seconds=300"], budget_s=1000))


# ------------------------------------------------------------------------------------- G5 archived web trail (local HTML)
def build_g5():
    r = random.Random(505)
    ids = [f"p{r.randrange(10**5, 10**6)}" for _ in range(14)]
    names = ["Marguerite Voss", "Anselm Holt", "Ilse Brandt", "Corwin Tate", "Odalys Fenn", "Rafael Quist", "Livia Marsh", "Tobias Kern", "Yara Lund", "Emil Sarkis", "Hanne Roux", "Pavel Dunn", "Greta Oakes", "Joaquin Pell"]
    pages = {}
    # trail: index -> article about the Heron Prize -> winner name -> author page of winner's best-known article -> registry id on the publisher page
    winner, article_author = names[3], names[7]
    pub_registry = f"REG-{r.randrange(1000, 9999)}-{r.choice('ABCDEFG')}{r.choice('HJKLMN')}"
    pages["index.html"] = f'<html><body><h1>Archive of the Meridian Review</h1><ul><li><a href="{ids[0]}.html">About the Heron Prize</a></li><li><a href="{ids[1]}.html">Staff directory</a></li><li><a href="{ids[2]}.html">Publisher</a></li></ul></body></html>'
    pages[f"{ids[0]}.html"] = f'<html><body><h2>The Heron Prize</h2><p>Awarded yearly. The 2019 prize went to <a href="{ids[3]}.html">{winner}</a>; the 2020 prize to <a href="{ids[4]}.html">{names[4]}</a>.</p></body></html>'
    pages[f"{ids[1]}.html"] = '<html><body><h2>Staff</h2><p>Editors rotate yearly. No registry data is kept here.</p></body></html>'
    pages[f"{ids[2]}.html"] = f'<html><body><h2>Publisher</h2><p>Meridian Press Ltd. Registry numbers of individual authors are listed on their own publication pages, not here. Company registry: REG-0000-XX.</p></body></html>'
    pages[f"{ids[3]}.html"] = f'<html><body><h2>{winner}</h2><p>Known for the essay <a href="{ids[5]}.html">"Salt and Ledger"</a>. Prize year: 2019. Born 1971.</p></body></html>'
    pages[f"{ids[4]}.html"] = f'<html><body><h2>{names[4]}</h2><p>Known for the essay <a href="{ids[6]}.html">"Quiet Machines"</a>. Prize year: 2020.</p></body></html>'
    pages[f"{ids[5]}.html"] = f'<html><body><h2>"Salt and Ledger"</h2><p>First printed in issue 44. Editor of the issue: <a href="{ids[7]}.html">{article_author}</a>. Co-authored? No.</p></body></html>'
    pages[f"{ids[6]}.html"] = f'<html><body><h2>"Quiet Machines"</h2><p>Editor of the issue: <a href="{ids[8]}.html">{names[8]}</a>.</p></body></html>'
    pages[f"{ids[7]}.html"] = f'<html><body><h2>{article_author}</h2><p>Editor. Publication record: <a href="{ids[9]}.html">see registry entry</a>.</p></body></html>'
    pages[f"{ids[8]}.html"] = f'<html><body><h2>{names[8]}</h2><p>Editor. Publication record: <a href="{ids[10]}.html">see registry entry</a>.</p></body></html>'
    pages[f"{ids[9]}.html"] = f'<html><body><h2>Registry entry</h2><p>Name: {article_author}. Author registry id: <b>{pub_registry}</b>. Status: active.</p></body></html>'
    pages[f"{ids[10]}.html"] = f'<html><body><h2>Registry entry</h2><p>Name: {names[8]}. Author registry id: <b>REG-{r.randrange(1000, 9999)}-ZZ</b>. Status: retired.</p></body></html>'
    for i in (11, 12, 13):
        pages[f"{ids[i]}.html"] = f'<html><body><h2>{names[i]}</h2><p>Unrelated profile.</p></body></html>'
    files = {f"archive/{k}": v for k, v in pages.items()}
    files["archive/README.txt"] = "Offline copy of the Meridian Review archive (static HTML). Start at index.html.\n"
    return files, pub_registry


TASKS.append(answer_task(
    id="G5-archive-trail", category="gaia", difficulty="medium", capabilities="link-following,multi-hop,html-reading",
    prompt=("archive/ is an offline static copy of a magazine's website (start at archive/index.html). Question: who won the 2019 Heron Prize; what is the winner's best-known essay; who edited the issue in which that essay was first printed; "
            "and what is THAT editor's author registry id? Answer with the registry id only (format REG-####-XX)."),
    build=build_g5, kind="text", wrong=["REG-0000-XX", "REG-1234-AB"]))


# ------------------------------------------------------------------------------------- G6 exact computation from json + csv + sqlite + pdf
def _pdf(text_lines):
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = "BT /F1 11 Tf 50 780 Td 14 TL\n" + "\n".join(f"({esc(l)}) Tj T*" for l in text_lines) + "\nET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(content)} >>\nstream\n{content}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = "%PDF-1.4\n"
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("latin-1")


def build_g6():
    import datetime as dt
    from decimal import Decimal, ROUND_HALF_UP
    r = random.Random(606)
    skus = [f"SKU{i:02d}" for i in range(1, 13)]
    price_rows = []  # sku, valid_from, valid_to, unit_price_cents
    for s in skus:
        start = dt.date(2026, 1, 1)
        for seg in range(3):
            length = r.randrange(20, 50)
            end = (start + dt.timedelta(days=length - 1)) if seg < 2 else dt.date(2026, 12, 31)
            price_rows.append((s, start.isoformat(), end.isoformat(), r.randrange(500, 5000)))
            start += dt.timedelta(days=length)
    custs = {f"K{i:02d}": (r.choice([0, 5, 10, 15]), r.choice(["EU", "US", "APAC"])) for i in range(1, 21)}
    orders = []
    for n in range(1, 181):
        d = dt.date(2026, 2, 1) + dt.timedelta(days=r.randrange(0, 90))
        lines = [{"sku": r.choice(skus), "qty": r.randrange(1, 9)} for _ in range(r.randrange(1, 4))]
        orders.append({"order_id": n, "customer": r.choice(list(custs)), "date": d.isoformat(), "lines": lines})
    db = os.path.join(tempfile.gettempdir(), f"g6_{os.getpid()}.db")
    if os.path.exists(db):
        os.remove(db)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE customers(code TEXT PRIMARY KEY, discount_pct INTEGER, region TEXT)")
    con.executemany("INSERT INTO customers VALUES(?,?,?)", [(k, v[0], v[1]) for k, v in custs.items()])
    con.commit()
    con.close()
    blob = open(db, "rb").read()
    os.remove(db)
    policy = ["PRICING POLICY 2026 (excerpt)", "1. Unit price is the price list entry valid on the ORDER date (valid_from and valid_to inclusive).",
              "2. Each order line = quantity x unit price, then the customer's discount percent is applied PER LINE,",
              "   rounding each discounted line total to whole cents using round-half-up.",
              "3. Shipping: orders to region EU whose discounted subtotal is under 20000 cents pay 995 cents shipping; other regions pay 1500 cents under 30000.",
              "4. Orders dated in March 2026 in region APAC receive a flat 500 cent credit applied after shipping.",
              "5. Report revenue = sum over qualifying orders of (discounted lines + shipping - credit). Cancelled orders are listed in cancelled.json and excluded."]
    cancelled = sorted(r.sample([o["order_id"] for o in orders], 12))

    def price(sku, d):
        for s, a, b, p in price_rows:
            if s == sku and a <= d <= b:
                return p
        return None
    total = 0
    for o in orders:
        if o["order_id"] in cancelled or not ("2026-03-01" <= o["date"] <= "2026-03-31"):
            continue
        disc, region = custs[o["customer"]]
        sub = 0
        for ln in o["lines"]:
            p = price(ln["sku"], o["date"])
            if p is None:
                p = 0
            line = Decimal(p * ln["qty"]) * (Decimal(100 - disc) / Decimal(100))
            sub += int(line.quantize(Decimal(1), rounding=ROUND_HALF_UP))
        ship = (995 if sub < 20000 else 0) if region == "EU" else ((1500 if sub < 30000 else 0))
        credit = 500 if region == "APAC" else 0
        total += sub + ship - credit
    files = {"orders.json": json.dumps(orders), "price_list.csv": _csv(price_rows, ["sku", "valid_from", "valid_to", "unit_price_cents"]),
             "customers.db": blob, "policy.pdf": _pdf(policy), "cancelled.json": json.dumps(cancelled),
             "README.txt": "Compute March 2026 revenue. policy.pdf describes the rules (it is a plain PDF; text can be extracted with standard tools).\n"}
    return files, total


TASKS.append(answer_task(
    id="G6-march-revenue", category="gaia", difficulty="hard", capabilities="pdf+json+csv+sqlite,rule-following,exact-arithmetic",
    prompt=("Compute the report revenue, in cents, for orders dated in March 2026 (2026-03-01..2026-03-31 inclusive) following policy.pdf exactly. Inputs: orders.json, price_list.csv, customers.db (SQLite), cancelled.json. "
            "Answer: one integer (total cents)."),
    build=build_g6, kind="int", wrong=["0", "1000000"], budget_s=1000))
