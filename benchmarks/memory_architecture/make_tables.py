"""Render markdown tables for the report from results/analysis/summary.json (so the report numbers are generated, not typed)."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = json.loads((HERE / "results" / "analysis" / "summary.json").read_text(encoding="utf-8"))


def n(x, d=0):
    if x is None:
        return "-"
    return f"{x:,.{d}f}" if isinstance(x, (int, float)) else str(x)


def pct(s, t):
    return f"{100 * s / t:.1f}%" if t else "-"


def diff(a, b, d=0, pct_=False):
    if a is None or b is None:
        return "-"
    v = b - a
    return f"{v:+,.{d}f}"


def overall():
    o = S["overall"]
    A, B = o["A"], o["B"]
    cs = S["cost_split"]
    rows = [("Scored objectives", n(A["n"]), n(B["n"]), ""),
            ("Correct objectives", n(A["success"]), n(B["success"]), diff(A["success"], B["success"])),
            ("Failed objectives", n(A["n"] - A["success"]), n(B["n"] - B["success"]), diff(A["n"] - A["success"], B["n"] - B["success"])),
            ("Overall accuracy", pct(A["success"], A["n"]), pct(B["success"], B["n"]), f"{100 * (B['success'] / B['n'] - A['success'] / A['n']):+.1f} pts"),
            ("First-attempt accuracy", pct(A["first_attempt"], A["n"]), pct(B["first_attempt"], B["n"]), f"{100 * (B['first_attempt'] / B['n'] - A['first_attempt'] / A['n']):+.1f} pts"),
            ("Ingestion + experience tokens", n(cs["A"]["static_ingestion"] + cs["A"]["a2_experience"]), n(cs["B"]["static_ingestion"] + cs["B"]["a2_experience"]), diff(cs["A"]["static_ingestion"] + cs["A"]["a2_experience"], cs["B"]["static_ingestion"] + cs["B"]["a2_experience"])),
            ("Memory-writing tokens (all phases)", n(A["memory_tokens"]), n(B["memory_tokens"]), diff(A["memory_tokens"], B["memory_tokens"])),
            ("Learning tokens (all phases)", n(A["learning_tokens"]), n(B["learning_tokens"]), diff(A["learning_tokens"], B["learning_tokens"])),
            ("Evaluation tokens (objectives only)", n(A["tokens_eval"]), n(B["tokens_eval"]), diff(A["tokens_eval"], B["tokens_eval"])),
            ("Total tokens (grand total incl. drain)", n(cs["A"]["grand_total"]), n(cs["B"]["grand_total"]), diff(cs["A"]["grand_total"], cs["B"]["grand_total"])),
            ("Cached input tokens", n(A["cached"]), n(B["cached"]), diff(A["cached"], B["cached"])),
            ("Uncached input tokens", n(A["uncached"]), n(B["uncached"]), diff(A["uncached"], B["uncached"])),
            ("Output tokens", n(A["output"]), n(B["output"]), diff(A["output"], B["output"])),
            ("Tokens per successful objective", n(A["tokens_per_success"]), n(B["tokens_per_success"]), diff(A["tokens_per_success"], B["tokens_per_success"])),
            ("Successful objectives per million tokens", n(A["successes_per_million"], 2), n(B["successes_per_million"], 2), diff(A["successes_per_million"], B["successes_per_million"], 2)),
            ("Memory + history tool calls", n(A["mem_tool_calls"] + A["hist_tool_calls"]), n(B["mem_tool_calls"] + B["hist_tool_calls"]), diff(A["mem_tool_calls"] + A["hist_tool_calls"], B["mem_tool_calls"] + B["hist_tool_calls"])),
            ("Median peak RAM per objective (MB)", n(A["median_ram_mb"], 0), n(B["median_ram_mb"], 0), diff(A["median_ram_mb"], B["median_ram_mb"]))]
    print("| Metric | Original Hermes | Our architecture | Difference (ours - original) |\n|---|---:|---:|---:|")
    for r in rows:
        print("| " + " | ".join(r) + " |")
    p = o["paired"]
    print(f"\nPaired: {p['pairs']} objective pairs; only original correct {p['only_A']}, only ours correct {p['only_B']}, exact McNemar p = {p['mcnemar_exact_p']}; success difference (ours - original) {100 * p.get('success_diff_B_minus_A', 0):+.1f} pts, cluster-bootstrap 95% CI {p.get('success_diff_ci95_cluster')}; token ratio ours/original {p.get('token_ratio_B_over_A')} (CI {p.get('token_ratio_ci95_cluster')}).")


def block(title, key, order=None):
    print(f"\n**{title}**\n")
    print("| Group | n (per arm) | Original success | Our success | Original tokens | Our tokens | Tokens/success original | Tokens/success ours | Paired p | Success diff (ours - orig) [95% CI] |\n|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for k, v in S[key].items():
        if order and k not in order:
            continue
        A, B, p = v["A"], v["B"], v["paired"]
        ci = p.get("success_diff_ci95_cluster")
        d = f"{100 * p.get('success_diff_B_minus_A', 0):+.1f} pts [{100 * ci[0]:+.1f}, {100 * ci[1]:+.1f}]" if ci else "-"
        print(f"| {k} | {A['n']}/{B['n']} | {A['success']} ({pct(A['success'], A['n'])}) | {B['success']} ({pct(B['success'], B['n'])}) | {n(A['tokens_total'])} | {n(B['tokens_total'])} | {n(A['tokens_per_success'])} | {n(B['tokens_per_success'])} | {p['mcnemar_exact_p']} | {d} |")


if __name__ == "__main__":
    print("## Overall\n")
    overall()
    block("Suites", "suites")
    block("Competencies", "competencies")
    block("History scale (static suites)", "scale", ["small", "medium", "large"])
    block("Evidence distance (earliest gold evidence)", "evidence_distance")
    block("Repetition", "rep")
    print("\n**Cost split (tokens)**\n")
    print("| Component | Original | Ours |\n|---|---:|---:|")
    for k in S["cost_split"]["A"]:
        print(f"| {k} | {n(S['cost_split']['A'][k])} | {n(S['cost_split']['B'][k])} |")
    print("\n**Retrieval diagnostics (static questions with gold evidence)**\n")
    print("| Arm | n | gold recall (any context source) | complete-evidence rate | recall via tool results | gold already in system prompt | distractor reach | success if evidence complete | success if incomplete |\n|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for arm, d in S["diagnostics_retrieval"].items():
        print(f"| {arm} | {d['n']} | {d['gold_recall_mean']} | {d['gold_complete_rate']} | {d['gold_via_tool_recall_mean']} | {d['gold_in_system_prompt_rate']} | {d['distractor_reach_mean']} | {d['success_given_complete']} | {d['success_given_incomplete']} |")
    print("\n**Abstention (B5)**\n")
    print("| Arm | unanswerable n | correct abstentions | hallucinated | answerable n | answerable correct | incorrect abstentions | abstained on other (answerable) questions |\n|---|---:|---:|---:|---:|---:|---:|---:|")
    for arm, d in S["abstention"].items():
        print(f"| {arm} | {d['unanswerable_n']} | {d['correct_abstention']} | {d['hallucinated']} | {d['answerable_n']} | {d['answerable_correct']} | {d['incorrect_abstention']} | {d['abstained_on_other_answerable_questions']}/{d['other_answerable_n']} |")
    print("\n**Failure taxonomy (failed static objectives)**\n")
    cats = sorted({c for a in S["failure_taxonomy"].values() for c in a})
    print("| Category | Original | Ours |\n|---|---:|---:|")
    for c in cats:
        print(f"| {c} | {S['failure_taxonomy']['A'].get(c, 0)} | {S['failure_taxonomy']['B'].get(c, 0)} |")
    print("\n**Workflow completion**\n")
    print("| Arm | workflows | completed all 6 | completed all 6 on first attempt |\n|---|---:|---:|---:|")
    for arm, d in S["workflow_completion"].items():
        print(f"| {arm} | {d['workflows']} | {d['completed_all_6']} | {d['completed_first_attempt_all_6']} |")
